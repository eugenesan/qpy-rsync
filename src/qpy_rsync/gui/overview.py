from __future__ import annotations

from dataclasses import dataclass, field

from PySide6.QtCore import QAbstractItemModel, QEvent, QModelIndex, QRect, Qt, Signal
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QHeaderView,
    QLabel,
    QMenu,
    QHBoxLayout,
    QSizePolicy,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTreeView,
    QVBoxLayout,
    QWidget,
)

from qpy_rsync.core.changes import Change, ChangeAction, ObjectKind
from qpy_rsync.core.units import (
    format_size,
    format_size_signed_ui,
    format_size_signed_ui_rich,
    format_size_ui_rich,
    size_format_settings,
    split_size_unit,
)

from .flat_comparison_view import _StretchableHeader
from .icons import ACCENT, action_icon

# The name FreeFileSync gives to the objects that live in the compared
# folder itself.
FILES_LABEL = "Files"


@dataclass(slots=True)
class OverviewNode:
    """One folder of the overview with the objects it contains."""

    name: str
    path: str
    parent: "OverviewNode | None" = None
    children: list["OverviewNode"] = field(default_factory=list)
    count: int = 0
    size: int = 0
    delta: int = 0
    is_files: bool = False
    is_total: bool = False
    # Filled bottom-up once after the tree is built. Sorting compares these
    # repeatedly, so recomputing recursively on every access is expensive.
    _total_count: int = 0
    _total_size: int = 0
    _total_delta: int = 0

    @property
    def total_count(self) -> int:
        return self._total_count

    @property
    def total_size(self) -> int:
        return self._total_size

    @property
    def total_delta(self) -> int:
        return self._total_delta

    def compute_totals(self) -> None:
        for child in self.children:
            child.compute_totals()
        self._total_count = self.count + sum(c.total_count for c in self.children)
        self._total_size = self.size + sum(c.total_size for c in self.children)
        self._total_delta = self.delta + sum(c.total_delta for c in self.children)


def _triple(value) -> tuple[int, int, int]:
    """Normalize an aggregate to (count, size, delta); pairs mean delta 0."""
    values = tuple(value)
    if len(values) >= 3:
        return int(values[0]), int(values[1]), int(values[2])
    if len(values) == 2:
        return int(values[0]), int(values[1]), 0
    if len(values) == 1:
        return int(values[0]), 0, 0
    return 0, 0, 0


def _change_delta(change: Change, source_size: int, dest_size: int) -> int:
    if change.action is ChangeAction.CREATE:
        return int(source_size)
    if change.action is ChangeAction.UPDATE_CONTENT:
        return int(source_size) - int(dest_size)
    if change.action is ChangeAction.DELETE:
        return -int(dest_size)
    return 0


