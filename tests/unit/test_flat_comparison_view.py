import os
import re

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent, QItemSelectionModel, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication

from qpy_rsync.core.changes import (
    Change,
    ChangeAction,
    ChangeDecision,
    ObjectKind,
)
from qpy_rsync.gui.flat_change_model import FlatChangeModel
from qpy_rsync.gui.flat_comparison_view import FlatComparisonView


def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _paths(model) -> list[str]:
    """The item paths of the visible rows, without the compared folder."""
    return [
        path
        for path in (model.row_path(row) for row in range(model.rowCount()))
        if path
    ]


def file_change(path: str, action: ChangeAction = ChangeAction.UPDATE_CONTENT, size: int = 100):
    code = {
        ChangeAction.CREATE: ">f+++++++++",
        ChangeAction.NO_CHANGE: "=",
        ChangeAction.UPDATE_CONTENT: ">f.st......",
        ChangeAction.DESTINATION_ONLY: "*deleting   ",
    }.get(action, ">f.st......")
    return Change(path, action, ObjectKind.FILE, code, size=size)


def test_a_directory_precedes_its_items_and_then_its_subdirectories() -> None:
    application = app()
    model = FlatChangeModel()
    model.set_changes(
        [
            file_change("docs/b.txt"),
            file_change("docs/a.txt"),
            file_change("docs/sub/c.txt"),
        ]
    )
    paths = _paths(model)
    assert paths == [
        "docs",
        "docs/a.txt",
        "docs/b.txt",
        "docs/sub",
        "docs/sub/c.txt",
    ]
    model.deleteLater()
    application.processEvents()


def test_every_row_alternates_even_inside_one_directory() -> None:
    from qpy_rsync.gui.flat_change_model import STRIPE_ROLE

    application = app()
    model = FlatChangeModel()
    model.set_changes(
        [
            file_change("docs/a.txt"),
            file_change("docs/b.txt"),
            file_change("docs/c.txt"),
            file_change("docs/sub/d.txt"),
            file_change("pics/e.jpg"),
            file_change("root.txt"),
        ]
    )
    stripes = [
        model.data(model.index(row, model.SOURCE_NAME), STRIPE_ROLE)
        for row in range(model.rowCount())
    ]
    # Every row differs from the one above it, so a directory and its first
    # item never share a stripe and a group of any size is still striped.
    for row in range(1, len(stripes)):
        assert stripes[row] != stripes[row - 1]
    model.deleteLater()
    application.processEvents()


def test_a_directory_row_is_a_decision_target() -> None:
    application = app()
    model = FlatChangeModel()
    model.set_changes(
        [
            file_change("docs/a.txt"),
            file_change("docs/b.txt"),
        ]
    )
    index = model.index_for_path("docs")
    assert index.isValid()
    action_index = index.siblingAtColumn(model.ACTION)
    assert model.data(action_index, Qt.ItemDataRole.CheckStateRole) is not None
    model.setData(action_index, Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole)
    assert model.decisions.explicit("docs") is ChangeDecision.EXCLUDE
    # The decision of the directory reaches the items below it.
    assert model.decisions.inherited("docs/a.txt") is ChangeDecision.EXCLUDE
    model.deleteLater()
    application.processEvents()


def test_the_items_of_a_directory_report_the_totals_of_the_directory() -> None:
    application = app()
    model = FlatChangeModel()
    model.set_changes(
        [
            file_change("docs/a.txt", size=100),
            file_change("docs/sub/b.txt", size=250),
        ]
    )
    docs = model.index_for_path("docs")
    items = model.data(docs.siblingAtColumn(model.SOURCE_ITEMS), Qt.ItemDataRole.DisplayRole)
    size = model.data(docs.siblingAtColumn(model.SOURCE_SIZE), Qt.ItemDataRole.DisplayRole)
    assert items == "2"
    assert "350" in str(size)
    model.deleteLater()
    application.processEvents()


def test_the_path_filter_keeps_the_directories_of_the_matches() -> None:
    application = app()
    model = FlatChangeModel()
    model.set_changes(
        [
            file_change("docs/a.txt"),
            file_change("pics/b.jpg"),
        ]
    )
    # The pattern matches the name of an item, the same as in the tree.
    model.set_path_filter("pics")
    paths = set(_paths(model))
    assert paths == {"pics"}
    # A pattern that ends with a slash also shows the contents.
    model.set_path_filter("pics/")
    paths = set(_paths(model))
    assert paths == {"pics", "pics/b.jpg"}
    model.deleteLater()
    application.processEvents()


def test_the_action_filter_hides_the_other_actions() -> None:
    application = app()
    model = FlatChangeModel()
    model.set_changes(
        [
            file_change("a.txt", ChangeAction.CREATE),
            file_change("b.txt", ChangeAction.UPDATE_CONTENT),
        ]
    )
    model.set_visible_actions({ChangeAction.CREATE})
    paths = set(_paths(model))
    assert "a.txt" in paths
    assert "b.txt" not in paths
    model.deleteLater()
    application.processEvents()


def test_the_unchanged_items_can_be_shown_and_hidden() -> None:
    application = app()
    model = FlatChangeModel()
    model.set_changes(
        [
            file_change("a.txt", ChangeAction.UPDATE_CONTENT),
            file_change("b.txt", ChangeAction.NO_CHANGE),
        ]
    )
    assert model.rowCount() == 3
    model.set_visible_actions({ChangeAction.UPDATE_CONTENT})
    assert model.rowCount() == 2
    model.deleteLater()
    application.processEvents()


def test_the_flat_view_shows_everything_without_expanding() -> None:
    application = app()
    view = FlatComparisonView()
    view.set_changes(
        [
            file_change("docs/a.txt"),
            file_change("docs/sub/b.txt"),
        ]
    )
    assert view.model.rowCount() == 5
    # There is nothing to expand: the rows are all there from the start.
    assert not hasattr(view, "expand_initial")
    view.close()
    application.processEvents()


def test_the_flat_view_sorts_the_whole_list_by_size() -> None:
    application = app()
    view = FlatComparisonView()
    view.set_changes(
        [
            file_change("docs/b.txt", size=10),
            file_change("docs/a.txt", size=20),
            file_change("pics/c.jpg", size=5),
        ]
    )
    # Size sorts the whole list, the way FreeFileSync does it; the directory
    # rows sort by the size of everything below them.
    view._sort_by_section(view.source, view.model.SOURCE_SIZE)
    paths = _paths(view.model)
    assert paths == ["pics/c.jpg", "pics", "docs/b.txt", "docs/a.txt", "docs"]

    # A second click reverses the order.
    view._sort_by_section(view.source, view.model.SOURCE_SIZE)
    paths = _paths(view.model)
    assert paths == ["docs", "docs/a.txt", "docs/b.txt", "pics", "pics/c.jpg"]
    view.close()
    application.processEvents()


