"""Tests for the optional native Qt view layer.

Skip cleanly when the extension has not been built; the Python view remains
the shipped default.
"""

from __future__ import annotations

import pytest

pytest.importorskip("qpy_rsync.native_hybrid")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication, QTableView  # noqa: E402

from qpy_rsync.core.changes import Change, ChangeAction, ObjectKind  # noqa: E402
from qpy_rsync.gui.native_hybrid_view import NativeHybridView  # noqa: E402


def test_decisions_tooltip_matches_python_view() -> None:
    """The native Decisions column carries the Python header/cell tooltip."""
    application = QApplication.instance() or QApplication([])
    change = Change(
        "a/file.txt", ChangeAction.UPDATE_CONTENT, ObjectKind.FILE,
        ">f..t......", size=10, modified_time="2026/11/26-10:00:00",
        reason="size differs",
    )
    view = NativeHybridView()
    view.set_changes([change])
    view.set_destination_metadata({"a/file.txt": (16, "2026/11/26-10:01:00")})
    application.processEvents()
    model = sorted(view.widget.findChildren(QTableView), key=lambda t: t.x())[1].model()
    header_role = Qt.ItemDataRole.ToolTipRole
    assert model.headerData(
        4, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole
    ) == "\U0001F832"
    unchanged_tip = model.headerData(4, Qt.Orientation.Horizontal, header_role)
    assert unchanged_tip.startswith("Decisions — tick an item")
    assert "State: unchanged" in unchanged_tip
    row = next(
        index for index in range(view.row_count())
        if view.path_of_row(index) == "a/file.txt"
    )
    tip = model.data(model.index(row, 4), header_role)
    assert "Source: a/file.txt" in tip
    assert "Destination: a/file.txt" in tip
    assert "Update" in tip
    assert ">f..t......: size differs" in tip
    assert "source 2026/11/26-10:00:00" in tip
    assert "destination 2026/11/26-10:01:00" in tip
    # Modified decisions tint the marker bold orange and switch the
    # tooltip to the changed state, like the Python view.
    view.set_decision_by_path("a/file.txt", 2)
    application.processEvents()
    changed_tip = model.headerData(4, Qt.Orientation.Horizontal, header_role)
    assert "State: changed — 1 decision(s) differ" in changed_tip
    color = model.headerData(
        4, Qt.Orientation.Horizontal, Qt.ItemDataRole.ForegroundRole
    )
    assert color.name().upper() == "#EA580C"
    modified_font = model.headerData(
        4, Qt.Orientation.Horizontal, Qt.ItemDataRole.FontRole
    )
    assert modified_font.bold() is True
    assert "Noto Sans Symbols2" in modified_font.families()
    view.shutdown()


def test_native_view_handoff_and_decision_diff() -> None:
    application = QApplication.instance() or QApplication([])
    changes = [
        Change(f"d{i % 3}/f{i}.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", 10)
        for i in range(30)
    ]
    view = NativeHybridView()
    view.set_changes(changes)
    # The native view adds one row per synthesized folder (d0..d2) plus the
    # virtual root on top of the 30 change rows.
    assert view.row_count() == 34
    before = view.decision_diff()
    view.set_checkstate(4, False)
    after = view.decision_diff()
    assert len(after) == len(before) + 1
    path_id, decision = after[-1]
    assert 0 <= path_id < 30
    assert decision == 2  # Exclude
    view.shutdown()


