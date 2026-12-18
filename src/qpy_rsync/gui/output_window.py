"""The modeless rsync output tail and log viewer window (C31, C35)."""

from __future__ import annotations

import os
import re

from PySide6.QtCore import QEvent, QTimer, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QKeySequence,
    QShortcut,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollBar,
    QSizePolicy,
    QStyle,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from qpy_rsync.backend.rsync_command import ITEM_SEPARATOR
from qpy_rsync.backend.sync_progress import is_rsync_backup_line, parse_sync_progress
from qpy_rsync.backend.tree_basis import parse_tree_basis_line
from qpy_rsync.core.changes import ChangeAction
from qpy_rsync.core.search_patterns import compile_glob, compile_regex

from .action_colours import current_colours
from .dialog_state import apply_saved_dialog_size
from .icons import search_next_icon, search_previous_icon
from .window_hints import apply_close_only_hints

DEFAULT_ACTION_COLOURS = ("#208020", "#eab308", "#7c3aed", "#ef4444", "#a05020")
MAX_DOCUMENT_BLOCKS = 10000
MAX_VIEWER_LINES = 8000
MAX_POLL_LINES = 4000
MAX_LIVE_BURST = 2000
MAX_VIEWER_BYTES = 16 * 1024 * 1024

_JOURNAL_STAMP = re.compile(
    r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)?\s+"
)


def viewer_display_line(raw_line: str) -> str:
    """One existing-log line in display form (timestamp dropped, itemized readable)."""
    line = raw_line
    if len(line) > 11 and line[4] == "-" and line[7] == "-" and line[10] == "T":
        if all(line[index].isdigit() for index in (0, 1, 2, 3, 5, 6, 8, 9)):
            space = line.find(" ")
            if space > 10:
                line = line[space + 1 :]
        else:
            line = _JOURNAL_STAMP.sub("", line, count=1)
    elif _JOURNAL_STAMP.match(line):
        line = _JOURNAL_STAMP.sub("", line, count=1)
    line = line.strip()
    if ITEM_SEPARATOR not in line:
        return line
    fields = line.split(ITEM_SEPARATOR)
    if len(fields) != 4:
        return line
    code = fields[0].strip()
    if len(code) > 11 and code[-12] == ")":
        code = code[-11:]
    return code + " " + fields[3]


def is_entry_start(line: str) -> bool:
    return (
        line.startswith("$ ")
        or line.startswith("[qt-rsync:")
        or line.startswith("[qpy-rsync:")
        or line.startswith("=====")
    )