class OverviewModel(QAbstractItemModel):
    """The folder structure of a comparison with the size of every folder.

    Like the overview of FreeFileSync, every row is a folder and reports the
    number of objects and the size of that folder. The objects of the
    compared folder itself are listed in a "Files" row.
    """

    ShareRole = Qt.ItemDataRole.UserRole + 20

    FOLDER = 0
    SHARE = 1
    ITEMS = 2
    SIZE = 3
    DELTA = 4
    COLUMN_COUNT = 5
    HEADERS = ("Item", "Share", "Items", "Size", "Delta")

    def __init__(self, parent: object | None = None) -> None:
        super().__init__(parent)
        self.root = OverviewNode("", "")
        self._level_totals: dict[int, int] = {}
        self._folder_nodes: dict[str, OverviewNode] = {}
        self._files_node: OverviewNode | None = None
        self._sort_column = OverviewModel.SHARE
        self._sort_order = Qt.SortOrder.DescendingOrder
        # Folders with no visible objects stay in the tree but are hidden
        # from the view. Cached per parent so rowCount and index stay cheap.
        self._visible_children: dict[int, list[OverviewNode]] = {}
        self._full_structure = False
        self._applied_counts: dict[str, tuple[int, int, int]] = {}
        self._expanded_paths: set[str] = set()
        # Estimated net destination size change, shown in the Total root
        # row's label ("Total - Δ ...") once statistics have selected it.
        self._change_size: int | None = None

    def _total_name(self) -> str:
        return "Total"

    def set_change_size(self, size: int | None) -> None:
        """Show the estimated net destination change in the Total Δ cell."""
        self._change_size = None if size is None else int(size)
        if not self.root.children:
            return
        total = self.root.children[0]
        total.name = "Total"
        if size is not None:
            total.delta = int(size)
            total._total_delta = int(size)
        index = self.index(0, 0)
        if index.isValid():
            self.dataChanged.emit(
                index,
                index,
                [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole],
            )
        delta_index = self.index(0, self.DELTA)
        if delta_index.isValid():
            self.dataChanged.emit(
                delta_index,
                delta_index,
                [Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.ToolTipRole],
            )

    def set_statistics(self, summary: object | None, *, estimate: bool = False) -> None:
        """Show the selected amounts below the overview."""
        self.statistics.set_summary(summary, estimate=estimate)

    def set_changes(self, changes: list[Change], root_name: str = "") -> None:
        """Rebuild from a change list.

        Kept for callers that only have the changes; the comparison model
        feeds :meth:`set_aggregates` directly so the overview never has to
        walk every change again when a filter changes.
        """
        counts: dict[str, list[int]] = {}
        for change in changes:
            path = str(getattr(change, "path", "")).rstrip("/")
            if not path:
                continue
            parent = path.rpartition("/")[0]
            values = counts.get(parent)
            source_size = (
                0
                if change.kind is ObjectKind.DIRECTORY
                else int(getattr(change, "size", None) or 0)
            )
            dest_size = int(getattr(change, "destination_size", None) or 0)
            size = source_size
            if (
                not size
                and change.action
                in (ChangeAction.DELETE, ChangeAction.DESTINATION_ONLY)
            ):
                size = dest_size
            delta = (
                0
                if change.kind is ObjectKind.DIRECTORY
                else _change_delta(change, source_size, dest_size)
            )
            if values is None:
                counts[parent] = [1, size, delta]
            else:
                values[0] += 1
                values[1] += size
                values[2] += delta
        self.set_aggregates(
            {
                parent: (values[0], values[1], values[2])
                for parent, values in counts.items()
            },
            root_name,
        )

    def set_paths(self, paths: list[str], root_name: str = "") -> None:
        """Build the complete folder tree once for a new comparison.

        With every folder already in the tree, a filter only changes counts.
        Empty folders are hidden by the model instead of being removed and
        recreated on every filter change.
        """
        structure = {path: (0, 0, 0) for path in paths}
        structure.setdefault("", (0, 0, 0))
        self._build_structure(structure, root_name)
        self._structure_signature = (root_name, "*")
        self._full_structure = True
        self._applied_counts = {}
        self._finish_totals(full=True)
        self.layoutChanged.emit()

    def _node_for(self, path: str) -> OverviewNode:
        if path == "" and self._files_node is not None:
            return self._files_node
        return self._folder_nodes[path]

    def _apply_counts_incrementally(
        self, aggregates: dict[str, tuple[int, int, int]]
    ) -> bool:
        """Update only the folders whose counts changed.

        The subtree totals are propagated as deltas up the tree, so a single
        decision touches its folder and the ancestors above it instead of
        every folder of a large comparison.
        """
        previous = self._applied_counts
        if previous == aggregates:
            return False
        changed = [
            path
            for path in aggregates.keys() | previous.keys()
            if aggregates.get(path) != previous.get(path)
        ]
        if not changed:
            return False
        folders = self._folder_nodes
        total = self.root.children[0] if self.root.children else None
        affected: set[str] = set()
        for path in changed:
            node = self._node_for(path)
            old_count, old_size, old_delta = node.count, node.size, node.delta
            count, size, delta = _triple(aggregates.get(path, (0, 0, 0)))
            node.count = count
            node.size = size
            node.delta = delta
            count_delta, size_delta = count - old_count, size - old_size
            delta_delta = delta - old_delta
            if not (count_delta or size_delta or delta_delta):
                continue
            # Every ancestor's total includes this folder's own count, so
            # propagate only the own delta. Children send their own deltas
            # separately; recomputing a parent from its children here would
            # count the same change twice.
            current = path
            while True:
                affected.add(current)
                folder = folders[current]
                folder._total_count += count_delta
                folder._total_size += size_delta
                folder._total_delta += delta_delta
                if not current:
                    break
                current = current.rpartition("/")[0]
            if path == "" and node is not folders[""]:
                node._total_count += count_delta
                node._total_size += size_delta
                node._total_delta += delta_delta
            if total is not None:
                total._total_count += count_delta
                total._total_size += size_delta
                total._total_delta += delta_delta
        for path in sorted(affected, key=lambda item: item.count("/"), reverse=True):
            self._sort_node(folders[path])
        nodes = [folders[path] for path in affected]
        if total is not None:
            nodes.extend((total, self.root))
        self._refresh_visible_children(nodes)
        self._refresh_level_totals(nodes, total)
        self._applied_counts = dict(aggregates)
        return True

    def set_aggregates(
        self, aggregates: dict[str, tuple[int, int, int]], root_name: str = ""
    ) -> None:
        """Apply per-folder totals without rebuilding the tree every time.

        A new comparison builds the full tree with :meth:`set_paths`, so a
        filter change only updates counts on the existing nodes.
        """
        aggregates = {path: _triple(value) for path, value in aggregates.items()}
        if not (
            self._full_structure
            and self._structure_signature == (root_name, "*")
        ):
            signature = (root_name, frozenset(aggregates))
            if signature != getattr(self, "_structure_signature", None):
                self._build_structure(aggregates, root_name)
                self._structure_signature = signature
                self._applied_counts = {}
            self._update_counts(aggregates)
            self._applied_counts = dict(aggregates)
            self._finish_totals()
            self.layoutChanged.emit()
        elif self._apply_counts_incrementally(aggregates):
            self.layoutChanged.emit()

    def _update_counts(
        self, aggregates: dict[str, tuple[int, int, int]]
    ) -> None:
        folders = self._folder_nodes
        files = self._files_node
        for path, node in folders.items():
            count, size, delta = _triple(aggregates.get(path, (0, 0, 0)))
            if path == "" and files is not None:
                node = files
            node.count = count
            node.size = size
            node.delta = delta

    def _build_structure(
        self, aggregates: dict[str, tuple[int, int, int]], root_name: str
    ) -> None:
        self.beginResetModel()
        self.root = OverviewNode("", "")
        base = OverviewNode(root_name or "/", "", self.root)
        self.root.children.append(base)
        folders: dict[str, OverviewNode] = {"": base}
        for path, value in aggregates.items():
            if not path:
                continue
            count, size, delta = _triple(value)
            node = self._ensure_folder(folders, path)
            node.count = count
            node.size = size
            node.delta = delta
        self._files_node = None
        if "" in aggregates:
            count, size, delta = _triple(aggregates[""])
            files = OverviewNode(
                FILES_LABEL, "", base, count=count, size=size,
                delta=delta, is_files=True
            )
            base.children.append(files)
            self._files_node = files
        self._folder_nodes = folders
        base.compute_totals()
        # A single Total root carries every row of the overview.
        total = OverviewNode(self._total_name(), "", self.root, is_total=True)
        total.children = base.children
        for child in total.children:
            child.parent = total
        total.compute_totals()
        self.root.children = [total] if total.children else []
        self.endResetModel()

    def _finish_totals(self, *, full: bool = False) -> None:
        """Recompute the subtree totals and the shares after a count change."""
        total = self.root.children[0] if self.root.children else None
        if total is not None:
            total.compute_totals()
        if full:
            self._sort_all_by_size()
        else:
            self._sort_top_and_expanded()
        nodes = [self.root, *self._folder_nodes.values()]
        if total is not None:
            nodes.append(total)
        self._refresh_visible_children(nodes)
        self._refresh_level_totals(nodes, total)

    def update_paths(self, paths: set[str], changes: list[Change]) -> bool:
        """Update only the folders affected by the given decision changes.

        Returns False when the tree would need structural changes, in which
        case the caller should do a full rebuild.
        """
        if not paths or not self._folder_nodes:
            return False
        affected: set[str] = set()
        for path in paths:
            clean = str(path).rstrip("/")
            parent = clean.rpartition("/")[0]
            while True:
                affected.add(parent)
                if not parent:
                    break
                parent = parent.rpartition("/")[0]
        if any(path not in self._folder_nodes for path in affected):
            return False
        counts: dict[str, list[int]] = {path: [0, 0, 0] for path in affected}
        for change in changes:
            path = str(getattr(change, "path", "")).rstrip("/")
            if not path:
                continue
            parent = path.rpartition("/")[0]
            if parent not in self._folder_nodes:
                # A decision added a folder that was not in the overview.
                return False
            values = counts.get(parent)
            if values is None:
                continue
            values[0] += 1
            if change.kind is not ObjectKind.DIRECTORY:
                source_size = int(getattr(change, "size", None) or 0)
                dest_size = int(
                    getattr(change, "destination_size", None) or 0
                )
                size = source_size
                if (
                    not size
                    and change.action
                    in (ChangeAction.DELETE, ChangeAction.DESTINATION_ONLY)
                ):
                    size = dest_size
                values[1] += size
                values[2] += _change_delta(change, source_size, dest_size)
        # A folder that loses its last direct object has to disappear from
        # the tree; that is a structural change and needs a full rebuild.
        for path, (count, _size, _delta) in counts.items():
            node = self._folder_nodes[path]
            if path == "" and self._files_node is not None:
                node = self._files_node
            if count == 0 and node.count > 0:
                return False
        for path, (count, size, delta) in counts.items():
            node = self._folder_nodes[path]
            if path == "" and self._files_node is not None:
                node = self._files_node
            node.count = count
            node.size = size
            node.delta = delta
        for path in sorted(affected, key=len, reverse=True):
            self._folder_nodes[path].compute_totals()
        self._finish_totals()
        self.layoutChanged.emit()
        return True

    def _ensure_folder(self, folders: dict[str, OverviewNode], path: str) -> OverviewNode:
        node = folders.get(path)
        if node is not None:
            return node
        parent_path, _separator, name = path.rpartition("/")
        parent = self._ensure_folder(folders, parent_path)
        node = OverviewNode(name, path, parent)
        parent.children.append(node)
        folders[path] = node
        return node

    def _children(self, node: OverviewNode) -> list[OverviewNode]:
        return self._visible_children.get(id(node), [])

    def index(self, row: int, column: int, parent: QModelIndex = QModelIndex()) -> QModelIndex:  # noqa: B008
        parent_node = parent.internalPointer() if parent.isValid() else self.root
        children = self._children(parent_node)
        if not 0 <= row < len(children):
            return QModelIndex()
        return self.createIndex(row, column, children[row])

    def parent(self, index: QModelIndex) -> QModelIndex:
        if not index.isValid():
            return QModelIndex()
        node: OverviewNode = index.internalPointer()
        parent = node.parent
        if parent is None or parent is self.root:
            return QModelIndex()
        row = self._children(parent.parent).index(parent)  # type: ignore[union-attr]
        return self.createIndex(row, 0, parent)

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: B008, N802
        if parent.isValid() and parent.column() != 0:
            return 0
        node = parent.internalPointer() if parent.isValid() else self.root
        return len(self._children(node))

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:  # noqa: ARG002, B008, N802
        return self.COLUMN_COUNT

    def headerData(self, section: int, orientation: Qt.Orientation, role: int = Qt.ItemDataRole.DisplayRole) -> object:  # noqa: N802
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            return self.HEADERS[section]
        return None

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> object:
        if not index.isValid():
            return None
        node: OverviewNode = index.internalPointer()
        if role == Qt.ItemDataRole.DisplayRole:
            if index.column() == self.FOLDER:
                return node.name
            if index.column() == self.SHARE:
                # The bar delegate paints the bar and this percentage. The
                # folder tree lives in its own column, so indentation cannot
                # cut the text off.
                return self._percentage(index)
            if index.column() == self.ITEMS:
                return str(node.total_count)
            if index.column() == self.DELTA:
                return format_size_signed_ui(node.total_delta)
            return format_size(node.total_size)
        if role == self.ShareRole:
            return self._share(index)
        if role == Qt.ItemDataRole.FontRole and node.is_total:
            font = QFont()
            font.setBold(True)
            return font
        if role == Qt.ItemDataRole.ToolTipRole:
            if node.is_total:
                return (
                    f"All items in this comparison\n"
                    f"{node.total_count} item(s), {format_size(node.total_size)}"
                )
            return (
                f"{node.path or '/'}\n{node.total_count} item(s), "
                f"{format_size(node.total_size)}"
            )
        return None

    def _share(self, index: QModelIndex) -> float:
        node: OverviewNode = index.internalPointer()
        parent = node.parent
        total = self._level_totals.get(id(parent), 0) if parent is not None else 0
        if not total:
            return 0.0
        return min(1.0, node.total_size / total)

    def _percentage(self, index: QModelIndex) -> str:
        # Round half up like Qt (round() in Python rounds halves to even).
        return f"{int(self._share(index) * 100.0 + 0.5)}%"

    def sort(self, column: int, order: Qt.SortOrder = Qt.SortOrder.AscendingOrder) -> None:  # noqa: A003
        """Sort the top level and the expanded folders (lazy, like Qt)."""
        self._sort_column = column
        self._sort_order = order
        # The rows move, so the model is reset; a layout change would leave
        # the accessibility interface with a stale row count.
        self.beginResetModel()
        self._sort_top_and_expanded()
        self._refresh_visible_children()
        self.endResetModel()

    def set_expanded(self, path: str, expanded: bool) -> None:
        if expanded:
            self._expanded_paths.add(path)
        else:
            self._expanded_paths.discard(path)

    def sort_subtree(self, index: QModelIndex) -> None:
        """Sort one folder's direct children in the active column order."""
        if not index.isValid():
            return
        node = index.internalPointer()
        if node is None or len(node.children) < 2:
            return
        self.layoutAboutToBeChanged.emit()
        self._sort_node(node)
        self._refresh_visible_children([node])
        self.layoutChanged.emit()

    def _sort_children_of(self, node: OverviewNode) -> None:
        self._sort_node(node)

    def _sort_top_and_expanded(self) -> None:
        total = self.root.children[0] if self.root.children else None
        if total is not None:
            self._sort_node(total)
        for path in sorted(
            self._expanded_paths, key=lambda item: (item.count("/"), item)
        ):
            node = self._folder_nodes.get(path)
            if node is not None:
                self._sort_node(node)

    def _refresh_visible_children(
        self, nodes: list[OverviewNode] | None = None
    ) -> None:
        if nodes is None:
            nodes = [self.root, *self._folder_nodes.values()]
            total = self.root.children[0] if self.root.children else None
            if total is not None:
                nodes.append(total)
        refreshed = {
            id(node): [child for child in node.children if child.total_count]
            for node in nodes
        }
        if nodes is None:
            self._visible_children = refreshed
        else:
            self._visible_children.update(refreshed)

    def _refresh_level_totals(
        self, nodes: list[OverviewNode], total: OverviewNode | None
    ) -> None:
        for node in nodes:
            self._level_totals[id(node)] = sum(
                child.total_size for child in node.children
            )
        if total is not None:
            self._level_totals[id(total)] = sum(
                child.total_size for child in total.children
            )
            self._level_totals[id(self.root)] = total.total_size

    def _sort_key(self):
        if self._sort_column == self.FOLDER:
            return lambda child: child.name.casefold()  # noqa: E731
        if self._sort_column == self.ITEMS:
            return lambda child: child.total_count  # noqa: E731
        if self._sort_column == self.DELTA:
            return lambda child: child.total_delta  # noqa: E731
        return lambda child: child.total_size  # noqa: E731

    def _sort_node(self, node: OverviewNode) -> None:
        # A stable name sort first makes ties deterministic, so an incremental
        # update produces the same order as a full rebuild.
        node.children.sort(key=lambda child: child.name.casefold())
        node.children.sort(
            key=self._sort_key(),
            reverse=self._sort_order == Qt.SortOrder.DescendingOrder,
        )

    def _sort_all(self) -> None:
        for node in [self.root, *self._folder_nodes.values()]:
            self._sort_node(node)

    def _sort_all_by_size(self) -> None:
        """Build-time order: own size descending, then name (Qt parity)."""
        for node in [self.root, *self._folder_nodes.values()]:
            node.children.sort(key=lambda child: child.name.casefold())
            node.children.sort(key=lambda child: child.size, reverse=True)
        total = self.root.children[0] if self.root.children else None
        if total is not None:
            total.children.sort(key=lambda child: child.name.casefold())
            total.children.sort(key=lambda child: child.total_size, reverse=True)