def test_native_search_patterns_and_regex() -> None:
    application = QApplication.instance() or QApplication([])
    from qpy_rsync.storage.settings import app_settings

    settings = app_settings()
    settings.clear()
    settings.setValue("search/regex", False)
    changes = [
        Change("a/image-shiba-2024.zip", ChangeAction.CREATE, ObjectKind.FILE, ">f"),
        Change("a/image-shiba-small.zip", ChangeAction.CREATE, ObjectKind.FILE, ">f"),
        Change("a/image-other.zip", ChangeAction.CREATE, ObjectKind.FILE, ">f"),
        Change("b/photo.jpg", ChangeAction.CREATE, ObjectKind.FILE, ">f"),
        Change("a/basis: .config", ChangeAction.CREATE, ObjectKind.FILE, ">f"),
    ]
    view = NativeHybridView()
    view.set_changes(changes)
    application.processEvents()

    def found(text: str) -> list[str]:
        return [view.path_of_row(row) for row in view.search(text)]

    assert len(found("image*shiba*.zip")) == 2
    assert len(found("shiba*")) == 2
    assert len(found("basis:*")) == 1
    settings.setValue("search/regex", True)
    assert len(found(r"image.*shiba.*\.zip")) == 2
    assert found(r"shiba-[0-9]{4}") == ["a/image-shiba-2024.zip"]
    assert found("(unclosed") == []
    settings.setValue("search/regex", False)
    assert len(found("image*shiba*.zip")) == 2
    view.shutdown()
    settings.clear()


def test_native_view_state_persists() -> None:
    application = QApplication.instance() or QApplication([])
    from qpy_rsync.storage.settings import app_settings

    settings = app_settings()
    settings.clear()
    changes = [
        Change(f"d{i % 2}/f{i}.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", 10)
        for i in range(8)
    ]
    first = NativeHybridView()
    first.set_changes(changes)
    first.widget.show()
    application.processEvents()
    first.set_column_widths(0, [0, 88, 140] + [0] * 8)
    first.set_column_widths(2, [0] * 6 + [77, 150] + [0] * 3)
    first._native.set_splitter_sizes([420, 58, 530])
    application.processEvents()
    first.save_view_state()
    first.shutdown()

    second = NativeHybridView()
    second.restore_view_state()
    second.set_changes(changes)
    second.widget.show()
    application.processEvents()
    source_widths = second.column_widths(0)
    destination_widths = second.column_widths(2)
    assert source_widths[1] == 88
    assert source_widths[2] == 140
    assert destination_widths[6] == 77
    assert destination_widths[7] == 150
    second.shutdown()
    settings.clear()


def test_native_compare_column_widths_and_decisions_slot() -> None:
    application = QApplication.instance() or QApplication([])
    from PySide6.QtWidgets import QTableView

    view = NativeHybridView()
    view.set_changes(
        [
            Change("docs/a.txt", ChangeAction.UPDATE_CONTENT, ObjectKind.FILE, ">f", 10),
            Change("docs/b.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", 20),
        ]
    )
    view.widget.resize(1200, 400)
    view.widget.show()
    application.processEvents()
    application.processEvents()
    widths = view.column_widths(0)
    destination = view.column_widths(2)
    assert widths[1] == 60
    assert widths[2] == 85
    assert destination[6] == 60
    assert destination[7] == 85
    # An inflated saved Decisions slot is pinned back to the 58px pane so no
    # blank strip opens beside the column.
    view._native.set_splitter_sizes([500, 120, 500])
    application.processEvents()
    assert view._native.splitter_sizes()[1] == 58
    panes = sorted(view.widget.findChildren(QTableView), key=lambda t: t.x())
    assert panes[1].width() == 58
    view.shutdown()


def test_native_old_default_size_width_migrates_to_85() -> None:
    application = QApplication.instance() or QApplication([])
    from qpy_rsync.gui.controls import SIZE_COLUMN_WIDTH
    from qpy_rsync.storage.plain_state import header_to_text
    from qpy_rsync.storage.settings import app_settings

    settings = app_settings()
    probe = NativeHybridView()
    metrics = probe.widget.fontMetrics()
    old_widths = {
        96,
        metrics.horizontalAdvance("0" * 11),
        metrics.horizontalAdvance("0" * 11) + 8,
    }
    for old_width in old_widths:
        settings.clear()
        settings.setValue(
            "comparison/flat-source-header",
            header_to_text([(2, old_width, False)]),
        )
        settings.setValue(
            "comparison/flat-destination-header",
            header_to_text([(7, old_width, False)]),
        )
        settings.sync()
        view = NativeHybridView()
        view.restore_view_state()
        assert view.column_widths(0)[2] == SIZE_COLUMN_WIDTH
        assert view.column_widths(2)[7] == SIZE_COLUMN_WIDTH
        view.shutdown()
    probe.shutdown()
    settings.clear()
    fresh = NativeHybridView()
    assert fresh.column_widths(0)[2] == SIZE_COLUMN_WIDTH
    assert fresh.column_widths(2)[7] == SIZE_COLUMN_WIDTH
    fresh.shutdown()


