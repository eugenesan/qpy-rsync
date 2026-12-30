from qpy_rsync.backend.rsync_command import (
    InvalidRsyncProgram,
    build_compare_spec,
    build_sync_argv,
    build_sync_spec,
    current_rsync_program,
    set_rsync_program,
)
from qpy_rsync.core.enums import DeleteTiming, EndpointKind
from qpy_rsync.core.models import BackupOptions, Endpoint, SyncProfile


def profile() -> SyncProfile:
    return SyncProfile(name="test", source=Endpoint(EndpointKind.LOCAL, "/src/"), destination=Endpoint(EndpointKind.LOCAL, "/dst/"))


def test_compare_is_dry_run_and_uses_argument_vector() -> None:
    spec = build_compare_spec(profile())
    assert spec.program == "rsync"
    assert "--dry-run" in spec.arguments
    assert spec.arguments[-3:] == ("--", "/src/", "/dst/")
    assert spec.environment == {}


def test_fuzzy_delete_forces_delete_after() -> None:
    item = profile()
    item.transfer.fuzzy = True
    item.transfer.delete = True
    item.transfer.delete_timing = DeleteTiming.BEFORE
    spec = build_sync_spec(item)
    assert "--fuzzy" in spec.arguments
    assert "--delete-after" in spec.arguments
    assert "--delete-before" not in spec.arguments


def test_output_format_uses_visible_application_separator() -> None:
    spec = build_compare_spec(profile())
    output_option = next(item for item in spec.arguments if item.startswith("--out-format="))
    assert "|qpy-rsync|" in output_option
    assert all(ord(char) >= 32 for char in output_option)


def test_compare_inventories_destination_only_objects_without_enabling_sync_delete() -> None:
    item = profile()
    item.transfer.delete = False
    compare = build_compare_spec(item)
    sync = build_sync_spec(item)
    assert "--delete-during" in compare.arguments
    assert not any(argument.startswith("--delete-") for argument in sync.arguments)


def test_remote_compare_passes_configured_askpass_through(monkeypatch, tmp_path) -> None:
    helper = tmp_path / "askpass"
    helper.write_text("#!/bin/sh\nexit 0\n")
    helper.chmod(0o700)
    monkeypatch.setenv("SSH_ASKPASS", str(helper))
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    item = profile()
    item.destination = Endpoint(EndpointKind.SSH, "/backup/", host="nas", user="alice")
    spec = build_compare_spec(item)
    assert spec.environment["SSH_ASKPASS"] == str(helper)
    assert "SSH_ASKPASS_REQUIRE" not in spec.environment


def test_remote_compare_works_without_helper_or_display(monkeypatch) -> None:
    monkeypatch.delenv("SSH_ASKPASS", raising=False)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    item = profile()
    item.destination = Endpoint(EndpointKind.SSH, "/backup/", host="nas", user="alice")
    spec = build_compare_spec(item)
    assert "SSH_ASKPASS" not in spec.environment
    assert "SSH_ASKPASS_REQUIRE" not in spec.environment
    assert set(spec.environment) <= {
        "XAUTHORITY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
        "DESKTOP_STARTUP_ID",
    }


def test_remote_compare_restores_display_and_uses_setsid(monkeypatch, tmp_path) -> None:
    helper = tmp_path / "askpass"
    helper.write_text("#!/bin/sh\nexit 0\n")
    helper.chmod(0o700)
    monkeypatch.setenv("SSH_ASKPASS", str(helper))
    monkeypatch.setenv("DISPLAY", ":0")
    item = profile()
    item.destination = Endpoint(EndpointKind.SSH, "/backup/", host="localhost")
    spec = build_compare_spec(item)
    assert spec.program == "setsid"
    assert spec.arguments[:2] == ("--wait", "rsync")
    index = spec.arguments.index("-e")
    assert spec.arguments[index + 1] == "env DISPLAY=:0 ssh"


def test_remote_sync_uses_same_remote_shell(monkeypatch, tmp_path) -> None:
    helper = tmp_path / "askpass"
    helper.write_text("#!/bin/sh\nexit 0\n")
    helper.chmod(0o700)
    monkeypatch.setenv("SSH_ASKPASS", str(helper))
    monkeypatch.setenv("DISPLAY", ":0")
    item = profile()
    item.destination = Endpoint(EndpointKind.SSH, "/backup/", host="localhost")
    spec = build_sync_spec(item)
    assert spec.program == "setsid"
    assert spec.arguments[:2] == ("--wait", "rsync")
    index = spec.arguments.index("-e")
    assert spec.arguments[index + 1] == "env DISPLAY=:0 ssh"

from qpy_rsync.core.enums import FilterRuleType
from qpy_rsync.core.models import BackupOptions, FilterRule


def test_backup_options_and_protection_precede_user_filters() -> None:
    item = profile()
    item.backup = BackupOptions(directory="/dst/.backup")
    item.filters = [FilterRule("*.tmp", rule_type=FilterRuleType.EXCLUDE)]
    compare = list(build_compare_spec(item).arguments)
    sync = list(build_sync_spec(item).arguments)
    expected = [
        "--backup",
        "--backup-dir=/dst/.backup",
        "--filter",
        "P /.backup/***",
        "--filter",
        "- /.backup/***",
        "--exclude=*.tmp",
    ]
    for arguments in (compare, sync):
        start = arguments.index("--backup")
        assert arguments[start : start + len(expected)] == expected
    # Qt adds --info=backup1 for synchronization only, before common options.
    assert "--info=backup1" not in compare
    assert sync.index("--info=backup1") < sync.index("--archive")


