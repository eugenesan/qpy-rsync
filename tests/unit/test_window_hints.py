"""Tests for the close-only dependent dialog hints (C32)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from qpy_rsync.core.enums import EndpointKind
from qpy_rsync.core.models import Endpoint, SyncProfile
from qpy_rsync.gui.filter_editor import FilterEditorDialog
from qpy_rsync.gui.help_dialog import HowToDialog
from qpy_rsync.gui.profile_editor import ProfileEditorDialog
from qpy_rsync.gui.settings_dialog import SettingsDialog
from qpy_rsync.gui.tools_panel import ExternalToolDialog
from qpy_rsync.gui.use_as_location_dialog import UseAsLocationDialog
from qpy_rsync.gui.window_hints import apply_close_only_hints


def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _assert_close_only(dialog: QWidget) -> None:
    flags = dialog.windowFlags()
    assert not (flags & Qt.WindowType.WindowMinimizeButtonHint)
    assert not (flags & Qt.WindowType.WindowMaximizeButtonHint)
    assert not (flags & Qt.WindowType.WindowMinMaxButtonsHint)
    assert not (flags & Qt.WindowType.WindowContextHelpButtonHint)
    assert flags & Qt.WindowType.WindowCloseButtonHint


def test_apply_close_only_hints_strips_min_max_and_reverts_states() -> None:
    application = app()
    dialog = QDialog()
    apply_close_only_hints(dialog)
    _assert_close_only(dialog)
    dialog.show()
    application.processEvents()
    # Simulate a WM maximize/minimize despite the hints: the filter
    # restores the normal state right away.
    dialog.showMaximized()
    application.processEvents()
    assert not (
        dialog.windowState() & Qt.WindowState.WindowMaximized
    )
    dialog.showMinimized()
    application.processEvents()
    assert not (
        dialog.windowState() & Qt.WindowState.WindowMinimized
    )
    dialog.close()
    application.processEvents()


def test_dialog_classes_offer_close_button_only() -> None:
    application = app()
    holder, log_panel, backup_panel = QWidget(), QWidget(), QWidget()
    dialogs = [
        HowToDialog(),
        FilterEditorDialog([]),
        UseAsLocationDialog("docs", "src", "dst"),
        ExternalToolDialog(),
        ProfileEditorDialog(
            SyncProfile(
                name="p",
                source=Endpoint(EndpointKind.LOCAL, "/src/"),
                destination=Endpoint(EndpointKind.LOCAL, "/dst/"),
            )
        ),
        SettingsDialog(
            holder=holder,
            log_panel=log_panel,
            backup_panel=backup_panel,
        ),
    ]
    for dialog in dialogs:
        _assert_close_only(dialog)
        dialog.close()
    application.processEvents()
    holder.close()
    log_panel.close()
    backup_panel.close()
    application.processEvents()