def test_sorting_by_name_keeps_the_hierarchy() -> None:
    application = app()
    view = FlatComparisonView()
    view.set_changes(
        [
            file_change("docs/b.txt"),
            file_change("docs/a.txt"),
        ]
    )
    # The list starts sorted by name, so the first click reverses it.
    view._sort_by_section(view.source, view.model.SOURCE_NAME)
    paths = _paths(view.model)
    assert paths == ["docs", "docs/b.txt", "docs/a.txt"]

    view._sort_by_section(view.source, view.model.SOURCE_NAME)
    paths = _paths(view.model)
    assert paths == ["docs", "docs/a.txt", "docs/b.txt"]
    view.close()
    application.processEvents()


def test_the_flat_view_selects_a_path() -> None:
    application = app()
    view = FlatComparisonView()
    view.set_changes([file_change("docs/a.txt")])
    view.select_path("docs/a.txt")
    assert view.source.currentIndex().isValid()
    view.close()
    application.processEvents()


def test_the_flat_view_reports_the_visible_changes() -> None:
    application = app()
    view = FlatComparisonView()
    view.set_changes(
        [
            file_change("a.txt", ChangeAction.CREATE),
            file_change("b.txt", ChangeAction.UPDATE_CONTENT),
        ]
    )
    assert len(view.visible_changes()) == 2
    view.set_action_filter({ChangeAction.CREATE})
    assert len(view.visible_changes()) == 1
    view.close()
    application.processEvents()


def test_the_root_row_carries_the_folder_name_and_the_totals() -> None:
    application = app()
    view = FlatComparisonView()
    view.source_root = "/home/user/data"
    view.set_changes(
        [
            file_change("docs/a.txt", size=100),
            file_change("docs/b.txt", size=200),
            file_change("pics/c.jpg", size=300),
        ]
    )
    index = view.model.index(0, 0)
    assert view.model.data(index, Qt.ItemDataRole.DisplayRole) == "data"
    assert view.model.data(view.model.index(0, 1), Qt.ItemDataRole.DisplayRole) == "3"
    assert "600" in str(
        view.model.data(view.model.index(0, 2), Qt.ItemDataRole.DisplayRole)
    )
    view.close()
    application.processEvents()


def test_the_optional_columns_can_be_switched_off() -> None:
    from qpy_rsync.storage.settings import app_settings

    application = app()
    app_settings().clear()
    view = FlatComparisonView()
    assert not view.source.isColumnHidden(view.model.SOURCE_SIZE)
    view._save_hidden_columns("source", {view.model.SOURCE_SIZE})
    view._apply_column_visibility()
    assert view.source.isColumnHidden(view.model.SOURCE_SIZE)
    assert not view.source.isColumnHidden(view.model.SOURCE_NAME)
    # The setting survives a new view.
    other = FlatComparisonView()
    assert other.source.isColumnHidden(view.model.SOURCE_SIZE)
    other.close()
    view.close()
    application.processEvents()


def test_a_narrow_saved_header_does_not_hide_the_names() -> None:
    from qpy_rsync.storage.settings import app_settings

    application = app()
    app_settings().clear()
    view = FlatComparisonView()
    header = view.source.horizontalHeader()
    header.resizeSection(view.model.SOURCE_NAME, 20)
    # Header state is a plain, hand-editable list of logical:width:hidden
    # entries; no Qt binary blob and no base64 payload.
    app_settings().setValue(
        "comparison/flat-source-header",
        ",".join(
            f"{logical}:{header.sectionSize(logical)}:"
            f"{1 if header.isSectionHidden(logical) else 0}"
            for logical in range(header.count())
        ),
    )
    app_settings().sync()
    view.close()

    restored = FlatComparisonView()
    assert restored.source.columnWidth(restored.model.SOURCE_NAME) >= 160
    restored.close()
    application.processEvents()


def test_default_size_column_width_and_old_default_migration() -> None:
    from qpy_rsync.gui.controls import SIZE_COLUMN_WIDTH
    from qpy_rsync.storage.plain_state import header_to_text
    from qpy_rsync.storage.settings import app_settings

    application = app()
    app_settings().clear()
    view = FlatComparisonView()
    assert view.source.columnWidth(view.model.SOURCE_SIZE) == SIZE_COLUMN_WIDTH
    assert view.destination.columnWidth(view.model.DESTINATION_SIZE) == SIZE_COLUMN_WIDTH
    view.close()

    metrics = view.source.fontMetrics()
    old_defaults = {
        96,
        metrics.horizontalAdvance("0" * 11),
        metrics.horizontalAdvance("0" * 11) + 8,
    }
    for old_width in old_defaults:
        app_settings().clear()
        app_settings().setValue(
            "comparison/flat-source-header",
            header_to_text([(view.model.SOURCE_SIZE, old_width, False)]),
        )
        app_settings().setValue(
            "comparison/flat-destination-header",
            header_to_text([(view.model.DESTINATION_SIZE, old_width, False)]),
        )
        app_settings().sync()
        restored = FlatComparisonView()
        assert restored.source.columnWidth(restored.model.SOURCE_SIZE) == SIZE_COLUMN_WIDTH
        assert (
            restored.destination.columnWidth(restored.model.DESTINATION_SIZE)
            == SIZE_COLUMN_WIDTH
        )
        restored.close()
    application.processEvents()


def test_header_state_round_trips_widths_and_hidden_columns() -> None:
    from qpy_rsync.storage.settings import app_settings

    application = app()
    app_settings().clear()
    view = FlatComparisonView()
    header = view.source.horizontalHeader()
    widths = [header.sectionSize(i) for i in range(header.count())]
    # SOURCE_NAME is the stretch column; use a fixed one for the exact width.
    widths[view.model.SOURCE_SIZE] = 321
    hidden_index = view.model.SOURCE_ITEMS
    app_settings().setValue(
        "comparison/flat-source-header",
        ",".join(
            f"{logical}:{width}:{1 if logical == hidden_index else 0}"
            for logical, width in enumerate(widths)
        ),
    )
    app_settings().sync()
    view.close()

    restored = FlatComparisonView()
    restored_header = restored.source.horizontalHeader()
    assert restored.source.columnWidth(restored.model.SOURCE_SIZE) == 321
    assert restored.source.isColumnHidden(hidden_index)
    # The saved value stays plain after the view writes its state back.
    saved = str(app_settings().value("comparison/flat-source-header", ""))
    assert "b64:" not in saved
    assert f"{view.model.SOURCE_SIZE}:321:0" in saved
    # Qt reports a hidden section as zero wide; the hidden flag is what
    # round-trips, and the visibility is also mirrored in flat-hidden-source.
    assert re.search(rf"(?:^|,){hidden_index}:\d+:1(?:,|$)", saved)
    restored.close()
    application.processEvents()


def test_local_items_offer_open_actions() -> None:
    application = app()
    view = FlatComparisonView()
    view.source_root = "/home/user/data"
    view.source_is_local = True
    view.set_changes([file_change("docs/a.txt")])
    index = view.model.index_for_path("docs/a.txt")
    tree = view.source
    row = view.model.row_data(index.row())
    _menu, actions = view._build_context_menu(
        tree, "docs/a.txt", index.data(Qt.ItemDataRole.UserRole), row
    )
    assert actions["open_file"] is not None
    assert actions["open_directory"] is not None
    view.close()
    application.processEvents()


