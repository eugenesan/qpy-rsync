from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication

from qpy_rsync.core.changes import Change, ChangeAction, ObjectKind
from qpy_rsync.gui.overview import OverviewModel, OverviewPane


def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _changes() -> list[Change]:
    return [
        Change("docs/a.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f+++++++++", size=100),
        Change("docs/b.txt", ChangeAction.UPDATE_CONTENT, ObjectKind.FILE, ">f.st......", size=200),
        Change("docs/old.txt", ChangeAction.DELETE, ObjectKind.FILE, "*deleting"),
        Change("root.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f+++++++++", size=50),
        Change(
            "only-destination.txt",
            ChangeAction.DESTINATION_ONLY,
            ObjectKind.FILE,
            "*deleting",
        ),
    ]


def test_overview_reports_the_size_and_the_count_of_every_folder() -> None:
    app()
    model = OverviewModel()
    model.set_changes(_changes(), "source")

    # A single Total root carries every row of the overview.
    assert model.rowCount() == 1
    total = model.index(0, 0)
    assert model.data(total, Qt.ItemDataRole.DisplayRole) == "Total"
    # The share column combines the bar and its percentage.
    assert model.data(total.siblingAtColumn(1), Qt.ItemDataRole.DisplayRole) == "100%"
    assert model.data(total.siblingAtColumn(2), Qt.ItemDataRole.DisplayRole) == "5"
    assert model.data(total.siblingAtColumn(3), Qt.ItemDataRole.DisplayRole) == "350 B"
    assert model.rowCount(total) == 2
    names = [
        model.data(model.index(row, 0, total), Qt.ItemDataRole.DisplayRole)
        for row in range(2)
    ]
    assert names == ["docs", "Files"]

    docs_index = model.index(0, 0, total)
    assert model.data(docs_index, Qt.ItemDataRole.DisplayRole) == "docs"
    assert model.data(model.index(0, 1, total), Qt.ItemDataRole.DisplayRole) == "86%"
    assert model.data(model.index(0, 2, total), Qt.ItemDataRole.DisplayRole) == "3"
    assert model.data(model.index(0, 3, total), Qt.ItemDataRole.DisplayRole) == "300 B"

    # The objects of the compared folder itself are listed in the Files row.
    files_index = model.index(1, 0, total)
    assert model.data(files_index, Qt.ItemDataRole.DisplayRole) == "Files"
    assert model.data(model.index(1, 1, total), Qt.ItemDataRole.DisplayRole) == "14%"
    assert model.data(model.index(1, 2, total), Qt.ItemDataRole.DisplayRole) == "2"
    assert model.data(model.index(1, 3, total), Qt.ItemDataRole.DisplayRole) == "50 B"


def test_overview_sorts_the_folders_by_size_or_by_count() -> None:
    app()
    model = OverviewModel()
    model.set_changes(_changes(), "source")

    # The size is the default order, the biggest folder first.
    model.sort(3, Qt.SortOrder.DescendingOrder)
    total = model.index(0, 0)
    assert model.index(0, 0, total).data() == "docs"

    # The Files row has fewer objects, so it comes first by the count.
    model.sort(2, Qt.SortOrder.DescendingOrder)
    total = model.index(0, 0)
    assert model.index(0, 0, total).data() == "docs"
    model.sort(2, Qt.SortOrder.AscendingOrder)
    total = model.index(0, 0)
    assert model.index(0, 0, total).data() == "Files"


def test_overview_jump_icon_reports_the_folder() -> None:
    application = app()
    pane = OverviewPane()
    pane.resize(520, 260)
    pane.set_changes(_changes(), "source")
    pane.show()
    application.processEvents()
    activated: list[str] = []
    pane.folder_activated.connect(activated.append)
    total = pane.model.index(0, 0)
    docs = pane.model.index(0, 0, total)
    row = pane.tree.visualRect(docs)

    def click(x: int) -> None:
        point = QPointF(x, row.center().y())
        event = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            point,
            point,
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        pane.tree.mousePressEvent(event)

    # A click on the name keeps the default select/expand behaviour.
    click(row.center().x())
    assert activated == []
    # Only the go-jump icon in the branch gutter reveals the folder.
    click(8)
    assert activated == ["docs"]
    pane.close()
    application.processEvents()


def test_overview_follows_the_action_filters() -> None:
    from qpy_rsync.core.changes import ChangeAction
    from qpy_rsync.gui.flat_comparison_view import FlatComparisonView

    application = app()
    view = FlatComparisonView()
    changes = [
        Change("a.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f+++++++++", size=100),
        Change("b.txt", ChangeAction.UPDATE_CONTENT, ObjectKind.FILE, ">f.st......", size=200),
    ]
    view.set_changes(changes)
    application.processEvents()
    assert len(view.visible_changes()) == 2

    # Hiding the updates removes the object from the overview as well.
    view.set_action_filter({ChangeAction.CREATE})
    application.processEvents()
    visible = view.visible_changes()
    assert [change.path for change in visible] == ["a.txt"]
    view.close()
    application.processEvents()


