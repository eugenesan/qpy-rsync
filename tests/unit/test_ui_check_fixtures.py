"""Hermetic checks for the X11 UI-check fixtures (no display needed)."""

from __future__ import annotations

from pathlib import Path
import hashlib
import subprocess
import sys

TOOLS = Path(__file__).resolve().parents[2] / "tools" / "ui-check"
MAKE = TOOLS / "make-fixtures.py"
CHECK = TOOLS / "check-results.py"


def _generate(tmp_path: Path, *scenarios: str) -> Path:
    root = tmp_path / "fixtures"
    command = [
        sys.executable, str(MAKE), "--root", str(root),
        "--sparse", "--size-mb", "1", *scenarios,
    ]
    result = subprocess.run(command, capture_output=True, text=True, check=True)
    assert result.stdout.strip().splitlines()[-1].startswith("ROOT=")
    return root


def _check(root: Path, scenario: str, mode: str) -> subprocess.CompletedProcess[str]:
    base = root / scenario
    return subprocess.run(
        [
            sys.executable, str(CHECK),
            "--manifest", str(base / "manifest.txt"),
            "--src", str(base / "src"),
            "--dst", str(base / "dst"),
            "--mode", mode,
        ],
        capture_output=True,
        text=True,
    )


def test_fixtures_include_utf8_names_and_verifiable_checksums(tmp_path: Path) -> None:
    root = _generate(tmp_path, "dir-move", "moved-edited")
    base = root / "dir-move"
    manifest = (base / "manifest.txt").read_text(encoding="utf-8")
    assert "βήτα.dat" in manifest
    assert "Source files (sha256" in manifest
    assert "Destination files (sha256" in manifest
    for side in ("src", "dst"):
        checksums = (base / f"{side}.sha256").read_text(encoding="utf-8")
        for line in checksums.splitlines():
            digest, name = line.split("  ", 1)
            data = (base / side / name).read_bytes()
            assert hashlib.sha256(data).hexdigest() == digest


def test_result_checker_accepts_an_untouched_fixture(tmp_path: Path) -> None:
    root = _generate(tmp_path, "file-rename")
    result = _check(root, "file-rename", "update")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "source intact" in result.stdout


def test_result_checker_rejects_changed_destination_data(tmp_path: Path) -> None:
    root = _generate(tmp_path, "file-rename")
    destination = root / "file-rename" / "dst"
    victim = next(path for path in destination.rglob("*") if path.is_file())
    victim.write_text("tampered", encoding="utf-8")
    result = _check(root, "file-rename", "update")
    assert result.returncode == 1
    assert "pre-existing destination file changed" in result.stdout


def test_result_checker_allows_mirror_deletions_but_not_update_loss(
    tmp_path: Path,
) -> None:
    root = _generate(tmp_path, "dir-move")
    destination = root / "dir-move" / "dst"
    victim = next(path for path in destination.rglob("*") if path.is_file())
    victim.unlink()
    assert _check(root, "dir-move", "mirror").returncode == 0
    update = _check(root, "dir-move", "update")
    assert update.returncode == 1
    assert "lost in Update" in update.stdout