def test_remote_items_do_not_offer_open_actions() -> None:
    application = app()
    view = FlatComparisonView()
    view.source_is_local = False
    view.set_changes([file_change("docs/a.txt")])
    index = view.model.index_for_path("docs/a.txt")
    row = view.model.row_data(index.row())
    _menu, actions = view._build_context_menu(
        view.source, "docs/a.txt", index.data(Qt.ItemDataRole.UserRole), row
    )
    assert actions["open_file"] is None
    assert actions["open_directory"] is None
    view.close()
    application.processEvents()


def test_each_side_names_its_own_root_folder() -> None:
    application = app()
    view = FlatComparisonView()
    view.source_root = "/home/user/source-data"
    view.destination_root = "/home/user/dest-data"
    view.set_changes([file_change("docs/a.txt")])
    assert view.model.data(view.model.index(0, 0), Qt.ItemDataRole.DisplayRole) == "source-data"
    assert (
        view.model.data(view.model.index(0, 5), Qt.ItemDataRole.DisplayRole)
        == "dest-data"
    )
    view.close()
    application.processEvents()


def test_the_row_context_menu_offers_reset_exclusions() -> None:
    application = app()
    view = FlatComparisonView()
    view.set_changes(
        [
            file_change("a.txt"),
            file_change("b.txt"),
        ]
    )
    view.exclude_path("a.txt")
    view.set_show_excluded(True)
    index = view.model.index_for_path("a.txt")
    row = view.model.row_data(index.row())
    _menu, actions = view._build_context_menu(
        view.action, "a.txt", index.data(Qt.ItemDataRole.UserRole), row
    )
    entry = actions["reset_exclusions"]
    assert entry is not None
    assert entry.text() == "Reset All Exclusions (1)"
    view.close()
    application.processEvents()


def test_the_actions_column_sorts_by_action_label() -> None:
    from qpy_rsync.gui.icons import ACTION_LABELS

    application = app()
    model = FlatChangeModel()
    model.set_changes(
        [
            file_change("a.txt", ChangeAction.CREATE),
            file_change("b.txt", ChangeAction.DELETE),
            file_change("c.txt", ChangeAction.UPDATE_CONTENT),
        ]
    )

    def labels() -> list[str]:
        rows = (
            model.row_data(row)
            for row in range(model.rowCount())
        )
        return [
            ACTION_LABELS[row.change.action]
            for row in rows
            if not row.is_directory
        ]

    model.sort(model.ACTION, Qt.SortOrder.AscendingOrder)
    assert labels() == sorted(labels(), key=str.casefold)
    model.sort(model.ACTION, Qt.SortOrder.DescendingOrder)
    assert labels() == sorted(labels(), key=str.casefold, reverse=True)
    model.deleteLater()
    application.processEvents()


def _nested_changes() -> list:
    return [
        file_change("docs/a.txt"),
        file_change("docs/b.txt"),
        file_change("docs/sub/c.txt"),
        file_change("pics/d.jpg"),
        file_change("root.txt"),
    ]


def test_a_folded_directory_hides_its_children_but_not_its_totals() -> None:
    application = app()
    model = FlatChangeModel()
    model.set_changes(_nested_changes())
    visible_before = {change.path for change in model.visible_changes()}

    assert model.toggle_collapsed("docs") is True
    model.refresh_collapsed()

    paths = _paths(model)
    assert paths == ["root.txt", "docs", "pics", "pics/d.jpg"]
    # The fold is display-only: the folded items are still in the comparison.
    assert {change.path for change in model.visible_changes()} == visible_before
    assert model.row_data(0).has_children is True
    assert model.row_data(2).has_children is True
    # Toggling a file makes no sense and reports that.
    assert model.toggle_collapsed("root.txt") is False
    model.deleteLater()
    application.processEvents()


def test_the_compared_folder_is_never_folded() -> None:
    application = app()
    model = FlatChangeModel()
    model.set_changes(_nested_changes())
    # The compared folder is the parent of the tree, so it stays open.
    assert model.toggle_collapsed("") is False
    model.refresh_collapsed()
    assert model.rowCount() == 9
    assert model.collapsed == set()
    model.deleteLater()
    application.processEvents()


def test_a_path_filter_temporarily_overrides_the_folds() -> None:
    application = app()
    model = FlatChangeModel()
    model.set_changes(_nested_changes())
    model.set_collapsed("docs", True)
    model.refresh_collapsed()
    assert "docs/a.txt" not in set(_paths(model))

    model.set_path_filter("a.txt")
    assert "docs/a.txt" in set(_paths(model))
    model.set_path_filter("")
    assert "docs/a.txt" not in set(_paths(model))
    model.deleteLater()
    application.processEvents()


def test_collapse_all_and_expand_all() -> None:
    application = app()
    model = FlatChangeModel()
    model.set_changes(_nested_changes())
    model.collapse_all()
    model.refresh_collapsed()
    # Every directory with children is folded; the compared folder stays open
    # with the items that sit directly in it.
    assert model.rowCount() == 4
    assert model.collapsed == {"docs", "docs/sub", "pics"}
    model.expand_all()
    model.refresh_collapsed()
    assert model.collapsed == set()
    assert "docs/sub/c.txt" in set(_paths(model))
    model.deleteLater()
    application.processEvents()


def test_a_fold_is_dropped_when_its_directory_disappears() -> None:
    application = app()
    model = FlatChangeModel()
    model.set_changes(_nested_changes())
    model.set_collapsed("docs/sub", True)
    model.set_changes([file_change("pics/d.jpg")])
    assert model.collapsed == set()
    model.deleteLater()
    application.processEvents()


def test_selecting_a_folded_item_reveals_its_parents() -> None:
    application = app()
    view = FlatComparisonView()
    view.set_changes(_nested_changes())
    view.collapse_path("docs")
    assert view.model.index_for_path("docs/sub/c.txt").isValid() is False

    view.select_path("docs/sub/c.txt")
    application.processEvents()
    assert view.is_collapsed("docs") is False
    assert view.model.index_for_path("docs/sub/c.txt").isValid()

    # The compared folder cannot be folded, so it never hides the tree.
    view.collapse_path("")
    assert view.is_collapsed("") is False
    assert view.model.rowCount() == 9
    view.close()
    application.processEvents()


def test_clicking_the_branch_marker_toggles_a_directory() -> None:
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent

    application = app()
    view = FlatComparisonView()
    view.set_changes(_nested_changes())
    application.processEvents()

    row = next(
        row for row in range(view.model.rowCount())
        if view.model.row_path(row) == "docs"
    )
    index = view.model.index(row, view.model.SOURCE_NAME)
    rect = view.source.visualRect(index)
    point = __import__(
        "qpy_rsync.gui.flat_comparison_view", fromlist=["FlatPathDelegate"]
    ).FlatPathDelegate.chevron_rect(rect, 0).center()

    def click(at: object) -> None:
        event = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(at),
            QPointF(view.source.viewport().mapToGlobal(at)),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        QApplication.sendEvent(view.source.viewport(), event)

    click(point)
    assert view.is_collapsed("docs") is True
    assert "docs/a.txt" not in set(_paths(view.model))
    click(point)
    assert view.is_collapsed("docs") is False
    assert "docs/a.txt" in set(_paths(view.model))
    view.close()
    application.processEvents()


