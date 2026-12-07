"""Local capability probes for the optional patched rsync.

`--version` reports the same number for patched and unpatched builds, so the
`--help` text is the cheap local capability signal. Results are cached by
resolved path, size and mtime, like Qt's `RsyncCapabilities`. A remote peer
that rejects the forwarded flag is detected separately from its exit status
and stderr text.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import subprocess

_CACHE: dict[str, bool] = {}
_VERSION_CACHE: dict[str, str] = {}


def resolved_program(program: str) -> str:
    configured = program.strip()
    if not configured:
        configured = "rsync"
    if "/" in configured:
        path = Path(configured).expanduser()
        return str(path.absolute()) if path.exists() else configured
    return shutil.which(configured) or configured


def _cache_key(program: str) -> str:
    path = Path(resolved_program(program))
    try:
        stat = path.stat()
        return f"{path}|{stat.st_size}|{stat.st_mtime_ns}"
    except OSError:
        return str(path)


def _probe(program: str, option: str) -> str:
    try:
        result = subprocess.run(
            [program, option],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout + result.stderr


def supports_fuzzy_tree(program: str) -> bool:
    key = _cache_key(program)
    if key not in _CACHE:
        _CACHE[key] = "--fuzzy-tree" in _probe(program, "--help")
    return _CACHE[key]


def version_line(program: str) -> str:
    key = _cache_key(program)
    if key not in _VERSION_CACHE:
        text = _probe(program, "--version")
        _VERSION_CACHE[key] = (
            text.splitlines()[0].strip() if text.splitlines() else ""
        )
    return _VERSION_CACHE[key]


def clear_cache() -> None:
    _CACHE.clear()
    _VERSION_CACHE.clear()


def is_fuzzy_tree_unknown_option(exit_code: int, stderr_text: str) -> bool:
    return exit_code in (4, 12) and "--fuzzy-tree: unknown option" in stderr_text