def test_overview_total_tracks_the_changes_it_receives() -> None:
    app()
    model = OverviewModel()
    model.set_changes(_changes(), "source")
    total = model.index(0, 0)
    assert model.data(total.siblingAtColumn(2)) == "5"
    assert model.data(total.siblingAtColumn(3)) == "350 B"

    # The Total follows a filtered change list, so it reports the visible set.
    model.set_changes(_changes()[:1], "source")
    total = model.index(0, 0)
    assert model.data(total.siblingAtColumn(2)) == "1"
    assert model.data(total.siblingAtColumn(3)) == "100 B"


def test_overview_stats_show_sizes_and_change() -> None:
    from PySide6.QtWidgets import QLabel

    from qpy_rsync.core.units import size_format_settings
    from qpy_rsync.gui.overview import OverviewPane

    application = app()
    format_settings = size_format_settings()
    saved = (
        format_settings.binary,
        format_settings.decimals,
        format_settings.max_length,
        format_settings.space,
        format_settings.italic_units,
    )
    format_settings.binary = True
    format_settings.decimals = 1
    format_settings.max_length = 5
    format_settings.space = True
    format_settings.italic_units = False
    changes = [
        Change("new1.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", size=2048),
        Change("new2.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", size=1024),
        Change("upd1.txt", ChangeAction.UPDATE_CONTENT, ObjectKind.FILE, ">f", size=3000),
        Change("upd2.txt", ChangeAction.UPDATE_CONTENT, ObjectKind.FILE, ">f", size=500),
        Change("del1.txt", ChangeAction.DELETE, ObjectKind.FILE, "*deleting"),
        Change("meta1.txt", ChangeAction.UPDATE_METADATA, ObjectKind.FILE, ".f", size=100),
        Change(
            "keep1.txt",
            ChangeAction.DESTINATION_ONLY,
            ObjectKind.FILE,
            "*deleting",
        ),
    ]
    from qpy_rsync.gui.flat_comparison_view import FlatComparisonView

    view = FlatComparisonView()
    view.set_changes(changes)
    view.merge_destination_metadata(
        {
            "upd1.txt": (1000, "t"),
            "upd2.txt": (1500, "t"),
            "del1.txt": (4096, "t"),
            "meta1.txt": (100, "t"),
            "keep1.txt": (700, "t"),
        }
    )
    application.processEvents()
    summary = view.model.visual_summary()
    pane = OverviewPane()
    pane.set_changes(view.model.changes)
    pane.set_statistics(summary)
    application.processEvents()
    texts = [
        label.text()
        for label in pane.statistics.findChildren(QLabel)
        if label.text()
    ]
    assert texts == [
        "2 +3.0 KiB",
        "⁞",
        "2 +1000 B",
        "⁞",
        "1 100 B",
        "⁞",
        "1 -4.0 KiB",
        "⁞",
        "1 700 B",
    ]
    coloured = [
        label.styleSheet()
        for label in pane.statistics.findChildren(QLabel)
        if label.text() and label.text() != "⁞"
    ]
    assert coloured == [
        "color: #208020;",
        "color: #eab308;",
        "color: #7c3aed;",
        "color: #ef4444;",
        "color: #a05020;",
    ]
    assert "size differential" in pane.statistics.toolTip()
    # Create 3072 - Deleted 4096 + Update differential 1000 = -24.
    total = pane.model.index(0, 0)
    assert pane.model.data(total) == "Total"
    assert pane.model.data(total.siblingAtColumn(OverviewModel.DELTA)) == "-24 B"
    view.close()
    pane.close()
    (
        format_settings.binary,
        format_settings.decimals,
        format_settings.max_length,
        format_settings.space,
        format_settings.italic_units,
    ) = saved
    application.processEvents()


def test_overview_percentage_rounds_halves_up_like_qt() -> None:
    application = app()
    model = OverviewModel()
    # 125 / 1000 = 12.5%, rounded half up to 13% (not banker's rounding).
    model.set_changes(
        [
            Change("p/a/x.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", size=125),
            Change("p/b/x.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", size=875),
        ],
        "src",
    )
    total = model.index(0, 0)
    dir_index = next(
        model.index(row, 0, total)
        for row in range(model.rowCount(total))
        if model.data(model.index(row, 0, total)) == "p"
    )
    rows = {
        model.data(model.index(row, 0, dir_index)): model.data(
            model.index(row, 1, dir_index)
        )
        for row in range(model.rowCount(dir_index))
    }
    assert rows["a"] == "13%"
    assert rows["b"] == "88%"


