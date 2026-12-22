from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys

from PySide6.QtWidgets import QMessageBox, QWidget

from qpy_rsync import __version__

_DESCRIPTION = (
    "A preview-driven frontend for rsync.\n\n"
    "Source and Destination are compared with a dry run, the selected "
    "decisions are verified and only then written. Every command is shown in "
    "the journal before it runs."
)


def version_string() -> str:
    """The version of the application, with the commit when it runs from one."""
    text = f"qpy-rsync {__version__}"
    stamp = build_stamp()
    if stamp:
        text = f"{text} ({stamp})"
    return text


def app_binary_path() -> str:
    """The real path of the launcher or installed application entry point."""
    env_path = os.environ.get("QPY_RSYNC_APP_PATH", "").strip()
    if env_path:
        try:
            return str(Path(env_path).resolve())
        except OSError:
            return env_path
    argv0 = sys.argv[0] if sys.argv else ""
    if argv0:
        try:
            candidate = Path(argv0)
            if candidate.exists():
                return str(candidate.resolve())
        except OSError:
            pass
        import shutil

        found = shutil.which(argv0)
        if found:
            try:
                return str(Path(found).resolve())
            except OSError:
                pass
    try:
        return str(Path(sys.executable).resolve())
    except OSError:
        return sys.executable or ""


def app_identity() -> str:
    """The journal identity line: version, build commit and launcher path."""
    text = version_string()
    return f"{text}: {app_binary_path()}"


def build_stamp() -> str:
    """The commit of the build, when one is known.

    The application often runs from a copy that is synchronized from
    another machine, so the commit tells which build is on the screen.
    The launcher exports QPY_RSYNC_GIT_COMMIT; a checkout or a packaged
    build carries it in .git or a BUILD_COMMIT file.
    """
    env_stamp = os.environ.get("QPY_RSYNC_GIT_COMMIT", "").strip()
    if env_stamp:
        return env_stamp
    here = Path(__file__).resolve()
    package_dir = here.parent.parent
    root = here.parents[3]
    for directory in (root, here.parents[2]):
        if not (directory / ".git").exists():
            continue
        try:
            result = subprocess.run(
                ("git", "rev-parse", "--short", "HEAD"),
                cwd=directory,
                capture_output=True,
                text=True,
                timeout=2,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout.strip()
    try:
        from qpy_rsync import _build_commit

        stamp = str(getattr(_build_commit, "BUILD_COMMIT", "")).strip()
        if stamp:
            return stamp
    except ImportError:
        pass
    for directory in (package_dir, root, root / "src" if root.exists() else root):
        stamp_file = directory / "BUILD_COMMIT"
        if not stamp_file.is_file():
            continue
        try:
            stamp = stamp_file.read_text(encoding="utf-8").strip()
        except OSError:
            stamp = ""
        if stamp:
            return stamp
    return ""


def show_about(parent: QWidget | None = None) -> None:
    """Show the About dialog of the application."""
    from PySide6 import __version__ as pyside_version

    stamp = build_stamp()
    version = f"qpy-rsync {__version__}"
    if stamp:
        version = f"{version} ({stamp})"
    text = (
        f"{version}\n\n"
        f"{_DESCRIPTION}\n\n"
        f"PySide6 {pyside_version}\n"
        f"Python {sys.version.split()[0]}"
    )
    QMessageBox.about(parent, "About qpy-rsync", text)