class OverviewTree(QTreeView):
    """The overview tree with a jump icon in the branch gutter.

    Single and double clicks keep Qt's default select/expand behaviour. Only
    the small go-jump icon left of the tree line reveals the folder in the
    comparison panes.
    """

    folder_jump_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._jump_icon = QIcon.fromTheme("go-jump-symbolic")
        if self._jump_icon.isNull():
            self._jump_icon = self.style().standardIcon(
                QStyle.StandardPixmap.SP_ArrowForward
            )

    def _jump_rect(self, index: QModelIndex) -> QRect:
        row = self.visualRect(index)
        return QRect(2, row.top() + 4, 12, max(0, row.height() - 8))

    def _jump_path(self, index: QModelIndex) -> str:
        if not index.isValid():
            return ""
        node = index.internalPointer()
        if node is None or node.is_total or not node.path:
            return ""
        return node.path

    def drawBranches(
        self, painter: QPainter, rect: QRect, index: QModelIndex
    ) -> None:
        super().drawBranches(painter, rect, index)
        if not self._jump_path(index) or self._jump_icon.isNull():
            return
        target = self._jump_rect(index)
        target.moveLeft(rect.left() + 2)
        self._jump_icon.paint(painter, target, Qt.AlignmentFlag.AlignCenter)

    def mousePressEvent(self, event: object) -> None:  # noqa: N802
        point = event.position().toPoint()  # type: ignore[attr-defined]
        index = self.indexAt(point)
        path = self._jump_path(index)
        if path and self._jump_rect(index).contains(point):
            self.folder_jump_requested.emit(path)
            event.accept()  # type: ignore[attr-defined]
            return
        super().mousePressEvent(event)  # type: ignore[arg-type]

    def mouseMoveEvent(self, event: object) -> None:  # noqa: N802
        point = event.position().toPoint()  # type: ignore[attr-defined]
        index = self.indexAt(point)
        over = bool(self._jump_path(index)) and self._jump_rect(index).contains(point)
        self.setCursor(
            Qt.CursorShape.PointingHandCursor
            if over
            else Qt.CursorShape.ArrowCursor
        )
        super().mouseMoveEvent(event)  # type: ignore[arg-type]


