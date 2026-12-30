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
from qpy_rsync.core.enums import DeleteTiming, EndpointKind, WholeFileMode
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
    caps = rsync_capabilities.fuzzy_tree_capabilities(str(rsync))
    assert caps.tree is True
    assert caps.extended is False
    assert caps.link is False
    assert rsync_capabilities.version_line(str(rsync)).startswith("rsync")
    assert rsync_capabilities.resolved_program(str(rsync)) == str(rsync)
    assert rsync_capabilities.supports_fuzzy_tree("/nonexistent/rsync") is False


def test_unknown_option_detection_keys_on_message_and_code() -> None:
    check = rsync_capabilities.rejected_fuzzy_tree_option
    assert check(12, "rsync: --fuzzy-tree: unknown option") == "fuzzy-tree"
    assert check(4, "--fuzzy-tree: unknown option") == "fuzzy-tree"
    assert check(12, "rsync: --fuzzy-tree-link: unknown option") == "fuzzy-tree-link"
    assert (
        check(12, "rsync: --fuzzy-tree-extended: unknown option")
        == "fuzzy-tree-extended"
    )
    assert check(23, "rsync: --fuzzy-tree: unknown option") is None
    assert check(12, "some other failure") is None
    old_check = rsync_capabilities.is_fuzzy_tree_unknown_option
    assert old_check(12, "--fuzzy-tree: unknown option") is True
    assert old_check(12, "--fuzzy-tree-link: unknown option") is False
    assert old_check(12, "--fuzzy-tree-extended: unknown option") is False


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
    # Auto adds neither whole-file flag, even with fuzzy-tree active.
    assert "--no-whole-file" not in enabled.arguments
    assert "--whole-file" not in enabled.arguments

    # With fuzzy-tree off, whole-file is also left to rsync defaults.
    plain = build_sync_spec(item, fuzzy_tree=False)
    assert "--no-whole-file" not in plain.arguments
    assert "--whole-file" not in plain.arguments


def test_whole_file_mode_selects_flag_with_or_without_tree() -> None:
    item = _profile()
    item.transfer.whole_file_mode = WholeFileMode.WHOLE
    sync = build_sync_spec(item, fuzzy_tree=True)
    assert "--fuzzy-tree" in sync.arguments
    assert "--whole-file" in sync.arguments
    assert "--no-whole-file" not in sync.arguments

    compare = build_compare_spec(item, fuzzy_tree=True)
    assert "--fuzzy-tree" in compare.arguments
    assert "--whole-file" in compare.arguments
    assert "--no-whole-file" not in compare.arguments

    # Without fuzzy-tree the explicit choice still applies unchanged.
    plain = build_sync_spec(item, fuzzy_tree=False)
    assert "--whole-file" in plain.arguments
    assert "--no-whole-file" not in plain.arguments

    item.transfer.whole_file_mode = WholeFileMode.DELTA
    delta = build_sync_spec(item, fuzzy_tree=True)
    assert "--fuzzy-tree" in delta.arguments
    assert "--no-whole-file" in delta.arguments
    assert "--whole-file" not in delta.arguments

    item.transfer.whole_file_mode = WholeFileMode.AUTO
    auto = build_sync_spec(item, fuzzy_tree=True)
    assert "--fuzzy-tree" in auto.arguments
    assert "--whole-file" not in auto.arguments
    assert "--no-whole-file" not in auto.arguments


