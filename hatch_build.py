"""Hatch build hook: embed the git revision in wheels and sdists."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile

from hatchling.builders.hooks.plugin.interface import BuildHookInterface


def _revision(root: Path) -> str:
    env = os.environ.get("QPY_RSYNC_GIT_COMMIT", "").strip()
    if env:
        return env
    stamp_file = root / "src" / "qpy_rsync" / "BUILD_COMMIT"
    if stamp_file.is_file():
        try:
            stamp = stamp_file.read_text(encoding="utf-8").strip()
        except OSError:
            stamp = ""
        if stamp:
            return stamp
    if (root / ".git").exists():
        try:
            result = subprocess.run(
                ("git", "rev-parse", "--short", "HEAD"),
                cwd=root,
                capture_output=True,
                text=True,
                timeout=2,
            )
        except (OSError, subprocess.SubprocessError):
            return ""
        if result.returncode == 0:
            return result.stdout.strip()
    return ""


class CustomBuildHook(BuildHookInterface):
    PLUGIN_NAME = "custom"

    def initialize(self, version: str, build_data: dict) -> None:
        root = Path(self.root)
        embedded = root / "src" / "qpy_rsync" / "_build_commit.py"
        if embedded.is_file():
            # The packaging step already embedded the revision in the source
            # tree; force it into the wheel because new files are untracked.
            build_data.setdefault("force_include", {})[str(embedded)] = (
                "qpy_rsync/_build_commit.py"
            )
            return
        revision = _revision(root)
        if not revision:
            return
        handle = tempfile.NamedTemporaryFile(
            mode="w", suffix=".py", prefix="qpy_build_commit_", delete=False
        )
        with handle:
            handle.write(f'BUILD_COMMIT = "{revision}"\n')
        build_data.setdefault("force_include", {})[handle.name] = (
            "qpy_rsync/_build_commit.py"
        )