class OverviewBarDelegate(QStyledItemDelegate):
    """Draw the share of a folder as a bar with the percentage inside it."""

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index: QModelIndex) -> None:
        styled = QStyleOptionViewItem(option)
        styled.text = ""
        widget = styled.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawPrimitive(
            QStyle.PrimitiveElement.PE_PanelItemViewItem, styled, painter, widget
        )
        share = index.data(OverviewModel.ShareRole)
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        if share is None or not text:
            return
        painter.save()
        painter.setClipRect(option.rect)
        # The bar grows from the left, the accent marks the share.
        bar = QColor(ACCENT)
        bar.setAlpha(120)
        width = int(option.rect.width() * float(share))
        painter.fillRect(
            option.rect.left(), option.rect.top(), width, option.rect.height(), bar
        )
        painter.setPen(option.palette.color(QPalette.ColorRole.Text))
        painter.drawText(
            option.rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            text,
        )
        painter.restore()


class OverviewSizeDelegate(QStyledItemDelegate):
    """Draw a size's unit in italic when the italic-units setting is on."""

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex,
    ) -> None:
        text = str(index.data(Qt.ItemDataRole.DisplayRole) or "")
        parts = split_size_unit(text)
        if not size_format_settings().italic_units or parts is None:
            super().paint(painter, option, index)
            return
        number_part, unit_part = parts
        styled = QStyleOptionViewItem(option)
        self.initStyleOption(styled, index)
        styled.text = ""
        widget = styled.widget
        style = widget.style() if widget is not None else QApplication.style()
        style.drawPrimitive(
            QStyle.PrimitiveElement.PE_PanelItemViewItem,
            styled,
            painter,
            widget,
        )
        painter.save()
        painter.setPen(
            styled.palette.color(
                styled.palette.ColorRole.HighlightedText
                if bool(styled.state & QStyle.StateFlag.State_Selected)
                else styled.palette.ColorRole.Text
            )
        )
        area = option.rect.adjusted(4, 0, -4, 0)
        painter.setFont(styled.font)
        painter.drawText(
            area,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            number_part,
        )
        italic = QFont(styled.font)
        italic.setItalic(True)
        painter.setFont(italic)
        unit_rect = QRect(area)
        unit_rect.setLeft(
            area.left()
            + option.fontMetrics.horizontalAdvance(number_part)
        )
        painter.drawText(
            unit_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            unit_part,
        )
        painter.restore()


