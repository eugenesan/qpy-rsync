from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shlex

from qpy_rsync.core.backup_paths import backup_protection_arguments, destination_backup_directory
from qpy_rsync.core.endpoints import Endpoint
from qpy_rsync.core.enums import DeleteTiming, EndpointKind, SyncMode
from qpy_rsync.core.models import SyncProfile
from qpy_rsync.core.validation import has_errors, validate_profile

from .filter_arguments import filter_arguments
from .ssh_askpass import askpass_environment

ITEM_SEPARATOR = "|qpy-rsync|"
DEFAULT_OUT_FORMAT = f"%i{ITEM_SEPARATOR}%l{ITEM_SEPARATOR}%M{ITEM_SEPARATOR}%n%L"

# The local rsync executable. A bare name keeps QProcess/PATH lookup; an
# absolute path (or one starting with "~/") must name an executable file.
# This is not rsync's own remote --rsync-path option.
DEFAULT_RSYNC_PROGRAM = "rsync"
_rsync_program = DEFAULT_RSYNC_PROGRAM


class InvalidRsyncProgram(ValueError):
    pass


def resolve_rsync_program(configured: str) -> str:
    program = configured.strip()
    if not program:
        return DEFAULT_RSYNC_PROGRAM
    if program.startswith("~/"):
        program = str(Path.home() / program[2:])
    if "/" in program:
        path = Path(program).expanduser()
        if not path.is_file() or not os.access(path, os.X_OK):
            raise InvalidRsyncProgram(
                f'Invalid rsync program "{program}": not an executable file. '
                "Check --rsync-path or Settings > Advanced > Rsync program."
            )
        return str(path.absolute())
    return program


def set_rsync_program(configured: str) -> None:
    global _rsync_program
    _rsync_program = resolve_rsync_program(configured)


def current_rsync_program() -> str:
    return _rsync_program


@dataclass(slots=True, frozen=True)
class ProcessSpec:
    program: str
    arguments: tuple[str, ...]
    environment: dict[str, str]

    def argv(self) -> list[str]:
        return [self.program, *self.arguments]


class InvalidProfileError(ValueError):
    pass


def _fuzzy_tree_arguments(
    profile: SyncProfile,
    fuzzy_tree: bool,
    fuzzy_tree_extended: bool = False,
    fuzzy_tree_link: bool = False,
) -> list[str]:
    if not (fuzzy_tree and profile.transfer.fuzzy_tree):
        return []
    if fuzzy_tree_link and profile.transfer.fuzzy_tree_link:
        # --fuzzy-tree-link implies --fuzzy-tree-extended and --fuzzy-tree.
        return ["--fuzzy-tree-link", "--info=copy1"]
    if fuzzy_tree_extended:
        return ["--fuzzy-tree-extended", "--info=copy1"]
    return ["--fuzzy-tree", "--info=copy1"]


def fuzzy_tree_effective(
    profile: SyncProfile,
    fuzzy_tree: bool,
    fuzzy_tree_extended: bool = False,
    fuzzy_tree_link: bool = False,
) -> bool:
    """Whether the run uses any fuzzy-tree mode, so whole-file is overridden."""
    return bool(
        _fuzzy_tree_arguments(
            profile, fuzzy_tree, fuzzy_tree_extended, fuzzy_tree_link
        )
    )


