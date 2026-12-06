"""Reveal a compared item in the desktop file manager.

The freedesktop FileManager1 ``ShowItems`` method selects the item itself,
which is more useful than opening the containing directory. Qt calls the D-Bus
service directly; this build of PySide6 has no ``QtDBus`` module, so the same
service is reached through ``gdbus``. When the service is unavailable or the
call fails, the containing directory is opened instead.
"""

from __future__ import annotations

from pathlib import Path
import subprocess

_SERVICE = "org.freedesktop.FileManager1"
_OBJECT = "/org/freedesktop/FileManager1"


def reveal_file(path: Path) -> bool:
    """Select ``path`` in the file manager, or open its parent directory."""
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    absolute = path.expanduser().absolute()
    uri = QUrl.fromLocalFile(str(absolute)).toString()
    items = "['" + uri.replace("'", "\\'") + "']"
    try:
        result = subprocess.run(
            [
                "gdbus", "call", "--session",
                "--dest", _SERVICE,
                "--object-path", _OBJECT,
                "--method", f"{_SERVICE}.ShowItems",
                items,
                "",
            ],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
        if result.returncode == 0:
            return True
    except (OSError, subprocess.SubprocessError):
        pass
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(absolute.parent)))