def test_the_fold_menu_offers_the_directory_and_the_whole_tree() -> None:
    application = app()
    view = FlatComparisonView()
    view.set_changes(_nested_changes())
    directory = view.model.index_for_path("docs")
    row = view.model.row_data(directory.row())
    _menu, actions = view._build_context_menu(
        view.source, "docs", directory.data(Qt.ItemDataRole.UserRole), row
    )
    assert actions["collapse"] is not None
    assert actions["collapse_all"] is not None
    assert actions["expand_all"] is not None

    file_index = view.model.index_for_path("docs/a.txt")
    file_row = view.model.row_data(file_index.row())
    _menu, file_actions = view._build_context_menu(
        view.source,
        "docs/a.txt",
        file_index.data(Qt.ItemDataRole.UserRole),
        file_row,
    )
    assert file_actions["collapse"] is None
    assert file_actions["collapse_all"] is not None
    view.close()
    application.processEvents()


def test_the_arrow_keys_fold_and_unfold_a_directory() -> None:
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent

    application = app()
    view = FlatComparisonView()
    view.set_changes(_nested_changes())
    directory = view.model.index_for_path("docs")
    view.source.setCurrentIndex(directory)

    left = QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_Left, Qt.KeyboardModifier.NoModifier
    )
    assert view.eventFilter(view.source, left) is True
    assert view.is_collapsed("docs") is True

    right = QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier
    )
    assert view.eventFilter(view.source, right) is True
    assert view.is_collapsed("docs") is False
    view.close()
    application.processEvents()


def test_double_clicking_a_directory_toggles_it() -> None:
    application = app()
    view = FlatComparisonView()
    view.set_changes(_nested_changes())
    view._handle_double_click(view.source, view.model.index_for_path("docs"))
    assert view.is_collapsed("docs") is True
    view._handle_double_click(view.source, view.model.index_for_path("docs"))
    assert view.is_collapsed("docs") is False
    view.close()
    application.processEvents()


def test_hover_does_not_mark_or_select_rows() -> None:
    application = app()
    view = FlatComparisonView()
    view.set_changes([file_change("docs/a.txt"), file_change("docs/b.txt")])
    first = view.model.index_for_path("docs/a.txt")
    view.select_path("docs/a.txt")
    assert view.model.hovered_row is None

    # A pointer moving over another row must not change the selection.
    second = view.model.index_for_path("docs/b.txt")
    rect = view.action.visualRect(second)
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent
    event = QMouseEvent(
        QEvent.Type.MouseMove,
        QPointF(rect.center()),
        QPointF(view.action.viewport().mapToGlobal(rect.center())),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
    )
    QApplication.sendEvent(view.action.viewport(), event)
    application.processEvents()
    assert view.model.hovered_row is None
    assert view.model.row_path(view.source.currentIndex().row()) == "docs/a.txt"
    view.close()
    application.processEvents()


def test_a_deleted_item_is_only_shown_where_it_exists() -> None:
    from qpy_rsync.core.changes import Change, ChangeAction, ObjectKind

    application = app()
    model = FlatChangeModel()
    model.set_changes(
        [Change("old.txt", ChangeAction.DELETE, ObjectKind.FILE, "*deleting   ")]
    )
    row = next(
        row for row in range(model.rowCount()) if model.row_path(row) == "old.txt"
    )
    source = model.data(model.index(row, model.SOURCE_NAME), Qt.ItemDataRole.DisplayRole)
    destination = model.data(
        model.index(row, model.DESTINATION_NAME), Qt.ItemDataRole.DisplayRole
    )
    # The file is removed from the destination, so the source side is empty.
    assert source == ""
    assert destination == "old.txt"
    model.deleteLater()
    application.processEvents()


def test_the_items_carry_the_colour_of_their_action() -> None:
    from PySide6.QtGui import QColor

    from qpy_rsync.core.changes import Change, ChangeAction, ObjectKind
    from qpy_rsync.gui.action_colours import DEFAULT_COLOURS

    application = app()
    model = FlatChangeModel()
    model.set_changes(
        [
            Change("new.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f"),
            Change("upd.txt", ChangeAction.UPDATE_CONTENT, ObjectKind.FILE, ">f"),
            Change("upd.py", ChangeAction.UPDATE_CONTENT, ObjectKind.FILE, ">f"),
        ]
    )
    for row, action in ((1, ChangeAction.CREATE), (2, ChangeAction.UPDATE_CONTENT),
                        (3, ChangeAction.UPDATE_CONTENT)):
        colour = model.data(
            model.index(row, model.SOURCE_NAME), Qt.ItemDataRole.ForegroundRole
        )
        assert colour == QColor(DEFAULT_COLOURS[action])
    icons = [
        model.data(model.index(row, model.SOURCE_NAME), Qt.ItemDataRole.DecorationRole)
        for row in (1, 2, 3)
    ]
    assert icons[0].cacheKey() != icons[1].cacheKey()
    # The item icon carries the action colour, not the file type.
    assert icons[1].cacheKey() == icons[2].cacheKey()
    model.deleteLater()
    application.processEvents()


def test_the_file_type_icons_tell_the_types_apart() -> None:
    from qpy_rsync.gui.icons import file_type_icon

    picture = file_type_icon("photo.jpg")
    document = file_type_icon("notes.txt")
    archive = file_type_icon("bundle.zip")
    assert picture.cacheKey() != document.cacheKey()
    assert picture.cacheKey() != archive.cacheKey()


def test_the_root_row_has_no_placeholder_name() -> None:
    application = app()
    model = FlatChangeModel()
    model.set_changes([file_change("docs/a.txt")])
    # Without a known folder the root row stays empty instead of showing a
    # dot, which would look like an item of the comparison.
    assert model.data(model.index(0, model.SOURCE_NAME), Qt.ItemDataRole.DisplayRole) == ""
    assert (
        model.data(model.index(0, model.DESTINATION_NAME), Qt.ItemDataRole.DisplayRole)
        == ""
    )

    model.source_root = "/home/user/Pictures"
    model.destination_root = "/mnt/backup/Pictures"
    model._build_rows()
    model._apply_filters()
    assert (
        model.data(model.index(0, model.SOURCE_NAME), Qt.ItemDataRole.DisplayRole)
        == "Pictures"
    )
    assert (
        model.data(model.index(0, model.DESTINATION_NAME), Qt.ItemDataRole.DisplayRole)
        == "Pictures"
    )
    model.deleteLater()
    application.processEvents()


def test_stale_root_carries_the_help_tooltip() -> None:
    from qpy_rsync.gui.flat_change_model import STALE_HELP_TEXT

    application = app()
    model = FlatChangeModel()
    model.source_root = "/home/user/Pictures"
    model.destination_root = "/mnt/backup/Pictures"
    model.set_changes([file_change("a.txt")])
    model._build_rows()
    model._apply_filters()
    model.stale = True
    tooltip = model.data(
        model.index(0, model.SOURCE_NAME), Qt.ItemDataRole.ToolTipRole
    )
    assert tooltip == STALE_HELP_TEXT
    model.deleteLater()
    application.processEvents()