def _common_arguments(
    profile: SyncProfile, *, filter_file: Path | None = None,
    fuzzy_tree: bool = False,
    fuzzy_tree_extended: bool = False,
    fuzzy_tree_link: bool = False,
) -> list[str]:
    messages = validate_profile(profile)
    if has_errors(messages):
        detail = "; ".join(message.message for message in messages if message.severity.value == "error")
        raise InvalidProfileError(detail)

    args: list[str] = []
    preserve = profile.preservation
    transfer = profile.transfer

    if preserve.archive:
        args.append("--archive")
    if preserve.hard_links:
        args.append("--hard-links")
    if preserve.acls:
        args.append("--acls")
    if preserve.xattrs:
        args.append("--xattrs")
    if preserve.numeric_ids:
        args.append("--numeric-ids")

    if transfer.copy_links:
        args.append("--copy-links")
    if transfer.whole_file:
        # An explicit whole-file choice wins over fuzzy-tree's default
        # --no-whole-file (slow disks may prefer whole-file transfers).
        args.append("--whole-file")
    elif fuzzy_tree_effective(
        profile, fuzzy_tree, fuzzy_tree_extended, fuzzy_tree_link
    ):
        # Local rsync implies --whole-file, which disables delta transfer and
        # most fuzzy-tree gains. Say so explicitly so delta/basis search can
        # work when whole-file was not requested.
        args.append("--no-whole-file")
    if transfer.relative:
        args.append("--relative")
    args.append("--compress" if transfer.compress else "--no-compress")
    if transfer.checksum:
        args.append("--checksum")
    if transfer.partial_dir:
        args.append(f"--partial-dir={transfer.partial_dir}")
        # rsync implies --partial here, but stating it keeps the preview clear.
        args.append("--partial")
    if transfer.inplace:
        args.append("--inplace")
    if transfer.one_file_system:
        args.append("--one-file-system")
    if transfer.sparse:
        args.append("--sparse")
    if transfer.ignore_times:
        args.append("--ignore-times")

    if transfer.mirror_enabled:
        timing = DeleteTiming.AFTER if transfer.fuzzy else transfer.delete_timing
        # Older/hand-edited profiles can carry the enum as a plain string.
        if not isinstance(timing, DeleteTiming):
            timing = DeleteTiming(timing)
        args.append(f"--delete-{timing.value}")
    if transfer.new_only_enabled:
        args.append("--ignore-existing")

    if profile.backup.enabled:
        args.extend((
            "--backup",
            f"--backup-dir={destination_backup_directory(profile)}",
        ))

    args.extend(backup_protection_arguments(profile))
    if filter_file is not None:
        args.append(f"--filter=merge {filter_file}")
    args.extend(filter_arguments(profile.filters))

    return args



def _process_environment(profile: SyncProfile) -> dict[str, str]:
    # Do not force the ASCII C locale: Qt-based askpass helpers require UTF-8.
    # The controlled rsync record format is locale-independent.
    environment: dict[str, str] = {}
    if EndpointKind.SSH in {profile.source.kind, profile.destination.kind}:
        environment.update(askpass_environment())
    return environment


def _has_remote_endpoint(profile: SyncProfile) -> bool:
    return EndpointKind.SSH in {profile.source.kind, profile.destination.kind}


def _remote_shell_argument(profile: SyncProfile) -> str | None:
    if not _has_remote_endpoint(profile):
        return None
    display = os.environ.get("DISPLAY", "").strip()
    if not display:
        return "ssh"
    return f"env DISPLAY={shlex.quote(display)} ssh"


def _process_spec(profile: SyncProfile, arguments: list[str]) -> ProcessSpec:
    environment = _process_environment(profile)
    program = current_rsync_program()
    if _has_remote_endpoint(profile):
        return ProcessSpec("setsid", ("--wait", program, *arguments), environment)
    return ProcessSpec(program, tuple(arguments), environment)

def build_compare_spec(
    profile: SyncProfile, *, filter_file: Path | None = None,
    fuzzy_tree: bool = False,
    fuzzy_tree_extended: bool = False,
    fuzzy_tree_link: bool = False,
) -> ProcessSpec:
    # Progress is reported on stdout with a carriage return. The compare
    # service splits on both newlines and carriage returns, so a progress
    # line can no longer be glued to the following record.
    args = [
        "--dry-run",
        "--itemize-changes",
        "--info=progress2",
        f"--out-format={DEFAULT_OUT_FORMAT}",
    ]
    remote_shell = _remote_shell_argument(profile)
    if remote_shell is not None:
        args.extend(("-e", remote_shell))
    args.extend(
        _fuzzy_tree_arguments(
            profile, fuzzy_tree, fuzzy_tree_extended, fuzzy_tree_link
        )
    )
    args.extend(
        _common_arguments(
            profile,
            filter_file=filter_file,
            fuzzy_tree=fuzzy_tree,
            fuzzy_tree_extended=fuzzy_tree_extended,
            fuzzy_tree_link=fuzzy_tree_link,
        )
    )
    # A one-way preview must inventory destination-only objects even when the
    # execution profile is configured to keep them. Dry-run makes this safe.
    # The parser labels them DESTINATION_ONLY unless deletion is enabled.
    if not profile.transfer.mirror_enabled:
        # Inventory destination-only objects for the comparison while the parser
        # keeps them as retained, non-executable rows.
        args.append("--delete-during")
    args.extend(("--", profile.source.rsync_operand(), profile.destination.rsync_operand()))
    return _process_spec(profile, args)