def test_native_overview_total_shows_the_net_change() -> None:
    from PySide6.QtWidgets import QTreeView

    application = QApplication.instance() or QApplication([])
    changes = [
        Change("new1.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", 2048),
        Change("new2.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", 1024),
        Change("upd1.txt", ChangeAction.UPDATE_CONTENT, ObjectKind.FILE, ">f", 3000),
        Change("upd2.txt", ChangeAction.UPDATE_CONTENT, ObjectKind.FILE, ">f", 500),
        Change("del1.txt", ChangeAction.DELETE, ObjectKind.FILE, "*deleting"),
        Change("meta1.txt", ChangeAction.UPDATE_METADATA, ObjectKind.FILE, ".f", 100),
        Change(
            "keep1.txt",
            ChangeAction.DESTINATION_ONLY,
            ObjectKind.FILE,
            "*deleting",
        ),
    ]
    view = NativeHybridView()
    view.set_changes(changes)
    view.set_destination_metadata(
        {
            "upd1.txt": (1000, "t"),
            "upd2.txt": (1500, "t"),
            "del1.txt": (4096, "t"),
            "meta1.txt": (100, "t"),
            "keep1.txt": (700, "t"),
        }
    )
    application.processEvents()
    tree = view.overview_widget.findChildren(QTreeView)[0]
    total = tree.model().index(0, 0)
    assert tree.model().data(total) == "Total"
    assert tree.model().data(total.siblingAtColumn(4)) == "-24 B"
    view.shutdown()


def test_native_overview_resorts_after_metadata_changes_sizes() -> None:
    from PySide6.QtWidgets import QTreeView

    application = QApplication.instance() or QApplication([])
    view = NativeHybridView()
    view.set_changes(
        [
            Change("a/file.txt", ChangeAction.UPDATE_CONTENT, ObjectKind.FILE, ">f", 100),
            Change("b/gone.bin", ChangeAction.DESTINATION_ONLY, ObjectKind.FILE, "*deleting"),
            Change("b/keep.bin", ChangeAction.DESTINATION_ONLY, ObjectKind.FILE, "*deleting"),
        ]
    )
    view.set_destination_metadata({})
    application.processEvents()
    tree = view.overview_widget.findChildren(QTreeView)[0]
    model = tree.model()
    total = model.index(0, 0)
    before = [
        model.data(model.index(row, 0, total))
        for row in range(model.rowCount(total))
    ]
    assert before == ["a", "b"]
    view.set_destination_metadata(
        {"b/gone.bin": (5000, "t"), "b/keep.bin": (9000, "t")}
    )
    application.processEvents()
    after = [
        (model.data(model.index(row, 0, total)),
         model.data(model.index(row, 1, total)),
         model.data(model.index(row, 3, total)))
        for row in range(model.rowCount(total))
    ]
    assert after == [("b", "99%", "14.0 KB"), ("a", "1%", "100 B")]
    shares = [
        int(model.data(model.index(row, 1, total)).rstrip("%"))
        for row in range(model.rowCount(total))
    ]
    assert shares == sorted(shares, reverse=True)
    view.shutdown()


