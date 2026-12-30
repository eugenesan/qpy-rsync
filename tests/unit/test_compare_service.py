import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from qpy_rsync.backend.process_runner import ProcessResult
from qpy_rsync.services.compare_service import CompareService
from qpy_rsync.services.plan_validation_service import PlanValidationService


def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_compare_service_streams_records_and_progress() -> None:
    app()
    service = CompareService()
    logs: list[str] = []
    progress: list[object] = []
    counts: list[int] = []
    service.on_log = logs.append
    service.on_progress = progress.append
    service.on_items = counts.append

    service._stdout_chunk(">f.st......|qpy-rsync|8|qpy-rsync|2024/01/01|qpy-rsync|file")
    assert logs == []
    service._stdout_chunk(".txt\n\r             8 100%    0.00kB/s    0:00:00 (xfr#1, to-chk=1/2)\r")
    assert logs == [">f.st......|qpy-rsync|8|qpy-rsync|2024/01/01|qpy-rsync|file.txt"]
    assert len(progress) == 1
    assert progress[0].files_completed == 1
    assert progress[0].percent == 50
    # Progress counts are batched and emitted once when the stream finishes.
    assert counts == []
    service._finish(ProcessResult(0, "", ""))
    assert counts == [1]


def test_compare_service_parses_a_deletion_appended_to_progress() -> None:
    app()
    service = CompareService()
    progress: list[object] = []
    finished: list[object] = []
    service.on_progress = progress.append
    service.on_finished = finished.append
    service._delete_enabled = True
    service._stdout_chunk(
        "23,633,524   0%   22.01GB/s    0:00:00 (xfr#1044, to-chk=0/141820)"
        "*deleting  |qpy-rsync|0|qpy-rsync|1969/12/31-17:00:00|qpy-rsync|"
        "kern-nexus/artifacts/old.img\r"
    )
    assert len(progress) == 1
    service._finish(ProcessResult(0, "", ""))
    assert len(finished) == 1
    changes = finished[0].parsed.changes
    assert [(change.path, change.action.value) for change in changes] == [
        ("kern-nexus/artifacts/old.img", "delete")
    ]


def test_compare_service_reports_cancellation_without_finishing() -> None:
    app()
    service = CompareService()
    finished: list[object] = []
    cancelled: list[bool] = []
    service.on_finished = finished.append
    service.on_cancelled = lambda: cancelled.append(True)
    service._cancelled = True
    service._finish(ProcessResult(0, "", ""))
    assert cancelled == [True]
    assert finished == []


def test_compare_service_reports_crashed_run_as_error() -> None:
    app()
    service = CompareService()
    finished: list[object] = []
    cancelled: list[bool] = []
    errors: list[str] = []
    service.on_finished = finished.append
    service.on_cancelled = lambda: cancelled.append(True)
    service.on_error = errors.append
    service._finish(ProcessResult(-1, "", "", crashed=True))
    assert cancelled == []
    assert finished == []
    assert errors == ["rsync terminated unexpectedly before comparison completed."]


def test_plan_validation_service_streams_stdout() -> None:
    app()
    service = PlanValidationService()
    logs: list[str] = []
    service.on_log = logs.append
    service._stdout_chunk(">f.st......|qpy-rsync|8|qpy-rsync|2024/01/01|qpy-rsync|file.txt\n")
    service._stdout_chunk("             8 100%    0.00kB/s    0:00:00 (xfr#1, to-chk=0/1)\n")
    assert logs == [">f.st......|qpy-rsync|8|qpy-rsync|2024/01/01|qpy-rsync|file.txt"]


def test_transfer_progress_stays_out_of_the_journal() -> None:
    from qpy_rsync.backend.rsync_command import ProcessSpec
    from qpy_rsync.services.sync_service import SyncService

    app()
    service = SyncService()
    logged: list[str] = []
    transient: list[str] = []
    progress: list[object] = []
    service.on_stdout = logged.append
    service.on_transient = transient.append
    service.on_progress = progress.append

    service._handle_stdout(
        ">f+++++++++|qpy-rsync|8|qpy-rsync|2024/01/01|qpy-rsync|file.txt\n\r"
        "             8 100%    0.00kB/s    0:00:00 (xfr#1, to-chk=0/1)\r"
    )
    # Itemized records are derived from the plan; only summaries reach the
    # journal while progress drives the bar and the session log.
    assert logged == []
    assert transient == ["8 100%    0.00kB/s    0:00:00 (xfr#1, to-chk=0/1)"]
    assert len(progress) == 1
    assert progress[0].percent == 100