def _header_height(widget: QWidget) -> int:
    """A header as short as its text allows, with room for the indicator."""
    metrics = widget.fontMetrics()
    return max(16, metrics.height() + 2)


class StatisticsBar(QWidget):
    """One-line statistics strip for the overview.

    The per-action counts and sizes: Create shows the new total, Update the
    signed differential (new - old), Metadata the metadata-only total, Delete
    the freed total and Keep the destination-only total. The item total and
    the net size change Δ live in the overview tree's Total row. Labels
    rather than painted text, so long entries cannot be clipped.
    """

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("statistics-bar")
        layout = QHBoxLayout(self)
        # Same height as the overview tree's header row, so the strip under
        # the tree lines up with that header instead of standing a few
        # pixels taller. The labels are vertically centered, so no vertical
        # layout margins are needed.
        layout.setContentsMargins(6, 0, 6, 0)
        layout.setSpacing(4)
        self.setFixedHeight(_header_height(self))
        self._values: list[QLabel] = []
        self._icons: list[QLabel] = []
        self._actions = (
            ChangeAction.CREATE,
            ChangeAction.UPDATE_CONTENT,
            ChangeAction.UPDATE_METADATA,
            ChangeAction.DELETE,
            ChangeAction.DESTINATION_ONLY,
        )
        tooltip = (
            "Create — new items: count and total size added on the destination\n"
            "Update — content-changed items: count and size differential\n"
            "Metadata only — metadata-only changes: count and total size "
            "(content unchanged)\n"
            "Delete — deleted items: count and total size freed on the "
            "destination\n"
            "Keep in Destination — kept destination-only items: count and "
            "their total size"
        )
        self.setToolTip(tooltip)
        for index, action in enumerate(self._actions):
            if index > 0:
                separator = QLabel("⁞", self)
                # Hover must reach the strip itself (which owns the one
                # tooltip); the display-only labels would otherwise swallow it.
                separator.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
                layout.addWidget(separator)
            icon = QLabel(self)
            icon.setPixmap(action_icon(action).pixmap(16, 16))
            icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            value = QLabel("0 0 B", self)
            value.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            value.setMinimumWidth(26)
            layout.addWidget(icon)
            layout.addWidget(value)
            self._icons.append(icon)
            self._values.append(value)
        layout.addStretch(1)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.refresh_colours()

    @staticmethod
    def _colour_for(action: ChangeAction) -> str:
        from .action_colours import DEFAULT_COLOURS, current_colours

        return current_colours().get(action) or DEFAULT_COLOURS.get(action, "#94a3b8")

    def refresh_colours(self) -> None:
        """Use the current decision colours for the glyphs and the values."""
        for action, icon, value in zip(self._actions, self._icons, self._values):
            icon.setPixmap(action_icon(action).pixmap(16, 16))
            value.setStyleSheet(f"color: {self._colour_for(action)};")

    def set_summary(self, summary: object | None, *, estimate: bool = False) -> None:
        """Show the numbers of the current plan, or clear them."""
        if summary is None:
            counts = (0, 0, 0, 0, 0)
            sizes = (
                format_size_ui_rich(0),
                format_size_ui_rich(0),
                format_size_ui_rich(0),
                format_size_ui_rich(0),
                format_size_ui_rich(0),
            )
        else:
            counts = (
                summary.creates,
                summary.updates,
                summary.metadata,
                summary.deletions,
                summary.retained_destination_only,
            )
            sizes = (
                format_size_signed_ui_rich(
                    int(getattr(summary, "created_size", 0))
                ),
                format_size_signed_ui_rich(
                    int(getattr(summary, "updated_delta", 0))
                ),
                format_size_ui_rich(int(getattr(summary, "metadata_size", 0))),
                format_size_signed_ui_rich(
                    -int(getattr(summary, "deleted_size", 0))
                ),
                format_size_ui_rich(int(getattr(summary, "kept_size", 0))),
            )
        for label, count, size in zip(self._values, counts, sizes):
            text = f"{count} {size}"
            label.setTextFormat(
                Qt.TextFormat.RichText
                if "<" in text
                else Qt.TextFormat.PlainText
            )
            label.setText(text)


