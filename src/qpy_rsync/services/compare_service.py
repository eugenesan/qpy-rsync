from __future__ import annotations

from dataclasses import dataclass
import re
from time import perf_counter
from typing import Callable

from qpy_rsync.backend.diagnostics import clean_qt_noise, debug, debug_timing
from qpy_rsync.backend.process_runner import (
    ProcessResult,
    ProcessState,
    QtProcessRunner,
)
from qpy_rsync.backend.rsync_capabilities import (
    fuzzy_tree_baseline_filter_refused,
    rejected_fuzzy_tree_option,
)
from qpy_rsync.backend.tree_basis import parse_tree_basis_line
from qpy_rsync.backend.rsync_command import build_compare_spec
from qpy_rsync.core.enums import EndpointKind
from qpy_rsync.backend.rsync_parser import (
    ParseResult,
    RsyncParseError,
    parse_record,
)
from qpy_rsync.backend.rsync_command import ITEM_SEPARATOR
from qpy_rsync.backend.sync_progress import SyncProgress, parse_sync_progress
from qpy_rsync.core.models import SyncProfile


@dataclass(slots=True, frozen=True)
class CompareResult:
    parsed: ParseResult
    stderr: str
    exit_code: int


class CompareService:
    def __init__(self, parent: object | None = None) -> None:
        self._delete_enabled = False
        self._cancelled = False
        self._buffer = ""
        # The records are parsed while rsync writes them, so the number of
        # items found can be reported while the comparison runs.
        self._changes: list[object] = []
        self._diagnostics: list[str] = []
        self._parse_error: str | None = None
        self._parse_seconds = 0.0
        self._log_seconds = 0.0
        self._total_seconds = 0.0
        self._started_at: float | None = None
        self._line_count = 0
        self._runner = QtProcessRunner(parent)  # type: ignore[arg-type]
        self.on_started: Callable[[], None] = lambda: None
        self.on_finished: Callable[[CompareResult], None] = lambda _result: None
        self.on_error: Callable[[str], None] = lambda _message: None
        self.on_cancelled: Callable[[], None] = lambda: None
        self.on_log: Callable[[str], None] = lambda _message: None
        self.on_diagnostic: Callable[[str], None] = lambda _message: None
        self.on_progress: Callable[[SyncProgress], None] = lambda _progress: None
        self.on_transient: Callable[[str], None] = lambda _text: None
        # The number of items the comparison has found so far.
        self.on_items: Callable[[int], None] = lambda _count: None
        # Set when a remote receiver rejects a fuzzy-tree option and the
        # compare is repeated at a lower stage.
        self.on_fuzzy_unavailable: Callable[[], None] = lambda: None
        self.on_fuzzy_extended_unavailable: Callable[[], None] = lambda: None
        self.on_fuzzy_link_unavailable: Callable[[], None] = lambda: None
        # Patched-rsync tree-basis advisories seen during the compare dry
        # run; the window aggregates them into the journal summary.
        self.on_tree_basis: Callable[[object], None] = lambda _basis: None
        self._fuzzy_tree_requested = False
        self._fuzzy_tree_extended_requested = False
        self._fuzzy_tree_link_requested = False
        self._fuzzy_tree_retried_options: set[str] = set()
        self._compare_profile: SyncProfile | None = None
        # Indirection is intentional: GUI callbacks are assigned after this service is constructed.
        self._runner.on_stdout = self._stdout_chunk
        self._runner.on_stderr = lambda text: self.on_log(text)
        self._runner.on_finished = self._finish
        self._runner.on_error = lambda message: self.on_error(message)

    def compare(
        self,
        profile: SyncProfile,
        *,
        fuzzy_tree: bool = False,
        fuzzy_tree_extended: bool = False,
        fuzzy_tree_link: bool = False,
    ) -> None:
        self._compare_profile = profile
        self._fuzzy_tree_requested = bool(fuzzy_tree)
        self._fuzzy_tree_extended_requested = bool(fuzzy_tree_extended)
        self._fuzzy_tree_link_requested = bool(fuzzy_tree_link)
        self._fuzzy_tree_retried_options = set()
        self._begin_compare(profile)
        self.on_started()
        self._runner.start(
            build_compare_spec(
                profile,
                fuzzy_tree=self._fuzzy_tree_requested,
                fuzzy_tree_extended=self._fuzzy_tree_extended_requested,
                fuzzy_tree_link=self._fuzzy_tree_link_requested,
            )
        )

    def _begin_compare(self, profile: SyncProfile) -> None:
        self._delete_enabled = profile.transfer.mirror_enabled
        self._cancelled = False
        self._buffer = ""
        self._changes = []
        self._diagnostics = []
        self._parse_error = None
        self._parse_seconds = 0.0
        self._log_seconds = 0.0
        self._total_seconds = 0.0
        self._started_at = perf_counter()
        self._first_stdout_at = None
        self._first_record_at = None
        self._line_count = 0

    def cancel(self) -> None:
        self._cancelled = True
        self._runner.cancel()

    @property
    def state(self) -> ProcessState:
        """Return the state of the rsync process."""
        return self._runner.state

    def pause(self) -> bool:
        """Suspend a running comparison."""
        return self._runner.pause()

    def resume(self) -> bool:
        """Continue a suspended comparison."""
        return self._runner.resume()

    @property
    def paused(self) -> bool:
        return self._runner.paused

    def shutdown(self, timeout_ms: int = 2000) -> None:
        """Stop a running comparison so the window can be closed."""
        self._cancelled = True
        self._runner.shutdown(timeout_ms)

    def _fuzzy_option_active(self, option: str) -> bool:
        if option == "fuzzy-tree-link":
            return self._fuzzy_tree_link_requested
        if option == "fuzzy-tree-extended":
            return self._fuzzy_tree_extended_requested
        if option == "fuzzy-tree":
            return self._fuzzy_tree_requested
        return False

    def _retry_fuzzy_tree_if_rejected(
        self, exit_code: int, stderr_text: str
    ) -> bool:
        """Step down link -> extended -> off; never use upstream plain tree."""
        if self._compare_profile is None:
            return False
        option = rejected_fuzzy_tree_option(exit_code, stderr_text)
        if option is None and fuzzy_tree_baseline_filter_refused(stderr_text):
            option = "fuzzy-tree-baseline-filter"
        if (
            option is None
            or option in self._fuzzy_tree_retried_options
            or (
                option != "fuzzy-tree-baseline-filter"
                and not self._fuzzy_option_active(option)
            )
            or (
                option == "fuzzy-tree-baseline-filter"
                and not self._fuzzy_tree_requested
            )
        ):
            return False
        self._fuzzy_tree_retried_options.add(option)
        if option == "fuzzy-tree-link":
            self._fuzzy_tree_link_requested = False
            self.on_fuzzy_link_unavailable()
            self.on_diagnostic(
                "Remote rsync lacks --fuzzy-tree-link; repeating without "
                "inode sharing."
            )
        elif option == "fuzzy-tree-baseline-filter":
            self._fuzzy_tree_requested = False
            self._fuzzy_tree_extended_requested = False
            self._fuzzy_tree_link_requested = False
            self.on_fuzzy_unavailable()
            self.on_diagnostic(
                "Remote rsync only has baseline --fuzzy-tree, which cannot "
                "be combined with filters; repeating the comparison without "
                "tree matching."
            )
        elif option == "fuzzy-tree-extended":
            self._fuzzy_tree_requested = False
            self._fuzzy_tree_extended_requested = False
            if self._fuzzy_tree_link_requested:
                self._fuzzy_tree_link_requested = False
                self.on_fuzzy_link_unavailable()
            self.on_fuzzy_extended_unavailable()
            self.on_fuzzy_unavailable()
            self.on_diagnostic(
                "Remote rsync lacks --fuzzy-tree-extended; repeating the "
                "comparison without tree matching."
            )
        else:
            self._fuzzy_tree_requested = False
            self._fuzzy_tree_extended_requested = False
            self._fuzzy_tree_link_requested = False
            self.on_fuzzy_unavailable()
            self.on_diagnostic(
                "Remote rsync does not support tree-basis detection; "
                "repeating the comparison without it."
            )
        self._begin_compare(self._compare_profile)
        self._runner.start(
            build_compare_spec(
                self._compare_profile,
                fuzzy_tree=self._fuzzy_tree_requested,
                fuzzy_tree_extended=self._fuzzy_tree_extended_requested,
                fuzzy_tree_link=self._fuzzy_tree_link_requested,
            )
        )
        return True

    def _fuzzy_support_diagnostic(self) -> str | None:
        if self._compare_profile is None or not self._fuzzy_tree_requested:
            return None
        if not {
            self._compare_profile.source.kind,
            self._compare_profile.destination.kind,
        } & {EndpointKind.SSH}:
            return None
        if (
            self._fuzzy_tree_link_requested
            and "fuzzy-tree-link" not in self._fuzzy_tree_retried_options
        ):
            return "Remote rsync --fuzzy-tree-link: supported"
        if (
            self._fuzzy_tree_extended_requested
            and "fuzzy-tree-extended" not in self._fuzzy_tree_retried_options
        ):
            return "Remote rsync --fuzzy-tree-extended: supported"
        if "fuzzy-tree" not in self._fuzzy_tree_retried_options:
            return "Remote rsync --fuzzy-tree: supported"
        return None

    def _stdout_chunk(self, text: str) -> None:
        """Stream rsync output while keeping partial lines buffered.

        Rsync separates itemized records with newlines and progress updates
        with carriage returns. Splitting on both gives complete lines even when
        QProcess delivers arbitrary chunk boundaries.
        """
        if not text:
            return
        # Callers that drive the service directly (tests, replay tools) may
        # not go through compare(); start the total clock on first output too.
        if self._started_at is None:
            self._started_at = perf_counter()
        if getattr(self, "_first_stdout_at", None) is None:
            self._first_stdout_at = perf_counter()
            debug_timing(
                "rsync dry run: first stdout read",
                ms=round((self._first_stdout_at - self._started_at) * 1000, 1),
            )
        self._buffer += text
        parts = re.split(r"[\r\n]", self._buffer)
        self._buffer = parts.pop()
        for line in parts:
            self._emit_line(line)

    def _emit_line(self, line: str) -> None:
        cleaned = line.strip()
        if not cleaned:
            return
        progress = parse_sync_progress(cleaned)
        if progress is not None:
            # Progress and speed belong in the session log only; the journal
            # keeps the itemized records and application states. A remote
            # rsync can append a deletion record directly after the progress
            # counter on the same line, so only stop when there is no record.
            self.on_progress(progress)
            if ITEM_SEPARATOR not in cleaned:
                self.on_transient(cleaned)
                return
        log_started = perf_counter()
        self.on_log(cleaned)
        self._log_seconds += perf_counter() - log_started
        basis = parse_tree_basis_line(cleaned)
        if basis is not None:
            # Per-file advisories reach the raw log only; the journal gets
            # the aggregate at compare finish, never these lines.
            self.on_tree_basis(basis)
            return
        if self._parse_error is not None:
            return
        parse_started = perf_counter()
        try:
            change = parse_record(cleaned, delete_enabled=self._delete_enabled)
        except RsyncParseError as exc:
            self._parse_seconds += perf_counter() - parse_started
            self._parse_error = str(exc)
            return
        self._parse_seconds += perf_counter() - parse_started
        self._line_count += 1
        if change is None:
            self._diagnostics.append(cleaned)
            return
        self._changes.append(change)
        if getattr(self, "_first_record_at", None) is None:
            self._first_record_at = perf_counter()
            debug_timing(
                "rsync dry run: first itemized record",
                ms=round((self._first_record_at - self._started_at) * 1000, 1),
            )
        # Updating the label for every record is visible work in the GUI;
        # a thousand-record cadence is still live but far cheaper.
        if len(self._changes) % 1000 == 0:
            self.on_items(len(self._changes))

    def _finish(self, process: ProcessResult) -> None:
        if self._buffer:
            self._emit_line(self._buffer)
            self._buffer = ""
        if self._started_at is None:
            self._started_at = perf_counter()
        # The total is measured from the start of the operation, not from the
        # sum of parse and journal time: rsync itself and GUI callbacks both
        # take real wall-clock time inside that span.
        self._total_seconds = perf_counter() - self._started_at
        self.on_items(len(self._changes))
        debug_timing(
            "compare.parse",
            lines=self._line_count,
            parse_ms=round(self._parse_seconds * 1000, 1),
            log_ms=round(self._log_seconds * 1000, 1),
            total_ms=round(self._total_seconds * 1000, 1),
        )
        self.on_diagnostic(
            f"Compare parse: {self._line_count:,} line(s), "
            f"parsing {self._parse_seconds:.2f} s, "
            f"journal writes {self._log_seconds:.2f} s, "
            f"total {self._total_seconds:.2f} s."
        )

        debug("compare.finish", exit_code=process.exit_code, stdout=repr(process.stdout[:2000]), stderr=repr(process.stderr[:2000]))
        if self._cancelled:
            self.on_cancelled()
            return
        if process.crashed:
            self.on_error("rsync terminated unexpectedly before comparison completed.")
            return
        if self._retry_fuzzy_tree_if_rejected(process.exit_code, process.stderr):
            return
        if process.exit_code != 0:
            self.on_error(
                f"rsync exited with status {process.exit_code}: "
                f"{clean_qt_noise(process.stderr).strip()}"
            )
            return
        if self._parse_error is not None:
            self.on_error(f"Could not parse rsync output: {self._parse_error}")
            return
        # A caller that fed the whole output at the end instead of
        # streaming it (a synchronous test or a runner) bypasses the
        # streaming path; parse it now so the result is complete.
        if not self._changes and process.stdout:
            from qpy_rsync.backend.rsync_parser import parse_output

            parse_started = perf_counter()
            try:
                parsed = parse_output(
                    process.stdout, delete_enabled=self._delete_enabled
                )
            except ValueError as exc:
                self._parse_seconds += perf_counter() - parse_started
                self.on_error(f"Could not parse rsync output: {exc}")
                return
            self._parse_seconds += perf_counter() - parse_started
            self._changes = list(parsed.changes)
            self._diagnostics = [
                line
                for line in parsed.diagnostics
                if parse_tree_basis_line(line) is None
            ]
            for line in process.stdout.splitlines():
                basis = parse_tree_basis_line(line)
                if basis is not None:
                    self.on_tree_basis(basis)
        parsed = ParseResult(list(self._changes), list(self._diagnostics))
        debug("compare.parsed", changes=len(parsed.changes), diagnostics=len(parsed.diagnostics))
        support = self._fuzzy_support_diagnostic()
        if support is not None:
            self.on_diagnostic(support)
        self.on_finished(CompareResult(parsed, process.stderr, process.exit_code))