def test_fuzzy_tree_mode_precedence_link_extended_plain() -> None:
    item = _profile()
    item.transfer.fuzzy_tree_link = True
    linked = build_sync_spec(
        item, fuzzy_tree=True, fuzzy_tree_extended=True, fuzzy_tree_link=True
    )
    assert "--fuzzy-tree-link" in linked.arguments
    assert "--fuzzy-tree-extended" not in linked.arguments
    assert "--fuzzy-tree" not in linked.arguments
    assert "--info=copy1" in linked.arguments
    assert "--no-whole-file" not in linked.arguments
    assert "--whole-file" not in linked.arguments

    extended = build_sync_spec(
        item, fuzzy_tree=True, fuzzy_tree_extended=True, fuzzy_tree_link=False
    )
    assert "--fuzzy-tree-extended" in extended.arguments
    assert "--fuzzy-tree-link" not in extended.arguments
    assert "--fuzzy-tree" not in extended.arguments
    assert "--info=copy1" in extended.arguments

    plain = build_compare_spec(item, fuzzy_tree=True)
    assert "--fuzzy-tree" in plain.arguments
    assert "--fuzzy-tree-link" not in plain.arguments
    assert "--fuzzy-tree-extended" not in plain.arguments
    assert "--no-whole-file" not in plain.arguments
    assert "--whole-file" not in plain.arguments

    # A profile link request without local link support falls back to the
    # caller's resolved extended/plain flags rather than being emitted.
    unsupported = build_sync_spec(
        item, fuzzy_tree=True, fuzzy_tree_extended=True, fuzzy_tree_link=False
    )
    assert "--fuzzy-tree-link" not in unsupported.arguments
    assert "--fuzzy-tree-extended" in unsupported.arguments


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
    assert dialog.whole_file_mode.isEnabled()
    assert dialog.whole_file_mode.currentData() == WholeFileMode.AUTO
    assert dialog.fuzzy_hint.text() == (
        "Searches the whole destination tree for a basis; needs patched rsync."
    )
    general = dialog.fuzzy_combo.toolTip()
    assert "--fuzzy looks" in general
    assert "Delete timing to After" in general
    assert "whole-file selector is independent" in general
    assert "Choose how rsync" in dialog.fuzzy_label.toolTip()
    assert "Delete timing to After" in dialog.fuzzy_label.toolTip()
    from PySide6.QtCore import Qt

    option_tips = [
        dialog.fuzzy_combo.itemData(index, Qt.ItemDataRole.ToolTipRole)
        for index in range(dialog.fuzzy_combo.count())
    ]
    assert all(isinstance(tip, str) and tip for tip in option_tips)
    assert "Off: no fuzzy basis" in option_tips[0]
    assert "same directory" in option_tips[1]
    assert "Delete timing to After" in option_tips[1]
    assert "whole destination tree" in option_tips[2]
    assert "extended/link support" in option_tips[2]
    assert "Rarely needed" in option_tips[3]
    # Link sharing is opt-in and disabled without tree matching.
    assert dialog.fuzzy_tree_link.isEnabled()
    assert dialog.fuzzy_tree_link.isChecked() is False
    dialog.whole_file_mode.setCurrentIndex(
        dialog.whole_file_mode.findData(WholeFileMode.WHOLE)
    )
    assert dialog.profile().transfer.whole_file_mode == WholeFileMode.WHOLE
    # The whole-file selector is independent of the fuzzy hint.
    assert dialog.fuzzy_hint.text() == (
        "Searches the whole destination tree for a basis; needs patched rsync."
    )
    dialog.whole_file_mode.setCurrentIndex(
        dialog.whole_file_mode.findData(WholeFileMode.DELTA)
    )
    assert dialog.profile().transfer.whole_file_mode == WholeFileMode.DELTA
    dialog.whole_file_mode.setCurrentIndex(
        dialog.whole_file_mode.findData(WholeFileMode.AUTO)
    )
    dialog.show()
    application.processEvents()
    assert (
        dialog.fuzzy_hint.geometry().bottom()
        < dialog.whole_file_mode.geometry().top()
    )
    assert dialog.fuzzy_hint.height() >= dialog.fuzzy_hint.heightForWidth(
        dialog.fuzzy_hint.width()
    )
    dialog.fuzzy_combo.showPopup()
    application.processEvents()
    assert dialog.fuzzy_combo.view().currentIndex().row() == 2
    dialog.fuzzy_combo.hidePopup()

    dialog.fuzzy_combo.setCurrentIndex(dialog.fuzzy_combo.findData(1))
    assert dialog.delete_timing.currentData() == DeleteTiming.AFTER
    assert not dialog.delete_timing.isEnabled()
    assert dialog.whole_file_mode.isEnabled()
    assert not dialog.fuzzy_tree_link.isEnabled()
    assert dialog.fuzzy_tree_link.isChecked() is False
    assert "Searches the same directory" in dialog.fuzzy_hint.text()
    edited = dialog.profile()
    assert edited.transfer.fuzzy is True
    assert edited.transfer.fuzzy_tree is False
    assert edited.transfer.fuzzy_tree_link is False
    assert edited.transfer.delete_timing == DeleteTiming.AFTER

    dialog.fuzzy_combo.setCurrentIndex(dialog.fuzzy_combo.findData(3))
    assert dialog.whole_file_mode.isEnabled()
    assert dialog.fuzzy_tree_link.isEnabled()
    assert "Tries the destination tree first" in dialog.fuzzy_hint.text()
    dialog.fuzzy_tree_link.setChecked(True)
    edited = dialog.profile()
    assert edited.transfer.fuzzy is True
    assert edited.transfer.fuzzy_tree is True
    assert edited.transfer.fuzzy_tree_link is True

    dialog.fuzzy_combo.setCurrentIndex(dialog.fuzzy_combo.findData(0))
    assert dialog.whole_file_mode.isEnabled()
    assert not dialog.fuzzy_tree_link.isEnabled()
    assert dialog.fuzzy_tree_link.isChecked() is False
    assert dialog.fuzzy_hint.text() == "No fuzzy basis search."
    dialog.close()
    application.processEvents()