class _OverviewContextMenu(QMenu):
    """A menu whose actions also answer to single-key presses (Qt parity)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._key_actions = {}

    def bind_key(self, key: str, action) -> None:
        self._key_actions[key.upper()] = action

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            event.accept()
            return
        try:
            name = Qt.Key(event.key()).name
        except (TypeError, ValueError):
            name = str(event.key())
        normalized = name.upper()
        if normalized.startswith("KEY_"):
            normalized = normalized[4:]
        action = self._key_actions.get(normalized)
        if action is not None and action.isEnabled():
            if action.menu() is not None:
                self.setActiveAction(action)
                from PySide6.QtGui import QKeyEvent

                self.keyPressEvent(
                    QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Right, Qt.KeyboardModifier.NoModifier)
                )
            else:
                action.trigger()
                self.close()
            event.accept()
            return
        super().keyPressEvent(event)


def build_overview_folder_menu(
    parent,
    path: str,
    *,
    source_local: bool = True,
    destination_local: bool = True,
    external_tools=(),
    diff_name: str = "Diff Tool",
    diff_enabled: bool = True,
    can_undo: bool = False,
    explicit_decision=None,
    decidable: bool = True,
    expanded: bool = False,
    on_copy=lambda _text: None,
    on_open=lambda _pane: None,
    on_diff=lambda: None,
    on_tool=lambda _name, _pane: None,
    on_use_as_location=lambda: None,
    on_filter=lambda _pattern: None,
    on_delete_filter=lambda _pattern: None,
    on_delete_sync=lambda: None,
    on_undo=lambda: None,
    on_exclude=lambda: None,
    on_remove_delete=lambda: None,
    on_fold=lambda: None,
    on_collapse_all=lambda: None,
    on_expand_all=lambda: None,
):
    """Build the overview folder menu shared by both views (Qt C39)."""
    from PySide6.QtWidgets import QApplication as _App

    from qpy_rsync.backend.rsync_patterns import delete_phrases_for, phrases_for
    from qpy_rsync.core.changes import ChangeDecision

    menu = _OverviewContextMenu(parent)
    menu.setToolTipsVisible(True)

    def add_keyed(text: str, key: str, slot):
        action = menu.addAction(f"{text}\t{key}")
        action.triggered.connect(lambda _checked=False, s=slot: s())
        menu.bind_key(key, action)
        return action

    heading = menu.addAction(path)
    heading.setEnabled(False)
    menu.addSeparator()
    add_keyed("Copy Path", "P", lambda: on_copy(path))
    add_keyed(
        "Copy Filename", "F",
        lambda: on_copy(path.rpartition("/")[2] or path),
    )
    add_keyed(
        "Copy Relative Path", "R", lambda: on_copy(path.lstrip("/"))
    )
    if source_local or destination_local:
        menu.addSeparator()
        if source_local:
            add_keyed(
                "Open Source Directory", "D", lambda: on_open(0)
            )
        if destination_local:
            if source_local:
                menu.addAction("Open Destination Directory").triggered.connect(
                    lambda _checked=False: on_open(2)
                )
            else:
                add_keyed(
                    "Open Destination Directory", "D", lambda: on_open(2)
                )
    enabled = [
        tool for tool in external_tools
        if getattr(tool, "enabled", True)
    ]
    directory_tools = [
        tool for tool in enabled if getattr(tool, "directories", False)
    ]
    if diff_enabled or directory_tools:
        menu.addSeparator()
    if diff_enabled:
        add_keyed(f"Open with {diff_name}", "1", on_diff)
    if directory_tools:
        source_menu = menu.addMenu("Open Source with ...")
        menu.bind_key("2", source_menu.menuAction())
        destination_menu = menu.addMenu("Open Destination with ...")
        menu.bind_key("3", destination_menu.menuAction())
        for tool in directory_tools:
            source_menu.addAction(tool.name).triggered.connect(
                lambda _checked=False, n=tool.name: on_tool(n, 0)
            )
            destination_menu.addAction(tool.name).triggered.connect(
                lambda _checked=False, n=tool.name: on_tool(n, 2)
            )
    menu.addSeparator()
    menu.addAction("Use as Source/Destination...").triggered.connect(
        lambda _checked=False: on_use_as_location()
    )
    menu.addSeparator()
    filter_menu = menu.addMenu("Exclude via Filter\tX")
    menu.bind_key("X", filter_menu.menuAction())
    for phrase in phrases_for(path, is_directory=True):
        filter_menu.addAction(phrase.label).triggered.connect(
            lambda _checked=False, p=phrase.pattern: on_filter(p)
        )
    delete_menu = menu.addMenu("Delete on Destination\tDel")
    menu.bind_key("Del", delete_menu.menuAction())
    for phrase in delete_phrases_for(path, is_directory=True):
        delete_menu.addAction(phrase.label).triggered.connect(
            lambda _checked=False, p=phrase.pattern: on_delete_filter(p)
        )
    delete_menu.addSeparator()
    delete_menu.addAction("Decision only (apply at sync)").triggered.connect(
        lambda _checked=False: on_delete_sync()
    )
    menu.addSeparator()
    undo_action = menu.addAction("Undo")
    undo_action.setEnabled(bool(can_undo))
    undo_action.triggered.connect(lambda _checked=False: on_undo())
    if explicit_decision is ChangeDecision.DELETE:
        menu.addAction("Remove Delete Decision").triggered.connect(
            lambda _checked=False: on_remove_delete()
        )
    elif explicit_decision is not ChangeDecision.EXCLUDE:
        if not decidable:
            exclude_action = menu.addAction("Exclude Folder\tSpace")
            exclude_action.setEnabled(False)
            exclude_action.setToolTip(
                "Unchanged folders have nothing to synchronize. Use "
                "Exclude via Filter to keep them out of future comparisons."
            )
        else:
            add_keyed("Exclude Folder", "Space", on_exclude)
    menu.addSeparator()
    menu.addAction(
        "Collapse Folder" if expanded else "Expand Folder"
    ).triggered.connect(lambda _checked=False: on_fold())
    add_keyed("Collapse All Folders", "C", on_collapse_all)
    add_keyed("Expand All Folders", "E", on_expand_all)
    return menu


class OverviewPane(QWidget):
    """A compact overview of the comparison, in the style of FreeFileSync."""

    folder_activated = Signal(str)
    # A folder the user excluded or restored, and the rsync rule they picked.
    exclusion_requested = Signal(str)
    restore_requested = Signal(str)
    filter_requested = Signal(str, str)
    use_as_location_requested = Signal(str)
    open_directory_requested = Signal(int, str)
    diff_requested = Signal(str)
    tool_requested = Signal(str, str, int)
    delete_filter_requested = Signal(str, str)
    delete_requested = Signal(str)
    undo_requested = Signal()
    reset_decision_requested = Signal(str)

    def __init__(self, parent: object | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("overview-pane")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(4)

        self.model = OverviewModel(self)
        # Lookups supplied by the main window for the folder menu (C39).
        self.pane_local_lookup = None
        self.external_tools_lookup = None
        self.diff_tool_lookup = None
        self.can_undo_lookup = None
        self.explicit_decision_lookup = None
        self.decidable_lookup = None
        self._hidden_column_widths: dict[int, int] = {}
        self._fitting_columns = False
        self._rebuilding_expansion = False
        self._last_sort_section = OverviewModel.SHARE
        self.tree = OverviewTree()
        self.tree.setObjectName("overview-tree")
        # The item column takes the free space but can still be dragged.
        self.tree.setHeader(
            _StretchableHeader(
                Qt.Orientation.Horizontal, self.tree, stretch_section=OverviewModel.FOLDER
            )
        )
        self.tree.setModel(self.model)
        self.tree.setUniformRowHeights(True)
        self.tree.setHeaderHidden(False)
        self.tree.setSortingEnabled(True)
        self.tree.setIndentation(20)
        self.tree.setItemDelegateForColumn(
            OverviewModel.SHARE, OverviewBarDelegate(self.tree)
        )
        self.tree.setItemDelegateForColumn(
            OverviewModel.SIZE, OverviewSizeDelegate(self.tree)
        )
        self.tree.setItemDelegateForColumn(
            OverviewModel.DELTA, OverviewSizeDelegate(self.tree)
        )
        self.tree.header().setSortIndicatorShown(True)
        self.tree.header().setSectionsClickable(True)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setFixedHeight(_header_height(self.tree))
        for section in range(OverviewModel.COLUMN_COUNT):
            self.tree.header().setSectionResizeMode(
                section, QHeaderView.ResizeMode.Interactive
            )
        self.tree.header().resizeSection(OverviewModel.FOLDER, 260)
        self.tree.header().resizeSection(OverviewModel.SHARE, 96)
        self.tree.header().resizeSection(OverviewModel.ITEMS, 64)
        self.tree.header().resizeSection(OverviewModel.SIZE, 84)
        self.tree.header().resizeSection(OverviewModel.DELTA, 96)
        header = self.tree.header()
        header.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        header.customContextMenuRequested.connect(
            lambda point: self._show_header_menu(header.mapToGlobal(point))
        )
        header.sectionResized.connect(
            lambda *_a: None if self._fitting_columns else self.fit_columns()
        )
        header.geometriesChanged.connect(
            lambda: None if self._fitting_columns else self.fit_columns()
        )
        header.sectionClicked.connect(self._on_header_section_clicked)
        self.tree.expanded.connect(self._on_tree_expanded)
        self.tree.collapsed.connect(self._on_tree_collapsed)
        self.tree.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout.addWidget(self.tree, 1)
        self.statistics = StatisticsBar(self)
        layout.addWidget(self.statistics, 0)

        # Share is the default order; its header carries the indicator.
        self.tree.sortByColumn(OverviewModel.SHARE, Qt.SortOrder.DescendingOrder)
        self.tree.folder_jump_requested.connect(self.folder_activated.emit)
        # The same filtering as in the comparison list: the space bar exclusiones
        # the selected folder, the context menu filters it with an rsync
        # pattern.
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._show_context_menu)
        self.tree.installEventFilter(self)

    # ------------------------------------------------------------------
    # Hiding and filtering, the way the comparison list does it
    # ------------------------------------------------------------------
    def fit_columns(self) -> None:
        """Fit the flexible column to the viewport (Qt fitColumns)."""
        if getattr(self, "_fitting_columns", False):
            return
        header = self.tree.header()
        flexible = -1
        if not header.isSectionHidden(OverviewModel.FOLDER):
            flexible = OverviewModel.FOLDER
        else:
            for column in range(OverviewModel.COLUMN_COUNT - 1, -1, -1):
                if not header.isSectionHidden(column):
                    flexible = column
                    break
        if flexible < 0:
            return
        self._fitting_columns = True
        try:
            stretchable = isinstance(header, _StretchableHeader)
            if stretchable:
                header._stretch_section = flexible
                header._user_resized = False
                header._grow()
            else:
                fixed = sum(
                    header.sectionSize(column)
                    for column in range(OverviewModel.COLUMN_COUNT)
                    if column != flexible and not header.isSectionHidden(column)
                )
                width = max(
                    header.minimumSectionSize(),
                    self.tree.viewport().width() - fixed,
                )
                header.resizeSection(flexible, width)
        finally:
            self._fitting_columns = False

    def _show_header_menu(self, position) -> None:
        header = self.tree.header()
        menu = QMenu(header)
        for column, title in enumerate(OverviewModel.HEADERS):
            action = menu.addAction(title)
            action.setCheckable(True)
            action.setChecked(not header.isSectionHidden(column))

            def toggled(checked, column=column):
                if not checked:
                    self._hidden_column_widths[column] = header.sectionSize(column)
                    header.setSectionHidden(column, True)
                else:
                    header.setSectionHidden(column, False)
                    width = self._hidden_column_widths.pop(column, 0)
                    if width > 0:
                        self._fitting_columns = True
                        header.resizeSection(column, width)
                        self._fitting_columns = False
                self.fit_columns()

            action.toggled.connect(toggled)
        menu.exec(position)

    def _on_header_section_clicked(self, section: int) -> None:
        if section == OverviewModel.DELTA and self._last_sort_section != OverviewModel.DELTA:
            self.tree.header().setSortIndicator(
                OverviewModel.DELTA, Qt.SortOrder.DescendingOrder
            )
        self._last_sort_section = section

    def _on_tree_expanded(self, index) -> None:
        if self._rebuilding_expansion or not index.isValid():
            return
        node = index.internalPointer()
        if node is None:
            return
        if node.path:
            self.model.set_expanded(node.path, True)
        column = self.tree.header().sortIndicatorSection()
        if column >= 0:
            self.model.sort_subtree(index)

    def _on_tree_collapsed(self, index) -> None:
        if self._rebuilding_expansion or not index.isValid():
            return
        node = index.internalPointer()
        if node is not None and node.path:
            self.model.set_expanded(node.path, False)

    def eventFilter(self, watched: object, event: object) -> bool:  # noqa: N802
        if (
            watched is self.tree
            and getattr(event, "type", lambda: None)() == QEvent.Type.KeyPress
        ):
            key = getattr(event, "key", lambda: None)()
            index = self.tree.currentIndex()
            if key == Qt.Key.Key_Space:
                if index.isValid():
                    node: OverviewNode = index.internalPointer()
                    if node.path and not node.is_total:
                        self.exclusion_requested.emit(node.path)
                        return True
            elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if index.isValid():
                    node = index.internalPointer()
                    if node is not None and node.path and not node.is_total:
                        rect = self.tree.visualRect(index)
                        self._show_context_menu(
                            self.tree.viewport().mapFromGlobal(
                                self.tree.viewport().mapToGlobal(rect.center())
                            ),
                            index=index,
                        )
                        return True
        return super().eventFilter(watched, event)  # type: ignore[arg-type]

    def _show_context_menu(self, point: object, index=None) -> None:
        if index is None:
            index = self.tree.indexAt(point)
        if not index.isValid():
            return
        node: OverviewNode = index.internalPointer()
        if not node.path or node.is_total:
            return
        path = node.path
        from PySide6.QtWidgets import QApplication as _App

        def located(pane: int) -> bool:
            lookup = getattr(self, "pane_local_lookup", None)
            return True if lookup is None else bool(lookup(pane))

        tools_lookup = getattr(self, "external_tools_lookup", None)
        try:
            tools = list(tools_lookup() or []) if tools_lookup else []
        except Exception:  # noqa: BLE001 - a broken lookup must not break the menu
            tools = []
        can_undo_lookup = getattr(self, "can_undo_lookup", None)
        explicit_lookup = getattr(self, "explicit_decision_lookup", None)
        decidable_lookup = getattr(self, "decidable_lookup", None)
        try:
            explicit = explicit_lookup(path) if explicit_lookup else None
        except Exception:  # noqa: BLE001
            explicit = None
        diff_lookup = getattr(self, "diff_tool_lookup", None)
        try:
            diff_tool = diff_lookup() if diff_lookup else None
        except Exception:  # noqa: BLE001 - a broken lookup must not break the menu
            diff_tool = None
        menu = build_overview_folder_menu(
            self.tree,
            path,
            source_local=located(0),
            destination_local=located(2),
            external_tools=tools,
            diff_name=(getattr(diff_tool, "name", "") or "Diff Tool")
            if diff_tool is not None
            else "Diff Tool",
            diff_enabled=bool(getattr(diff_tool, "enabled", True)),
            can_undo=bool(can_undo_lookup() if can_undo_lookup else False),
            explicit_decision=explicit,
            decidable=bool(decidable_lookup(path))
            if decidable_lookup
            else True,
            expanded=self.tree.isExpanded(index),
            on_copy=lambda text: _App.clipboard().setText(text),
            on_open=lambda pane: self.open_directory_requested.emit(pane, path),
            on_diff=lambda: self.diff_requested.emit(path),
            on_tool=lambda name, pane: self.tool_requested.emit(
                name, path, pane
            ),
            on_use_as_location=lambda: self.use_as_location_requested.emit(path),
            on_filter=lambda pattern: self.filter_requested.emit(pattern, path),
            on_delete_filter=lambda pattern: self.delete_filter_requested.emit(
                pattern, path
            ),
            on_delete_sync=lambda: self.delete_requested.emit(path),
            on_undo=lambda: self.undo_requested.emit(),
            on_exclude=lambda: self.exclusion_requested.emit(path),
            on_remove_delete=lambda: self.reset_decision_requested.emit(path),
            on_fold=lambda i=index: self.tree.setExpanded(
                i, not self.tree.isExpanded(i)
            ),
            on_collapse_all=lambda: self.tree.collapseAll(),
            on_expand_all=lambda: self.tree.expandAll(),
        )
        menu.exec(self.tree.viewport().mapToGlobal(point))

    def refresh_action_colours(self) -> None:
        """Repaint the statistics strip after the action colours changed."""
        self.statistics.refresh_colours()

    def set_statistics(self, summary: object | None, *, estimate: bool = False) -> None:
        """Show the selected amounts below the overview."""
        self.statistics.set_summary(summary, estimate=estimate)
        if summary is None:
            self.model.set_change_size(None)
            return
        change = (
            int(getattr(summary, "created_size", 0))
            - int(getattr(summary, "deleted_size", 0))
            + int(getattr(summary, "updated_delta", 0))
        )
        self.model.set_change_size(change)

    def column_widths(self) -> list[int]:
        """The current widths of the five overview columns."""
        header = self.tree.header()
        return [
            header.sectionSize(column)
            for column in range(OverviewModel.COLUMN_COUNT)
        ]

    def set_column_widths(self, widths: list[int]) -> None:
        """Restore saved column widths; the item column still refits."""
        if not widths:
            return
        header = self.tree.header()
        stretchable = isinstance(header, _StretchableHeader)
        if stretchable:
            header._auto_resizing = True
        try:
            for column, width in enumerate(widths[: OverviewModel.COLUMN_COUNT]):
                if width > 0:
                    header.resizeSection(column, width)
        finally:
            if stretchable:
                header._auto_resizing = False
        if stretchable:
            header._grow()

    def set_changes(self, changes: list[Change], root_name: str = "") -> None:
        header = self.tree.header()
        column = header.sortIndicatorSection()
        order = header.sortIndicatorOrder()
        if column < 0:
            column = OverviewModel.SHARE
            order = Qt.SortOrder.DescendingOrder
        self.model.set_changes(changes, root_name)
        self._rebuilding_expansion = True
        try:
            self.tree.sortByColumn(column, order)
        finally:
            self._rebuilding_expansion = False
        total = self.model.index(0, 0)
        if total.isValid():
            self.tree.expand(total)

    def set_paths(self, paths: list[str], root_name: str = "") -> None:
        """Build the folder tree of a new comparison once."""
        self.model.set_paths(paths, root_name)
        total = self.model.index(0, 0)
        if total.isValid():
            self._rebuilding_expansion = True
            try:
                self.tree.expand(total)
            finally:
                self._rebuilding_expansion = False

    def set_aggregates(
        self, aggregates: dict[str, tuple[int, int, int]], root_name: str = ""
    ) -> None:
        """Apply totals collected by the comparison model's filter pass."""
        self.model.set_aggregates(aggregates, root_name)
        total = self.model.index(0, 0)
        if total.isValid():
            self._rebuilding_expansion = True
            try:
                self.tree.expand(total)
            finally:
                self._rebuilding_expansion = False
