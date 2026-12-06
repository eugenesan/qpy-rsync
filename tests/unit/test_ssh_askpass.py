from pathlib import Path

from qpy_rsync.backend.ssh_askpass import askpass_environment, discover_askpass


def _helper(tmp_path: Path, name: str = "askpass") -> Path:
    helper = tmp_path / name
    helper.write_text("#!/bin/sh\nexit 0\n")
    helper.chmod(0o700)
    return helper


def test_explicit_executable_ssh_askpass_is_passed_through(tmp_path: Path) -> None:
    helper = _helper(tmp_path)
    env = {"SSH_ASKPASS": str(helper), "PATH": "", "DISPLAY": ":0"}
    config = discover_askpass(env)
    assert config is not None
    assert config.executable == str(helper)
    assert config.source == "SSH_ASKPASS"

    result = askpass_environment(env)
    assert result["SSH_ASKPASS"] == str(helper)
    assert "SSH_ASKPASS_REQUIRE" not in result
    assert result["DISPLAY"] == ":0"


def test_missing_askpass_and_display_are_not_an_error() -> None:
    # Key-only/agent authentication works headlessly: no helper is searched,
    # no exception is raised, and the child environment stays empty.
    assert askpass_environment({"PATH": "", "SSH_ASKPASS": ""}) == {}
    assert discover_askpass({"SSH_ASKPASS": "/nonexistent/qpy-askpass"}) is None


def test_headless_session_variables_are_forwarded() -> None:
    result = askpass_environment(
        {"DISPLAY": ":50", "XDG_RUNTIME_DIR": "/run/user/1000"}
    )
    assert result == {
        "DISPLAY": ":50",
        "XDG_RUNTIME_DIR": "/run/user/1000",
    }


def test_wayland_session_does_not_force_qt_platform(tmp_path: Path) -> None:
    result = askpass_environment(
        {
            "SSH_ASKPASS": str(_helper(tmp_path, "ksshaskpass")),
            "PATH": "",
            "WAYLAND_DISPLAY": "wayland-0",
            "XDG_RUNTIME_DIR": "/run/user/1000",
        }
    )
    assert result["WAYLAND_DISPLAY"] == "wayland-0"
    assert result["XDG_RUNTIME_DIR"] == "/run/user/1000"
    assert "QT_QPA_PLATFORM" not in result


def test_existing_qt_platform_is_not_forwarded(tmp_path: Path) -> None:
    result = askpass_environment(
        {
            "SSH_ASKPASS": str(_helper(tmp_path)),
            "PATH": "",
            "QT_QPA_PLATFORM": "xcb",
            "DISPLAY": ":0",
        }
    )
    assert result["DISPLAY"] == ":0"
    assert "QT_QPA_PLATFORM" not in result


def test_x11_display_and_authority_are_explicitly_forwarded(tmp_path: Path) -> None:
    result = askpass_environment(
        {
            "SSH_ASKPASS": str(_helper(tmp_path, "ksshaskpass")),
            "PATH": "",
            "DISPLAY": ":0",
            "XAUTHORITY": "/run/user/1000/xauth_test",
            "DBUS_SESSION_BUS_ADDRESS": "unix:path=/run/user/1000/bus",
            "DESKTOP_STARTUP_ID": "qpy-rsync;1",
        }
    )
    assert result["DISPLAY"] == ":0"
    assert result["XAUTHORITY"] == "/run/user/1000/xauth_test"
    assert result["DBUS_SESSION_BUS_ADDRESS"] == "unix:path=/run/user/1000/bus"
    assert result["DESKTOP_STARTUP_ID"] == "qpy-rsync;1"
    assert "QT_QPA_PLATFORM" not in result


def test_askpass_is_not_searched_on_path(tmp_path: Path) -> None:
    helper = _helper(tmp_path, "ksshaskpass")
    result = askpass_environment({"PATH": str(tmp_path), "DISPLAY": ":0"})
    assert "SSH_ASKPASS" not in result
    assert result["DISPLAY"] == ":0"
