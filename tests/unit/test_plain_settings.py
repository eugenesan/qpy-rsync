"""All persisted settings are plain, human-editable INI scalars."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import re
from pathlib import Path

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from qpy_rsync.core.changes import ChangeAction
from qpy_rsync.gui.action_colours import default_colours, save_colours
from qpy_rsync.gui.main_window import MainWindow
from qpy_rsync.services.external_tools import (
    ExternalTool,
    save_diff_command,
    save_tools,
)
from qpy_rsync.storage.settings import (
    SettingsRouter,
    app_settings,
    config_settings_path,
    settings_path,
)


@pytest.fixture
def isolated_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> SettingsRouter:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    settings = app_settings()
    settings.clear()
    return settings


def _settings_files() -> list[Path]:
    return [path for path in (settings_path(), config_settings_path()) if path.exists()]


def test_settings_are_split_by_category(isolated_settings: SettingsRouter) -> None:
    config_keys = {
        "logging/timing",
        "sound/enabled",
        "search/regex",
        "sizes/binary",
        "verification/enabled",
        "decisions/preserve",
        "advanced/rsync_program",
        "tools/diff/command",
        "colours/actions/create",
        "comparison/backup",
        "comparison/filter-directories",
        "overview/sync-mode",
        "profile/current_path",
    }
    state_keys = {
        "main-window/geometry",
        "main-window/layout-state-normal",
        "comparison/flat-splitter",
        "comparison/flat-source-header",
        "dialogs/settings/size",
        "operation/clock",
    }
    for key in config_keys | state_keys:
        isolated_settings.setValue(key, "value")
    isolated_settings.sync()

    config = QSettings(str(config_settings_path()), QSettings.Format.IniFormat)
    state = QSettings(str(settings_path()), QSettings.Format.IniFormat)
    assert set(config.allKeys()) == config_keys
    assert set(state.allKeys()) == state_keys


def test_settings_router_does_not_migrate_state_preferences(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    state_path = settings_path()
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(
        "[search]\nregex=true\n\n[logging]\ntiming=true\n\n"
        "[main-window]\nmaximized=false\n",
        encoding="utf-8",
    )
    assert not config_settings_path().exists()

    settings = SettingsRouter()
    settings.sync()
    assert settings.value("search/regex", False, type=bool) is False
    assert settings.value("logging/timing", False, type=bool) is False
    assert settings.value("main-window/maximized", True, type=bool) is False

    settings.setValue("sizes/binary", True)
    settings.sync()
    config = QSettings(str(config_settings_path()), QSettings.Format.IniFormat)
    assert config.contains("sizes/binary")
    assert not config.contains("search/regex")
    assert not config.contains("logging/timing")
    state_text = state_path.read_text(encoding="utf-8")
    assert "regex=true" in state_text
    assert "timing=true" in state_text


def test_widget_state_is_written_as_plain_scalars(isolated_settings: SettingsRouter) -> None:
    window = MainWindow()
    window.main_splitter.setSizes([320, 180])
    window.close()
    isolated_settings.sync()

    settings = isolated_settings
    geometry = str(settings.value("main-window/geometry", ""))
    assert re.fullmatch(r"-?\d+,-?\d+,\d+,\d+", geometry)
    assert settings.value("main-window/maximized", False, bool) is False
    for key in (
        "main-window/layout-state-normal",
        "comparison/flat-splitter",
    ):
        value = str(settings.value(key, ""))
        assert re.fullmatch(r"\d+(,\d+)*", value), (key, value)
    # The command preview is a temporary journal entry now, so its splitter
    # state is obsolete and is dropped while restoring the window.
    assert not settings.contains("command-preview/splitter")
    for key in (
        "comparison/flat-source-header",
        "comparison/flat-destination-header",
    ):
        value = str(settings.value(key, ""))
        assert re.fullmatch(r"\d+:\d+:[01](,\d+:\d+:[01])*", value), (key, value)
    for path in _settings_files():
        contents = path.read_text(encoding="utf-8")
        assert "b64:" not in contents
        assert "@ByteArray" not in contents
    assert "maximized=false" in settings_path().read_text(encoding="utf-8")
    QApplication.instance().processEvents()  # type: ignore[union-attr]


def test_tools_and_colours_are_written_as_plain_values(
    isolated_settings: SettingsRouter,
) -> None:
    save_tools(
        [
            ExternalTool(
                name="Editor",
                command="kate %a",
                options="--wait",
                enabled=False,
            )
        ]
    )
    save_diff_command("meld %a %A")
    colours = default_colours()
    colours[ChangeAction.DELETE] = None
    save_colours(colours)

    settings = isolated_settings
    assert settings.value("tools/external/count") == 1
    assert settings.value("tools/external/1/name") == "Editor"
    assert settings.value("tools/diff-command") == "meld %a %A"
    assert settings.value("colours/actions/delete") == ""
    for path in _settings_files():
        contents = path.read_text(encoding="utf-8")
        assert "b64:" not in contents
        assert "@ByteArray" not in contents