def test_main_window_fuzzy_gate_and_startup_report(tmp_path, monkeypatch) -> None:
    from PySide6.QtWidgets import QApplication

    from qpy_rsync.gui.main_window import MainWindow
    from qpy_rsync.storage.settings import app_settings
    from qpy_rsync.backend.rsync_capabilities import FuzzyTreeCapabilities

    application = QApplication.instance() or QApplication([])
    app_settings().clear()
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    window = MainWindow()
    window.source_edit.setText("/src/")
    window.destination_edit.setText("/dst/")
    profile = _profile()
    profile.transfer.fuzzy_tree_link = True
    window._active_profile = profile

    caps = FuzzyTreeCapabilities(tree=True, extended=True, link=True)
    monkeypatch.setattr(
        "qpy_rsync.gui.main_window.fuzzy_tree_capabilities", lambda _p: caps
    )
    assert window._fuzzy_tree_flags(profile) == (True, True, True)
    assert window._fuzzy_tree_enabled(profile) is True
    window._fuzzy_tree_link_unavailable = True
    assert window._fuzzy_tree_flags(profile) == (True, True, False)
    window._fuzzy_tree_link_unavailable = False
    window._fuzzy_tree_unavailable = True
    assert window._fuzzy_tree_enabled(profile) is False
    window._fuzzy_tree_unavailable = False
    # Whole-file mode never vetoes fuzzy-tree.
    profile.transfer.whole_file_mode = WholeFileMode.WHOLE
    assert window._fuzzy_tree_enabled(profile) is True
    profile.transfer.whole_file_mode = WholeFileMode.AUTO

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
    assert "Local rsync --fuzzy-tree: supported" in text
    assert "Local rsync --fuzzy-tree-extended: supported" in text
    assert "Local rsync --fuzzy-tree-link: supported" in text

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
    profile.transfer.fuzzy_tree = True
    window._fuzzy_tree_requested = True
    window._fuzzy_tree_extended_requested = True
    window._fuzzy_tree_link_requested = True
    window._fuzzy_tree_retried_stages = set()
    window._sync_retry_plan = plan
    window._sync_retry_filter_path = filter_path
    window._sync_retry_dry_run = True

    # Link rejection drops only link and retries with extended still active.
    window._sync_service.last_stderr = "rsync: --fuzzy-tree-link: unknown option"
    window._sync_error("rsync: --fuzzy-tree-link: unknown option")
    assert calls and calls[-1]["fuzzy_tree"] is True
    assert calls[-1]["fuzzy_tree_extended"] is True
    assert calls[-1]["fuzzy_tree_link"] is False
    assert window._fuzzy_tree_link_unavailable is True
    assert "lacks --fuzzy-tree-link" in window.log.toPlainText()

    # Extended rejection drops all remote tree matching instead of using
    # upstream baseline --fuzzy-tree (which ignores extended/link or refuses
    # receiver filters).
    window._sync_service.last_stderr = "rsync: --fuzzy-tree-extended: unknown option"
    window._sync_error("rsync: --fuzzy-tree-extended: unknown option")
    assert calls[-1]["fuzzy_tree"] is False
    assert calls[-1]["fuzzy_tree_extended"] is False
    assert calls[-1]["fuzzy_tree_link"] is False
    assert calls[-1]["dry_run"] is True
    assert window._fuzzy_tree_extended_unavailable is True
    assert window._fuzzy_tree_unavailable is True
    assert "lacks --fuzzy-tree-extended" in window.log.toPlainText()

    # An upstream 3.5.3 receiver only has baseline --fuzzy-tree and refuses
    # receiver filters: drop tree matching and retry without it.
    window._fuzzy_tree_requested = True
    window._fuzzy_tree_extended_requested = True
    window._fuzzy_tree_link_requested = False
    window._fuzzy_tree_unavailable = False
    window._fuzzy_tree_extended_unavailable = False
    window._fuzzy_tree_retried_stages = set()
    baseline_message = (
        "rsync: on remote machine: --fuzzy-tree cannot be combined with "
        "filters, --files-from or directory markers"
    )
    window._sync_service.last_exit_code = 12
    window._sync_service.last_stderr = baseline_message
    window._sync_error(baseline_message)
    assert calls[-1]["fuzzy_tree"] is False
    assert calls[-1]["fuzzy_tree_extended"] is False
    assert calls[-1]["fuzzy_tree_link"] is False
    assert window._fuzzy_tree_unavailable is True
    assert "only has baseline --fuzzy-tree" in window.log.toPlainText()
    assert "without tree matching" in window.log.toPlainText()

    window._baseline_profile = window._profile()
    window.close()
    application.processEvents()


