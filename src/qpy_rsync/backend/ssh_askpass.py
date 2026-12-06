from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

_SESSION_VARIABLES = (
    "DISPLAY",
    "XAUTHORITY",
    "WAYLAND_DISPLAY",
    "XDG_RUNTIME_DIR",
    "DBUS_SESSION_BUS_ADDRESS",
    "DESKTOP_STARTUP_ID",
)


@dataclass(slots=True, frozen=True)
class AskpassConfiguration:
    executable: str
    source: str


def discover_askpass(environment: dict[str, str] | None = None) -> AskpassConfiguration | None:
    """The user-provided askpass helper, if it is an executable file.

    We deliberately do not search ``PATH``: an installed helper may belong to
    a different desktop session, and key-only or ssh-agent authentication must
    keep working without one.
    """
    env = os.environ if environment is None else environment
    configured = env.get("SSH_ASKPASS", "").strip()
    if not configured:
        return None
    path = Path(configured).expanduser()
    if path.is_file() and os.access(path, os.X_OK):
        return AskpassConfiguration(str(path), "SSH_ASKPASS")
    return None


def askpass_environment(environment: dict[str, str] | None = None) -> dict[str, str]:
    """Pass through configured askpass and session variables, never force a prompt.

    Remote runs work headlessly with an unlocked key or ssh-agent: neither a
    helper nor a graphical session is required. We never set
    ``SSH_ASKPASS_REQUIRE=force`` (it would make ssh prompt for unrelated keys)
    and never export ``QT_QPA_PLATFORM`` (that selects this app's plugin, not
    ssh's).
    """
    env = os.environ if environment is None else environment
    result: dict[str, str] = {}
    config = discover_askpass(env)
    if config is not None:
        result["SSH_ASKPASS"] = config.executable
    for name in _SESSION_VARIABLES:
        value = env.get(name, "").strip()
        if value:
            result[name] = value
    return result
