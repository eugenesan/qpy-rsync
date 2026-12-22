"""Application settings: logging, backups and completion sounds."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from qpy_rsync.core.changes import ChangeAction
from qpy_rsync.gui.icons import ACTION_LABELS
from qpy_rsync.services.external_tools import ExternalTool
from qpy_rsync.storage.settings import app_settings

from .action_colours import DEFAULT_COLOURS
from .dialog_state import apply_saved_dialog_size, reset_window_and_dialog_sizes
from .window_hints import apply_close_only_hints

from .tools_panel import ToolsPanel

# The tabs are named so a context menu can open the matching one.
SECTIONS = ("general", "logging", "tools", "advanced")


class SettingsDialog(QDialog):
    """The settings that are not part of a sync profile.

    The logging and backup panels are built by the main window, because they
    already bind to its state; the dialog only presents them in tabs and
    hands them back when it closes.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        holder: QWidget,
        log_panel: QWidget,
        backup_panel: QWidget,
        sound_enabled: bool = False,
        search_regex: bool = False,
        section: str = "general",
        tools: list[ExternalTool] | None = None,
        diff_command: str = "",
        diff_tool: ExternalTool | None = None,
        colours: dict[ChangeAction, str | None] | None = None,
        verification_enabled: bool = False,
        verification_rsync: bool = False,
        detect_inherited_conflicts: bool = False,
        logging_enabled: bool = True,
        rsync_output_logging: bool = False,
        rsync_log_compare: bool = True,
        rsync_log_metadata: bool = True,
        rsync_log_synchronization: bool = True,
        rsync_log_verification: bool = True,
        metadata_two_pass: bool = False,
        inventory_preload: bool = False,
        python_view: bool = False,
        timing_logging: bool = False,
        size_warning_mb: int = 1024,
        rsync_program: str = "rsync",
    ) -> None:
        super().__init__(parent)
        apply_close_only_hints(self)
        self.setWindowTitle("Settings")
        self.resize(720, 600)
        apply_saved_dialog_size(self, "settings", (720, 600))
        self._holder = holder
        self._log_panel = log_panel
        self._backup_panel = backup_panel

        layout = QVBoxLayout(self)
        self.tabs = QTabWidget(self)
        layout.addWidget(self.tabs, 1)

        general = QWidget(self.tabs)
        general_layout = QVBoxLayout(general)
        self.sound_checkbox = QCheckBox(
            "Play a sound when a comparison or a sync finishes"
        )
        self.sound_checkbox.setChecked(bool(sound_enabled))
        self.sound_checkbox.setToolTip(
            "Uses the desktop sound when one is installed and the terminal "
            "bell otherwise."
        )
        general_layout.addWidget(self.sound_checkbox)
        self.search_regex_checkbox = QCheckBox(
            "Use regular expressions in search"
        )
        self.search_regex_checkbox.setChecked(bool(search_regex))
        self.search_regex_checkbox.setToolTip(
            "When on, the main-window and log-viewer searches interpret the "
            "text as a case-insensitive regular expression. When off (the "
            "default), they match plain text with * ? [ ] as shell-pattern "
            "globs. Regular expressions can be slow on very large trees and "
            "logs."
        )
        general_layout.addWidget(self.search_regex_checkbox)
        hint = QLabel(
            "Logging and backup configuration live in their own tabs. The "
            "toolbar keeps a button that opens each location."
        )
        hint.setWordWrap(True)
        general_layout.addWidget(hint)

        stored = app_settings()
        sizes_box = QGroupBox("Size format", general)
        sizes_layout = QFormLayout(sizes_box)
        self.size_base_combo = QComboBox(sizes_box)
        self.size_base_combo.addItems(
            ["Binary (KiB, 1024-based)", "Decimal (KB, 1000-based)"]
        )
        self.size_base_combo.setCurrentIndex(
            0 if bool(stored.value("sizes/binary", False, type=bool)) else 1
        )
        self.size_base_combo.setToolTip(
            "Binary units divide by 1024 (KiB, MiB); decimal by 1000 (KB, "
            "MB). This choice also applies to sizes written in the journal "
            "and logs; the other size options below apply to displayed "
            "sizes only."
        )
        sizes_layout.addRow("Units", self.size_base_combo)
        self.size_decimals_spin = QSpinBox(sizes_box)
        self.size_decimals_spin.setRange(0, 3)
        try:
            decimals = int(stored.value("sizes/decimals", 2))
        except (TypeError, ValueError):
            decimals = 2
        self.size_decimals_spin.setValue(max(0, min(3, decimals)))
        self.size_decimals_spin.setToolTip(
            "Decimal places shown for sizes (0 shows whole units)."
        )
        sizes_layout.addRow("Decimal places", self.size_decimals_spin)
        self.size_max_length_spin = QSpinBox(sizes_box)
        self.size_max_length_spin.setRange(3, 8)
        if stored.contains("sizes/max_length"):
            try:
                length = int(stored.value("sizes/max_length", 4))
            except (TypeError, ValueError):
                length = 4
        elif stored.contains("sizes/max_digits"):
            try:
                length = int(stored.value("sizes/max_digits", 4)) + 1
            except (TypeError, ValueError):
                length = 4
        else:
            length = 4
        self.size_max_length_spin.setValue(max(3, min(8, length)))
        self.size_max_length_spin.setToolTip(
            "Maximum length of the number itself, counting the decimal "
            "point. Longer numbers first lose decimal places instead of "
            "jumping to the next unit (with 3: 145.4 KB shows as 145 KB); "
            "the unit promotes only when the whole part alone is too long."
        )
        sizes_layout.addRow("Number length", self.size_max_length_spin)
        self.size_space_checkbox = QCheckBox(
            "Space between number and unit", sizes_box
        )
        self.size_space_checkbox.setChecked(
            bool(stored.value("sizes/space", True, type=bool))
        )
        sizes_layout.addRow("", self.size_space_checkbox)
        self.size_italic_checkbox = QCheckBox("Italic units", sizes_box)
        self.size_italic_checkbox.setChecked(
            bool(stored.value("sizes/italic_units", False, type=bool))
        )
        self.size_italic_checkbox.setToolTip(
            "Show size units (KB, KiB, MB, ...) in italic in displayed sizes."
        )
        sizes_layout.addRow("", self.size_italic_checkbox)
        general_layout.addWidget(sizes_box)

        self.reset_sizes_button = QPushButton(
            "Reset window and dialog sizes", general
        )
        self.reset_sizes_button.setObjectName("reset-sizes-button")
        self.reset_sizes_button.setToolTip(
            "Forget the saved main-window geometry, splitter and column sizes "
            "and every dialog size; defaults apply from the next start "
            "(dialogs use them when next opened)."
        )
        self.reset_sizes_button.clicked.connect(reset_window_and_dialog_sizes)
        general_layout.addWidget(self.reset_sizes_button)

        # The colours that mark the actions.
        colours_box = QGroupBox("Decision colours", general)
        colours_layout = QVBoxLayout(colours_box)
        colours_hint = QLabel(
            "The colour marks the items of a decision in the list. "
            "Switch the marking off to leave a decision in the plain colour.",
            colours_box,
        )
        colours_hint.setWordWrap(True)
        colours_layout.addWidget(colours_hint)
        self.colour_table = QTableWidget(0, 3, colours_box)
        self.colour_table.setHorizontalHeaderLabels(
            ["Decision", "Colour", "Marked"]
        )
        self.colour_table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.colour_table.verticalHeader().setVisible(False)
        header = self.colour_table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        colours_layout.addWidget(self.colour_table)
        general_layout.addWidget(colours_box, 1)
        general_layout.addStretch(0)
        self.colour_table.cellClicked.connect(self._colour_clicked)
        self.set_action_colours(colours)
        self.tools_panel = ToolsPanel(
            self, tools or [], diff_command, diff_tool=diff_tool
        )
        advanced = QWidget(self.tabs)
        advanced_layout = QVBoxLayout(advanced)
        self.verification_checkbox = QCheckBox(
            "Require verification before synchronizing", advanced
        )
        self.verification_checkbox.setChecked(bool(verification_enabled))
        self.verification_checkbox.setToolTip(
            "Off by default: Verify in the review dialog (Synchronize, F8) "
            "is optional, and a mismatch only warns. On: Synchronize Now "
            "stays disabled until Verify succeeds."
        )
        self.rsync_program_edit = QLineEdit(advanced)
        self.rsync_program_edit.setObjectName("rsync-program-edit")
        self.rsync_program_edit.setPlaceholderText("rsync")
        self.rsync_program_edit.setText(str(rsync_program))
        self.rsync_program_edit.setToolTip(
            "The LOCAL rsync executable. A bare name is found on PATH; an "
            "absolute path (or one starting with \"~/\") must name an "
            "executable file. This is not rsync's own remote --rsync-path "
            "option. The --rsync-path startup option overrides this value "
            "for one launch."
        )
        advanced_layout.addWidget(QLabel("Rsync program (local executable):", advanced))
        advanced_layout.addWidget(self.rsync_program_edit)

        advanced_layout.addWidget(self.verification_checkbox)
        self.verification_rsync_checkbox = QCheckBox(
            "Verify with a second rsync dry run", advanced
        )
        self.verification_rsync_checkbox.setChecked(bool(verification_rsync))
        self.verification_rsync_checkbox.setToolTip(
            "Off by default. Re-scans the live tree and reports differences "
            "from the reviewed comparison as a warning. On a changing "
            "directory this will report unrelated changes; re-compare close "
            "to verification to reduce them."
        )
        advanced_layout.addWidget(self.verification_rsync_checkbox)
        self.inherited_checkbox = QCheckBox(
            "Flag new destination-only items below included folders", advanced
        )
        self.inherited_checkbox.setChecked(bool(detect_inherited_conflicts))
        self.inherited_checkbox.setToolTip(
            "Off by default. When a folder has an INCLUDE decision, a new "
            "destination-only item below it would be deleted. This check "
            "flags that decision for review.\n"
            "A folder-wide INCLUDE is often a deliberate choice\n"
            "to own everything below it: rotating logs under\n"
            "/var/log, for example, would produce a review on every\n"
            "sync. Leave off unless those deletions should be\n"
            "confirmed explicitly."
        )
        advanced_layout.addWidget(self.inherited_checkbox)
        self.metadata_two_pass_checkbox = QCheckBox(
            "Use two rsync runs for destination metadata", advanced
        )
        self.metadata_two_pass_checkbox.setChecked(bool(metadata_two_pass))
        self.metadata_two_pass_checkbox.setToolTip(
            "Off by default: one unfiltered rsync listing fills in destination "
            "sizes and dates after a compare. Turn on to run a filtered listing "
            "first and an unfiltered one only for paths the filters hid. This "
            "can be faster when the profile excludes very large subtrees, but "
            "normally costs an extra rsync process and SSH handshake."
        )
        advanced_layout.addWidget(self.metadata_two_pass_checkbox)
        self.inventory_preload_checkbox = QCheckBox(
            "Preload the source listing for unchanged items", advanced
        )
        self.inventory_preload_checkbox.setChecked(bool(inventory_preload))
        self.inventory_preload_checkbox.setToolTip(
            "Off by default: the source is listed only when you ask to show "
            "unchanged items. Turn on to list source and destination together "
            "after each compare, so showing unchanged needs no extra rsync. "
            "Useful when you routinely browse unchanged items, but endpoint "
            "I/O contention can cancel the benefit: two listings at once may "
            "be no faster than one, and every compare pays the extra work. "
            "It also keeps roughly a million extra entries in memory."
        )
        advanced_layout.addWidget(self.inventory_preload_checkbox)
        self.python_view_checkbox = QCheckBox(
            "Use legacy Python comparison views", advanced
        )
        self.python_view_checkbox.setChecked(bool(python_view))
        self.python_view_checkbox.setToolTip(
            "Off by default: the native Qt comparison views are used. Enable "
            "this to switch to the original Python view for compatibility or "
            "when the native extension is unavailable. Both views share the "
            "same decisions, plan and validation in Python. The setting "
            "applies immediately; switching back rebuilds the Python view."
        )
        advanced_layout.addWidget(self.python_view_checkbox)
        self.timing_logging_checkbox = QCheckBox(
            "Include diagnostics in the session log", advanced
        )
        self.timing_logging_checkbox.setChecked(bool(timing_logging))
        self.timing_logging_checkbox.setToolTip(
            "Off by default. When enabled, plan, model, sort and native-view "
            "timings plus rsync/SSH command arguments, exit codes and "
            "diagnostic samples are written to the session log and standard "
            "error. Use this when reporting a performance problem or a "
            "failure that needs command details: reproduce it, then attach "
            "the session log from "
            "$XDG_CACHE_HOME/qpy-rsync/<profile>-journal.log.\n\n"
            "Volume is normally low (a few lines per operation), but a large "
            "tree with this on can add many lines. Applies immediately; no "
            "restart needed."
        )
        advanced_layout.addWidget(self.timing_logging_checkbox)
        advanced_layout.addSpacing(24)
        advanced_hint = QLabel(
            "Verification checks are diagnostics, not gates: the "
            "synchronization confirmation dialog remains the final review "
            "before writing, and the optional rsync check needs Verify "
            "Decisions. Native Qt comparison views are the default; the "
            "legacy Python view remains available for compatibility, with "
            "decisions, plan and validation in Python in both modes."
        )
        advanced_hint.setWordWrap(True)
        advanced_layout.addWidget(advanced_hint)
        self.verification_checkbox.toggled.connect(
            self._verification_toggle_changed
        )
        self.verification_rsync_checkbox.toggled.connect(
            self._rsync_toggle_changed
        )
        self._rsync_toggle_changed(self.verification_rsync_checkbox.isChecked())
        advanced_layout.addStretch(1)

        logging_tab = QWidget(self.tabs)
        logging_layout = QFormLayout(logging_tab)
        logging_layout.setContentsMargins(8, 8, 8, 8)
        self.session_logging_checkbox = QCheckBox("Enable logging", logging_tab)
        self.session_logging_checkbox.setObjectName("session-logging-checkbox")
        self.session_logging_checkbox.setChecked(bool(logging_enabled))
        self.session_logging_checkbox.setToolTip(
            "Writes the journal to <profile>-journal.log in "
            "$XDG_CACHE_HOME/qpy-rsync and allows the separate raw rsync log."
        )
        logging_layout.addRow("", self.session_logging_checkbox)
        self.rsync_output_checkbox = QCheckBox("Log raw rsync output", logging_tab)
        self.rsync_output_checkbox.setObjectName("rsync-output-checkbox")
        self.rsync_output_checkbox.setChecked(bool(rsync_output_logging))
        self.rsync_output_checkbox.setToolTip(
            "Off by default. Writes every rsync output line to "
            "<profile>-rsync.log beside the journal; the name comes from the "
            "same profile. Needs Enable logging, can grow very large, and is "
            "disabled for a launch by --no-log-file."
        )
        logging_layout.addRow("", self.rsync_output_checkbox)
        runs_widget = QWidget(logging_tab)
        runs_layout = QVBoxLayout(runs_widget)
        runs_layout.setContentsMargins(24, 0, 0, 0)
        self.rsync_compare_checkbox = QCheckBox("Compare (dry run)", runs_widget)
        self.rsync_compare_checkbox.setObjectName("rsync-compare-checkbox")
        self.rsync_compare_checkbox.setChecked(bool(rsync_log_compare))
        self.rsync_compare_checkbox.setToolTip(
            "Log the rsync dry run that builds the comparison."
        )
        self.rsync_metadata_checkbox = QCheckBox(
            "Destination metadata listing(s)", runs_widget
        )
        self.rsync_metadata_checkbox.setObjectName("rsync-metadata-checkbox")
        self.rsync_metadata_checkbox.setChecked(bool(rsync_log_metadata))
        self.rsync_metadata_checkbox.setToolTip(
            "Log the destination listing, including the optional second pass "
            "for unchanged or hidden items."
        )
        self.rsync_synchronization_checkbox = QCheckBox(
            "Synchronization", runs_widget
        )
        self.rsync_synchronization_checkbox.setObjectName(
            "rsync-synchronization-checkbox"
        )
        self.rsync_synchronization_checkbox.setChecked(
            bool(rsync_log_synchronization)
        )
        self.rsync_synchronization_checkbox.setToolTip(
            "Log the write-capable synchronization run and a review-dialog "
            "dry run."
        )
        self.rsync_verification_checkbox = QCheckBox(
            "Verification (second dry run)", runs_widget
        )
        self.rsync_verification_checkbox.setObjectName(
            "rsync-verification-checkbox"
        )
        self.rsync_verification_checkbox.setChecked(bool(rsync_log_verification))
        self.rsync_verification_checkbox.setToolTip(
            "Log the optional second dry run used by Verify."
        )
        for box in (
            self.rsync_compare_checkbox,
            self.rsync_metadata_checkbox,
            self.rsync_synchronization_checkbox,
            self.rsync_verification_checkbox,
        ):
            runs_layout.addWidget(box)
        logging_layout.addRow("", runs_widget)
        size_row = QHBoxLayout()
        size_row.addWidget(
            QLabel(
                "Warn when this profile's logs together grow above:",
                logging_tab,
            )
        )
        self.size_warning_spin = QSpinBox(logging_tab)
        self.size_warning_spin.setObjectName("size-warning-spin")
        self.size_warning_spin.setRange(1, 1_000_000)
        self.size_warning_spin.setSuffix(" MB")
        self.size_warning_spin.setValue(int(size_warning_mb))
        self.size_warning_spin.setToolTip(
            "Per profile: write one warning when this profile's journal and "
            "raw rsync log together reach this size; the warning names both "
            "files separately. Other profiles' logs are not counted. It "
            "appears once per session; use the Log button's menu to clear "
            "either log. Default: 1024 MB."
        )
        size_row.addWidget(self.size_warning_spin)
        size_row.addStretch(1)
        logging_layout.addRow("", size_row)
        logging_note = QLabel(
            "The journal is <profile>-journal.log and the optional raw rsync "
            "log is <profile>-rsync.log under $XDG_CACHE_HOME/qpy-rsync; the "
            "toolbar button opens the journal and its menu can clear either log.",
            logging_tab,
        )
        logging_note.setWordWrap(True)
        logging_layout.addRow("", logging_note)
        self.session_logging_checkbox.toggled.connect(
            self._update_logging_dependencies
        )
        self.rsync_output_checkbox.toggled.connect(
            self._update_logging_dependencies
        )
        self._update_logging_dependencies()

        self.tabs.addTab(general, "General")
        self.tabs.addTab(logging_tab, "Logging")
        self.tabs.addTab(self.tools_panel, "Tools")
        self.tabs.addTab(advanced, "Advanced")
        self._verification_checkbox = self.verification_checkbox
        self._verification_rsync_checkbox = self.verification_rsync_checkbox

        button_row = QHBoxLayout()
        defaults_button = QPushButton("Defaults", self)
        defaults_button.setToolTip(
            "Restore the built-in values of the current tab only. Other tabs "
            "keep their edits; OK applies, Cancel discards."
        )
        defaults_button.clicked.connect(self._reset_defaults)
        button_row.addWidget(defaults_button)
        button_row.addStretch(1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        button_row.addWidget(buttons)
        layout.addLayout(button_row)

        self.show_section(section)

    def show_section(self, section: str) -> None:
        """Select the tab named by a settings section."""
        try:
            index = SECTIONS.index(section)
        except ValueError:
            index = 0
        if index < self.tabs.count():
            self.tabs.setCurrentIndex(index)

    def sound_enabled(self) -> bool:
        return self.sound_checkbox.isChecked()

    def _verification_toggle_changed(self, _checked: bool) -> None:
        self.verification_rsync_checkbox.setEnabled(
            self.verification_checkbox.isChecked()
        )

    def _rsync_toggle_changed(self, checked: bool) -> None:
        if checked and not self.verification_checkbox.isChecked():
            self.verification_checkbox.setChecked(True)
        self.verification_rsync_checkbox.setEnabled(
            self.verification_checkbox.isChecked()
        )

    def verification_enabled(self) -> bool:
        return self.verification_checkbox.isChecked()

    def rsync_program(self) -> str:
        return self.rsync_program_edit.text().strip()

    def logging_enabled(self) -> bool:
        return self.session_logging_checkbox.isChecked()

    def _update_logging_dependencies(self, _checked: bool | None = None) -> None:
        session = self.session_logging_checkbox.isChecked()
        self.rsync_output_checkbox.setEnabled(session)
        if not session and self.rsync_output_checkbox.isChecked():
            self.rsync_output_checkbox.setChecked(False)
        runs_on = session and self.rsync_output_checkbox.isChecked()
        for box in (
            self.rsync_compare_checkbox,
            self.rsync_metadata_checkbox,
            self.rsync_synchronization_checkbox,
            self.rsync_verification_checkbox,
        ):
            box.setEnabled(runs_on)

    def rsync_output_logging(self) -> bool:
        return self.rsync_output_checkbox.isChecked()

    def rsync_log_compare(self) -> bool:
        return self.rsync_compare_checkbox.isChecked()

    def rsync_log_metadata(self) -> bool:
        return self.rsync_metadata_checkbox.isChecked()

    def rsync_log_synchronization(self) -> bool:
        return self.rsync_synchronization_checkbox.isChecked()

    def rsync_log_verification(self) -> bool:
        return self.rsync_verification_checkbox.isChecked()

    def size_warning_mb(self) -> int:
        return self.size_warning_spin.value()

    def search_regex(self) -> bool:
        return self.search_regex_checkbox.isChecked()

    def size_binary(self) -> bool:
        return self.size_base_combo.currentIndex() == 0

    def size_decimals(self) -> int:
        return self.size_decimals_spin.value()

    def size_max_length(self) -> int:
        return self.size_max_length_spin.value()

    def size_space(self) -> bool:
        return self.size_space_checkbox.isChecked()

    def size_italic_units(self) -> bool:
        return self.size_italic_checkbox.isChecked()

    def metadata_two_pass(self) -> bool:
        return self.metadata_two_pass_checkbox.isChecked()

    def inventory_preload(self) -> bool:
        return self.inventory_preload_checkbox.isChecked()

    def python_view(self) -> bool:
        return self.python_view_checkbox.isChecked()

    def timing_logging(self) -> bool:
        return self.timing_logging_checkbox.isChecked()

    def detect_inherited_conflicts(self) -> bool:
        return self.inherited_checkbox.isChecked()

    def verification_rsync(self) -> bool:
        return (
            self.verification_enabled()
            and self.verification_rsync_checkbox.isChecked()
        )

    def set_action_colours(
        self, colours: dict[ChangeAction, str | None] | None
    ) -> None:
        """Show the colours of the actions."""
        self.colour_table.setRowCount(0)
        for action, default in DEFAULT_COLOURS.items():
            row = self.colour_table.rowCount()
            self.colour_table.insertRow(row)
            self.colour_table.setItem(
                row, 0, QTableWidgetItem(ACTION_LABELS.get(action, action.value))
            )
            value = colours.get(action, default) if colours else default
            self._set_colour(row, value)
            marked = QTableWidgetItem("")
            marked.setFlags(
                Qt.ItemFlag.ItemIsEnabled
                | Qt.ItemFlag.ItemIsSelectable
                | Qt.ItemFlag.ItemIsUserCheckable
            )
            marked.setCheckState(
                Qt.CheckState.Checked if value else Qt.CheckState.Unchecked
            )
            self.colour_table.setItem(row, 2, marked)

    def action_colours(self) -> dict[ChangeAction, str | None]:
        """The colours the page describes."""
        colours: dict[ChangeAction, str | None] = {}
        for row in range(self.colour_table.rowCount()):
            name = self.colour_table.item(row, 0)
            if name is None:
                continue
            action = next(
                (
                    action
                    for action in DEFAULT_COLOURS
                    if ACTION_LABELS.get(action, action.value) == name.text()
                ),
                None,
            )
            if action is None:
                continue
            marked = self.colour_table.item(row, 2)
            if marked is not None and marked.checkState() != Qt.CheckState.Checked:
                colours[action] = None
                continue
            item = self.colour_table.item(row, 1)
            colours[action] = item.text() if item is not None else None
        return colours

    def _set_colour(self, row: int, value: str | None) -> None:
        """Show one colour in the table."""
        item = QTableWidgetItem(value or "")
        if value:
            colour = QColor(value)
            item.setBackground(QBrush(colour))
            # A readable text on the colour itself.
            item.setForeground(
                QBrush(QColor("#000000") if colour.lightness() > 128 else QColor("#ffffff"))
            )
            item.setToolTip(value)
        self.colour_table.setItem(row, 1, item)

    def _colour_clicked(self, row: int, column: int) -> None:
        """Open the colour picker of one action."""
        if column != 1:
            return
        item = self.colour_table.item(row, 1)
        current = QColor(item.text()) if item is not None else QColor()
        chosen = QColorDialog.getColor(current, self, "Decision colour")
        if not chosen.isValid():
            return
        self._set_colour(row, chosen.name())
        marked = self.colour_table.item(row, 2)
        if marked is not None and marked.checkState() != Qt.CheckState.Checked:
            marked.setCheckState(Qt.CheckState.Checked)

    def _reset_defaults(self) -> None:
        """Reset only the tab that is currently visible (Qt C24)."""
        from PySide6.QtWidgets import QMessageBox

        section = SECTIONS[self.tabs.currentIndex()]
        answer = QMessageBox.question(
            self,
            "Restore defaults",
            f"Restore the default values of the {self.tabs.tabText(self.tabs.currentIndex())} tab?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        if section == "general":
            self.sound_checkbox.setChecked(False)
            self.set_action_colours(None)
        elif section == "logging":
            self.session_logging_checkbox.setChecked(True)
            self.rsync_output_checkbox.setEnabled(True)
            self.rsync_output_checkbox.setChecked(False)
            for box in (
                self.rsync_compare_checkbox,
                self.rsync_metadata_checkbox,
                self.rsync_synchronization_checkbox,
                self.rsync_verification_checkbox,
            ):
                box.setChecked(True)
            self.size_warning_spin.setValue(1024)
            self._update_logging_dependencies()
        elif section == "tools":
            from qpy_rsync.services.external_tools import ExternalTool

            self.tools_panel.set_tools(
                [],
                ExternalTool(name="Diff Tool", command="", is_diff=True),
            )
        elif section == "advanced":
            self.verification_checkbox.setChecked(False)
            self.verification_rsync_checkbox.setChecked(False)
            self.inherited_checkbox.setChecked(False)
            self.metadata_two_pass_checkbox.setChecked(False)
            self.inventory_preload_checkbox.setChecked(False)
            self.python_view_checkbox.setChecked(False)
            self.timing_logging_checkbox.setChecked(False)
            self.rsync_program_edit.setText("rsync")

    def external_tools(self) -> list[ExternalTool]:
        """The tools the page describes."""
        return self.tools_panel.tools()

    def diff_command(self) -> str:
        """The diff tool command the page describes."""
        return self.tools_panel.diff_command()

    def diff_tool(self) -> ExternalTool:
        """The fixed diff tool the page describes."""
        return self.tools_panel.diff_tool()

    def done(self, result: int) -> None:  # noqa: D102
        # The panels belong to the main window; keep them alive when the
        # dialog closes, otherwise their widgets would be destroyed.
        for widget in (self._log_panel, self._backup_panel):
            widget.setParent(self._holder)
            widget.setVisible(False)
        super().done(result)
