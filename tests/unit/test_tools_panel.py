import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from qpy_rsync.gui.tools_panel import ExternalToolDialog, ToolsPanel
from qpy_rsync.services.external_tools import ExternalTool


def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_the_tools_page_shows_the_tools_and_the_diff_command() -> None:
    app()
    panel = ToolsPanel(
        tools=[
            ExternalTool(name="Kate", command="kate %d/%f"),
            ExternalTool(name="Meld", command="meld %D %d", enabled=False),
        ],
        diff_command="meld %a %A",
    )
    tools = panel.tools()
    assert [tool.name for tool in tools] == ["Kate", "Meld"]
    assert tools[0].command == "kate %d/%f"
    assert tools[1].enabled is False
    assert panel.diff_command() == "meld %a %A"

    panel.set_tools([])
    assert panel.tools() == []
    assert panel.diff_command() == "meld %a %A"


def test_the_window_offers_the_configured_tools(tmp_path, monkeypatch) -> None:
    from qpy_rsync.gui.main_window import MainWindow
    from qpy_rsync.services.external_tools import save_tools
    from qpy_rsync.storage.settings import app_settings

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    app_settings().clear()
    save_tools([ExternalTool(name="Kate", command="kate %d/%f")])

    application = app()
    window = MainWindow()
    assert [tool.name for tool in window.comparison._external_tools] == ["Kate"]
    window.close()
    application.processEvents()


def test_the_context_menu_offers_the_tools() -> None:
    from qpy_rsync.gui.flat_comparison_view import FlatComparisonView
    from qpy_rsync.core.changes import Change, ChangeAction, ObjectKind

    application = app()
    view = FlatComparisonView()
    view.set_changes(
        [
            Change("docs/a.txt", ChangeAction.UPDATE_CONTENT, ObjectKind.FILE, ">f"),
        ]
    )
    view.set_external_tools([ExternalTool(name="Kate", command="kate %d/%f")])
    index = view.model.index_for_path("docs/a.txt")
    row = view.model.row_data(index.row())
    _menu, actions = view._build_context_menu(
        view.source, "docs/a.txt", index.data(Qt.ItemDataRole.UserRole), row
    )
    assert len(actions["tools"]) == 1
    entry = actions["tools"][0]
    assert entry.text().startswith("Open with Kate")
    # The entry carries the tool, the path, the pane and the kind of item.
    assert entry.data() == ("Kate", "docs/a.txt", "source", False)
    view.close()
    application.processEvents()


def test_a_configured_tool_runs_on_the_item() -> None:
    import sys

    from qpy_rsync.core.endpoints import parse_endpoint
    from qpy_rsync.core.models import SyncProfile
    from qpy_rsync.gui.main_window import MainWindow

    application = app()
    window = MainWindow()
    window._active_profile = SyncProfile(
        name="test",
        source=parse_endpoint("/home/user/src"),
        destination=parse_endpoint("/home/user/dst"),
    )
    window._external_tools = [
        ExternalTool(name="Noop", command=f"{sys.executable} -c pass")
    ]
    window._run_external_tool("Noop", "docs/a.txt", "source", False)
    application.processEvents()

    assert "Started Noop." in window.status_edit.text()
    assert any("pass" in line for line in window.log.toPlainText().splitlines())
    window.close()
    application.processEvents()


def test_external_tool_dialog_add_and_edit_round_trip_directories() -> None:
    app()
    dialog = ExternalToolDialog()
    dialog.name_edit.setText("Kate")
    dialog.command_edit.setText("kate %d/%f")
    dialog.directories_box.setChecked(True)
    tool = dialog.tool()
    assert tool.directories is True
    dialog.close()

    existing = ExternalTool(
        name="Meld", command="meld %a", directories=True, journal=True
    )
    editor = ExternalToolDialog(tool=existing)
    assert editor.directories_box.isChecked() is True
    assert editor.journal_box.isChecked() is True
    editor.directories_box.setChecked(False)
    edited = editor.tool()
    assert edited.directories is False
    assert edited.journal is True
    editor.close()


def test_tools_panel_add_tool_uses_dialog_tool(monkeypatch) -> None:
    from PySide6.QtWidgets import QDialog

    app()
    panel = ToolsPanel()
    original_exec = ExternalToolDialog.exec

    def fake_exec(self) -> int:
        self.name_edit.setText("Kate")
        self.command_edit.setText("kate %d/%f")
        self.directories_box.setChecked(True)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(ExternalToolDialog, "exec", fake_exec)
    try:
        panel.add_button.click()
    finally:
        monkeypatch.setattr(ExternalToolDialog, "exec", original_exec)
    tools = panel.tools()
    assert len(tools) == 1
    assert tools[0].name == "Kate"
    assert tools[0].directories is True
    panel.close()
