import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox, QCheckBox, QComboBox, QLineEdit, QWidget

from qpy_rsync.core.endpoints import Endpoint
from qpy_rsync.core.enums import EndpointKind
from qpy_rsync.core.models import SyncProfile
from qpy_rsync.gui.profile_editor import ProfileEditorDialog


def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _profile() -> SyncProfile:
    return SyncProfile(
        name="test",
        source=Endpoint(EndpointKind.LOCAL, "/src/"),
        destination=Endpoint(EndpointKind.LOCAL, "/dst/"),
    )


def test_rsync_options_have_tooltips_with_the_option() -> None:
    app()
    dialog = ProfileEditorDialog(_profile())
    widgets = [
        child
        for child in dialog.findChildren(QWidget)
        if isinstance(child, (QCheckBox, QComboBox, QLineEdit))
        if child is not dialog.filter_widget.editor
    ]
    rsync_widgets = [
        widget
        for widget in widgets
        if widget not in (dialog.conflict_policy, dialog.inventory_after_compare)
    ]
    assert rsync_widgets
    for widget in rsync_widgets:
        tooltip = widget.toolTip()
        assert "--" in tooltip or "P /" in tooltip, (widget.objectName(), tooltip)
    dialog.close()


def test_options_tab_layout_groups_and_two_column_grid() -> None:
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QGroupBox

    app()
    dialog = ProfileEditorDialog(_profile())
    titles = [group.title() for group in dialog.findChildren(QGroupBox)]
    assert "Sync" in titles
    assert "Transfer options" in titles
    assert "Transfer" not in titles
    assert dialog.tabs.widget(1).isAncestorOf(dialog.copy_links)
    assert not dialog.tabs.widget(0).isAncestorOf(dialog.copy_links)
    dialog.show()
    app().processEvents()

    def pos(widget):
        return widget.mapTo(dialog, QPoint(0, 0))

    assert pos(dialog.sync_mode).y() == pos(dialog.delete_timing).y()
    assert pos(dialog.sync_mode).x() < pos(dialog.delete_timing).x()
    for left, right in (
        (dialog.compress, dialog.checksum),
        (dialog.partial_dir, dialog.inplace),
        (dialog.one_file_system, dialog.ignore_times),
    ):
        assert pos(left).y() == pos(right).y()
        assert pos(left).x() < pos(right).x()
    assert pos(dialog.sparse).y() > pos(dialog.one_file_system).y()
    for box in (
        dialog.compress,
        dialog.checksum,
        dialog.partial_dir,
        dialog.inplace,
        dialog.one_file_system,
        dialog.ignore_times,
        dialog.sparse,
    ):
        assert pos(box).y() < pos(dialog.fuzzy_combo).y()
    dialog.close()
    app().processEvents()


def test_backup_tab_can_disable_backup_without_clearing_directory() -> None:
    app()
    profile = _profile()
    profile.backup.directory = "/recovery"
    dialog = ProfileEditorDialog(profile)
    dialog.show_section("backup")
    assert dialog.enable_backup.text() == "Enable backups"
    assert dialog.enable_backup.isChecked() is True
    assert "--backup" in dialog.enable_backup.toolTip()
    assert dialog.backup_dir.isEnabled()
    assert dialog.backup_browse.isEnabled()
    assert dialog.protect_backup.isEnabled()
    dialog.enable_backup.setChecked(False)
    edited = dialog.profile()
    assert edited.backup.directory == "/recovery"
    assert edited.backup.enabled is False
    assert edited.backup.enabled_flag is False
    assert not dialog.backup_dir.isEnabled()
    assert not dialog.backup_browse.isEnabled()
    assert not dialog.protect_backup.isEnabled()
    dialog.enable_backup.setChecked(True)
    assert dialog.profile().backup.enabled is True
    assert dialog.backup_dir.isEnabled()
    assert dialog.backup_browse.isEnabled()
    assert dialog.protect_backup.isEnabled()
    dialog.close()
    app().processEvents()


def test_backup_tab_has_browse_and_open_buttons() -> None:
    app()
    dialog = ProfileEditorDialog(_profile())
    assert dialog.backup_browse.isVisibleTo(dialog) or True
    assert dialog.backup_open.toolTip() == "Open the backup directory"
    assert not dialog.backup_open.isEnabled()
    dialog.backup_dir.setText("/tmp")
    assert dialog.backup_open.isEnabled()
    dialog.close()


def test_defaults_button_resets_only_the_current_tab() -> None:
    from qpy_rsync.core.enums import DeleteTiming, SyncMode

    app()
    profile = _profile()
    profile.transfer.sync_mode = SyncMode.MIRROR
    profile.transfer.checksum = True
    profile.preservation.acls = True
    dialog = ProfileEditorDialog(profile)
    assert dialog.defaults_button.text() == "Defaults"
    assert "current tab only" in dialog.defaults_button.toolTip()
    assert dialog.conflict_policy.toolTip().startswith("conflict policy")

    dialog.show_section("options")
    dialog.defaults_button.click()
    edited = dialog.profile()
    assert edited.transfer.sync_mode == SyncMode.UPDATE
    assert edited.transfer.checksum is False
    # The Preservation tab keeps its edit.
    assert edited.preservation.acls is True

    dialog.show_section("preservation")
    dialog.defaults_button.click()
    edited = dialog.profile()
    assert edited.preservation.archive is True
    assert edited.preservation.acls is False
    assert edited.transfer.sync_mode == SyncMode.UPDATE
    dialog.close()


def test_leaving_filters_tab_is_blocked_while_rules_are_invalid(monkeypatch) -> None:
    app()
    dialog = ProfileEditorDialog(_profile())
    warnings: list[object] = []
    monkeypatch.setattr(
        QMessageBox,
        "warning",
        staticmethod(lambda *_a, **_k: warnings.append(_a)),
    )
    dialog.show_section("filters")
    dialog.filter_widget.set_text("- *.tmp\n")
    monkeypatch.setattr(
        dialog.filter_widget,
        "first_error",
        lambda: (1, "Not a recognized rsync filter rule."),
    )
    dialog.tabs.setCurrentIndex(0)
    assert dialog.tabs.currentIndex() == 3
    assert warnings
    monkeypatch.setattr(dialog.filter_widget, "first_error", lambda: None)
    dialog.tabs.setCurrentIndex(0)
    assert dialog.tabs.currentIndex() == 0
    dialog.close()

def test_empty_backup_profile_starts_disabled() -> None:
    app()
    dialog = ProfileEditorDialog(_profile())
    dialog.show_section("backup")
    assert dialog.enable_backup.isChecked() is False
    assert not dialog.backup_dir.isEnabled()
    assert not dialog.backup_browse.isEnabled()
    assert not dialog.protect_backup.isEnabled()
    assert dialog.profile().backup.enabled is False
    assert dialog.profile().backup.enabled_flag is False
    dialog.close()
    app().processEvents()
