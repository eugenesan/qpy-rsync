"""The modeless rsync output tail and log viewer window (C31, C35)."""

from __future__ import annotations

from datetime import datetime
import os
from pathlib import Path
import re
import time

from PySide6.QtCore import QEvent, QPoint, QSize, QTimer, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontDatabase,
    QKeySequence,
    QPalette,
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
    QMessageBox,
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
        or (line.startswith("[qt-rsync:") and ":finish]" not in line)
        or line.startswith("[qpy-rsync:")
        or line.startswith("=====")
    )


def _run_marker_token(label: str) -> str:
    return label.lower().replace(" ", "-").replace("(", "").replace(")", "")


def action_colour_list() -> list[str]:
    """Action colours in create/update/metadata/delete/destination order."""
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
    return values


def log_line_format(line: str, palette, action_colours) -> QTextCharFormat:
    """Shared line colouring for live output, log viewer and journal (C41)."""
    def action_colour(index: int) -> QColor:
        if index < 0 or index >= len(action_colours):
            if 0 <= index < len(DEFAULT_ACTION_COLOURS):
                return QColor(DEFAULT_ACTION_COLOURS[index])
            return QColor()
        value = action_colours[index]
        return QColor(value) if value else QColor()

    fmt = QTextCharFormat()
    fmt.setForeground(palette.color(QPalette.ColorRole.Text))

    def set_colour(colour: QColor) -> None:
        if colour.isValid():
            fmt.setForeground(colour)

    if (
        line.startswith("$ ")
        or line.startswith("[qt-rsync:")
        or line.startswith("[qpy-rsync:")
        or line.startswith("=====")
    ):
        set_colour(QColor("#D97706"))
        fmt.setFontWeight(QFont.Weight.Bold)
        return fmt
    base = palette.color(QPalette.ColorRole.Base)
    dark = (
        base.red() * 299 + base.green() * 587 + base.blue() * 114
    ) // 255 < 128
    if is_rsync_backup_line(line):
        set_colour(QColor("#F472B6" if dark else "#DB2777"))
        return fmt
    if (
        line.startswith("found tree basis:")
        or line.startswith("verified tree basis:")
    ) and parse_tree_basis_line(line) is not None:
        set_colour(QColor("#60A5FA" if dark else "#2563EB"))
        return fmt
    if parse_sync_progress(line) is not None and (
        "to-chk=" in line or "ir-chk=" in line
    ):
        set_colour(QColor("#9CA3AF" if dark else "#6B7280"))
        fmt.setFontItalic(True)
        return fmt
    lowered = line.lower()
    if any(
        f"{option}: supported" in lowered
        for option in (
            "--fuzzy-tree",
            "--fuzzy-tree-extended",
            "--fuzzy-tree-link",
        )
    ):
        set_colour(QColor("#15803D"))
        return fmt
    if (
        any(
            f"{option}: not supported" in lowered
            for option in (
                "--fuzzy-tree",
                "--fuzzy-tree-extended",
                "--fuzzy-tree-link",
            )
        )
        or "does not support tree-basis detection" in lowered
        or "lacks --fuzzy-tree" in lowered
        or "cannot be combined with filters" in lowered
        or "only has baseline --fuzzy-tree" in lowered
    ):
        set_colour(QColor("#B45309"))
        return fmt
    # Itemized lines reach the display as "<code> <path>".
    split = line.find(" ")
    if split > 0:
        code = line[:split]
        if code == "*deleting":
            set_colour(action_colour(3))
            return fmt
        if len(code) >= 11:
            attrs = code[2:11]
            if "+" in attrs:
                set_colour(action_colour(0))
                return fmt
            if code[0] in "><ch":
                set_colour(action_colour(1))
                return fmt
            set_colour(action_colour(2))
            return fmt
    if any(word in lowered for word in ("fail", "error", "cancel", "mismatch")):
        set_colour(QColor("#DC2626"))
    elif any(word in lowered for word in ("complete", "matched")):
        set_colour(QColor("#15803D"))
    elif "warning" in lowered:
        set_colour(QColor("#B45309"))
    return fmt


