import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialogButtonBox, QWidget

from qpy_rsync.gui.settings_dialog import SECTIONS, SettingsDialog


def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _dialog(**kwargs) -> tuple[SettingsDialog, QWidget, QWidget, QWidget]:
    """A settings dialog with the panels the main window would pass."""
    app()
    holder = QWidget()
    log_panel = QWidget(holder)
    backup_panel = QWidget(holder)
    dialog = SettingsDialog(
        holder,
        holder=holder,
        log_panel=log_panel,
        backup_panel=backup_panel,
        **kwargs,
    )
    return dialog, holder, log_panel, backup_panel


def test_the_dialog_has_a_tab_for_every_section() -> None:
    dialog, _holder, _log, _backup = _dialog()
    titles = [dialog.tabs.tabText(index) for index in range(dialog.tabs.count())]
    assert titles == ["General", "Logging", "Tools", "Advanced"]
    assert len(SECTIONS) == 4


def test_show_section_selects_the_tab() -> None:
    dialog, _holder, _log, _backup = _dialog(section="logging")
    assert dialog.tabs.currentIndex() == SECTIONS.index("logging")
    dialog.show_section("logging")
    assert dialog.tabs.currentIndex() == SECTIONS.index("logging")
    # An unknown section falls back to the first tab.
    dialog.show_section("nonsense")
    assert dialog.tabs.currentIndex() == 0


def test_the_sound_setting_is_read_back() -> None:
    dialog, _holder, _log, _backup = _dialog(sound_enabled=True)
    assert dialog.sound_enabled() is True
    dialog.sound_checkbox.setChecked(False)
    assert dialog.sound_enabled() is False


def test_the_search_regex_setting_is_read_back() -> None:
    dialog, _holder, _log, _backup = _dialog(search_regex=True)
    assert dialog.search_regex() is True
    dialog.search_regex_checkbox.setChecked(False)
    assert dialog.search_regex() is False


def test_the_size_format_settings_are_read_back() -> None:
    from qpy_rsync.storage.settings import app_settings

    settings = app_settings()
    settings.clear()
    settings.setValue("sizes/binary", True)
    settings.setValue("sizes/decimals", 1)
    settings.setValue("sizes/max_length", 6)
    settings.setValue("sizes/space", False)
    settings.setValue("sizes/italic_units", True)
    dialog, _holder, _log, _backup = _dialog()
    assert dialog.size_binary() is True
    assert dialog.size_decimals() == 1
    assert dialog.size_max_length() == 6
    assert dialog.size_space() is False
    assert dialog.size_italic_units() is True
    dialog.size_base_combo.setCurrentIndex(1)
    dialog.size_decimals_spin.setValue(3)
    dialog.size_max_length_spin.setValue(4)
    dialog.size_space_checkbox.setChecked(True)
    dialog.size_italic_checkbox.setChecked(False)
    assert dialog.size_binary() is False
    assert dialog.size_decimals() == 3
    assert dialog.size_max_length() == 4
    assert dialog.size_space() is True
    assert dialog.size_italic_units() is False
    settings.clear()


def test_closing_the_dialog_keeps_the_panels_alive() -> None:
    dialog, holder, log_panel, backup_panel = _dialog()
    dialog.done(0)
    # The panels belong to the main window, so they go back to their holder
    # instead of being destroyed with the dialog.
    assert log_panel.parent() is holder
    assert backup_panel.parent() is holder
    assert log_panel.isVisible() is False
    assert backup_panel.isVisible() is False


def test_the_dialog_offers_ok_and_cancel() -> None:
    dialog, _holder, _log, _backup = _dialog()
    buttons = dialog.findChildren(QDialogButtonBox)
    assert buttons
    standard = buttons[0].standardButtons()
    assert standard & QDialogButtonBox.StandardButton.Ok
    assert standard & QDialogButtonBox.StandardButton.Cancel


def test_the_tools_page_carries_the_tools_and_the_diff_command() -> None:
    from qpy_rsync.services.external_tools import ExternalTool

    dialog, _holder, _log, _backup = _dialog(
        tools=[ExternalTool(name="Kate", command="kate %d/%f")],
        diff_command="meld %a %A",
    )
    tools = dialog.external_tools()
    assert [tool.name for tool in tools] == ["Kate"]
    assert tools[0].command == "kate %d/%f"
    assert dialog.diff_command() == "meld %a %A"
    diff = dialog.diff_tool()
    assert diff.name == "Diff Tool"
    assert diff.command == "meld %a %A"
    assert diff.is_diff is True
    # The Tools tab can be opened on its own.
    dialog.show_section("tools")
    assert dialog.tabs.currentIndex() == SECTIONS.index("tools")


def test_the_colour_page_carries_the_colours_of_the_actions() -> None:
    from qpy_rsync.core.changes import ChangeAction
    from qpy_rsync.gui.action_colours import default_colours

    colours = default_colours()
    dialog, _holder, _log, _backup = _dialog(colours=colours)
    assert dialog.action_colours() == colours

    # An action that is not marked reads back as disabled.
    colours[ChangeAction.UPDATE_METADATA] = None
    dialog.set_action_colours(colours)
    assert dialog.action_colours()[ChangeAction.UPDATE_METADATA] is None
    assert dialog.action_colours()[ChangeAction.CREATE] is not None


