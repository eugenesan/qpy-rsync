"""Overview Visual/Sync modes and object-size totals (Qt parity)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from qpy_rsync.core.changes import (
    Change,
    ChangeAction,
    ChangeDecision,
    ObjectKind,
)
from qpy_rsync.gui.action_filters import ActionFilterBar
from qpy_rsync.gui.flat_change_model import FlatChangeModel
from qpy_rsync.gui.overview import OverviewModel


def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _model() -> FlatChangeModel:
    app()
    model = FlatChangeModel()
    model.set_changes(
        [
            Change("a/new.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", size=100),
            Change("a/old.txt", ChangeAction.DELETE, ObjectKind.FILE, "*deleting"),
            Change(
                "a/kept.txt",
                ChangeAction.DESTINATION_ONLY,
                ObjectKind.FILE,
                "*deleting",
            ),
            Change(
                "a/skipped.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", size=25
            ),
        ]
    )
    model.set_destination_metadata(
        {"a/old.txt": (300, "t"), "a/kept.txt": (50, "t")}
    )
    model.decisions.set("a/skipped.txt", ChangeDecision.EXCLUDE)
    model.show_excluded = True
    model.refresh_exclusions()
    return model


def test_visual_aggregates_count_shown_excluded_rows_at_object_sizes() -> None:
    model = _model()
    aggregates = model.overview_aggregates()
    # create 100 + delete 300 (destination) + kept 50 (destination)
    # + excluded-but-shown 25.
    assert aggregates["a"] == (4, 475, -175)
    summary = model.visual_summary()
    assert summary.included == 4
    assert summary.included_size == 475
    assert summary.deletions == 1
    assert summary.deleted_size == 300
    assert summary.retained_destination_only == 1


def test_sync_aggregates_count_only_what_the_plan_synchronizes() -> None:
    model = _model()
    model.set_overview_sync_mode(True)
    # Kept destination-only and excluded rows drop out; the deletion counts
    # at its destination size.
    assert model.overview_aggregates()["a"] == (2, 400, -200)
    model.set_overview_sync_mode(False)
    assert model.overview_aggregates()["a"] == (4, 475, -175)


def test_overview_model_set_changes_uses_destination_sizes_for_deletions() -> None:
    app()
    model = OverviewModel()
    model.set_changes(
        [
            Change("a/new.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", size=100),
            Change(
                "a/old.txt",
                ChangeAction.DELETE,
                ObjectKind.FILE,
                "*deleting",
                destination_size=300,
            ),
        ],
        "src",
    )
    total = model.index(0, 0)
    assert model.data(total.siblingAtColumn(3)) == "400 B"
    assert model.data(total.siblingAtColumn(2)) == "2"


def test_action_filter_bar_has_overview_sync_checkbox() -> None:
    app()
    bar = ActionFilterBar()
    assert bar.overview_sync_box.objectName() == "overview-sync-checkbox"
    assert not bar.overview_sync()
    fired: list[bool] = []
    bar.overview_sync_toggled.connect(fired.append)
    bar.overview_sync_box.setChecked(True)
    assert fired == [True]
    bar.set_overview_sync(False)
    assert not bar.overview_sync()
    bar.close()


def test_main_window_overview_checkbox_drives_the_model(tmp_path, monkeypatch) -> None:
    from qpy_rsync.gui.main_window import MainWindow
    from qpy_rsync.storage.settings import app_settings

    application = app()
    app_settings().clear()
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    window = MainWindow()
    window.source_edit.setText("/src/")
    window.destination_edit.setText("/dst/")
    window.action_filters.overview_sync_box.setChecked(True)
    assert window.comparison.model.overview_sync_mode is True
    window.action_filters.overview_sync_box.setChecked(False)
    assert window.comparison.model.overview_sync_mode is False
    window._baseline_profile = window._profile()
    window.close()
    application.processEvents()


def test_overview_delta_column_and_lazy_sort() -> None:
    from qpy_rsync.gui.overview import OverviewModel, OverviewPane

    application = app()
    pane = OverviewPane()
    pane.set_changes(
        [
            Change("a/new.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", size=100),
            Change(
                "a/upd.txt",
                ChangeAction.UPDATE_CONTENT,
                ObjectKind.FILE,
                ">f",
                size=300,
                destination_size=100,
            ),
            Change(
                "a/old.txt",
                ChangeAction.DELETE,
                ObjectKind.FILE,
                "*deleting",
                destination_size=50,
            ),
            Change("b/x.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", size=10),
        ],
        "src",
    )
    model = pane.model
    total = model.index(0, 0)
    assert model.columnCount() == 5
    assert model.headerData(OverviewModel.DELTA, Qt.Orientation.Horizontal) == "Delta"
    assert model.data(total) == "Total"
    # +100 create, +200 update delta, -50 delete, +10 create in b.
    assert model.data(total.siblingAtColumn(OverviewModel.DELTA)) == "+260 B"

    def folder_delta(name: str) -> str:
        for row in range(model.rowCount(total)):
            index = model.index(row, 0, total)
            if model.data(index) == name:
                return model.data(index.siblingAtColumn(OverviewModel.DELTA))
        return ""

    assert folder_delta("a") == "+250 B"
    assert folder_delta("b") == "+10 B"

    # Sorting by Delta descending puts a first.
    pane.tree.header().setSortIndicator(
        OverviewModel.DELTA, Qt.SortOrder.DescendingOrder
    )
    app().processEvents()
    assert model.data(model.index(0, 0, total)) == "a"
    pane.close()
    application.processEvents()


def test_overview_header_menu_hides_and_refits_columns() -> None:
    from qpy_rsync.gui.overview import OverviewPane

    application = app()
    pane = OverviewPane()
    pane.resize(600, 300)
    pane.show()
    application.processEvents()
    header = pane.tree.header()
    assert not header.isSectionHidden(OverviewModel.DELTA)
    header.setSectionHidden(OverviewModel.DELTA, True)
    pane.fit_columns()
    assert header.isSectionHidden(OverviewModel.DELTA)
    header.setSectionHidden(OverviewModel.DELTA, False)
    pane.fit_columns()
    assert header.sectionSize(OverviewModel.DELTA) == 96 or header.sectionSize(OverviewModel.DELTA) > 0
    pane.close()
    application.processEvents()


def test_overview_folder_menu_keys_trigger_actions() -> None:
    from PySide6.QtCore import QEvent, Qt as _Qt
    from PySide6.QtGui import QKeyEvent

    from qpy_rsync.gui.overview import build_overview_folder_menu

    application = app()
    calls: list[str] = []
    menu = build_overview_folder_menu(
        None,
        "docs",
        on_collapse_all=lambda: calls.append("collapse"),
        on_expand_all=lambda: calls.append("expand"),
    )
    menu.keyPressEvent(
        QKeyEvent(QEvent.Type.KeyPress, _Qt.Key.Key_C, _Qt.KeyboardModifier.NoModifier)
    )
    application.processEvents()
    assert calls == ["collapse"]
    menu.keyPressEvent(
        QKeyEvent(QEvent.Type.KeyPress, _Qt.Key.Key_E, _Qt.KeyboardModifier.NoModifier)
    )
    application.processEvents()
    assert calls == ["collapse", "expand"]