def test_argument_order_matches_qt_rsync() -> None:
    from qpy_rsync.backend.rsync_command import ITEM_SEPARATOR

    item = profile()
    item.backup = BackupOptions(directory="/dst/.backup")
    item.filters = [FilterRule("*.tmp", rule_type=FilterRuleType.EXCLUDE)]
    item.transfer.fuzzy_tree = True
    out = f"--out-format=%i{ITEM_SEPARATOR}%l{ITEM_SEPARATOR}%M{ITEM_SEPARATOR}%n%L"
    assert list(build_compare_spec(item, fuzzy_tree=True).arguments) == [
        "--dry-run",
        "--itemize-changes",
        "--info=progress2",
        out,
        "--fuzzy-tree",
        "--info=copy1",
        "--archive",
        "--no-compress",
        "--backup",
        "--backup-dir=/dst/.backup",
        "--filter",
        "P /.backup/***",
        "--filter",
        "- /.backup/***",
        "--exclude=*.tmp",
        "--delete-during",
        "--",
        "/src/",
        "/dst/",
    ]
    assert list(build_sync_spec(item, fuzzy_tree=True).arguments) == [
        "--itemize-changes",
        "--info=progress2",
        "--stats",
        out,
        "--fuzzy-tree",
        "--info=copy1",
        "--info=backup1",
        "--archive",
        "--no-compress",
        "--backup",
        "--backup-dir=/dst/.backup",
        "--filter",
        "P /.backup/***",
        "--filter",
        "- /.backup/***",
        "--exclude=*.tmp",
        "--",
        "/src/",
        "/dst/",
    ]


def test_disabled_backup_keeps_directory_without_emitting_backup_flags() -> None:
    item = profile()
    item.backup = BackupOptions(directory="/dst/.backup", enabled=False)
    for arguments in (
        build_compare_spec(item).arguments,
        build_sync_spec(item).arguments,
    ):
        assert "--backup" not in arguments
        assert not any(arg.startswith("--backup-dir=") for arg in arguments)
        assert not any("P /.backup/***" == arg for arg in arguments)
        assert "--filter" not in arguments


def test_empty_backup_emits_no_backup_arguments() -> None:
    arguments = build_compare_spec(profile()).arguments
    assert "--backup" not in arguments
    assert not any(item.startswith("--backup-dir=") for item in arguments)

def test_local_backup_directory_expands_home(monkeypatch) -> None:
    monkeypatch.setenv("HOME", "/home/tester")
    item = profile()
    item.destination = Endpoint(EndpointKind.LOCAL, "~/dst/")
    item.backup = BackupOptions(directory="~/dst/.backup")
    arguments = build_compare_spec(item).arguments
    assert "--backup-dir=/home/tester/dst/.backup" in arguments
    assert "P /.backup/***" in arguments

def test_the_comparison_reports_progress_without_breaking_the_records() -> None:
    arguments = list(build_compare_spec(profile()).arguments)
    # The compare service splits stdout on carriage returns, so progress2 can
    # no longer be glued to the following record.
    assert "--info=progress2" in arguments
    assert "--info=progress2" in list(build_sync_spec(profile()).arguments)


def test_new_transfer_options_reach_the_command() -> None:
    from qpy_rsync.core.models import TransferOptions

    item = profile()
    item.transfer = TransferOptions(checksum=True, partial_dir=".rsync-partial", inplace=True)
    arguments = build_sync_spec(item).arguments
    assert "--checksum" in arguments
    assert "--partial-dir=.rsync-partial" in arguments
    assert "--partial" in arguments
    assert "--inplace" in arguments


def test_string_delete_timing_is_accepted() -> None:
    from qpy_rsync.core.enums import SyncMode
    from qpy_rsync.core.models import TransferOptions

    item = profile()
    item.transfer = TransferOptions(sync_mode=SyncMode.MIRROR, delete_timing="delay")  # type: ignore[arg-type]
    arguments = build_compare_spec(item).arguments
    assert "--delete-delay" in arguments


def test_rsync_program_override_applies_to_local_and_remote_specs(tmp_path) -> None:
    helper = tmp_path / "my-rsync"
    helper.write_text("#!/bin/sh\nexit 0\n")
    helper.chmod(0o700)
    original = current_rsync_program()
    try:
        set_rsync_program(str(helper))
        local = build_compare_spec(profile())
        assert local.program == str(helper.absolute())
        assert local.arguments[0] == "--dry-run"
        item = profile()
        item.destination = Endpoint(EndpointKind.SSH, "/backup/", host="nas")
        remote = build_sync_spec(item)
        assert remote.program == "setsid"
        assert remote.arguments[:2] == ("--wait", str(helper.absolute()))
        assert build_sync_argv(profile())[0] == str(helper.absolute())
    finally:
        set_rsync_program(original)


def test_invalid_absolute_rsync_program_is_refused() -> None:
    original = current_rsync_program()
    try:
        try:
            set_rsync_program("/nonexistent/qpy-rsync-not-here")
        except InvalidRsyncProgram as exc:
            assert "--rsync-path" in str(exc)
        else:
            raise AssertionError("invalid rsync program was accepted")
        assert current_rsync_program() == original
    finally:
        set_rsync_program(original)


def test_tilde_rsync_program_is_expanded(monkeypatch, tmp_path) -> None:
    helper = tmp_path / "tilde-rsync"
    helper.write_text("#!/bin/sh\nexit 0\n")
    helper.chmod(0o700)
    monkeypatch.setenv("HOME", str(tmp_path))
    original = current_rsync_program()
    try:
        set_rsync_program("~/tilde-rsync")
        assert build_compare_spec(profile()).program == str(helper)
    finally:
        set_rsync_program(original)