def test_statistics_strip_matches_the_overview_header_height() -> None:
    application = app()
    pane = OverviewPane()
    pane.show()
    application.processEvents()
    header_height = pane.tree.header().height()
    assert header_height == max(16, pane.tree.fontMetrics().height() + 2)
    assert pane.statistics.height() == header_height
    pane.close()
    application.processEvents()


def test_overview_headers_are_resizable_and_separate_the_share() -> None:
    application = app()
    pane = OverviewPane()
    header = pane.tree.header()
    # The item column takes the free space but stays resizable.
    assert header.sectionResizeMode(OverviewModel.FOLDER) == header.ResizeMode.Interactive
    for section in range(1, OverviewModel.COLUMN_COUNT):
        assert header.sectionResizeMode(section) == header.ResizeMode.Interactive
    assert pane.model.headerData(OverviewModel.FOLDER, Qt.Orientation.Horizontal) == "Item"
    assert pane.model.headerData(OverviewModel.SHARE, Qt.Orientation.Horizontal) == "Share"
    assert pane.model.headerData(OverviewModel.ITEMS, Qt.Orientation.Horizontal) == "Items"
    pane.close()
    application.processEvents()


def test_set_aggregates_matches_a_full_rebuild() -> None:
    application = app()
    changes = _changes()
    expected = OverviewModel()
    expected.set_changes(changes, "source")

    # The comparison model sends only the per-folder totals it collected
    # during its filter pass. The overview must look identical.
    aggregates: dict[str, list[int]] = {}
    for change in changes:
        path = str(change.path).rstrip("/")
        parent = path.rpartition("/")[0]
        values = aggregates.get(parent, [0, 0])
        values[0] += 1
        values[1] += int(change.size or 0)
        aggregates[parent] = values
    model = OverviewModel()
    model.set_aggregates(
        {path: (values[0], values[1]) for path, values in aggregates.items()},
        "source",
    )

    assert model.rowCount() == expected.rowCount()
    total = model.index(0, 0)
    expected_total = expected.index(0, 0)
    assert model.data(total.siblingAtColumn(2)) == expected.data(
        expected_total.siblingAtColumn(2)
    )
    assert model.data(total.siblingAtColumn(3)) == expected.data(
        expected_total.siblingAtColumn(3)
    )
    assert [
        model.data(model.index(row, 0, total), Qt.ItemDataRole.DisplayRole)
        for row in range(model.rowCount(total))
    ] == [
        expected.data(expected.index(row, 0, expected_total), Qt.ItemDataRole.DisplayRole)
        for row in range(expected.rowCount(expected_total))
    ]
    model.deleteLater()
    expected.deleteLater()
    application.processEvents()


def test_set_aggregates_reuses_the_folder_nodes() -> None:
    application = app()
    model = OverviewModel()
    model.set_changes(_changes(), "source")
    nodes = dict(model._folder_nodes)

    # A filter change keeps the same folder structure, so no node is rebuilt.
    model.set_aggregates({"docs": (1, 100), "": (2, 50)}, "source")
    assert model._folder_nodes.keys() == nodes.keys()
    assert all(model._folder_nodes[path] is node for path, node in nodes.items())
    assert model._folder_nodes["docs"].total_count == 1
    model.deleteLater()
    application.processEvents()


def test_incremental_aggregates_match_a_rebuild() -> None:
    application = app()
    paths = ["docs", "docs/sub", "pics", ""]
    first = {"docs": (2, 200), "docs/sub": (1, 50), "pics": (1, 10), "": (1, 5)}
    second = {"docs": (1, 100), "pics": (3, 30), "": (1, 5)}
    model = OverviewModel()
    model.set_paths(paths, "source")
    model.set_aggregates(first, "source")
    model.set_aggregates(second, "source")
    expected = OverviewModel()
    expected.set_paths(paths, "source")
    expected.set_aggregates(second, "source")

    for name in ("docs", "pics"):
        node = model._folder_nodes[name]
        other = expected._folder_nodes[name]
        assert (node.count, node.total_count, node.total_size) == (
            other.count,
            other.total_count,
            other.total_size,
        )
    total = model.index(0, 0)
    expected_total = expected.index(0, 0)
    assert model.data(total.siblingAtColumn(2)) == expected.data(
        expected_total.siblingAtColumn(2)
    )
    assert model.data(total.siblingAtColumn(3)) == expected.data(
        expected_total.siblingAtColumn(3)
    )
    model.deleteLater()
    expected.deleteLater()
    application.processEvents()


def test_update_paths_matches_a_full_rebuild() -> None:
    application = app()
    changes = _changes()
    model = OverviewModel()
    model.set_changes(changes)
    expected = OverviewModel()
    expected.set_changes(changes[1:])

    assert model.update_paths({"docs/a.txt"}, changes[1:])
    assert model._folder_nodes[""].total_count == expected._folder_nodes[""].total_count
    assert model._folder_nodes[""].total_size == expected._folder_nodes[""].total_size
    model.deleteLater()
    expected.deleteLater()
    application.processEvents()