class RsyncOutputWindow(QDialog):
    """Modeless live tail window, reused as the journal/rsync log viewer."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("rsync output")
        self.setModal(False)
        apply_close_only_hints(self)
        apply_saved_dialog_size(self, "log-viewer", (900, 540))
        if parent is not None:
            frame = parent.window().frameGeometry()
            self.move(
                frame.center().x() - self.width() // 2,
                frame.center().y() - self.height() // 2,
            )
        self._mode = "tail"
        self._base_title = ""
        self._log_path = ""
        self._log_offset = 0
        self._entry_blocks: list[int] = []
        self._entry_blocks_stale = False
        self._search_text = ""
        self._search_matches: list[tuple[int, int]] = []
        self._search_position = -1
        self._live_lines: list[str] = []
        self._action_colours = list(DEFAULT_ACTION_COLOURS)
        self._apply_current_colours()

        layout = QVBoxLayout(self)
        # Search row, mirroring the main window's search field.
        search_row = QHBoxLayout()
        self.search_previous_button = QToolButton(self)
        self.search_previous_button.setIcon(search_previous_icon())
        self.search_previous_button.setAccessibleName(
            "Previous log search match"
        )
        self.search_previous_button.setToolTip(
            "Previous match (Ctrl+Shift+G)"
        )
        self.search_previous_button.hide()
        self.search_previous_button.clicked.connect(self.find_previous)
        search_row.addWidget(self.search_previous_button)
        self.search_next_button = QToolButton(self)
        self.search_next_button.setIcon(search_next_icon())
        self.search_next_button.setAccessibleName("Next log search match")
        self.search_next_button.setToolTip("Next match (Ctrl+G)")
        self.search_next_button.hide()
        self.search_next_button.clicked.connect(self.find_next)
        search_row.addWidget(self.search_next_button)
        self.search_edit = QLineEdit(self)
        self.search_edit.setObjectName("log-search-edit")
        self.search_edit.installEventFilter(self)
        self.search_edit.setPlaceholderText("Search the log...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumWidth(120)
        self.search_edit.setToolTip(
            "Find text in the log, as plain text or a shell pattern "
            "(* ? [ ]); with “Use regular expressions in search” on "
            "(Settings → General) it is a case-insensitive regular "
            "expression. Enter jumps to the next match, Shift+Enter to "
            "the previous one, Ctrl+G repeats it from anywhere.\n\n"
            "Shortcut: Ctrl+F"
        )
        search_row.addWidget(self.search_edit, 1)
        self.search_status = QLabel(self)
        self.search_status.setObjectName("log-search-status")
        self.search_status.setToolTip("Search matches in the log")
        self.search_status.setMinimumWidth(52)
        self.search_status.hide()
        search_row.addWidget(self.search_status)
        layout.addLayout(search_row)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(250)
        self._search_timer.timeout.connect(self._search_timed_out)
        self.search_edit.textChanged.connect(
            lambda _text: self._search_timer.start()
        )
        self.search_edit.returnPressed.connect(self.find_next)
        QShortcut(QKeySequence("Ctrl+F"), self, activated=self.focus_search)
        QShortcut(QKeySequence("Ctrl+G"), self, activated=self.find_next)
        QShortcut(
            QKeySequence("Ctrl+Shift+G"), self, activated=self.find_previous
        )

        self.view = QPlainTextEdit(self)
        self.view.setObjectName("rsync-output-view")
        self.view.setReadOnly(True)
        self.view.setMaximumBlockCount(MAX_DOCUMENT_BLOCKS)
        self.view.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.view.setFont(
            QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        )
        layout.addWidget(self.view, 1)

        self._scroll_timer = QTimer(self)
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.timeout.connect(self._scroll_to_bottom_if_following)
        self._follow_scroll_pending = False
        self._adjusting_follow_scroll = False
        vertical = self.view.verticalScrollBar()
        vertical.rangeChanged.connect(self._on_scroll_range_changed)
        vertical.valueChanged.connect(self._on_scroll_value_changed)
        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.setInterval(0)
        self._flush_timer.timeout.connect(self._flush_live_batch)

        bottom = QHBoxLayout()
        self.status = QLabel(self)
        self.status.setObjectName("rsync-output-status")
        # A long log path must not widen the window past its saved size.
        self.status.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        bottom.addWidget(self.status, 1)
        self.nav_start = self._nav_button(
            "log-viewer-start",
            "Jump to the beginning of the log",
            QStyle.StandardPixmap.SP_MediaSkipBackward,
            self.jump_to_first,
        )
        self.nav_prev = self._nav_button(
            "log-viewer-prev-entry",
            "Jump to the previous entry",
            QStyle.StandardPixmap.SP_ArrowUp,
            lambda: self.jump_entry(-1),
        )
        self.nav_next = self._nav_button(
            "log-viewer-next-entry",
            "Jump to the next entry",
            QStyle.StandardPixmap.SP_ArrowDown,
            lambda: self.jump_entry(1),
        )
        self.nav_end = self._nav_button(
            "log-viewer-end",
            "Jump to the end of the log",
            QStyle.StandardPixmap.SP_MediaSkipForward,
            self.jump_to_last,
        )
        for button in (
            self.nav_start,
            self.nav_prev,
            self.nav_next,
            self.nav_end,
        ):
            bottom.addWidget(button)
        self.reload_button = QPushButton("Reload", self)
        self.reload_button.setObjectName("log-viewer-reload")
        self.reload_button.setToolTip(
            "Reload the log file from disk. New lines also arrive "
            "automatically while this viewer is open."
        )
        self.reload_button.setVisible(False)
        self.reload_button.clicked.connect(self.reload_log_file)
        bottom.addWidget(self.reload_button)
        self._tail_timer = QTimer(self)
        self._tail_timer.setInterval(750)
        self._tail_timer.timeout.connect(self.append_new_log_data)
        self.follow_checkbox = QCheckBox("Follow tail", self)
        self.follow_checkbox.setObjectName("rsync-output-follow")
        self.follow_checkbox.setChecked(True)
        self.follow_checkbox.setToolTip(
            "Keep the newest output at the bottom. Uncheck or scroll up to "
            "read earlier output while the run continues."
        )
        self.follow_checkbox.toggled.connect(
            lambda on: self._scroll_to_bottom_if_following() if on else None
        )
        bottom.addWidget(self.follow_checkbox)
        clear_button = QPushButton("Clear", self)
        clear_button.setObjectName("rsync-output-clear")
        clear_button.clicked.connect(self._clear)
        bottom.addWidget(clear_button)
        copy_button = QPushButton("Copy all", self)
        copy_button.setObjectName("rsync-output-copy")
        copy_button.clicked.connect(
            lambda: QApplication.clipboard().setText(self.view.toPlainText())
        )
        bottom.addWidget(copy_button)
        close_button = QPushButton("Close", self)
        close_button.setObjectName("rsync-output-close")
        close_button.clicked.connect(self.close)
        bottom.addWidget(close_button)
        layout.addLayout(bottom)

    def _nav_button(self, name, tip, icon, slot):
        button = QToolButton(self)
        button.setObjectName(name)
        button.setAccessibleName(tip)
        button.setToolTip(tip)
        button.setAutoRaise(True)
        button.setIcon(self.style().standardIcon(icon))
        button.setVisible(False)
        button.clicked.connect(slot)
        return button

    def _apply_current_colours(self) -> None:
        colours = current_colours()
        mapping = (
            ChangeAction.CREATE,
            ChangeAction.UPDATE_CONTENT,
            ChangeAction.UPDATE_METADATA,
            ChangeAction.DELETE,
            ChangeAction.DESTINATION_ONLY,
        )
        values = []
        for action, default in zip(mapping, DEFAULT_ACTION_COLOURS):
            value = colours.get(action)
            values.append(value if value else default)
        self._action_colours = values

    def set_action_colours(self, _colours: object = None) -> None:
        self._apply_current_colours()

    # ------------------------------------------------------------------
    # Modes
    # ------------------------------------------------------------------
    def begin_run(self, title: str, command_line: str = "") -> None:
        self._mode = "tail"
        self._tail_timer.stop()
        self._log_path = ""
        self._log_offset = 0
        self._entry_blocks.clear()
        for button in (
            self.nav_start,
            self.nav_prev,
            self.nav_next,
            self.nav_end,
        ):
            button.setVisible(True)
        self.reload_button.setVisible(False)
        self.follow_checkbox.setVisible(True)
        self._base_title = title
        self.setWindowTitle(f"rsync output — {title}")
        self.view.clear()
        self.follow_checkbox.setChecked(True)
        self.status.setText("Running…")
        if command_line:
            self.append_line("$ " + command_line)
        self._reset_stale_window_state()
        self.show()
        self.raise_()
        self.activateWindow()

    def show_log_file(self, title: str, path: str) -> None:
        self._mode = "viewer"
        self._base_title = title
        self._log_path = path
        self.setWindowTitle(f"Log viewer — {title}")
        self.follow_checkbox.setVisible(True)
        self.follow_checkbox.setChecked(False)
        self.reload_button.setVisible(True)
        for button in (
            self.nav_start,
            self.nav_prev,
            self.nav_next,
            self.nav_end,
        ):
            button.setVisible(True)
        self.load_log_file()
        self._tail_timer.start()
        self._reset_stale_window_state()
        self.show()
        self.raise_()
        self.activateWindow()

    def _reset_stale_window_state(self) -> None:
        if not self.isVisible() and (
            self.windowState()
            & (
                Qt.WindowState.WindowMaximized
                | Qt.WindowState.WindowMinimized
            )
        ):
            normal = self.normalGeometry().size()
            self.setWindowState(Qt.WindowState.WindowNoState)
            if not normal.isEmpty():
                self.resize(normal)

    def is_viewer_mode(self) -> bool:
        return self._mode == "viewer"

    # ------------------------------------------------------------------
    # File viewing
    # ------------------------------------------------------------------
    def load_log_file(self) -> None:
        self.view.clear()
        self._entry_blocks.clear()
        self._log_offset = 0
        try:
            with open(self._log_path, "rb") as handle:
                size = os.fstat(handle.fileno()).st_size
                truncated = size > MAX_VIEWER_BYTES
                if truncated:
                    handle.seek(size - MAX_VIEWER_BYTES)
                raw = handle.read()
                self._log_offset = handle.tell()
        except OSError:
            self.status.setText(f"Could not open {self._log_path}")
            return
        content = raw.decode("utf-8", errors="replace")
        content = content.replace("\r\n", "\n").replace("\r", "\n")
        lines = content.split("\n")
        while lines and not lines[-1].strip():
            lines.pop()
        first_wanted = 1 if truncated and lines else 0
        keep_from = max(first_wanted, len(lines) - MAX_VIEWER_LINES)
        line_truncated = keep_from > first_wanted
        display = [viewer_display_line(line) for line in lines[keep_from:]]
        self.append_lines(display)
        if truncated or line_truncated:
            self.status.setText(
                f"{self._log_path} (showing the last {len(display)} lines)"
            )
        else:
            self.status.setText(self._log_path)
        self.jump_to_last()

    def reload_log_file(self) -> None:
        if self._mode != "viewer":
            return
        block = -1 if self.follow_tail() else self.view.textCursor().blockNumber()
        self.load_log_file()
        if block >= 0:
            self.jump_to_block(block)

    def append_new_log_data(self) -> None:
        if self._mode != "viewer" or not self._log_path:
            return
        try:
            size = os.path.getsize(self._log_path)
        except OSError:
            return
        if size < self._log_offset:
            self.reload_log_file()
            return
        if size == self._log_offset:
            return
        try:
            with open(self._log_path, "rb") as handle:
                handle.seek(self._log_offset)
                chunk = handle.read()
        except OSError:
            return
        last_newline = chunk.rfind(b"\n")
        if last_newline < 0:
            return
        consumed = last_newline + 1
        self._log_offset += consumed
        content = chunk[:consumed].decode("utf-8", errors="replace")
        content = content.replace("\r\n", "\n").replace("\r", "\n")
        lines = content.split("\n")[:-1]
        skip = max(0, len(lines) - MAX_POLL_LINES)
        display: list[str] = []
        if skip > 0:
            display.append(f"--- skipped {skip} line(s) ---")
        display.extend(viewer_display_line(line) for line in lines[skip:])
        self.append_lines(display)

    # ------------------------------------------------------------------
    # Live output
    # ------------------------------------------------------------------
    def append_line(self, line: str) -> None:
        self.append_lines([line])

    def append_live_raw(self, line: str) -> None:
        """Queue one raw rsync line; painted once per spool tick."""
        self._live_lines.append(viewer_display_line(line.strip()))
        if not self._flush_timer.isActive():
            self._flush_timer.start()

    def append_live_lines(self, lines: list[str]) -> None:
        for line in lines:
            cleaned = line.strip()
            if cleaned:
                self._live_lines.append(viewer_display_line(cleaned))
        if not self._flush_timer.isActive():
            self._flush_timer.start()

    def _flush_live_batch(self) -> None:
        if not self._live_lines:
            return
        lines = self._live_lines
        self._live_lines = []
        if len(lines) > MAX_LIVE_BURST:
            skipped = len(lines) - MAX_LIVE_BURST
            lines = [f"--- skipped {skipped} line(s) ---"] + lines[-MAX_LIVE_BURST:]
        self.append_lines(lines)

    def append_lines(self, lines: list[str]) -> None:
        if not lines:
            return
        if self._mode == "tail" and len(lines) > MAX_LIVE_BURST:
            skipped = len(lines) - MAX_LIVE_BURST
            lines = [f"--- skipped {skipped} line(s) ---"] + lines[-MAX_LIVE_BURST:]
        document = self.view.document()
        blocks_before = document.blockCount()
        bar = self.view.verticalScrollBar()
        was_at_bottom = (
            bar is None
            or bar.maximum() == 0
            or bar.value() >= bar.maximum() - 1
        )
        self.view.setUpdatesEnabled(False)
        try:
            last_progress = (
                not document.isEmpty()
                and parse_sync_progress(document.lastBlock().text()) is not None
            )
            # Count new blocks and drop excess from the front in one operation.
            new_blocks = 0
            progress_state = last_progress
            for line in lines:
                progress = parse_sync_progress(line) is not None
                if not (progress and progress_state):
                    new_blocks += 1
                progress_state = progress
            excess = document.blockCount() + new_blocks - MAX_DOCUMENT_BLOCKS
            if excess > 0:
                drop_to = min(excess, document.blockCount() - 1)
                if drop_to > 0:
                    block = document.findBlockByNumber(drop_to)
                    drop = QTextCursor(document)
                    drop.movePosition(QTextCursor.MoveOperation.Start)
                    drop.setPosition(block.position(), QTextCursor.MoveMode.KeepAnchor)
                    drop.removeSelectedText()
                    self._entry_blocks_stale = True
                    last_progress = (
                        not document.isEmpty()
                        and parse_sync_progress(document.lastBlock().text())
                        is not None
                    )
            cursor = QTextCursor(document)
            cursor.movePosition(QTextCursor.MoveOperation.End)
            for line in lines:
                if document.isEmpty() and not line:
                    continue
                progress = parse_sync_progress(line) is not None
                fmt = self._format_for_line(line)
                if progress and last_progress:
                    last = document.lastBlock()
                    replace = QTextCursor(document)
                    replace.setPosition(last.position())
                    replace.setPosition(
                        last.position() + len(last.text()),
                        QTextCursor.MoveMode.KeepAnchor,
                    )
                    replace.insertText(line, fmt)
                    cursor.movePosition(QTextCursor.MoveOperation.End)
                else:
                    if not document.isEmpty():
                        cursor.insertBlock()
                    cursor.insertText(line, fmt)
                last_progress = progress
        finally:
            self.view.setUpdatesEnabled(True)
        if self._entry_blocks_stale:
            self._rebuild_entry_blocks()
        else:
            self._rebuild_entry_blocks_from(max(0, blocks_before - 1))
        if self.search_edit.text().strip():
            self._search_timer.start()
        if self.follow_tail() and was_at_bottom:
            self._follow_scroll_pending = True
            self._scroll_timer.start()
        else:
            self._follow_scroll_pending = False

    def finish_run(self, status: str) -> None:
        self.status.setText(status)
        self.setWindowTitle(
            f"rsync output — {self._base_title} (finished)"
        )
        if not self.view.document().isEmpty():
            self.append_line(f"--- {status} ---")

    def text(self) -> str:
        return self.view.toPlainText()

    def follow_tail(self) -> bool:
        return self.follow_checkbox.isChecked()

    def _format_for_line(self, line: str) -> QTextCharFormat:
        fmt = QTextCharFormat()
        base = self.view.palette().color(self.view.palette().ColorRole.Text)
        fmt.setForeground(base)
        if is_entry_start(line) or line.startswith("$ "):
            fmt.setForeground(QColor("#D97706"))
            fmt.setFontWeight(QFont.Weight.Bold)
            return fmt
        palette_base = self.view.palette().color(
            self.view.palette().ColorRole.Base
        )
        dark = (
            palette_base.red() * 299
            + palette_base.green() * 587
            + palette_base.blue() * 114
        ) // 255 < 128
        if is_rsync_backup_line(line):
            fmt.setForeground(QColor("#F472B6" if dark else "#DB2777"))
            return fmt
        if (
            line.startswith("found tree basis:")
            or line.startswith("verified tree basis:")
        ) and parse_tree_basis_line(line) is not None:
            fmt.setForeground(QColor("#60A5FA" if dark else "#2563EB"))
            return fmt
        if parse_sync_progress(line) is not None:
            fmt.setForeground(QColor("#9CA3AF" if dark else "#6B7280"))
            fmt.setFontItalic(True)
            return fmt
        split = line.find(" ")
        if split > 0:
            code = line[:split]
            if code == "*deleting":
                fmt.setForeground(QColor(self._action_colours[3]))
                return fmt
            if len(code) >= 11:
                attrs = code[2:11]
                if "+" in attrs:
                    fmt.setForeground(QColor(self._action_colours[0]))
                    return fmt
                if code[0] in "><ch":
                    fmt.setForeground(QColor(self._action_colours[1]))
                    return fmt
                fmt.setForeground(QColor(self._action_colours[2]))
                return fmt
        lowered = line.lower()
        if any(
            word in lowered
            for word in ("fail", "error", "cancel", "mismatch")
        ):
            fmt.setForeground(QColor("#DC2626"))
        elif any(word in lowered for word in ("complete", "matched")):
            fmt.setForeground(QColor("#15803D"))
        elif "warning" in lowered:
            fmt.setForeground(QColor("#B45309"))
        return fmt

    # ------------------------------------------------------------------
    # Entry navigation
    # ------------------------------------------------------------------
    def _rebuild_entry_blocks(self) -> None:
        self._entry_blocks = []
        self._entry_blocks_stale = False
        document = self.view.document()
        for number in range(document.blockCount()):
            if is_entry_start(document.findBlockByNumber(number).text()):
                self._entry_blocks.append(number)

    def _rebuild_entry_blocks_from(self, first_block: int) -> None:
        while self._entry_blocks and self._entry_blocks[-1] >= first_block:
            self._entry_blocks.pop()
        self._entry_blocks_stale = False
        document = self.view.document()
        block = document.findBlockByNumber(first_block)
        while block.isValid():
            if is_entry_start(block.text()):
                self._entry_blocks.append(block.blockNumber())
            block = block.next()

    def jump_to_block(self, block_number: int) -> None:
        document = self.view.document()
        block = document.findBlockByNumber(block_number)
        if not block.isValid():
            return
        cursor = QTextCursor(block)
        cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        self.view.setTextCursor(cursor)
        bar = self.view.verticalScrollBar()
        if bar is not None:
            bar.setValue(block.firstLineNumber())

    def jump_to_first(self) -> None:
        self.jump_to_block(0)

    def jump_to_last(self) -> None:
        cursor = self.view.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.view.setTextCursor(cursor)
        bar = self.view.verticalScrollBar()
        if bar is not None:
            bar.setValue(bar.maximum())

    def jump_entry(self, direction: int) -> None:
        if self._entry_blocks_stale:
            self._rebuild_entry_blocks()
        if direction == 0 or not self._entry_blocks:
            return
        current = self.view.textCursor().blockNumber()
        target = -1
        if direction < 0:
            for entry in reversed(self._entry_blocks):
                if entry < current:
                    target = entry
                    break
        else:
            for entry in self._entry_blocks:
                if entry > current:
                    target = entry
                    break
        if target >= 0:
            self.jump_to_block(target)

    def _scroll_to_bottom_if_following(self) -> None:
        if not self.follow_tail():
            self._follow_scroll_pending = False
            return
        bar = self.view.verticalScrollBar()
        if bar is None:
            return
        self._adjusting_follow_scroll = True
        bar.setValue(bar.maximum())
        self._adjusting_follow_scroll = False

    def _on_scroll_range_changed(self, _minimum: int, maximum: int) -> None:
        # Qt can raise the range after the follow timer ran (the horizontal
        # scrollbar appearing shortens the viewport); keep the newest line
        # fully visible while a follow scroll is pending.
        if not self.follow_tail() or not self._follow_scroll_pending:
            return
        bar = self.view.verticalScrollBar()
        self._adjusting_follow_scroll = True
        bar.setValue(maximum)
        self._adjusting_follow_scroll = False

    def _on_scroll_value_changed(self, value: int) -> None:
        if self._adjusting_follow_scroll or not self._follow_scroll_pending:
            return
        bar = self.view.verticalScrollBar()
        if bar is not None and value < bar.maximum():
            self._follow_scroll_pending = False

    def _clear(self) -> None:
        self.view.clear()
        self._entry_blocks.clear()
        if self.search_edit.text().strip():
            self._search_timer.start()

    # ------------------------------------------------------------------
    # Search (mirrors the main window's search rules)
    # ------------------------------------------------------------------
    def _search_timed_out(self) -> None:
        self._refresh_search_matches()
        if self._search_matches:
            self._step_search(1)

    def focus_search(self) -> None:
        self.search_edit.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search_edit.selectAll()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.search_edit and event.type() == QEvent.Type.KeyPress:
            key = event.key()  # type: ignore[attr-defined]
            if key == Qt.Key.Key_Escape:
                self._search_timer.stop()
                self.search_edit.clear()
                self._search_matches.clear()
                self._search_position = -1
                self._refresh_search_matches()
                self.view.setFocus()
                return True
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:  # type: ignore[attr-defined]
                    self.find_previous()
                else:
                    self.find_next()
                return True
        return super().eventFilter(watched, event)

    def _refresh_search_matches(self) -> None:
        from qpy_rsync.storage.settings import app_settings

        text = self.search_edit.text()
        raw = text.strip()
        self._search_text = raw
        self._search_matches = []
        self._search_position = -1
        has_text = bool(raw)
        self.search_status.setVisible(has_text)
        if not has_text:
            self.search_status.clear()
            self.search_previous_button.hide()
            self.search_next_button.hide()
            self._update_search_highlights()
            return
        regex_mode = bool(app_settings().value("search/regex", False, type=bool))
        is_glob = any(character in raw for character in "*?[")
        if not regex_mode and not is_glob:
            needle = raw.casefold()
            document = self.view.document()
            block = document.begin()
            while block.isValid():
                haystack = block.text().casefold()
                start = 0
                while True:
                    found = haystack.find(needle, start)
                    if found < 0:
                        break
                    self._search_matches.append(
                        (block.position() + found, len(needle))
                    )
                    start = found + max(1, len(needle))
                block = block.next()
        else:
            expression = (
                compile_regex(raw) if regex_mode else compile_glob(raw)
            )
            if expression is not None:
                document = self.view.document()
                block = document.begin()
                while block.isValid():
                    for match in expression.finditer(block.text()):
                        if match.end() > match.start():
                            self._search_matches.append(
                                (
                                    block.position() + match.start(),
                                    match.end() - match.start(),
                                )
                            )
                    block = block.next()
        self.search_previous_button.setVisible(bool(self._search_matches))
        self.search_next_button.setVisible(bool(self._search_matches))
        self.search_status.setText(
            "no match"
            if not self._search_matches
            else f"0/{len(self._search_matches)}"
        )
        self._update_search_highlights()

    def _update_search_highlights(self) -> None:
        from PySide6.QtWidgets import QTextEdit

        selections = []
        document = self.view.document()
        active = (
            self._search_matches[self._search_position]
            if 0 <= self._search_position < len(self._search_matches)
            else None
        )
        for position, length in self._search_matches:
            selection = QTextEdit.ExtraSelection()
            cursor = QTextCursor(document)
            cursor.setPosition(position)
            cursor.setPosition(
                position + length, QTextCursor.MoveMode.KeepAnchor
            )
            selection.cursor = cursor
            fmt = QTextCharFormat()
            if (position, length) == active:
                fmt.setBackground(QColor("#F59E0B"))
            else:
                fmt.setBackground(QColor("#FDE68A"))
            selection.format = fmt
            selections.append(selection)
        self.view.setExtraSelections(selections)

    def _step_search(self, direction: int) -> None:
        matches = self._search_matches
        if not matches:
            if self._search_text:
                self._refresh_search_matches()
                matches = self._search_matches
            if not matches:
                return
        self._search_position = (
            self._search_position + direction
        ) % len(matches)
        position, length = matches[self._search_position]
        cursor = QTextCursor(self.view.document())
        # Anchor at the end, caret at the start: the match stays selected,
        # but scrolling centers on where the match begins.
        cursor.setPosition(position + length)
        cursor.setPosition(position, QTextCursor.MoveMode.KeepAnchor)
        self.view.setTextCursor(cursor)
        self.view.ensureCursorVisible()
        self._update_search_highlights()
        self.search_status.setText(
            f"{self._search_position + 1}/{len(matches)}"
        )

    def find_next(self) -> None:
        raw = self.search_edit.text().strip()
        if not raw:
            self.focus_search()
            return
        self._search_timer.stop()
        if raw != self._search_text or not self._search_matches:
            self._refresh_search_matches()
        self._step_search(1)

    def find_previous(self) -> None:
        raw = self.search_edit.text().strip()
        if not raw:
            self.focus_search()
            return
        self._search_timer.stop()
        if raw != self._search_text or not self._search_matches:
            self._refresh_search_matches()
        self._step_search(-1)
