"""One temporary-file root for a qpy-rsync session.

Qt keeps rules, rsync spool files, diff staging and reports under
``<temp>/qt-rsync.<PID>/`` and removes the tree when the window closes. qpy
uses in-process ``QProcess`` pipes rather than spool files, but the same root
keeps decision rules and diff staging out of the user's temp directory and
makes cleanup deterministic.

The module is refcounted: the main window acquires it for its lifetime and
each temporary filter/diff context acquires it while it is open.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import tempfile

_COUNT = 0
_ROOT: Path | None = None


def root_path() -> Path:
    """The session root, whether or not it has been created yet."""
    return Path(tempfile.gettempdir()) / f"qt-rsync.{os.getpid()}"


def acquire_temp_root() -> Path:
    """Create (once) and return the session temp root."""
    global _COUNT, _ROOT
    path = root_path()
    path.mkdir(parents=True, exist_ok=True)
    _ROOT = path
    _COUNT += 1
    return path


def release_temp_root() -> None:
    """Drop one reference; remove the tree when the last one is gone."""
    global _COUNT, _ROOT
    if _COUNT <= 0:
        return
    _COUNT -= 1
    if _COUNT == 0 and _ROOT is not None:
        shutil.rmtree(_ROOT, ignore_errors=True)
        _ROOT = None


def current_temp_root() -> Path | None:
    return _ROOT


def _allocate(name: str) -> Path:
    root = acquire_temp_root()
    candidate = root / name
    if not candidate.exists():
        return candidate
    stem, suffix = candidate.stem, candidate.suffix
    index = 2
    while True:
        candidate = root / f"{stem}-{index}{suffix}"
        if not candidate.exists():
            return candidate
        index += 1


def rules_path() -> Path:
    """A private rsync merge file for the current decision plan."""
    return _allocate("plan.rules")


def rsync_spool_path(number: int) -> Path:
    """A numbered rsync stdout spool path (for runners that use spool files)."""
    root = acquire_temp_root()
    return root / f"rsync-{number}"


def diff_directory() -> Path:
    """A private directory for staging remote files for a diff tool."""
    path = _allocate("diff")
    path.mkdir(parents=True, exist_ok=True)
    return path


def report_path(name: str) -> Path:
    root = acquire_temp_root()
    return root / name