class RsyncOutputWindow(QDialog):
    """Modeless live tail window, reused as the journal/rsync log viewer.

    Embedded instances live in the main window's comparison stack instead
    of a top-level dialog and share the main window's search bar (C41).
    """

    closed = Signal()
    search_state_changed = Signal()

    def __init__(
        self, parent: QWidget | None = None, embedded: bool = False
    ) -> None:
        super().__init__(parent)
        self._embedded = bool(embedded)
        if self._embedded:
            self.setWindowFlags(Qt.WindowType.Widget)
        else:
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
        self._run_token = ""
        self._run_started: float | None = None
        self._log_path = ""
        self._log_offset = 0
        self._entry_blocks: list[int] = []
        self._entry_blocks_stale = False
        self._search_text = ""
        self._search_matches: list[tuple[int, int]] = []
        self._search_position = -1
        self._live_lines: list[str] = []
        self._retain_all = False
        self._discard_confirmed = False
        self._save_target: Path | None = None
        self._formatted_blocks: list[bool] = []
        self._formatting_visible = False
        self._format_cache: dict[str, QTextCharFormat] = {}
        self._action_colours = list(DEFAULT_ACTION_COLOURS)
        self._apply_current_colours()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(2)
        bar_height = max(22, self.fontMetrics().height() + 4)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(3)
        # Left: the log file name (full path in its tooltip) and the
        # disabled-logging note; the status text sits next to them.
        self.path_label = QLabel(self)
        self.path_label.setObjectName("rsync-output-path")
        self.path_label.setTextFormat(Qt.TextFormat.PlainText)
        self.path_label.hide()
        top.addWidget(self.path_label)
        self.log_disabled_label = QLabel("(rsync log disabled)", self)
        self.log_disabled_label.setObjectName("rsync-output-log-disabled")
        self.log_disabled_label.setTextFormat(Qt.TextFormat.PlainText)
        disabled_palette = self.log_disabled_label.palette()
        disabled_palette.setColor(
            QPalette.ColorRole.WindowText, QColor("#D97706")
        )
        self.log_disabled_label.setPalette(disabled_palette)
        self.log_disabled_label.setToolTip(
            "The raw rsync log is currently disabled. Enable logging and "
            "Log raw rsync output in Settings > Logging to keep it up to date."
        )
        self.log_disabled_label.hide()
        top.addWidget(self.log_disabled_label)
        self.status = QLabel(self)
        self.status.setObjectName("rsync-output-status")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        top.addWidget(self.status)
        top.addStretch(1)

        # Center: the standalone search field lives in the toolbar; the
        # docked viewer hides these widgets and uses the main search bar.
        self.search_previous_button = QToolButton(self)
        self.search_previous_button.setIcon(search_previous_icon())
        self.search_previous_button.setAccessibleName(
            "Previous log search match"
        )
        self.search_previous_button.setToolTip(
            "Previous match (Ctrl+Shift+G)"
        )
        self.search_previous_button.setIconSize(QSize(16, 16))
        self.search_previous_button.setFixedSize(bar_height, bar_height)
        self.search_previous_button.hide()
        self.search_previous_button.clicked.connect(self.find_previous)
        top.addWidget(self.search_previous_button)
        self.search_next_button = QToolButton(self)
        self.search_next_button.setIcon(search_next_icon())
        self.search_next_button.setAccessibleName("Next log search match")
        self.search_next_button.setToolTip("Next match (Ctrl+G)")
        self.search_next_button.setIconSize(QSize(16, 16))
        self.search_next_button.setFixedSize(bar_height, bar_height)
        self.search_next_button.hide()
        self.search_next_button.clicked.connect(self.find_next)
        top.addWidget(self.search_next_button)
        self.search_edit = QLineEdit(self)
        self.search_edit.setObjectName("log-search-edit")
        self.search_edit.installEventFilter(self)
        self.search_edit.setPlaceholderText("Search the log...")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setMinimumWidth(160)
        self.search_edit.setMaximumWidth(320)
        self.search_edit.setFixedHeight(bar_height)
        self.search_edit.setToolTip(
            "Find text in the log, as plain text or a shell pattern "
            "(* ? [ ]); with “Use regular expressions in search” on "
            "(Settings → General) it is a case-insensitive regular "
            "expression. Enter jumps to the next match, Shift+Enter to "
            "the previous one, Ctrl+G repeats it from anywhere.\n\n"
            "Shortcut: Ctrl+F"
        )
        top.addWidget(self.search_edit)
        self.search_status = QLabel(self)
        self.search_status.setObjectName("log-search-status")
        self.search_status.setToolTip("Search matches in the log")
        self.search_status.setMinimumWidth(52)
        self.search_status.hide()
        top.addWidget(self.search_status)
        top.addStretch(1)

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
            button.setIconSize(QSize(16, 16))
            button.setFixedSize(bar_height, bar_height)
            top.addWidget(button)
        top.addStretch(1)

        # Right: Follow before Reload, then Clear/Copy/Close.
        self.follow_checkbox = QCheckBox("Follow", self)
        self.follow_checkbox.setObjectName("rsync-output-follow")
        self.follow_checkbox.setChecked(True)
        self.follow_checkbox.setMaximumHeight(bar_height)
        self.follow_checkbox.setToolTip(
            "Keep the newest output at the bottom. Uncheck or scroll up to "
            "read earlier output while the run continues."
        )
        self.follow_checkbox.toggled.connect(
            lambda on: self._scroll_to_bottom_if_following() if on else None
        )
        top.addWidget(self.follow_checkbox)
        self.reload_button = QPushButton("Reload", self)
        self.reload_button.setObjectName("log-viewer-reload")
        self.reload_button.setFixedHeight(bar_height)
        self.reload_button.setToolTip(
            "Reload the log file from disk. New lines also arrive "
            "automatically while this viewer is open."
        )
        self.reload_button.setVisible(False)
        self.reload_button.clicked.connect(self.reload_log_file)
        top.addWidget(self.reload_button)
        self._tail_timer = QTimer(self)
        self._tail_timer.setInterval(750)
        self._tail_timer.timeout.connect(self.append_new_log_data)
        self.clear_button = QPushButton("Clear", self)
        self.clear_button.setObjectName("rsync-output-clear")
        self.clear_button.setFixedHeight(bar_height)
        self.clear_button.clicked.connect(self._clear)
        top.addWidget(self.clear_button)
        self.copy_button = QPushButton("Copy all", self)
        self.copy_button.setObjectName("rsync-output-copy")
        self.copy_button.setFixedHeight(bar_height)
        self.copy_button.clicked.connect(
            lambda: QApplication.clipboard().setText(self.view.toPlainText())
            if hasattr(self, "view")
            else None
        )
        top.addWidget(self.copy_button)
        self.save_button = QPushButton("Save", self)
        self.save_button.setObjectName("rsync-output-save")
        self.save_button.setAccessibleName("Save live rsync output")
        self.save_button.setFixedHeight(bar_height)
        self.save_button.clicked.connect(self.save_live_output)
        top.addWidget(self.save_button)
        self.close_button = QPushButton("Close", self)
        self.close_button.setObjectName("rsync-output-close")
        self.close_button.setFixedHeight(bar_height)
        self.close_button.clicked.connect(self.close)
        top.addWidget(self.close_button)
        layout.addLayout(top)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(250)
        self._search_timer.timeout.connect(self._search_timed_out)
        self.search_edit.textChanged.connect(
            lambda _text: self._search_timer.start()
        )
        self.search_edit.returnPressed.connect(self.find_next)
        if self._embedded:
            self.search_previous_button.hide()
            self.search_next_button.hide()
            self.search_edit.hide()
            self.search_status.hide()
        else:
            QShortcut(QKeySequence("Ctrl+F"), self, activated=self.focus_search)
            QShortcut(QKeySequence("Ctrl+G"), self, activated=self.find_next)
            QShortcut(
                QKeySequence("Ctrl+Shift+G"),
                self,
                activated=self.find_previous,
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
        self._format_timer = QTimer(self)
        self._format_timer.setSingleShot(True)
        self._format_timer.setInterval(0)
        self._format_timer.timeout.connect(self._format_visible_blocks)
        self._follow_scroll_pending = False
        self._adjusting_follow_scroll = False
        vertical = self.view.verticalScrollBar()
        vertical.rangeChanged.connect(self._on_scroll_range_changed)
        vertical.valueChanged.connect(self._on_scroll_value_changed)
        self._flush_timer = QTimer(self)
        self._flush_timer.setSingleShot(True)
        self._flush_timer.setInterval(0)
        self._flush_timer.timeout.connect(self._flush_live_batch)

    def _save_tooltip(self) -> str:
        if self._save_target is None:
            return (
                "Save this live rsync output to the profile's rsync log file."
            )
        return (
            "Save this live rsync output to the profile's rsync log:\n"
            f"{self._save_target}"
        )

    def set_save_target(self, path: object | None) -> None:
        """Set the profile rsync log that the Save button appends to."""
        self._save_target = Path(path) if path else None
        button = getattr(self, "save_button", None)
        if button is not None:
            button.setToolTip(self._save_tooltip())

    def save_live_output(self) -> bool:
        """Append the displayed live output to the profile's rsync log."""
        if self._save_target is None:
            QMessageBox.warning(
                self,
                "Save rsync output",
                "This window is not attached to a profile's rsync log.",
            )
            return False
        text = self.view.toPlainText().rstrip("\n")
        if not text:
            return True
        path = self._save_target
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            prefix = ""
            if path.exists() and path.stat().st_size > 0:
                with path.open("rb") as handle:
                    handle.seek(max(0, path.stat().st_size - 2))
                    tail = handle.read()
                if tail.endswith(b"\n\n"):
                    prefix = ""
                elif tail.endswith(b"\n"):
                    prefix = "\n"
                else:
                    prefix = "\n\n"
            with path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(prefix + text + "\n")
        except OSError as exc:
            QMessageBox.warning(
                self,
                "Save rsync output",
                f"Could not save the output to {path}: {exc}",
            )
            return False
        self._discard_confirmed = True
        self.status.setText(f"Saved to {path.name}")
        self.status.setToolTip(str(path))
        self.status.show()
        return True

    def prompt_close_only_copy(self, parent: QWidget | None = None) -> bool:
        """Ask Save / Discard / Cancel before closing the only-copy output."""
        if not self._only_copy():
            return True
        box = QMessageBox(parent if parent is not None else self)
        apply_close_only_hints(box)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle("Close live rsync output?")
        box.setText(
            "This window contains the only copy of the rsync output "
            "because raw rsync logging is disabled.\n\n"
            "Save it to the profile's rsync log before closing?"
        )
        save = box.addButton("Save", QMessageBox.ButtonRole.AcceptRole)
        save.setToolTip(self._save_tooltip())
        discard = box.addButton(
            "Discard", QMessageBox.ButtonRole.DestructiveRole
        )
        discard.setToolTip("Close and discard this output.")
        cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(cancel)
        box.setEscapeButton(cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked is save:
            return self.save_live_output()
        if clicked is discard:
            self._discard_confirmed = True
            return True
        return False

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
        self._action_colours = action_colour_list()
        self._format_cache.clear()

    def is_embedded(self) -> bool:
        return self._embedded

    def set_retain_all(self, retain: bool) -> None:
        """Keep every live line when the window is the only record.

        With raw rsync logging on, the file keeps the full run and the
        anti-freeze caps (burst discard, 10k-block document) only trim
        the display. With logging off, discarding would lose the run's
        output for good, so retention is unbounded for this run.
        """
        self._retain_all = bool(retain)
        self.view.setMaximumBlockCount(
            0 if self._retain_all else MAX_DOCUMENT_BLOCKS
        )

    def set_action_colours(self, _colours: object = None) -> None:
        self._apply_current_colours()

    # ------------------------------------------------------------------
    # Modes
    # ------------------------------------------------------------------
    def begin_run(self, title: str, command_line: str = "") -> None:
        self._discard_confirmed = False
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
        self.save_button.setVisible(True)
        self._base_title = title
        self.setWindowTitle(f"rsync output — {title}")
        self.view.clear()
        self._reset_format_tracker()
        self.path_label.clear()
        self.path_label.hide()
        self.log_disabled_label.hide()
        self.follow_checkbox.setChecked(True)
        self.status.show()
        self.status.setText("Running…")
        if command_line:
            self.append_line("$ " + command_line)
        self._run_token = _run_marker_token(title or "rsync")
        self._run_started = time.monotonic()
        timestamp = datetime.now().astimezone().isoformat(timespec="milliseconds")
        self.append_line(f"[qt-rsync:{self._run_token}:start] {timestamp}")
        self._reset_stale_window_state()
        if not self._embedded:
            self.show()
            self.raise_()
            self.activateWindow()

    def show_log_file(
        self, title: str, path: str, rsync_logging_disabled: bool = False
    ) -> None:
        self.set_retain_all(False)
        self._mode = "viewer"
        self._base_title = title
        self._log_path = path
        self.setWindowTitle(f"Log viewer — {title}")
        self.follow_checkbox.setVisible(True)
        self.follow_checkbox.setChecked(False)
        self.reload_button.setVisible(True)
        self.save_button.setVisible(False)
        self.path_label.setText(f"Log: {Path(path).name}")
        self.path_label.setToolTip(str(Path(path)))
        self.path_label.show()
        self.log_disabled_label.setVisible(bool(rsync_logging_disabled))
        self.status.clear()
        self.status.hide()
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
        if not self._embedded:
            self.show()
            self.raise_()
            self.activateWindow()

    def _only_copy(self) -> bool:
        """Whether closing would discard the only copy of the run output."""
        return (
            self._retain_all
            and self._mode == "tail"
            and not self._discard_confirmed
            and not self.view.document().isEmpty()
        )

    def holds_only_copy(self) -> bool:
        """Whether this live-output window is the only copy of its run."""
        return self._only_copy()

    def confirm_discard(self) -> None:
        """Record that the user accepted discarding this run output."""
        self._discard_confirmed = True

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._only_copy() and not self.prompt_close_only_copy(self):
            event.ignore()
            return
        super().closeEvent(event)
        if self._embedded:
            self.closed.emit()

    def keyPressEvent(self, event) -> None:  # noqa: N802
        # QDialog's default Esc handling hides a docked viewer without a
        # close event; route Esc through close() so the main window can
        # restore the comparison pane (and so the only-copy confirmation
        # also applies to Esc on a standalone window).
        if event.key() == Qt.Key.Key_Escape:
            event.accept()
            self.close()
            return
        super().keyPressEvent(event)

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
        self._reset_format_tracker()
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
            self.status.setText("Could not open log file")
            self.status.show()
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
            self.status.setText(f"Showing the last {len(display)} lines")
            self.status.show()
        else:
            self.status.clear()
            self.status.hide()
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
        if len(lines) > MAX_LIVE_BURST and not self._retain_all:
            skipped = len(lines) - MAX_LIVE_BURST
            lines = [f"--- skipped {skipped} line(s) ---"] + lines[-MAX_LIVE_BURST:]
        self.append_lines(lines)

    def _reset_format_tracker(self, formatted: bool = False) -> None:
        count = self.view.document().blockCount()
        self._formatted_blocks = [formatted] * count

    def _format_visible_blocks(self) -> None:
        if self._formatting_visible:
            return
        document = self.view.document()
        count = document.blockCount()
        if count == 0:
            return
        if len(self._formatted_blocks) != count:
            if not self._retain_all:
                return
            self._formatted_blocks = (
                self._formatted_blocks[:count]
                + [False] * max(0, count - len(self._formatted_blocks))
            )[:count]
        self._formatting_visible = True
        try:
            edit = QTextCursor(document)
            edit.beginEditBlock()
            line_height = max(1, self.view.fontMetrics().lineSpacing())
            visible = max(
                8,
                self.view.viewport().height() // line_height + 6,
            )
            first = self.view.cursorForPosition(QPoint(1, 1)).block()
            start = (
                max(0, first.blockNumber() - 2)
                if first.isValid()
                else max(0, count - visible)
            )
            end = min(count, start + visible)
            for number in range(start, end):
                if self._formatted_blocks[number]:
                    continue
                block = document.findBlockByNumber(number)
                if not block.isValid():
                    continue
                text = block.text()
                self._formatted_blocks[number] = True
                if not text:
                    continue
                cursor = QTextCursor(block)
                cursor.movePosition(
                    QTextCursor.MoveOperation.EndOfBlock,
                    QTextCursor.MoveMode.KeepAnchor,
                )
                cursor.setCharFormat(self._format_for_line(text))
            edit.endEditBlock()
        finally:
            self._formatting_visible = False

    def _append_lines_lazy(
        self,
        lines: list[str],
        blocks_before: int,
        was_at_bottom: bool,
    ) -> None:
        document = self.view.document()
        try:
            last_progress = (
                not document.isEmpty()
                and parse_sync_progress(document.lastBlock().text()) is not None
            )
            cursor = QTextCursor(document)
            cursor.movePosition(QTextCursor.MoveOperation.End)
            run: list[str] = []
            run_entries: list[bool] = []
            document_empty = document.isEmpty()

            def flush_run() -> None:
                nonlocal run, run_entries
                if not run:
                    return
                added = len(run)
                text = "\n".join(run)
                first_block = document.blockCount()
                if not document.isEmpty():
                    cursor.insertBlock()
                cursor.insertText(text)
                cursor.movePosition(QTextCursor.MoveOperation.End)
                self._formatted_blocks.extend([False] * added)
                for offset, is_entry in enumerate(run_entries):
                    if is_entry:
                        self._entry_blocks.append(first_block + offset)
                run = []
                run_entries = []

            for line in lines:
                if document_empty and not line:
                    continue
                progress = parse_sync_progress(line) is not None
                if progress and last_progress:
                    flush_run()
                    last = document.lastBlock()
                    replace = QTextCursor(document)
                    replace.setPosition(last.position())
                    replace.setPosition(
                        last.position() + len(last.text()),
                        QTextCursor.MoveMode.KeepAnchor,
                    )
                    replace.insertText(line)
                    cursor.movePosition(QTextCursor.MoveOperation.End)
                    number = last.blockNumber()
                    if number < len(self._formatted_blocks):
                        self._formatted_blocks[number] = False
                elif not line:
                    flush_run()
                    if document.isEmpty():
                        continue
                    cursor.insertBlock()
                    cursor.movePosition(QTextCursor.MoveOperation.End)
                    self._formatted_blocks.append(False)
                else:
                    run.append(line)
                    run_entries.append(
                        bool(line) and line[0] in "$[=" and is_entry_start(line)
                    )
                last_progress = progress
                document_empty = document.isEmpty()
            flush_run()
        finally:
            pass
        if self._entry_blocks_stale:
            self._rebuild_entry_blocks()
        if self.search_edit.text().strip():
            self._search_timer.start()
        if self.follow_tail() and was_at_bottom:
            self._follow_scroll_pending = True
            self._scroll_timer.start()
        else:
            self._follow_scroll_pending = False
            self._format_visible_blocks()

    def append_lines(self, lines: list[str]) -> None:
        if not lines:
            return
        self._discard_confirmed = False
        if (
            self._mode == "tail"
            and len(lines) > MAX_LIVE_BURST
            and not self._retain_all
        ):
            skipped = len(lines) - MAX_LIVE_BURST
            lines = [f"--- skipped {skipped} line(s) ---"] + lines[-MAX_LIVE_BURST:]
        document = self.view.document()
        blocks_before = document.blockCount()
        if len(self._formatted_blocks) != blocks_before:
            if len(self._formatted_blocks) > blocks_before:
                del self._formatted_blocks[blocks_before:]
            else:
                self._formatted_blocks.extend(
                    [True] * (blocks_before - len(self._formatted_blocks))
                )
        bar = self.view.verticalScrollBar()
        was_at_bottom = (
            bar is None
            or bar.maximum() == 0
            or bar.value() >= bar.maximum() - 1
        )
        if (
            self._retain_all
            and self._mode == "tail"
            and blocks_before + len(lines) > 2000
        ):
            self._append_lines_lazy(lines, blocks_before, was_at_bottom)
            return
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
            excess = (
                0
                if self._retain_all
                else document.blockCount() + new_blocks - MAX_DOCUMENT_BLOCKS
            )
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
            # Insert consecutive non-progress lines that share one format as
            # a single text run: a per-line insertText for a 200k-line sync
            # is pathologically slow and floods one spool tick.
            run_text = ""
            run_format = None
            run_key = None
            has_run = False

            def format_key(fmt: QTextCharFormat):
                return (
                    fmt.foreground().color().name(),
                    fmt.fontWeight(),
                    fmt.fontItalic(),
                )

            def flush_run() -> None:
                nonlocal run_text, run_format, run_key, has_run
                if not has_run:
                    return
                if not document.isEmpty():
                    cursor.insertBlock()
                cursor.insertText(run_text, run_format)
                cursor.movePosition(QTextCursor.MoveOperation.End)
                run_text = ""
                run_format = None
                run_key = None
                has_run = False

            for line in lines:
                if document.isEmpty() and not line:
                    continue
                progress = parse_sync_progress(line) is not None
                if progress and last_progress:
                    flush_run()
                    last = document.lastBlock()
                    replace = QTextCursor(document)
                    replace.setPosition(last.position())
                    replace.setPosition(
                        last.position() + len(last.text()),
                        QTextCursor.MoveMode.KeepAnchor,
                    )
                    replace.insertText(line, self._format_for_line(line))
                    cursor.movePosition(QTextCursor.MoveOperation.End)
                elif not line:
                    flush_run()
                    if not document.isEmpty():
                        cursor.insertBlock()
                    cursor.insertText(line, self._format_for_line(line))
                else:
                    fmt = self._format_for_line(line)
                    key = format_key(fmt)
                    if has_run and key == run_key:
                        run_text += "\n" + line
                    else:
                        flush_run()
                        run_text = line
                        run_format = fmt
                        run_key = key
                        has_run = True
                last_progress = progress
            flush_run()
        finally:
            self.view.setUpdatesEnabled(True)
        if self._entry_blocks_stale:
            self._rebuild_entry_blocks()
            self._reset_format_tracker(True)
        else:
            self._rebuild_entry_blocks_from(max(0, blocks_before - 1))
            added = document.blockCount() - blocks_before
            if added > 0:
                if len(self._formatted_blocks) != blocks_before:
                    self._reset_format_tracker(True)
                else:
                    self._formatted_blocks.extend([True] * added)
        if self.search_edit.text().strip():
            self._search_timer.start()
        if self.follow_tail() and was_at_bottom:
            self._follow_scroll_pending = True
            self._scroll_timer.start()
        else:
            self._follow_scroll_pending = False

    def finish_run(self, status: str) -> None:
        self.status.setText(status)
        self.status.show()
        self.setWindowTitle(
            f"rsync output — {self._base_title} (finished)"
        )
        token = getattr(self, "_run_token", "") or _run_marker_token(
            self._base_title or "rsync"
        )
        started = getattr(self, "_run_started", None)
        elapsed = time.monotonic() - started if started is not None else 0.0
        timestamp = datetime.now().astimezone().isoformat(timespec="milliseconds")
        self.append_line(
            f"[qt-rsync:{token}:finish] {timestamp} "
            f"[finished in {elapsed:.2f}s]"
        )
        if self.isVisible():
            # The viewer replaces the comparison or runs as a modeless window;
            # after the run ends it must hold keyboard focus so Esc reaches it
            # instead of the main window or a hidden comparison pane.
            top = self.window()
            if top is not None:
                top.activateWindow()
            self.view.setFocus(Qt.FocusReason.OtherFocusReason)

    def text(self) -> str:
        return self.view.toPlainText()

    def follow_tail(self) -> bool:
        return self.follow_checkbox.isChecked()

    def _format_for_line(self, line: str) -> QTextCharFormat:
        if (
            line
            and not line.startswith(
                (
                    "backed up ",
                    "found tree basis:",
                    "verified tree basis:",
                    "[qt-rsync:",
                    "[qpy-rsync:",
                    "=====",
                    "$ ",
                )
            )
            and "to-chk=" not in line
            and "ir-chk=" not in line
            and "backup_dir is" not in line
            and "--fuzzy-tree" not in line.lower()
        ):
            space = line.find(" ")
            if space > 0:
                code = line[:space]
                if code == "*deleting" or len(code) == 11:
                    cached = self._format_cache.get(code)
                    if cached is None:
                        cached = log_line_format(
                            line, self.view.palette(), self._action_colours
                        )
                        self._format_cache[code] = cached
                    return cached
        return log_line_format(line, self.view.palette(), self._action_colours)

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
        self._format_visible_blocks()

    def jump_to_first(self) -> None:
        self.jump_to_block(0)

    def jump_to_last(self) -> None:
        cursor = self.view.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.view.setTextCursor(cursor)
        bar = self.view.verticalScrollBar()
        if bar is not None:
            bar.setValue(bar.maximum())
        self._format_visible_blocks()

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
        self._format_visible_blocks()

    def _on_scroll_range_changed(self, _minimum: int, maximum: int) -> None:
        # Qt can raise the range after the follow timer ran (the horizontal
        # scrollbar appearing shortens the viewport); keep the newest line
        # fully visible while a follow scroll is pending.
        if not self._adjusting_follow_scroll:
            self._format_timer.start()
        if not self.follow_tail() or not self._follow_scroll_pending:
            return
        bar = self.view.verticalScrollBar()
        self._adjusting_follow_scroll = True
        bar.setValue(maximum)
        self._adjusting_follow_scroll = False
        self._format_timer.start()

    def _on_scroll_value_changed(self, value: int) -> None:
        if not self._adjusting_follow_scroll:
            self._format_timer.start()
        if self._adjusting_follow_scroll or not self._follow_scroll_pending:
            return
        bar = self.view.verticalScrollBar()
        if bar is not None and value < bar.maximum():
            self._follow_scroll_pending = False

    def _clear(self) -> None:
        self.view.clear()
        self._reset_format_tracker()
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
        if not self._embedded:
            self.search_status.setVisible(has_text)
        if not has_text:
            self.search_status.clear()
            if not self._embedded:
                self.search_previous_button.hide()
                self.search_next_button.hide()
            self._update_search_highlights()
            self.search_state_changed.emit()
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
        if not self._embedded:
            self.search_previous_button.setVisible(bool(self._search_matches))
            self.search_next_button.setVisible(bool(self._search_matches))
        self.search_status.setText(
            "no match"
            if not self._search_matches
            else f"0/{len(self._search_matches)}"
        )
        self._update_search_highlights()
        self.search_state_changed.emit()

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
        self.search_state_changed.emit()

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

    # Docked mode: the main window's search bar drives this viewer.
    def docked_search_count(self) -> int:
        return len(self._search_matches)

    def docked_search_status(self) -> str:
        return self.search_status.text()

    def set_docked_search_query(self, text: str) -> None:
        self._search_timer.stop()
        blocked = self.search_edit.blockSignals(True)
        if self.search_edit.text() != text:
            self.search_edit.setText(text)
        self.search_edit.blockSignals(blocked)
        self._refresh_search_matches()

    def step_docked_search(self, direction: int, focus_result: bool) -> None:
        self._step_search(direction)
        if focus_result:
            self.view.setFocus()