def test_compare_service_logs_parse_timing_on_finish() -> None:
    app()
    service = CompareService()
    logs: list[str] = []
    diagnostics: list[str] = []
    service.on_log = logs.append
    service.on_diagnostic = diagnostics.append
    service._stdout_chunk(">f+++++++++|qpy-rsync|8|qpy-rsync|2024/01/01|qpy-rsync|file.txt\r")
    service._finish(ProcessResult(0, "", ""))
    assert any("Compare parse:" in line and "line(s)" in line for line in diagnostics)
    assert not any("Compare parse:" in line for line in logs)


def test_first_output_diagnostics_are_reported_once() -> None:
    from qpy_rsync.backend import diagnostics

    app()
    service = CompareService()
    service.on_log = lambda _text: None
    service.on_items = lambda _count: None
    lines: list[str] = []
    diagnostics.set_timing_sink(lines.append)
    diagnostics.set_timing_enabled(True)
    try:
        service._stdout_chunk(">f.st......|qpy-rsync|8|qpy-rsync|2024/01/01|qpy-rsync|file.txt\n")
        service._stdout_chunk(">f+++++++++|qpy-rsync|8|qpy-rsync|2024/01/01|qpy-rsync|next.txt\n")
        service._finish(ProcessResult(0, "", ""))
    finally:
        diagnostics.set_timing_enabled(False)
        diagnostics.set_timing_sink(None)
    assert sum("first stdout read" in line for line in lines) == 1
    assert sum("first itemized record" in line for line in lines) == 1


def test_compare_retries_without_fuzzy_tree_when_remote_rejects_it() -> None:
    from qpy_rsync.core.enums import EndpointKind
    from qpy_rsync.core.models import Endpoint, SyncProfile

    app()
    service = CompareService()
    diagnostics: list[str] = []
    unavailable: list[bool] = []
    service.on_diagnostic = diagnostics.append
    service.on_fuzzy_unavailable = lambda: unavailable.append(True)
    service.on_log = lambda _t: None
    service.on_items = lambda _c: None
    started_specs: list[object] = []
    service._runner.start = lambda spec: started_specs.append(spec)  # type: ignore[method-assign]
    profile = SyncProfile(
        "remote",
        Endpoint(EndpointKind.LOCAL, "/src/"),
        Endpoint(EndpointKind.SSH, "/dst/", host="nas"),
    )
    profile.transfer.fuzzy_tree = True
    service.compare(profile, fuzzy_tree=True)
    assert "--fuzzy-tree" in started_specs[0].arguments  # type: ignore[attr-defined]
    service._finish(
        ProcessResult(12, "", "rsync: on remote machine: --fuzzy-tree: unknown option")
    )
    assert unavailable == [True]
    assert any("repeating the comparison without it" in line for line in diagnostics)
    assert len(started_specs) == 2
    assert "--fuzzy-tree" not in started_specs[1].arguments  # type: ignore[attr-defined]


def test_compare_retries_link_then_extended_then_tree_when_remote_rejects() -> None:
    from qpy_rsync.core.enums import EndpointKind
    from qpy_rsync.core.models import Endpoint, SyncProfile

    app()
    service = CompareService()
    diagnostics: list[str] = []
    link_unavailable: list[bool] = []
    extended_unavailable: list[bool] = []
    tree_unavailable: list[bool] = []
    service.on_diagnostic = diagnostics.append
    service.on_fuzzy_link_unavailable = lambda: link_unavailable.append(True)
    service.on_fuzzy_extended_unavailable = lambda: extended_unavailable.append(True)
    service.on_fuzzy_unavailable = lambda: tree_unavailable.append(True)
    service.on_log = lambda _t: None
    service.on_items = lambda _c: None
    started_specs: list[object] = []
    service._runner.start = lambda spec: started_specs.append(spec)  # type: ignore[method-assign]
    profile = SyncProfile(
        "remote",
        Endpoint(EndpointKind.LOCAL, "/src/"),
        Endpoint(EndpointKind.SSH, "/dst/", host="nas"),
    )
    profile.transfer.fuzzy_tree = True
    profile.transfer.fuzzy_tree_link = True
    service.compare(profile, fuzzy_tree=True, fuzzy_tree_extended=True, fuzzy_tree_link=True)
    assert "--fuzzy-tree-link" in started_specs[0].arguments  # type: ignore[attr-defined]
    service._finish(
        ProcessResult(12, "", "rsync: on remote machine: --fuzzy-tree-link: unknown option")
    )
    assert link_unavailable == [True]
    assert any("lacks --fuzzy-tree-link" in line for line in diagnostics)
    assert "--fuzzy-tree-extended" in started_specs[1].arguments  # type: ignore[attr-defined]
    assert "--fuzzy-tree-link" not in started_specs[1].arguments  # type: ignore[attr-defined]

    service._finish(
        ProcessResult(12, "", "rsync: on remote machine: --fuzzy-tree-extended: unknown option")
    )
    assert extended_unavailable == [True]
    assert tree_unavailable == [True]
    assert "--fuzzy-tree-extended" not in started_specs[2].arguments  # type: ignore[attr-defined]
    assert "--fuzzy-tree" not in started_specs[2].arguments  # type: ignore[attr-defined]
    assert "--fuzzy-tree-link" not in started_specs[2].arguments  # type: ignore[attr-defined]
    assert len(started_specs) == 3
    # A repeat rejection of an already-downgraded stage does not loop.
    errors: list[str] = []
    service.on_error = errors.append
    service._finish(
        ProcessResult(12, "", "rsync: on remote machine: --fuzzy-tree: unknown option")
    )
    assert errors
    assert len(started_specs) == 3