def test_native_stats_strip_uses_qt_layout_spacing() -> None:
    from PySide6.QtWidgets import QWidget

    application = QApplication.instance() or QApplication([])
    view = NativeHybridView()
    view.set_changes(
        [Change("new.bin", ChangeAction.CREATE, ObjectKind.FILE, ">f", 1000)]
    )
    application.processEvents()
    widgets = [
        widget for widget in view.overview_widget.findChildren(QWidget)
        if "Create — new items" in widget.toolTip()
    ]
    assert len(widgets) == 1
    stats = widgets[0]
    metrics = stats.fontMetrics()
    texts = ["1 +1.00 KB", "0 0 B", "0 0 B", "0 0 B", "0 0 B"]
    widgets_count = 5 * 2 + 4
    expected = (
        12
        + 5 * 16
        + sum(metrics.horizontalAdvance(text) for text in texts)
        + 4 * metrics.horizontalAdvance("⁞")
        + (widgets_count - 1) * 4
    )
    assert stats.sizeHint().width() == expected
    view.shutdown()


def test_native_overview_delta_survives_metadata_and_stats_stay_coloured() -> None:
    from PySide6.QtWidgets import QLabel, QTreeView, QWidget

    application = QApplication.instance() or QApplication([])
    changes = [
        Change("dir/a.txt", ChangeAction.UPDATE_CONTENT, ObjectKind.FILE, ">f", 1000),
        Change("dir/b.txt", ChangeAction.UPDATE_CONTENT, ObjectKind.FILE, ">f", 2000),
        Change("dir/new.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", 300),
        Change("del.txt", ChangeAction.DELETE, ObjectKind.FILE, "*deleting"),
        Change("dir/sub/c.txt", ChangeAction.UPDATE_CONTENT, ObjectKind.FILE, ">f", 4000),
    ]
    view = NativeHybridView()
    view.set_changes(changes)
    view.widget.show()
    view.set_destination_metadata(
        {
            "dir/a.txt": (400, ""),
            "dir/b.txt": (1500, ""),
            "del.txt": (500, ""),
            "dir/sub/c.txt": (1000, ""),
            "dir": (4096, ""),
        }
    )
    application.processEvents()
    tree = view.overview_widget.findChildren(QTreeView)[0]
    model = tree.model()
    total = model.index(0, 0)
    assert model.data(total.siblingAtColumn(4)) == "+3.90 KB"
    dirs = {
        model.data(model.index(row, 0, total)): [
            model.data(model.index(row, column, total)) for column in range(5)
        ]
        for row in range(model.rowCount(total))
    }
    assert dirs["dir"][3] == "7.30 KB"
    assert dirs["dir"][4] == "+4.40 KB"
    # Destination folder totals roll up files, not the folder's own listing size.
    tables = sorted(view.widget.findChildren(QTableView), key=lambda t: t.x())
    destination = tables[2].model()
    row = next(
        row for row in range(destination.rowCount())
        if destination.data(destination.index(row, 5)) == "dir"
    )
    assert destination.data(destination.index(row, 7)) == "2.90 KB"
    stats = [
        widget for widget in view.overview_widget.findChildren(QWidget)
        if "Create — new items" in widget.toolTip()
    ]
    assert len(stats) == 1
    assert "Keep in Destination" in stats[0].toolTip()
    view.shutdown()


def test_undo_restores_the_excluded_row_and_cursor() -> None:
    application = QApplication.instance() or QApplication([])
    changes = [
        Change(f"d{i % 4}/f{i:04d}.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", i)
        for i in range(80)
    ]
    view = NativeHybridView()
    view.set_changes(changes)
    native = view._native
    from PySide6.QtWidgets import QTableView

    tables = sorted(view.widget.findChildren(QTableView), key=lambda t: t.x())
    source = tables[0]
    source.setFocus()
    original_row = 30
    original_path = view.path_of_row(original_row)
    source.setCurrentIndex(source.model().index(original_row, 0))
    application.processEvents()

    view.set_decision_by_path(original_path, 2)
    application.processEvents()
    assert view.decision_for_path(original_path) == 2
    assert view.path_of_row(source.currentIndex().row()) != original_path

    view.apply_python_decisions({})
    application.processEvents()
    assert view.decision_for_path(original_path) == 0
    assert view.path_of_row(source.currentIndex().row()) == original_path
    view.shutdown()


