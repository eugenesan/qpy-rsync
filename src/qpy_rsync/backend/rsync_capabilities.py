"""Local capability probes for the optional patched rsync.

The option is validated directly (`rsync --fuzzy-tree --help`); the plain
help text is only a fallback for unusual wrappers. `--version` reports the
same number for patched and unpatched builds. Results are cached by resolved
path, size and mtime, like Qt's `RsyncCapabilities`. A remote peer that
rejects the forwarded flag is detected separately from its exit status and
stderr text.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import re
import shutil
import subprocess


@dataclass(frozen=True)
class FuzzyTreeCapabilities:
    tree: bool = False
    extended: bool = False
    link: bool = False


_CACHE: dict[str, FuzzyTreeCapabilities] = {}
_VERSION_CACHE: dict[str, str] = {}
_REJECTED_OPTION = re.compile(
    r"--(fuzzy-tree(?:-extended|-link)?): unknown option"
)
_BASELINE_FILTER_REFUSAL = re.compile(
    r"--fuzzy-tree cannot be combined with (?:receiver )?filters"
)


def resolved_program(program: str) -> str:
    configured = program.strip()
    if not configured:
        configured = "rsync"
    if configured.startswith("~/"):
        configured = str(Path.home() / configured[2:])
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


def _probe(program: str, *options: str) -> tuple[str, int | None]:
    try:
        result = subprocess.run(
            [program, *options],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "", None
    return result.stdout + result.stderr, result.returncode


def _help_lists(option: str, help_text: str) -> bool:
    """Match the exact option token, never a longer option's prefix."""
    pattern = rf"(?m)^\s*{re.escape(option)}(?![-\w])"
    return re.search(pattern, help_text) is not None


def fuzzy_tree_capabilities(program: str) -> FuzzyTreeCapabilities:
    key = _cache_key(program)
    cached = _CACHE.get(key)
    if cached is not None:
        return cached
    executable = resolved_program(program)
    help_text: str | None = None

    def supports(option: str) -> bool:
        nonlocal help_text
        output, code = _probe(executable, option, "--help")
        if code == 0 and "Usage:" in output and "unknown option" not in output:
            return True
        # Fallback for wrappers that reject the option combined with
        # --help but advertise it in the regular help screen.
        if help_text is None:
            help_text, _code = _probe(executable, "--help")
        return _help_lists(option, help_text)

    tree = supports("--fuzzy-tree")
    extended = supports("--fuzzy-tree-extended")
    link = supports("--fuzzy-tree-link")
    capabilities = FuzzyTreeCapabilities(tree=tree, extended=extended, link=link)
    _CACHE[key] = capabilities
    return capabilities


def supports_fuzzy_tree(program: str) -> bool:
    return fuzzy_tree_capabilities(program).tree


def version_line(program: str) -> str:
    key = _cache_key(program)
    if key not in _VERSION_CACHE:
        text, _code = _probe(resolved_program(program), "--version")
        _VERSION_CACHE[key] = (
            text.splitlines()[0].strip() if text.splitlines() else ""
        )
    return _VERSION_CACHE[key]


def clear_cache() -> None:
    _CACHE.clear()
    _VERSION_CACHE.clear()


def rejected_fuzzy_tree_option(exit_code: int, stderr_text: str) -> str | None:
    if exit_code not in (4, 12):
        return None
    match = _REJECTED_OPTION.search(stderr_text)
    return match.group(1) if match else None


def fuzzy_tree_baseline_filter_refused(stderr_text: str) -> bool:
    """Upstream 3.5.3 baseline --fuzzy-tree rejects receiver filters."""
    return _BASELINE_FILTER_REFUSAL.search(stderr_text) is not None


def is_fuzzy_tree_unknown_option(exit_code: int, stderr_text: str) -> bool:
    return rejected_fuzzy_tree_option(exit_code, stderr_text) == "fuzzy-tree"