def test_destination_only_items_count_on_the_source_and_metadata_republishes() -> None:
    application = app()
    view = FlatComparisonView()
    emitted: list[str] = []
    view.changes_updated.connect(emitted.append)
    view.set_changes(
        [
            Change("pics/new.png", ChangeAction.CREATE, ObjectKind.FILE, ">f", size=2000),
            Change("pics/image.jpg", ChangeAction.UPDATE_CONTENT, ObjectKind.FILE, ">f", size=3000),
            Change("pics/keep.bin", ChangeAction.DESTINATION_ONLY, ObjectKind.FILE, "*deleting"),
        ]
    )
    view.set_destination_metadata(
        {"pics/image.jpg": (1000, "t"), "pics/keep.bin": (900, "t")}
    )
    application.processEvents()
    assert emitted and emitted[-1] == "display"
    aggregates = view.model.overview_aggregates()
    assert aggregates["pics"] == (3, 5900, 4000)
    rows = {
        view.model.row_path(row): view.model.data(
            view.model.index(row, view.model.SOURCE_ITEMS)
        )
        for row in range(view.model.rowCount())
    }
    assert rows["pics"] == "3"
    view.close()
    application.processEvents()


def test_exact_byte_size_columns() -> None:
    application = app()
    model = FlatChangeModel()
    model.set_changes(
        [Change("a.txt", ChangeAction.UPDATE_CONTENT, ObjectKind.FILE, ">f", size=12345)]
    )
    model._build_rows()
    model._apply_filters()
    assert (
        model.data(model.index(1, model.SOURCE_SIZE_BYTES), Qt.ItemDataRole.DisplayRole)
        == "12345"
    )
    model.set_destination_metadata({"a.txt": (6789, "2026/11/14-10:00:00")})
    model._apply_filters()
    assert (
        model.data(model.index(1, model.DESTINATION_SIZE_BYTES), Qt.ItemDataRole.DisplayRole)
        == "6789"
    )
    model.deleteLater()
    application.processEvents()


def test_context_menu_copies_filename_and_relative_path() -> None:
    application = app()
    view = FlatComparisonView()
    view.set_changes([file_change("docs/a.txt")])
    index = view.model.index_for_path("docs/a.txt")
    row = view.model.row_data(index.row())
    menu, actions = view._build_context_menu(
        view.source, "docs/a.txt", index.data(Qt.ItemDataRole.UserRole), row
    )
    labels = [action.text() for action in menu.actions()]
    assert any(label.startswith("Copy Path") for label in labels)
    assert any(label.startswith("Copy Filename") for label in labels)
    assert any(label.startswith("Copy Relative Path") for label in labels)
    assert actions["copy_name"] is not None
    assert actions["copy_relative"] is not None
    view.close()
    application.processEvents()


def test_decision_change_is_forwarded_to_the_view() -> None:
    from PySide6.QtCore import Qt

    application = app()
    view = FlatComparisonView()
    view.set_changes([file_change("a.txt")])
    fired: list[bool] = []
    view.decision_changed.connect(lambda: fired.append(True))
    index = view.model.index(1, view.model.ACTION)
    assert view.model.setData(index, Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole)
    assert fired
    view.close()
    application.processEvents()


def test_single_decision_uses_incremental_refresh() -> None:
    from PySide6.QtCore import Qt
    from qpy_rsync.core.changes import ChangeDecision

    application = app()
    model = FlatChangeModel()
    model.set_changes(
        [
            file_change("a.txt"),
            file_change("b.txt"),
        ]
    )
    full: list[int] = []
    original = model._refresh_filters
    model._refresh_filters = lambda: full.append(1) or original()  # type: ignore[method-assign]
    model.decisions.set("a.txt", ChangeDecision.EXCLUDE)
    model._after_decision_change({"a.txt"})
    assert not full
    assert [model.row_path(i) for i in range(model.rowCount())] == ["", "b.txt"]
    model.deleteLater()
    application.processEvents()


def test_ctrl_up_and_down_walk_the_hierarchy() -> None:
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    application = app()
    view = FlatComparisonView()
    view.set_changes(
        [
            file_change("d1/a.txt"),
            file_change("d1/sub/b.txt"),
            file_change("d2/c.txt"),
        ]
    )
    application.processEvents()
    view.select_path("d1/sub/b.txt")

    def press(key: int) -> None:
        event = QKeyEvent(
            QEvent.Type.KeyPress, key, Qt.KeyboardModifier.ControlModifier
        )
        assert view.eventFilter(view.source, event) is True
        application.processEvents()

    def current() -> str:
        return str(view.model.row_path(view.source.currentIndex().row()))

    def selected() -> list[str]:
        return [
            str(view.model.row_path(index.row()))
            for index in view.source.selectionModel().selectedRows()
        ]

    press(Qt.Key.Key_Up)
    assert current() == "d1/sub"
    assert selected() == ["d1/sub"]
    press(Qt.Key.Key_Up)
    assert current() == "d1"
    assert selected() == ["d1"]
    press(Qt.Key.Key_Down)
    assert current() == "d1/a.txt"
    assert selected() == ["d1/a.txt"]
    # A file has no children, so Ctrl+Down keeps the selection.
    press(Qt.Key.Key_Down)
    assert current() == "d1/a.txt"
    view.close()
    application.processEvents()


def test_ctrl_hierarchy_jump_leaves_the_target_current_and_focused() -> None:
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication

    application = app()
    view = FlatComparisonView()
    view.set_changes(
        [
            file_change("d1/sub/a.txt"),
            file_change("b.txt"),
        ]
    )
    view.show()
    application.processEvents()
    view.select_path("d1/sub/a.txt")
    view.source.setFocus()
    application.processEvents()
    assert QApplication.focusWidget() is view.source

    event = QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_Up, Qt.KeyboardModifier.ControlModifier
    )
    assert view.eventFilter(view.source, event) is True
    application.processEvents()
    index = view.source.currentIndex()
    assert index.isValid()
    assert view.model.row_path(index.row()) == "d1/sub"
    assert view.source.selectionModel().isSelected(index)
    assert view.source.visualRect(index).isValid()
    assert QApplication.focusWidget() is view.source
    view.close()
    application.processEvents()


def test_excluding_a_symlink_hides_the_row_and_clears_the_checkbox() -> None:
    from qpy_rsync.core.changes import ChangeDecision, ChangeAction, ObjectKind
    from qpy_rsync.core.changes import Change

    application = app()
    view = FlatComparisonView()
    # A listing can still hand us the decorated rsync name; the model keeps
    # the link target in its own field and the decision under the plain path.
    symlink = Change(
        "link -> target", ChangeAction.CREATE, ObjectKind.SYMLINK,
        ">L+++++++++", 4, None, "target", "new object",
    )
    view.set_changes([symlink, file_change("a.txt")])
    application.processEvents()
    assert view.model.changes[0].path == "link"
    assert view.model.changes[0].link_target == "target"
    assert "link" in [view.model.row_path(row) for row in range(view.model.rowCount())]

    view.model.decisions.set("link", ChangeDecision.EXCLUDE)
    view.model._after_decision_change({"link"})
    assert view.model.exclusions.is_excluded("link")
    assert "link" not in [view.model.row_path(row) for row in range(view.model.rowCount())]
    view.close()
    application.processEvents()