def test_decisions_pane_pointer_click_focuses_pane() -> None:
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent

    application = QApplication.instance() or QApplication([])
    changes = [
        Change("docs/a.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", 10),
        Change("docs/b.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", 10),
    ]
    view = NativeHybridView()
    view.set_changes(changes)
    view.widget.show()
    application.processEvents()
    tables = sorted(view.widget.findChildren(QTableView), key=lambda t: t.x())
    source, action = tables[0], tables[1]
    view.select_path("docs/b.txt")
    source.setFocus()
    application.processEvents()
    assert not action.hasFocus()

    row = next(
        index for index in range(view.row_count())
        if view.path_of_row(index) == "docs/b.txt"
    )
    rect = action.visualRect(action.model().index(row, 4))
    # The native hit rect is the painted checkbox itself, centred in
    # the cell as a 16px indicator inside a 40px checkbox+icon group.
    indicator_x = rect.left() + max(0, (rect.width() - 40) // 2) + 8
    local = QPointF(indicator_x, rect.center().y())
    global_point = QPointF(action.viewport().mapToGlobal(local.toPoint()))
    for event_type, buttons in (
        (QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton),
        (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton),
    ):
        QApplication.sendEvent(
            action.viewport(),
            QMouseEvent(
                event_type, local, global_point, Qt.MouseButton.LeftButton,
                buttons, Qt.KeyboardModifier.NoModifier,
            ),
        )
    application.processEvents()
    # The delegate consumes the checkbox press; the pane must still take
    # keyboard focus, and the click toggles the clicked row's decision.
    assert action.hasFocus()
    assert view.decision_for_path("docs/b.txt") == 2
    assert view.decision_for_path("docs/a.txt") == 0
    view.shutdown()


def test_excluding_a_symlink_hides_its_row() -> None:
    """A symlink whose listing path still carries `` -> target`` must behave
    like every other item when it is excluded."""
    application = QApplication.instance() or QApplication([])
    from qpy_rsync.backend.rsync_parser import parse_record

    link = parse_record(
        ">L+++++++++|qpy-rsync|4|qpy-rsync|2026/11/26-09:00:00|qpy-rsync|link -> target"
    )
    assert link is not None
    # Simulate a path that came from a listing rather than the parser: the
    # decision store and the native model must still agree on the key.
    link = link.__class__(
        "link -> target", link.action, link.kind, link.itemized_code,
        link.size, link.modified_time, link.link_target, link.reason,
    )
    view = NativeHybridView()
    view.set_changes([link, Change("a.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", 10)])
    application.processEvents()
    assert view._paths == ["link", "a.txt"]
    assert view.path_id_for_path("link") == 0
    assert "link" in [view.path_of_row(row) for row in range(view.row_count())]

    view.set_decision_by_path("link", 2)
    application.processEvents()
    assert view.decision_for_path("link") == 2
    assert "link" not in [view.path_of_row(row) for row in range(view.row_count())]

    # A decision mirrored from the Python side uses the same path key.
    view.apply_python_decisions({})
    application.processEvents()
    assert view.decision_for_path("link") == 0
    assert "link" in [view.path_of_row(row) for row in range(view.row_count())]
    view.shutdown()


def test_native_bridge_exposes_row_tooltips() -> None:
    application = QApplication.instance() or QApplication([])
    change = Change(
        "held.txt", ChangeAction.UPDATE_CONTENT, ObjectKind.FILE,
        ">f..t......", size=10, modified_time="2026/11/26-10:00:00",
        reason="size differs",
    )
    view = NativeHybridView()
    view.set_changes([change])
    application.processEvents()
    row = next(
        index for index in range(view.row_count())
        if view.path_of_row(index) == "held.txt"
    )
    assert "held.txt" in view.tooltip_for_pane(0, row, 0)
    assert "Source: held.txt" in view.tooltip_for_pane(2, row, 4)


def test_main_window_held_shift_starts_native_tooltip_timer(monkeypatch) -> None:
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent

    from qpy_rsync.gui.main_window import MainWindow
    from qpy_rsync.storage.settings import app_settings

    application = QApplication.instance() or QApplication([])
    monkeypatch.setenv("QPY_HYBRID_VIEW", "1")
    monkeypatch.delenv("QPY_PYTHON_VIEW", raising=False)
    app_settings().clear()
    app_settings().setValue("advanced/python_view", False)
    app_settings().sync()
    window = MainWindow()
    window.source_edit.setText("/src/")
    window.destination_edit.setText("/dst/")
    application.processEvents()
    panes = window._native_pane_widgets()
    if panes is None:
        window.close()
        application.processEvents()
        pytest.skip("native view not available")
    event = QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_Shift, Qt.KeyboardModifier.ShiftModifier
    )
    window.eventFilter(panes[0], event)
    assert window._native_tooltip_hold.isActive()
    other = QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.ShiftModifier
    )
    window.eventFilter(panes[0], other)
    assert not window._native_tooltip_hold.isActive()
    window.close()
    application.processEvents()