def build_fetch_spec(
    profile: SyncProfile, endpoint: Endpoint, remote_path: str, local_path: Path
) -> ProcessSpec:
    """Fetch one remote file into a local staging path."""
    args = ["--archive", "--no-compress"]
    remote_shell = _remote_shell_argument(profile)
    if remote_shell is not None:
        args.extend(("-e", remote_shell))
    operand = endpoint.rsync_operand().rstrip("/")
    args.extend(("--", f"{operand}/{remote_path.lstrip('/')}", str(local_path)))
    return _process_spec(profile, args)


def build_inventory_spec(profile: SyncProfile, endpoint: Endpoint) -> ProcessSpec:
    """List one endpoint's objects using the profile's include/exclude rules."""
    operand = endpoint.rsync_operand()
    if not operand.endswith("/"):
        operand += "/"
    args = ["-r", "--list-only"]
    remote_shell = _remote_shell_argument(profile)
    if remote_shell is not None:
        args.extend(("-e", remote_shell))
    args.extend(filter_arguments(profile.filters))
    args.extend(("--", operand))
    return _process_spec(profile, args)


def build_sync_spec(
    profile: SyncProfile, *, filter_file: Path | None = None,
    fuzzy_tree: bool = False,
    fuzzy_tree_extended: bool = False,
    fuzzy_tree_link: bool = False,
    dry_run: bool = False,
) -> ProcessSpec:
    args = _sync_arguments(
        profile,
        filter_file=filter_file,
        fuzzy_tree=fuzzy_tree,
        fuzzy_tree_extended=fuzzy_tree_extended,
        fuzzy_tree_link=fuzzy_tree_link,
        dry_run=dry_run,
    )
    return _process_spec(profile, args)


def _sync_arguments(
    profile: SyncProfile, *, filter_file: Path | None = None,
    fuzzy_tree: bool = False,
    fuzzy_tree_extended: bool = False,
    fuzzy_tree_link: bool = False,
    dry_run: bool = False,
) -> list[str]:
    args: list[str] = []
    if dry_run:
        args.append("--dry-run")
    args.extend(
        (
            "--itemize-changes",
            "--info=progress2",
            "--stats",
            f"--out-format={DEFAULT_OUT_FORMAT}",
        )
    )
    remote_shell = _remote_shell_argument(profile)
    if remote_shell is not None:
        args.extend(("-e", remote_shell))
    if profile.transfer.fuzzy:
        args.append("--fuzzy")
    args.extend(
        _fuzzy_tree_arguments(
            profile, fuzzy_tree, fuzzy_tree_extended, fuzzy_tree_link
        )
    )
    if profile.backup.enabled:
        args.append("--info=backup1")
    args.extend(
        _common_arguments(
            profile,
            filter_file=filter_file,
            fuzzy_tree=fuzzy_tree,
            fuzzy_tree_extended=fuzzy_tree_extended,
            fuzzy_tree_link=fuzzy_tree_link,
        )
    )
    args.extend(("--", profile.source.rsync_operand(), profile.destination.rsync_operand()))
    return args


def build_sync_argv(
    profile: SyncProfile, *, filter_file: Path | None = None,
    fuzzy_tree: bool = False,
    fuzzy_tree_extended: bool = False,
    fuzzy_tree_link: bool = False,
    dry_run: bool = False,
) -> list[str]:
    """Build the command line without requiring the runtime askpass session."""
    args = _sync_arguments(
        profile,
        filter_file=filter_file,
        fuzzy_tree=fuzzy_tree,
        fuzzy_tree_extended=fuzzy_tree_extended,
        fuzzy_tree_link=fuzzy_tree_link,
        dry_run=dry_run,
    )
    program = current_rsync_program()
    if _has_remote_endpoint(profile):
        return ["setsid", "--wait", program, *args]
    return [program, *args]