def test_undo_redo_restores_an_excluded_and_hidden_item() -> None:
    from qpy_rsync.core.changes import ChangeDecision

    application = app()
    view = FlatComparisonView()
    view.set_changes([file_change("docs/a.txt"), file_change("docs/b.txt")])
    application.processEvents()

    def visible() -> list[str]:
        return [
            str(view.model.row_path(row))
            for row in range(view.model.rowCount())
            if view.model.row_path(row)
        ]

    index = view.model.index_for_path("docs/a.txt")
    assert view.model.setData(
        view.model.index(index.row(), view.model.ACTION),
        Qt.CheckState.Unchecked,
        Qt.ItemDataRole.CheckStateRole,
    )
    assert "docs/a.txt" not in visible()
    assert view.model.decision_history.can_undo
    assert not view.model.decision_history.can_redo

    assert view.undo_decision()
    assert "docs/a.txt" in visible()
    assert view.model.decisions.explicit("docs/a.txt") is ChangeDecision.INHERIT
    assert view.model.decision_history.can_redo

    assert view.redo_decision()
    assert "docs/a.txt" not in visible()
    assert view.model.decisions.explicit("docs/a.txt") is ChangeDecision.EXCLUDE
    assert not view.model.decision_history.can_redo
    view.close()
    application.processEvents()


def test_undo_redo_and_reset_land_on_the_affected_item() -> None:
    from qpy_rsync.core.changes import ChangeDecision

    application = app()
    view = FlatComparisonView()
    view.set_changes([file_change("docs/a.txt"), file_change("docs/b.txt")])
    application.processEvents()

    def current() -> str:
        row = view.source.currentIndex().row()
        return str(view.model.row_path(row))

    index = view.model.index_for_path("docs/a.txt")
    view.model.setData(
        view.model.index(index.row(), view.model.ACTION),
        Qt.CheckState.Unchecked,
        Qt.ItemDataRole.CheckStateRole,
    )
    assert view.model.decisions.explicit("docs/a.txt") is ChangeDecision.EXCLUDE

    view.select_path("docs/b.txt")
    assert view.undo_decision()
    assert current() == "docs/a.txt"

    assert view.redo_decision()
    assert current() == "docs/b.txt"

    view.reset_exclusions()
    assert current() == "docs/a.txt"
    view.close()
    application.processEvents()


def test_decisions_column_is_fixed_width_without_a_strip() -> None:
    from PySide6.QtWidgets import QHeaderView

    from qpy_rsync.gui.controls import ACTION_PANE_WIDTH

    application = app()
    view = FlatComparisonView()
    view.resize(900, 300)
    view.show()
    application.processEvents()
    header = view.action.horizontalHeader()
    # Fixed like Qt: the pane is one column wide, and narrowing the
    # section would leave an empty vertical strip on its right.
    assert (
        header.sectionResizeMode(view.model.ACTION)
        == QHeaderView.ResizeMode.Fixed
    )
    assert header.sectionSize(view.model.ACTION) == ACTION_PANE_WIDTH
    assert view.action.width() == ACTION_PANE_WIDTH
    view.close()
    application.processEvents()


def test_inflated_saved_decisions_slot_is_clamped_on_restore() -> None:
    # QSplitter.setSizes can inflate the slot of the fixed-width Decisions
    # pane (dragging a neighbouring handle, then saved state); the widget
    # stays 58px wide inside its slot, leaving a blank strip beside the
    # column. Restoring must pin the slot back to the fixed width.
    from qpy_rsync.storage.plain_state import ints_to_text
    from qpy_rsync.storage.settings import app_settings

    application = app()
    app_settings().clear()
    app_settings().setValue(
        "comparison/flat-splitter", ints_to_text([500, 120, 500])
    )
    app_settings().sync()
    view = FlatComparisonView()
    view.resize(1200, 300)
    view.show()
    application.processEvents()
    assert view.splitter.sizes()[1] == view.action.width()
    # Live handle moves clamp the same way (excess to the far pane).
    view.splitter.setSizes([500, 120, 500])
    application.processEvents()
    view._clamp_action_slot(0, 0)
    application.processEvents()
    assert view.splitter.sizes()[1] == view.action.width()
    view.close()
    application.processEvents()


def test_decisions_pane_pointer_click_focuses_pane() -> None:
    from PySide6.QtCore import QEvent, QPointF
    from PySide6.QtGui import QMouseEvent

    application = app()
    view = FlatComparisonView()
    view.set_changes([file_change("docs/a.txt"), file_change("docs/b.txt")])
    view.show()
    application.processEvents()
    view.select_path("docs/a.txt")
    view.source.setFocus()
    application.processEvents()

    index = view.model.index_for_path("docs/b.txt")
    rect = view.action.visualRect(index.siblingAtColumn(view.model.ACTION))
    local = QPointF(rect.center())
    global_point = QPointF(view.action.viewport().mapToGlobal(rect.center()))
    for event_type, buttons in (
        (QEvent.Type.MouseButtonPress, Qt.MouseButton.LeftButton),
        (QEvent.Type.MouseButtonRelease, Qt.MouseButton.NoButton),
    ):
        QApplication.sendEvent(
            view.action.viewport(),
            QMouseEvent(
                event_type, local, global_point, Qt.MouseButton.LeftButton,
                buttons, Qt.KeyboardModifier.NoModifier,
            ),
        )
    application.processEvents()
    # The delegate consumes the checkbox press; the pane must still take
    # keyboard focus, and the click toggles the clicked row's decision.
    assert view.action.hasFocus()
    assert view.model.exclusions.is_excluded("docs/b.txt")
    view.close()
    application.processEvents()


def test_new_comparison_clears_the_decision_history() -> None:
    application = app()
    model = FlatChangeModel()
    model.set_changes([file_change("a.txt")])
    index = model.index_for_path("a.txt")
    model.setData(
        model.index(index.row(), model.ACTION),
        Qt.CheckState.Unchecked,
        Qt.ItemDataRole.CheckStateRole,
    )
    assert model.decision_history.can_undo
    model.set_changes([file_change("b.txt")])
    assert not model.decision_history.can_undo
    assert not model.decision_history.can_redo
    model.deleteLater()
    application.processEvents()