def test_fuzzy_tree_round_trips_through_profile_json(tmp_path: Path) -> None:
    profile = _profile()
    profile.transfer.fuzzy = True
    profile.transfer.fuzzy_tree_link = True
    path = tmp_path / "fuzzy.json"
    save_profile(path, profile)
    loaded = load_profile(path)
    assert loaded.transfer.fuzzy is True
    assert loaded.transfer.fuzzy_tree is True
    assert loaded.transfer.fuzzy_tree_link is True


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


def test_capability_probe_detects_extended_and_link_variants(tmp_path: Path) -> None:
    script = tmp_path / "fork-rsync"
    script.write_text(
        "#!/bin/sh\n"
        "case \"$1\" in\n"
        "  --fuzzy-tree|--fuzzy-tree-extended|--fuzzy-tree-link)\n"
        "    echo 'Usage: rsync [OPTION]... SRC DEST'; exit 0 ;;\n"
        "  --version) echo 'rsync  version 3.5.2  protocol version 33' ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    rsync_capabilities.clear_cache()
    caps = rsync_capabilities.fuzzy_tree_capabilities(str(script))
    assert caps.tree is True
    assert caps.extended is True
    assert caps.link is True


def test_plain_help_fallback_matches_exact_option_tokens(tmp_path: Path) -> None:
    script = tmp_path / "wrapper-rsync"
    script.write_text(
        "#!/bin/sh\n"
        "case \"$1\" in\n"
        "  --fuzzy-tree|--fuzzy-tree-extended|--fuzzy-tree-link) exit 1 ;;\n"
        "  --help) echo 'Usage: rsync'; echo '  --fuzzy-tree-link  share inodes' ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    script.chmod(0o755)
    rsync_capabilities.clear_cache()
    caps = rsync_capabilities.fuzzy_tree_capabilities(str(script))
    # The longer option must not satisfy the plain --fuzzy-tree token check.
    assert caps.tree is False
    assert caps.extended is False
    assert caps.link is True
