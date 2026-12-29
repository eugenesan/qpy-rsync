"""Optional patched-rsync --fuzzy-tree support (queue item C22)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest

from qpy_rsync.backend import rsync_capabilities
from qpy_rsync.backend.rsync_command import build_compare_spec, build_sync_spec
from qpy_rsync.backend.sync_progress import is_rsync_summary_line
from qpy_rsync.backend.tree_basis import TreeBasisSummary, parse_tree_basis_line
from qpy_rsync.core.changes import Change, ChangeAction, ChangeDecisions, ObjectKind
from qpy_rsync.core.enums import DeleteTiming, EndpointKind
from qpy_rsync.core.execution_plan import build_execution_plan
from qpy_rsync.core.models import Endpoint, SyncProfile
from qpy_rsync.storage.profile_store import load_profile, save_profile


def _profile() -> SyncProfile:
    profile = SyncProfile(
        "fuzzy",
        Endpoint(EndpointKind.LOCAL, "/src/"),
        Endpoint(EndpointKind.LOCAL, "/dst/"),
    )
    profile.transfer.fuzzy_tree = True
    return profile


def _fake_rsync(tmp_path: Path) -> Path:
    script = tmp_path / "rsync"
    script.write_text(
        "#!/bin/sh\n"
        "case \"$1\" in\n"
        "  --fuzzy-tree) echo 'Usage: rsync [OPTION]... SRC DEST' ;;\n"
        "  --help) echo 'rsync options: --fuzzy-tree' ;;\n"
        "  --version) echo 'rsync  version 3.5.2  protocol version 33' ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    return script


def test_capability_probe_and_version_are_cached(tmp_path: Path) -> None:
    rsync = _fake_rsync(tmp_path)
    rsync_capabilities.clear_cache()
    assert rsync_capabilities.supports_fuzzy_tree(str(rsync)) is True
    assert rsync_capabilities.version_line(str(rsync)).startswith("rsync")
    assert rsync_capabilities.resolved_program(str(rsync)) == str(rsync)
    assert rsync_capabilities.supports_fuzzy_tree("/nonexistent/rsync") is False


def test_unknown_option_detection_keys_on_message_and_code() -> None:
    check = rsync_capabilities.is_fuzzy_tree_unknown_option
    assert check(12, "rsync: --fuzzy-tree: unknown option") is True
    assert check(4, "--fuzzy-tree: unknown option") is True
    assert check(23, "--fuzzy-tree: unknown option") is False
    assert check(12, "some other failure") is False


def test_tree_basis_parser_and_verify_supersession() -> None:
    found = parse_tree_basis_line(
        "found tree basis: old/βήτα.dat => new/βήτα.dat (verify)"
    )
    assert found is not None
    assert found.kind == "verify"
    assert found.old_path == "old/βήτα.dat"

    summary = TreeBasisSummary()
    summary.record(found)
    final = parse_tree_basis_line(
        "verified tree basis: old/βήτα.dat => new/βήτα.dat (link)"
    )
    assert final is not None and final.verified
    summary.record(final)
    summary.record(
        parse_tree_basis_line("found tree basis: a => b (copy)")  # type: ignore[arg-type]
    )
    assert summary.total == 2
    assert summary.links == 1 and summary.copies == 1 and summary.verify == 0
    lines = summary.journal_lines()
    assert lines == ["Tree basis: 2 match(es) - link 1, copy 1, delta 0"]
    assert not hasattr(summary, "samples")
    assert parse_tree_basis_line("not a basis line") is None
    assert parse_tree_basis_line("found tree basis: a => b (mystery)") is None


def test_unresolved_verify_counts_as_delta() -> None:
    summary = TreeBasisSummary()
    summary.record(
        parse_tree_basis_line("found tree basis: old => new (verify)")  # type: ignore[arg-type]
    )
    assert summary.journal_lines()[0].endswith("delta 1")


def test_fuzzy_tree_flag_is_sync_only_and_capability_gated() -> None:
    item = _profile()
    item.transfer.fuzzy = True
    compare = build_compare_spec(item)
    assert "--fuzzy-tree" not in compare.arguments
    assert "--fuzzy" not in compare.arguments

    compared = build_compare_spec(item, fuzzy_tree=True)
    assert "--fuzzy-tree" in compared.arguments
    assert "--info=copy1" in compared.arguments
    assert "--fuzzy" not in compared.arguments

    disabled = build_sync_spec(item, fuzzy_tree=False)
    assert "--fuzzy-tree" not in disabled.arguments
    assert "--info=copy1" not in disabled.arguments
    assert "--fuzzy" in disabled.arguments

    enabled = build_sync_spec(item, fuzzy_tree=True)
    index = enabled.arguments.index("--fuzzy-tree")
    assert enabled.arguments[index + 1] == "--info=copy1"
    # Local rsync implies whole-file; fuzzy-tree must explicitly turn it off.
    assert "--no-whole-file" in enabled.arguments
    assert "--whole-file" not in enabled.arguments

    # With fuzzy-tree off, whole-file is unchanged.
    plain = build_sync_spec(item, fuzzy_tree=False)
    assert "--no-whole-file" not in plain.arguments
    assert "--whole-file" not in plain.arguments


def test_fuzzy_tree_overrides_a_profile_whole_file_request() -> None:
    item = _profile()
    item.transfer.whole_file = True
    sync = build_sync_spec(item, fuzzy_tree=True)
    assert "--fuzzy-tree" in sync.arguments
    assert "--no-whole-file" in sync.arguments
    assert "--whole-file" not in sync.arguments

    compare = build_compare_spec(item, fuzzy_tree=True)
    assert "--fuzzy-tree" in compare.arguments
    assert "--no-whole-file" in compare.arguments
    assert "--whole-file" not in compare.arguments

    # Without fuzzy-tree the explicit profile choice still applies.
    plain = build_sync_spec(item, fuzzy_tree=False)
    assert "--whole-file" in plain.arguments
    assert "--no-whole-file" not in plain.arguments


def test_blocks_touched_is_a_summary_line() -> None:
    assert is_rsync_summary_line(
        "Number of 4 KiB logical blocks touched: 1,536"
    )


def test_profile_editor_combo_maps_to_fuzzy_flags_and_timing() -> None:
    from PySide6.QtWidgets import QApplication

    from qpy_rsync.gui.profile_editor import ProfileEditorDialog

    application = QApplication.instance() or QApplication([])
    dialog = ProfileEditorDialog(_profile())
    assert dialog.fuzzy_combo.currentData() == 2
    assert dialog.delete_timing.isEnabled()
    assert not dialog.whole_file.isEnabled()

    dialog.fuzzy_combo.setCurrentIndex(dialog.fuzzy_combo.findData(1))
    assert dialog.delete_timing.currentData() == DeleteTiming.AFTER
    assert not dialog.delete_timing.isEnabled()
    assert dialog.whole_file.isEnabled()
    edited = dialog.profile()
    assert edited.transfer.fuzzy is True
    assert edited.transfer.fuzzy_tree is False
    assert edited.transfer.delete_timing == DeleteTiming.AFTER

    dialog.fuzzy_combo.setCurrentIndex(dialog.fuzzy_combo.findData(3))
    assert not dialog.whole_file.isEnabled()
    edited = dialog.profile()
    assert edited.transfer.fuzzy is True
    assert edited.transfer.fuzzy_tree is True

    dialog.fuzzy_combo.setCurrentIndex(dialog.fuzzy_combo.findData(0))
    assert dialog.whole_file.isEnabled()
    dialog.close()
    application.processEvents()


def test_main_window_fuzzy_gate_and_startup_report(tmp_path, monkeypatch) -> None:
    from PySide6.QtWidgets import QApplication

    from qpy_rsync.gui.main_window import MainWindow
    from qpy_rsync.storage.settings import app_settings

    application = QApplication.instance() or QApplication([])
    app_settings().clear()
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    window = MainWindow()
    window.source_edit.setText("/src/")
    window.destination_edit.setText("/dst/")
    profile = _profile()
    window._active_profile = profile

    monkeypatch.setattr(
        "qpy_rsync.gui.main_window.supports_fuzzy_tree", lambda _p: True
    )
    assert window._fuzzy_tree_enabled(profile) is True
    window._fuzzy_tree_unavailable = True
    assert window._fuzzy_tree_enabled(profile) is False
    window._fuzzy_tree_unavailable = False
    # Whole-file no longer vetoes fuzzy-tree: the command overrides it.
    profile.transfer.whole_file = True
    assert window._fuzzy_tree_enabled(profile) is True
    profile.transfer.whole_file = False

    monkeypatch.setattr(
        "qpy_rsync.gui.main_window.resolved_program", lambda _p: "/fake/rsync"
    )
    monkeypatch.setattr(
        "qpy_rsync.gui.main_window.version_line",
        lambda _p: "rsync  version 3.5.2  protocol version 33",
    )
    monkeypatch.setattr(
        MainWindow, "_app_identity", staticmethod(lambda: "qpy-rsync test")
    )
    window._report_rsync_program()
    text = window.log.toPlainText()
    assert "Rsync program: /fake/rsync" in text
    assert "rsync version: rsync  version 3.5.2" in text
    assert "rsync --fuzzy-tree: supported" in text

    basis = parse_tree_basis_line("found tree basis: old => new (copy)")
    assert basis is not None
    window._record_tree_basis(basis)
    window._journal_tree_basis_summary()
    assert "Tree basis: 1 match(es)" in window.log.toPlainText()

    window._baseline_profile = window._profile()
    window.close()
    application.processEvents()


def test_remote_unknown_option_retries_once_without_fuzzy_tree(
    tmp_path, monkeypatch
) -> None:
    from PySide6.QtWidgets import QApplication

    from qpy_rsync.gui.main_window import MainWindow
    from qpy_rsync.storage.settings import app_settings

    application = QApplication.instance() or QApplication([])
    app_settings().clear()
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    window = MainWindow()
    window.source_edit.setText("/src/")
    window.destination_edit.setText("/dst/")
    profile = _profile()
    window._active_profile = profile
    plan = build_execution_plan(
        profile,
        [Change("new.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f+++++++++")],
        ChangeDecisions(),
    )
    filter_path = tmp_path / "plan.rules"
    filter_path.write_text("+ /new.txt\n", encoding="utf-8")

    calls: list[dict[str, object]] = []

    def fake_synchronize(*_args, **kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(window._sync_service, "synchronize", fake_synchronize)
    window._sync_service.last_exit_code = 12
    window._sync_service.last_stderr = "rsync: --fuzzy-tree: unknown option"
    window._fuzzy_tree_requested = True
    window._fuzzy_tree_retried = False
    window._sync_retry_plan = plan
    window._sync_retry_filter_path = filter_path
    window._sync_retry_dry_run = True

    window._sync_error("rsync: --fuzzy-tree: unknown option")

    assert calls and calls[0]["fuzzy_tree"] is False
    assert calls[0]["dry_run"] is True
    assert window._fuzzy_tree_unavailable is True
    assert "repeating the dry run without it" in window.log.toPlainText()

    window._baseline_profile = window._profile()
    window.close()
    application.processEvents()


def test_fuzzy_tree_round_trips_through_profile_json(tmp_path: Path) -> None:
    profile = _profile()
    profile.transfer.fuzzy = True
    path = tmp_path / "fuzzy.json"
    save_profile(path, profile)
    loaded = load_profile(path)
    assert loaded.transfer.fuzzy is True
    assert loaded.transfer.fuzzy_tree is True


def test_capability_probe_rejects_unknown_option_and_version_uses_resolved(
    tmp_path: Path,
) -> None:
    script = tmp_path / "old-rsync"
    script.write_text(
        "#!/bin/sh\n"
        "if [ \"$1\" = '--fuzzy-tree' ]; then\n"
        "  echo 'rsync: --fuzzy-tree: unknown option' >&2; exit 1; fi\n"
        "case \"$1\" in\n"
        "  --help) echo 'rsync options' ;;\n"
        "  --version) echo 'rsync  version 3.5.2' ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    rsync_capabilities.clear_cache()
    assert rsync_capabilities.supports_fuzzy_tree(str(script)) is False
    assert rsync_capabilities.version_line(str(script)).startswith("rsync")


def test_capability_probe_falls_back_to_help_text(tmp_path: Path) -> None:
    script = tmp_path / "wrapper-rsync"
    script.write_text(
        "#!/bin/sh\n"
        "if [ \"$1\" = '--fuzzy-tree' ]; then exit 1; fi\n"
        "if [ \"$1\" = '--help' ]; then echo 'Usage: rsync'; echo '--fuzzy-tree'; fi\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    rsync_capabilities.clear_cache()
    assert rsync_capabilities.supports_fuzzy_tree(str(script)) is True