def test_native_overview_sync_mode_and_object_sizes() -> None:
    application = QApplication.instance() or QApplication([])
    changes = [
        Change("a/new.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", size=100),
        Change("a/old.txt", ChangeAction.DELETE, ObjectKind.FILE, "*deleting"),
        Change(
            "a/kept.txt",
            ChangeAction.DESTINATION_ONLY,
            ObjectKind.FILE,
            "*deleting",
        ),
    ]
    view = NativeHybridView()
    view.set_changes(changes)
    view.set_destination_metadata(
        {"a/old.txt": (300, "t"), "a/kept.txt": (50, "t")}
    )
    application.processEvents()
    trees = sorted(
        view.overview_widget.findChildren(QTableView) or
        view.overview_widget.findChildren(__import__("PySide6.QtWidgets", fromlist=["QTreeView"]).QTreeView),
        key=lambda t: t.x(),
    )
    assert trees, "native overview tree not found"
    model = trees[0].model()
    total = model.index(0, 0)
    # Visual: 100 + 300 (destination) + 50 (destination).
    assert model.data(total.siblingAtColumn(3)) == "450 B"
    view.set_overview_sync_mode(True)
    application.processEvents()
    total = model.index(0, 0)
    # Sync: kept destination-only drops out.
    assert model.data(total.siblingAtColumn(3)) == "400 B"


def test_hybrid_panes_live_in_the_comparison_stack(monkeypatch) -> None:
    application = QApplication.instance() or QApplication([])
    from qpy_rsync.gui.main_window import MainWindow
    from qpy_rsync.storage.settings import app_settings

    monkeypatch.setenv("QPY_HYBRID_VIEW", "1")
    monkeypatch.delenv("QPY_PYTHON_VIEW", raising=False)
    app_settings().clear()
    app_settings().setValue("advanced/python_view", False)
    app_settings().sync()
    window = MainWindow()
    window.show()
    application.processEvents()
    if window._hybrid_view is None:
        window.close()
        application.processEvents()
        pytest.skip("native view not available")
    # Regression: the native widget must be the stack's current page, not
    # merely parented to the window (the stack showed empty panes).
    assert window.comparison_stack.currentWidget() is window._hybrid_view.widget
    assert window._hybrid_view.widget.isVisible()
    window._disable_hybrid_view()
    application.processEvents()
    assert window.comparison_stack.currentWidget() is window.comparison
    window._enable_hybrid_view()
    application.processEvents()
    assert window._hybrid_view is not None
    assert window.comparison_stack.currentWidget() is window._hybrid_view.widget
    window.close()
    application.processEvents()