def test_compare_drops_tree_when_upstream_baseline_refuses_filters() -> None:
    from qpy_rsync.core.enums import EndpointKind
    from qpy_rsync.core.models import Endpoint, SyncProfile

    app()
    service = CompareService()
    diagnostics: list[str] = []
    unavailable: list[bool] = []
    service.on_diagnostic = diagnostics.append
    service.on_fuzzy_unavailable = lambda: unavailable.append(True)
    service.on_log = lambda _t: None
    service.on_items = lambda _c: None
    started_specs: list[object] = []
    service._runner.start = lambda spec: started_specs.append(spec)  # type: ignore[method-assign]
    profile = SyncProfile(
        "remote",
        Endpoint(EndpointKind.LOCAL, "/src/"),
        Endpoint(EndpointKind.SSH, "/dst/", host="nas"),
    )
    profile.transfer.fuzzy_tree = True
    profile.filters = []
    service.compare(profile, fuzzy_tree=True, fuzzy_tree_extended=True)
    assert "--fuzzy-tree-extended" in started_specs[0].arguments  # type: ignore[attr-defined]
    message = (
        "rsync: on remote machine: --fuzzy-tree cannot be combined with "
        "filters, --files-from or directory markers"
    )
    service._finish(ProcessResult(12, "", message))
    assert unavailable == [True]
    assert len(started_specs) == 2
    assert "--fuzzy-tree" not in started_specs[1].arguments  # type: ignore[attr-defined]
    assert "--fuzzy-tree-extended" not in started_specs[1].arguments  # type: ignore[attr-defined]
    assert any("only has baseline --fuzzy-tree" in line for line in diagnostics)


def test_compare_journals_remote_support_on_success() -> None:
    from qpy_rsync.core.enums import EndpointKind
    from qpy_rsync.core.models import Endpoint, SyncProfile

    app()
    service = CompareService()
    diagnostics: list[str] = []
    finished: list[object] = []
    service.on_diagnostic = diagnostics.append
    service.on_finished = finished.append
    service.on_log = lambda _t: None
    service.on_items = lambda _c: None
    service._runner.start = lambda spec: None  # type: ignore[method-assign]
    profile = SyncProfile(
        "remote",
        Endpoint(EndpointKind.SSH, "/src/", host="nas"),
        Endpoint(EndpointKind.LOCAL, "/dst/"),
    )
    profile.transfer.fuzzy_tree = True
    service.compare(profile, fuzzy_tree=True)
    service._finish(ProcessResult(0, "", ""))
    assert "Remote rsync --fuzzy-tree: supported" in diagnostics
    assert finished


def test_compare_service_routes_tree_basis_out_of_diagnostics() -> None:
    app()
    service = CompareService()
    bases: list[object] = []
    finished: list[object] = []
    service.on_tree_basis = bases.append
    service.on_finished = finished.append
    service.on_log = lambda _line: None
    service._stdout_chunk(
        "sending incremental file list\n"
        "found tree basis: old/x.txt => new/x.txt (copy)\n"
        ">f+++++++++|qpy-rsync|8|qpy-rsync|2024/01/01|qpy-rsync|file.txt\n"
    )
    service._finish(ProcessResult(0, "", ""))
    assert [basis.kind for basis in bases] == ["copy"]
    assert finished
    diagnostics = finished[0].parsed.diagnostics
    assert "sending incremental file list" in diagnostics
    assert not any("found tree basis" in line for line in diagnostics)