def test_checkbox_click_keeps_the_cursor_on_the_next_item() -> None:
    application = app()
    view = FlatComparisonView()
    view.set_changes([file_change(f"docs/f{i}.txt") for i in range(5)])
    application.processEvents()
    view.select_path("docs/f2.txt")

    index = view.model.index_for_path("docs/f2.txt")
    assert view.model.setData(
        view.model.index(index.row(), view.model.ACTION),
        Qt.CheckState.Unchecked,
        Qt.ItemDataRole.CheckStateRole,
    )
    application.processEvents()
    assert "docs/f2.txt" not in [
        view.model.row_path(row) for row in range(view.model.rowCount())
    ]
    assert view.model.row_path(view.source.currentIndex().row()) == "docs/f3.txt"
    assert view.model.row_path(view.action.currentIndex().row()) == "docs/f3.txt"

    # Hiding the last visible item falls back to the one above it.
    view.select_path("docs/f4.txt")
    index = view.model.index_for_path("docs/f4.txt")
    view.model.setData(
        view.model.index(index.row(), view.model.ACTION),
        Qt.CheckState.Unchecked,
        Qt.ItemDataRole.CheckStateRole,
    )
    application.processEvents()
    assert view.model.row_path(view.source.currentIndex().row()) == "docs/f3.txt"
    view.close()
    application.processEvents()


def test_space_exclusion_moves_the_cursor_and_keeps_selection() -> None:
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent

    application = app()
    view = FlatComparisonView()
    view.set_changes([file_change(f"d/f{i}.txt") for i in range(4)])
    application.processEvents()
    view.select_path("d/f1.txt")

    event = QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier
    )
    assert view.eventFilter(view.source, event) is True
    application.processEvents()
    assert view.model.row_path(view.source.currentIndex().row()) == "d/f2.txt"
    assert [
        view.model.row_path(index.row())
        for index in view.source.selectionModel().selectedRows()
    ] == ["d/f2.txt"]
    view.close()
    application.processEvents()


def test_home_and_end_jump_to_the_first_and_last_items() -> None:
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent

    application = app()
    view = FlatComparisonView()
    view.set_changes([file_change(f"d/f{i}.txt") for i in range(5)])
    application.processEvents()
    view.select_path("d/f2.txt")

    def press(key: int) -> None:
        event = QKeyEvent(
            QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier
        )
        assert view.eventFilter(view.source, event) is True
        application.processEvents()

    press(Qt.Key.Key_Home)
    assert view.model.row_path(view.source.currentIndex().row()) == "d/f0.txt"
    press(Qt.Key.Key_End)
    assert view.model.row_path(view.source.currentIndex().row()) == "d/f4.txt"
    view.close()
    application.processEvents()


def test_folding_hides_rows_but_keeps_totals_and_aggregates() -> None:
    application = app()
    model = FlatChangeModel()
    model.set_changes(
        [file_change("docs/f0.txt"), file_change("docs/sub/f1.txt"), file_change("other/f2.txt")]
    )
    aggregates = dict(model.overview_aggregates())
    total = model._directories[""].subtree_items
    visible = [model.row_path(row) for row in range(model.rowCount())]
    assert "docs/sub/f1.txt" in visible

    model.set_collapsed("docs", True)
    model.refresh_collapsed({"docs"})
    hidden = [model.row_path(row) for row in range(model.rowCount())]
    assert "docs/sub/f1.txt" not in hidden
    assert "other/f2.txt" in hidden
    assert model.overview_aggregates() == aggregates
    assert model._directories[""].subtree_items == total

    model.set_collapsed("docs", False)
    model.refresh_collapsed({"docs"})
    assert [model.row_path(row) for row in range(model.rowCount())] == visible
    model.deleteLater()
    application.processEvents()


def test_search_buttons_step_through_matches() -> None:
    application = app()
    view = FlatComparisonView()
    view.set_changes([file_change(f"d/f{i}.txt") for i in range(4)])
    application.processEvents()
    view.search_edit.setText("f")
    view._search_timer.stop()
    view._run_search(jump=False)

    view.search_next_button.click()
    assert view.search_status.text() == "1/4"
    view.search_next_button.click()
    assert view.search_status.text() == "2/4"
    view.search_previous_button.click()
    assert view.search_status.text() == "1/4"
    view.close()
    application.processEvents()


def test_search_has_no_standalone_find_button() -> None:
    application = app()
    view = FlatComparisonView()
    assert not hasattr(view, "find_button")
    assert view.search_edit is not None
    assert view.find_next and view.find_previous
    view.close()
    application.processEvents()


def test_escape_clears_the_search_like_the_clear_button() -> None:
    application = app()
    view = FlatComparisonView()
    view.set_changes([file_change("a.txt"), file_change("b.txt")])
    application.processEvents()
    view.search_edit.setText("a.txt")
    view._search_timer.stop()
    view._run_search(jump=False)
    assert not view.search_status.isHidden()
    assert not view.search_next_button.isHidden()

    QApplication.sendEvent(
        view.search_edit,
        QKeyEvent(
            QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier
        ),
    )

    assert view.search_edit.text() == ""
    assert view.search_status.isHidden()
    assert view.search_next_button.isHidden()
    assert view.search_previous_button.isHidden()
    view.close()
    application.processEvents()


def test_search_results_replace_the_selection_and_keep_a_visible_cell() -> None:
    application = app()
    view = FlatComparisonView()
    view.set_changes([file_change(name) for name in ("a.txt", "b.txt", "c.txt")])
    application.processEvents()

    view.select_path("a.txt")
    view.select_path("b.txt")

    for tree, column in (
        (view.source, view.model.SOURCE_NAME),
        (view.action, view.model.ACTION),
        (view.destination, view.model.DESTINATION_NAME),
    ):
        assert len(tree.selectionModel().selectedRows()) == 1
        current = tree.currentIndex()
        assert current.column() == column
        assert view.model.row_path(current.row()) == "b.txt"

    view.search_edit.setText("txt")
    view._search_timer.stop()
    view._run_search(jump=False)
    view.find_next()
    view.find_next()
    assert len(view.source.selectionModel().selectedRows()) == 1
    view.close()
    application.processEvents()


def test_current_index_set_in_a_hidden_column_moves_into_view() -> None:
    application = app()
    view = FlatComparisonView()
    view.set_changes([file_change("a.txt"), file_change("b.txt")])
    application.processEvents()

    # A pane focus shortcut may set column 0 of the Decisions pane, which is
    # hidden. Arrow keys cannot move from there until the cell is corrected.
    index = view.model.index_for_path("a.txt")
    view.action.selectionModel().setCurrentIndex(
        index,
        QItemSelectionModel.SelectionFlag.Select
        | QItemSelectionModel.SelectionFlag.Rows,
    )
    assert not view.action.currentIndex().column() == view.model.SOURCE_NAME
    assert view.action.currentIndex().column() == view.model.ACTION
    assert view.model.row_path(view.action.currentIndex().row()) == "a.txt"
    view.close()
    application.processEvents()


