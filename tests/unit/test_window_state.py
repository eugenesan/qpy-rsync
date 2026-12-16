"""Persistence of window, splitter, column and dialog sizes (C36)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSize
from PySide6.QtWidgets import QApplication, QWidget

from qpy_rsync.gui.main_window import MainWindow
from qpy_rsync.gui.overview import OverviewModel
from qpy_rsync.gui.settings_dialog import SettingsDialog
from qpy_rsync.storage.settings import SettingsRouter, app_settings


@pytest.fixture
def isolated_settings(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> SettingsRouter:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    settings = app_settings()
    settings.clear()
    return settings


def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_log_splitter_persists_verbatim_and_only_from_normal_layout(
    isolated_settings: SettingsRouter,
) -> None:
    application = app()
    window = MainWindow()
    window.resize(1400, 900)
    window.show()
    application.processEvents()
    window.log_splitter.setSizes([720, 560])
    application.processEvents()
    saved = window.log_splitter.sizes()
    assert saved[1] == 560
    window.close()
    application.processEvents()
    assert isolated_settings.value("main-window/log-splitter") == (
        f"{saved[0]},{saved[1]}"
    )

    restored = MainWindow()
    restored.resize(1400, 900)
    restored.show()
    application.processEvents()
    assert abs(restored.log_splitter.sizes()[1] - saved[1]) <= 2
    restored.close()
    application.processEvents()

    # Leaving the normal layout and quitting there must not overwrite the
    # saved journal/overview pair with a one-element list, and a wide restart
    # seeds its overview width from that saved split.
    wide = MainWindow()
    wide.resize(1400, 900)
    wide.show()
    application.processEvents()
    wide._set_layout_mode("wide")
    application.processEvents()
    wide.close()
    application.processEvents()
    assert isolated_settings.value("main-window/log-splitter") == (
        f"{saved[0]},{saved[1]}"
    )

    wide_restart = MainWindow()
    wide_restart.resize(1400, 900)
    wide_restart.show()
    application.processEvents()
    assert wide_restart._layout_mode == "wide"
    assert abs(wide_restart.overview.width() - saved[1]) <= 2
    wide_restart.close()
    application.processEvents()


def test_overview_column_widths_persist_across_runs(
    isolated_settings: SettingsRouter,
) -> None:
    application = app()
    window = MainWindow()
    window.show()
    application.processEvents()
    if window._hybrid_view is not None:
        from PySide6.QtWidgets import QTreeView

        tree = window._hybrid_view.overview_widget.findChildren(QTreeView)[0]
    else:
        tree = window.overview.tree
    header = tree.header()
    header.resizeSection(OverviewModel.SHARE, 123)
    header.resizeSection(OverviewModel.ITEMS, 77)
    header.resizeSection(OverviewModel.SIZE, 111)
    application.processEvents()
    window.close()
    application.processEvents()
    saved = isolated_settings.value("main-window/overview-columns")
    assert saved is not None

    restored = MainWindow()
    restored.show()
    application.processEvents()
    widths = restored.overview.column_widths()
    assert widths[OverviewModel.SHARE] == 123
    assert widths[OverviewModel.ITEMS] == 77
    assert widths[OverviewModel.SIZE] == 111
    restored.close()
    application.processEvents()


def test_dialog_sizes_persist_and_reset_forgets_them(
    isolated_settings: SettingsRouter,
) -> None:
    application = app()
    holder = QWidget()
    log_panel = QWidget(holder)
    backup_panel = QWidget(holder)

    def make_dialog() -> SettingsDialog:
        return SettingsDialog(
            holder,
            holder=holder,
            log_panel=log_panel,
            backup_panel=backup_panel,
        )

    dialog = make_dialog()
    dialog.resize(810, 640)
    dialog.show()
    application.processEvents()
    dialog.close()
    application.processEvents()
    assert isolated_settings.value("dialogs/settings/size") == "810,640"

    reopened = make_dialog()
    assert reopened.size() == QSize(810, 640)
    reopened.reset_sizes_button.click()
    isolated_settings.sync()
    assert not isolated_settings.contains("dialogs/settings/size")

    defaults = make_dialog()
    assert defaults.size() == QSize(720, 600)
    for widget in (dialog, reopened, defaults, holder, log_panel, backup_panel):
        widget.close()
    application.processEvents()


def test_reset_button_clears_window_splitter_and_column_state(
    isolated_settings: SettingsRouter,
) -> None:
    application = app()
    window = MainWindow()
    window.show()
    application.processEvents()
    window.close()
    application.processEvents()
    assert isolated_settings.contains("main-window/geometry")
    assert isolated_settings.contains("main-window/log-splitter")

    holder = QWidget()
    dialog = SettingsDialog(
        holder,
        holder=holder,
        log_panel=QWidget(holder),
        backup_panel=QWidget(holder),
    )
    dialog.reset_sizes_button.click()
    isolated_settings.sync()
    for key in (
        "main-window/geometry",
        "main-window/maximized",
        "main-window/log-splitter",
        "main-window/overview-columns",
        "main-window/layout-state-normal",
        "main-window/layout-state-wide",
        "main-window/layout-state-focus",
        "comparison/flat-splitter",
        "comparison/flat-source-header",
        "comparison/flat-destination-header",
        "comparison/flat-hidden-source",
        "comparison/flat-hidden-destination",
    ):
        assert not isolated_settings.contains(key), key
    dialog.close()
    holder.close()
    application.processEvents()
