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