def test_decisions_header_marker_tooltip_and_roles() -> None:
    from qpy_rsync.gui.flat_change_model import (
        ACTION_HEADER_ACCENT,
        ACTION_HEADER_MARKER,
    )

    application = app()
    view = FlatComparisonView()
    view.set_changes([file_change("a.txt"), file_change("b.txt")])
    application.processEvents()

    header = view.action.horizontalHeader()
    # The splitter handles delimit the pane: the lone section gets no
    # outline of its own, and the header is centered and short.
    assert header.styleSheet() == ""
    assert header.defaultAlignment() & Qt.AlignmentFlag.AlignHCenter
    assert view.action.width() == 58

    model = view.model
    display = Qt.ItemDataRole.DisplayRole
    tooltip = Qt.ItemDataRole.ToolTipRole
    foreground = Qt.ItemDataRole.ForegroundRole
    font = Qt.ItemDataRole.FontRole
    assert model.headerData(model.ACTION, Qt.Orientation.Horizontal, display) == ACTION_HEADER_MARKER
    unchanged_tip = model.headerData(model.ACTION, Qt.Orientation.Horizontal, tooltip)
    assert unchanged_tip.startswith("Decisions — tick an item")
    assert "State: unchanged" in unchanged_tip
    assert model.headerData(model.ACTION, Qt.Orientation.Horizontal, foreground) is None
    assert model.headerData(model.ACTION, Qt.Orientation.Horizontal, font) is None

    # Excluding an item marks the header as modified: orange, bold and
    # carrying the symbol-font fallback plus the changed-state tooltip.
    index = model.index_for_path("a.txt")
    model.setData(
        model.index(index.row(), model.ACTION),
        Qt.CheckState.Unchecked,
        Qt.ItemDataRole.CheckStateRole,
    )
    assert model.headerData(model.ACTION, Qt.Orientation.Horizontal, display) == ACTION_HEADER_MARKER
    changed_tip = model.headerData(model.ACTION, Qt.Orientation.Horizontal, tooltip)
    assert "State: changed — 1 decision(s) differ" in changed_tip
    color = model.headerData(model.ACTION, Qt.Orientation.Horizontal, foreground)
    assert color.name().upper() == ACTION_HEADER_ACCENT
    modified_font = model.headerData(model.ACTION, Qt.Orientation.Horizontal, font)
    assert modified_font.bold() is True
    assert "Noto Sans Symbols2" in modified_font.families()
    view.close()
    application.processEvents()


def test_the_compared_folder_has_no_exclude_checkbox() -> None:
    application = app()
    view = FlatComparisonView()
    view.set_changes([file_change("a.txt"), file_change("b.txt")])
    root = view.model.index(0, view.model.ACTION)
    assert view.model.row_path(root.row()) == ""
    assert view.model.data(root, Qt.ItemDataRole.CheckStateRole) is None
    assert not (
        view.model.flags(root) & Qt.ItemFlag.ItemIsUserCheckable
    )
    assert not view.model.setData(
        root, Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole
    )
    view.source.selectRow(0)
    view.action.selectRow(0)
    assert not view._toggle_excluded()
    assert not view.model.decisions.explicit_items()
    view.close()
    application.processEvents()


def test_double_click_in_the_decisions_column_or_root_does_not_collapse() -> None:
    application = app()
    view = FlatComparisonView()
    view.set_changes([file_change("docs/a.txt"), file_change("docs/b.txt")])
    docs = view.model.index_for_path("docs")
    assert docs.isValid()

    view._handle_double_click(view.action, docs.siblingAtColumn(view.model.ACTION))
    assert not view.is_collapsed("docs")

    root = view.model.index(0, view.model.SOURCE_NAME)
    view._handle_double_click(view.source, root)
    assert "" not in view.model.collapsed

    # The source name column still folds a real directory.
    view._handle_double_click(view.source, docs)
    assert view.is_collapsed("docs")
    view.close()
    application.processEvents()


def test_holding_shift_starts_and_cancels_the_focused_tooltip() -> None:
    from PySide6.QtCore import QEvent
    from PySide6.QtGui import QKeyEvent

    application = app()
    view = FlatComparisonView()
    view.set_changes(_nested_changes())
    view.source.setCurrentIndex(view.model.index_for_path("docs"))
    shift = QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_Shift, Qt.KeyboardModifier.ShiftModifier
    )
    view.eventFilter(view.source, shift)
    assert view._tooltip_hold_timer.isActive()
    other = QKeyEvent(
        QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.ShiftModifier
    )
    view.eventFilter(view.source, other)
    assert not view._tooltip_hold_timer.isActive()

    view.eventFilter(view.source, shift)
    view.show()
    application.processEvents()
    view.source.setFocus()
    view._show_focused_tooltip()
    assert view._tooltip_expire_timer.isActive()
    view._hide_focused_tooltip()
    view.close()


def test_context_menu_tools_have_nine_shortcuts_and_directory_filter() -> None:
    from qpy_rsync.services.external_tools import ExternalTool

    application = app()
    view = FlatComparisonView()
    changes = _nested_changes()
    view.set_changes(changes)
    tools = [
        ExternalTool(f"tool{index}", f"tool{index} %a", directories=index == 0)
        for index in range(11)
    ]
    view.set_external_tools(tools)
    index = view.model.index_for_path("docs/a.txt")
    row = view.model.row_data(index.row())
    menu, actions = view._build_context_menu(
        view.source, "docs/a.txt", index.data(Qt.ItemDataRole.UserRole), row
    )
    labels = [action.text() for action in menu.actions()]
    # Diff takes key 1, so eight external tools are direct and the rest
    # overflow into "Open with ...".
    assert sum("\t" in label for label in labels if "tool" in label) == 8
    assert any(label.startswith("Open with ...") for label in labels)
    assert [action.text() for action in actions["tools"][-3:]] == [
        "Open with tool8", "Open with tool9", "Open with tool10"
    ]

    directory = view.model.index_for_path("docs")
    drow = view.model.row_data(directory.row())
    dmenu, _ = view._build_context_menu(
        view.source, "docs", directory.data(Qt.ItemDataRole.UserRole), drow
    )
    dlabels = [action.text() for action in dmenu.actions()]
    assert any(label.startswith("Open with tool0") for label in dlabels)
    assert not any(label.startswith("Open with tool1") for label in dlabels)
    assert not any(action.menu() is not None and action.text().startswith("Collapse / Expand") for action in dmenu.actions())
    view.close()


def test_context_menu_actions_carry_the_qt_shortcuts() -> None:
    application = app()
    view = FlatComparisonView()
    view.set_changes(_nested_changes())
    index = view.model.index_for_path("docs/a.txt")
    row = view.model.row_data(index.row())
    menu, actions = view._build_context_menu(
        view.source, "docs/a.txt", index.data(Qt.ItemDataRole.UserRole), row
    )
    by_text = {action.text(): action for action in menu.actions()}
    assert actions["copy"].shortcut().toString() == "P"
    assert actions["copy_name"].shortcut().toString() == "F"
    assert actions["copy_relative"].shortcut().toString() == "R"
    assert actions["open_file"].shortcut().toString() == "O"
    assert actions["open_directory"].shortcut().toString() == "D"
    assert actions["diff"].shortcut().toString() == "1"
    assert actions["collapse_all"].shortcut().toString() == "C"
    assert actions["expand_all"].shortcut().toString() == "E"
    assert by_text["Exclude via Filter\tX"].shortcut().toString() == "X"
    assert by_text["Delete on Destination\tDel"].shortcut().toString() == "Del"
    view.close()
    application.processEvents()