def test_command_preview_does_not_grow_with_long_commands() -> None:
    from qpy_rsync.gui.command_preview import CommandPreview

    app()
    preview = CommandPreview()
    preview.setText("rsync " + " ".join(f"--option-{i}" for i in range(200)))
    cap = preview.fontMetrics().lineSpacing() * preview.MAX_VISIBLE_LINES + 12
    assert preview.minimumHeight() <= cap


def test_log_size_warning_default_and_round_trip() -> None:
    from PySide6.QtWidgets import QSpinBox

    dialog, _holder, _log, _backup = _dialog()
    spin = dialog.findChild(QSpinBox, "size-warning-spin")
    assert spin is not None
    assert spin.value() == 1024
    assert dialog.tabs.widget(1).isAncestorOf(spin)
    assert not dialog.tabs.widget(3).isAncestorOf(spin)
    spin.setValue(64)
    assert dialog.size_warning_mb() == 64
    dialog.close()


def test_rsync_program_setting_is_read_back() -> None:
    from PySide6.QtWidgets import QLineEdit

    dialog, _holder, _log, _backup = _dialog(rsync_program="/opt/bin/rsync")
    edit = dialog.findChild(QLineEdit, "rsync-program-edit")
    assert edit is not None
    assert edit.text() == "/opt/bin/rsync"
    edit.setText("rsync-next")
    assert dialog.rsync_program() == "rsync-next"
    dialog.close()


def test_defaults_button_resets_only_the_current_tab(monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *_a, **_k: QMessageBox.StandardButton.Yes),
    )
    dialog, _holder, _log, _backup = _dialog(rsync_program="/custom/rsync")
    dialog.sound_checkbox.setChecked(True)
    dialog.rsync_program_edit.setText("/custom/rsync")
    dialog.size_warning_spin.setValue(64)

    dialog.tabs.setCurrentIndex(0)  # General
    dialog._reset_defaults()
    assert not dialog.sound_checkbox.isChecked()
    assert dialog.rsync_program_edit.text() == "/custom/rsync"
    assert dialog.size_warning_spin.value() == 64

    dialog.tabs.setCurrentIndex(3)  # Advanced
    dialog._reset_defaults()
    assert dialog.rsync_program_edit.text() == "rsync"
    assert dialog.size_warning_spin.value() == 64

    dialog.tabs.setCurrentIndex(1)  # Logging
    dialog._reset_defaults()
    assert dialog.size_warning_spin.value() == 1024
    dialog.close()


def test_defaults_button_resets_the_tools_tab(monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    from qpy_rsync.services.external_tools import ExternalTool

    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *_a, **_k: QMessageBox.StandardButton.Yes),
    )
    dialog, _holder, _log, _backup = _dialog(
        tools=[ExternalTool(name="Kate", command="kate %d/%f")],
        diff_tool=ExternalTool(
            name="ComparePro",
            command="comparepro %a %A",
            enabled=False,
            directories=True,
            is_diff=True,
        ),
    )
    dialog.tabs.setCurrentIndex(2)  # Tools
    dialog._reset_defaults()
    assert dialog.external_tools() == []
    diff = dialog.diff_tool()
    assert diff.name == "Diff Tool"
    assert diff.command == ""
    assert diff.enabled is True
    assert diff.directories is False
    assert diff.is_diff is True
    dialog.close()


def test_logging_tab_run_toggles_and_dependencies(monkeypatch) -> None:
    from PySide6.QtWidgets import QMessageBox

    dialog, _holder, _log, _backup = _dialog(
        logging_enabled=True,
        rsync_output_logging=True,
        rsync_log_compare=False,
        rsync_log_synchronization=True,
    )
    assert dialog.logging_enabled() is True
    assert dialog.rsync_output_logging() is True
    assert dialog.rsync_log_compare() is False
    assert dialog.rsync_log_metadata() is True
    assert dialog.rsync_compare_checkbox.isEnabled()

    dialog.session_logging_checkbox.setChecked(False)
    assert dialog.rsync_output_logging() is False
    assert not dialog.rsync_output_checkbox.isEnabled()
    assert not dialog.rsync_compare_checkbox.isEnabled()

    monkeypatch.setattr(
        QMessageBox,
        "question",
        staticmethod(lambda *_a, **_k: QMessageBox.StandardButton.Yes),
    )
    dialog.tabs.setCurrentIndex(1)  # Logging
    dialog._reset_defaults()
    assert dialog.logging_enabled() is True
    assert dialog.rsync_output_logging() is False
    assert dialog.rsync_log_compare() is True
    assert not dialog.rsync_compare_checkbox.isEnabled()
    dialog.close()


def test_edits_survive_tab_switches() -> None:
    dialog, _holder, _log, _backup = _dialog()
    dialog.sound_checkbox.setChecked(True)
    dialog.size_warning_spin.setValue(64)
    dialog.tabs.setCurrentIndex(3)
    dialog.tabs.setCurrentIndex(0)
    assert dialog.sound_checkbox.isChecked()
    dialog.tabs.setCurrentIndex(3)
    assert dialog.size_warning_spin.value() == 64
    dialog.close()
