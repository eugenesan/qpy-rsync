"""The settings page for the external tools.

The page lists the tools the user can run on an item of the comparison.
Row zero is always the fixed diff tool (Qt parity): it has the same
editable columns and flags as an external tool, cannot be removed, and
an empty command uses the automatically detected diff tool.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from qpy_rsync.services.external_tools import (
    PLACEHOLDER_HELP,
    ExternalTool,
    ExternalToolError,
    unknown_placeholders,
)

from .dialog_state import apply_saved_dialog_size
from .window_hints import apply_close_only_hints

COLUMNS = ("Name", "Command", "Options", "Enabled", "Directories", "Journal", "Terminal")

_DEFAULT_DIFF = ExternalTool(name="Diff Tool", command="", is_diff=True)


def _as_diff_tool(tool: ExternalTool) -> ExternalTool:
    """The diff tool with the fixed-row invariants applied."""
    return ExternalTool(
        name=tool.name.strip() or "Diff Tool",
        command=tool.command.strip(),
        options=tool.options,
        enabled=tool.enabled,
        journal=tool.journal,
        terminal=tool.terminal,
        directories=tool.directories,
        is_diff=True,
    )


class ExternalToolDialog(QDialog):
    """Edit one external tool (or the diff tool, with ``is_diff``)."""

    def __init__(
        self,
        parent: QWidget | None = None,
        tool: ExternalTool | None = None,
        *,
        is_diff: bool = False,
    ) -> None:
        super().__init__(parent)
        apply_close_only_hints(self)
        self._is_diff = is_diff or bool(tool is not None and tool.is_diff)
        self.setWindowTitle("Diff tool" if self._is_diff else "External tool")
        self.resize(560, 460)
        apply_saved_dialog_size(self, "external-tool", (560, 460))

        layout = QVBoxLayout(self)
        self.name_edit = QLineEdit(self)
        self.name_edit.setPlaceholderText("Diff Tool" if self._is_diff else "Kate")
        self.command_edit = QLineEdit(self)
        self.command_edit.setPlaceholderText(
            "empty detects the diff tool automatically"
            if self._is_diff
            else "kate %d/%f"
        )
        self.options_edit = QLineEdit(self)
        self.options_edit.setPlaceholderText("options for the tool")

        form = QVBoxLayout()
        for label, edit in (
            ("Name", self.name_edit),
            ("Command", self.command_edit),
            ("Options", self.options_edit),
        ):
            caption = QLabel(label, self)
            form.addWidget(caption)
            form.addWidget(edit)
        layout.addLayout(form)

        self.enabled_box = QCheckBox("Offer the tool in the context menu", self)
        self.enabled_box.setChecked(True)
        layout.addWidget(self.enabled_box)
        self.directories_box = QCheckBox("Allow the tool on directories", self)
        self.directories_box.setToolTip(
            "Off by default: the tool is only offered for files. "
            "Turn on for tools such as a terminal or file manager "
            "that also accept a directory."
        )
        layout.addWidget(self.directories_box)
        self.journal_box = QCheckBox("Send the tool's output to the Journal", self)
        self.journal_box.setToolTip(
            "Run the command in the background and append its "
            "stdout and stderr to the session journal (and log). "
            "Use this for non-interactive CLI tools."
        )
        layout.addWidget(self.journal_box)
        self.terminal_box = QCheckBox("Run the tool in a terminal window", self)
        self.terminal_box.setToolTip(
            "Launch the command in the system terminal emulator "
            "instead of detaching it without a console. Journal "
            "output is not captured in this mode; the command line "
            "is still journaled."
        )
        layout.addWidget(self.terminal_box)

        self.warning = QLabel(self)
        self.warning.setObjectName("tool-placeholder-warning")
        self.warning.setWordWrap(True)
        self.warning.setVisible(False)
        layout.addWidget(self.warning)

        help_box = QGroupBox("Placeholders", self)
        help_layout = QVBoxLayout(help_box)
        help_text = "\n".join(
            f"{name}   {text}" for name, text in PLACEHOLDER_HELP
        )
        help_label = QLabel(help_text, help_box)
        help_label.setTextFormat(Qt.TextFormat.PlainText)
        help_label.setWordWrap(True)
        help_layout.addWidget(help_label)
        layout.addWidget(help_box, 1)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        if tool is not None:
            self.name_edit.setText(tool.name)
            self.command_edit.setText(tool.command)
            self.options_edit.setText(tool.options)
            self.enabled_box.setChecked(tool.enabled)
            self.directories_box.setChecked(tool.directories)
            self.journal_box.setChecked(tool.journal)
            self.terminal_box.setChecked(tool.terminal)
            if tool.terminal:
                self.journal_box.setEnabled(False)
                self.journal_box.setChecked(False)
        self.terminal_box.toggled.connect(self._terminal_toggled)
        self.command_edit.textChanged.connect(self._check_command)

    def _terminal_toggled(self, checked: bool) -> None:
        self.journal_box.setEnabled(not checked)
        if checked:
            self.journal_box.setChecked(False)

    def _check_command(self) -> None:
        """Warn about a placeholder that the tool does not know."""
        command = self.command_edit.text()
        unknown = unknown_placeholders(command)
        if unknown:
            self.warning.setText(
                "Unknown placeholder(s): " + ", ".join(sorted(unknown))
            )
            self.warning.setVisible(True)
        else:
            self.warning.setVisible(False)

    def tool(self) -> ExternalTool:
        """The tool the dialog describes."""
        name = self.name_edit.text().strip()
        command = self.command_edit.text().strip()
        if not name or (not command and not self._is_diff):
            raise ExternalToolError(
                "The diff tool needs a name."
                if self._is_diff
                else "A tool needs a name and a command."
            )
        return ExternalTool(
            name=name,
            command=command,
            options=self.options_edit.text().strip(),
            enabled=self.enabled_box.isChecked(),
            journal=self.journal_box.isChecked() and not self.terminal_box.isChecked(),
            terminal=self.terminal_box.isChecked(),
            directories=self.directories_box.isChecked(),
            is_diff=self._is_diff,
        )


class ToolsPanel(QWidget):
    """The Tools settings page: the diff tool first, then external tools."""

    def __init__(
        self,
        parent: QWidget | None = None,
        tools: list[ExternalTool] | None = None,
        diff_command: str = "",
        *,
        diff_tool: ExternalTool | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("tools-panel")
        layout = QVBoxLayout(self)

        caption = QLabel(
            "Tools that the context menu offers on an item. The first row is "
            "the diff tool: it cannot be removed, and an empty command uses "
            "the automatically detected diff tool.",
            self,
        )
        caption.setWordWrap(True)
        layout.addWidget(caption)

        self.table = QTableWidget(0, len(COLUMNS), self)
        self.table.setHorizontalHeaderLabels(list(COLUMNS))
        self.table.setSelectionBehavior(
            QAbstractItemView.SelectionBehavior.SelectRows
        )
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        for column in range(2, len(COLUMNS)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.table, 1)

        buttons = QHBoxLayout()
        self.add_button = QPushButton("Add...", self)
        self.edit_button = QPushButton("Edit...", self)
        self.remove_button = QPushButton("Remove", self)
        for button in (self.add_button, self.edit_button, self.remove_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.add_button.clicked.connect(self._add_tool)
        self.edit_button.clicked.connect(self._edit_tool)
        self.remove_button.clicked.connect(self._remove_tools)
        self.table.cellDoubleClicked.connect(lambda _row, _col: self._edit_tool())

        if diff_tool is not None:
            initial_diff = _as_diff_tool(diff_tool)
        elif diff_command:
            initial_diff = _as_diff_tool(
                ExternalTool(name="Diff Tool", command=diff_command)
            )
        else:
            initial_diff = _DEFAULT_DIFF
        self.set_tools(tools or [], initial_diff)

    # -- table <-> tools ---------------------------------------------------

    def _append_row(self, tool: ExternalTool) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QTableWidgetItem(tool.name))
        self.table.setItem(row, 1, QTableWidgetItem(tool.command))
        self.table.setItem(row, 2, QTableWidgetItem(tool.options))
        for column, checked in (
            (3, tool.enabled),
            (4, tool.directories),
            (5, tool.journal),
            (6, tool.terminal),
        ):
            item = QTableWidgetItem("")
            item.setFlags(
                Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
                | Qt.ItemFlag.ItemIsUserCheckable
            )
            item.setCheckState(
                Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
            )
            self.table.setItem(row, column, item)

    def _read_row(self, row: int) -> ExternalTool:
        def text(column: int) -> str:
            item = self.table.item(row, column)
            return item.text().strip() if item is not None else ""

        return ExternalTool(
            name=text(0),
            command=text(1),
            options=text(2),
            enabled=self._checked(row, 3),
            directories=self._checked(row, 4),
            journal=self._checked(row, 5),
            terminal=self._checked(row, 6),
            is_diff=row == 0,
        )

    def _checked(self, row: int, column: int) -> bool:
        item = self.table.item(row, column)
        return bool(item and item.checkState() == Qt.CheckState.Checked)

    def tools(self) -> list[ExternalTool]:
        """The external tools the table describes (without the diff row)."""
        return [
            self._read_row(row)
            for row in range(1, self.table.rowCount())
        ]

    def diff_tool(self) -> ExternalTool:
        """The fixed diff tool (row zero of the table)."""
        if self.table.rowCount() == 0:
            return _DEFAULT_DIFF
        return _as_diff_tool(self._read_row(0))

    def set_diff_tool(self, tool: ExternalTool) -> None:
        """Replace the diff row, keeping the external tools."""
        self.set_tools(self.tools(), _as_diff_tool(tool))

    def set_tools(
        self, tools: list[ExternalTool], diff_tool: ExternalTool | None = None
    ) -> None:
        """Show the given tools under a fixed diff row (row zero)."""
        diff = self.diff_tool() if diff_tool is None else _as_diff_tool(diff_tool)
        self.table.setRowCount(0)
        self._append_row(diff)
        for tool in tools:
            if not tool.is_diff:
                self._append_row(tool)
        self.table.setCurrentCell(0, 0)

    # Compatibility with the former separate diff-command field.
    def diff_command(self) -> str:
        """The diff tool command the user wrote."""
        return self.diff_tool().command

    def set_diff_command(self, command: str) -> None:
        tool = self.diff_tool()
        self.set_diff_tool(
            ExternalTool(
                name=tool.name,
                command=command,
                options=tool.options,
                enabled=tool.enabled,
                journal=tool.journal,
                terminal=tool.terminal,
                directories=tool.directories,
                is_diff=True,
            )
        )

    # -- editing ------------------------------------------------------------

    def _selected_row(self) -> int:
        rows = self.table.selectionModel().selectedRows()
        if rows:
            return rows[0].row()
        return self.table.currentRow()

    def _dialog_tool(self, dialog: ExternalToolDialog, is_diff: bool) -> ExternalTool | None:
        """The dialog's tool, warned about like Qt's ``validTool``."""
        try:
            return dialog.tool()
        except ExternalToolError as exc:
            QMessageBox.warning(
                self, "Diff tool" if is_diff else "External tool", str(exc)
            )
            return None

    def _add_tool(self) -> None:
        dialog = ExternalToolDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        tool = self._dialog_tool(dialog, is_diff=False)
        if tool is None:
            return
        self.set_tools([*self.tools(), tool])

    def _edit_tool(self) -> None:
        row = self._selected_row()
        if row < 0 or row >= self.table.rowCount():
            return
        dialog = ExternalToolDialog(self, self._read_row(row))
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        tool = self._dialog_tool(dialog, is_diff=row == 0)
        if tool is None:
            return
        if row == 0:
            self.set_tools(self.tools(), tool)
        else:
            tools = self.tools()
            tools[row - 1] = tool
            self.set_tools(tools)

    def _remove_tools(self) -> None:
        rows = sorted(
            {
                index.row() - 1
                for index in self.table.selectionModel().selectedRows()
            },
            reverse=True,
        )
        tools = self.tools()
        for row in rows:
            if 0 <= row < len(tools):
                del tools[row]
        self.set_tools(tools)
