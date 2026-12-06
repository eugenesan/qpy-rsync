#!/usr/bin/env python3
"""Create source/destination pairs for qpy-rsync's X11 UI correctness checks.

Adapted from rsync's ``tests/make-fixtures.py`` with all fuzzy-tree/basis
expectations removed. The fixtures exercise ordinary comparison and sync
behaviour: real random or sparse data, at least three directory levels, three
candidates per case, UTF-8 names and reproducible mtimes.

Each scenario gets ``<root>/<scenario>/src``, ``dst``, ``manifest.txt`` and
``src.sha256`` / ``dst.sha256`` (checkable with ``sha256sum -c`` from the
matching directory).

Usage:
    make-fixtures.py [--root DIR] [--size-mb N] [--sparse] [--whole-seconds] [SCENARIO ...]

    ROOT=$(make-fixtures.py --sparse --size-mb 2 dir-move | tail -1 | cut -d= -f2)
"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

MTIME = 1700000000
NSEC = 123456789
BLOCK = 4096
MAX_SIZE_MB = 1024

SCENARIOS = (
    "dir-move", "file-rename", "moved-edited",
    "coincidental", "restructure", "mixed",
)

WHOLE_SECONDS = False


def set_mtime(path: Path, sec: int) -> None:
    ns = sec * 1_000_000_000 + (0 if WHOLE_SECONDS else NSEC)
    os.utime(path, ns=(ns, ns))


def write_data(path: Path, size: int, seed: int, sparse: bool) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if sparse:
        with path.open("wb") as handle:
            handle.truncate(size)
            for offset in (0, size // 2, max(0, size - BLOCK)):
                if offset + BLOCK <= size:
                    handle.seek(offset)
                    handle.write(
                        bytes(((seed * 31 + index) & 0xFF) for index in range(BLOCK))
                    )
    else:
        full_mb = size // (1 << 20)
        remainder = size % (1 << 20)
        if full_mb:
            subprocess.run(
                ["dd", "if=/dev/urandom", f"of={path}", "bs=1M",
                 f"count={full_mb}", "status=none"],
                check=True,
            )
        if remainder:
            with path.open("ab") as handle:
                handle.write(os.urandom(remainder))
    set_mtime(path, MTIME)


def copy_file(source: Path, destination: Path) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(source, destination)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def similar(old: Path, new: Path, size: int, seed: int, sparse: bool) -> None:
    """Two similar files with a small, different edited region and mtime."""
    write_data(new, size, seed, sparse)
    copy_file(new, old)
    edit_at = size // 2
    with new.open("r+b") as handle:
        handle.seek(edit_at)
        handle.write(b"A" * 128)
    with old.open("r+b") as handle:
        handle.seek(edit_at)
        handle.write(b"Z" * 128)
    set_mtime(old, MTIME - 60)


def build(scenario: str, src: Path, dst: Path, size: int, sparse: bool) -> None:
    deep = Path("level1") / "level2" / "level3"

    if scenario == "dir-move":
        for index, name in enumerate(("alpha.dat", "βήτα.dat", "gamma.dat")):
            fresh = src / "newroot" / deep / name
            write_data(fresh, size, 1 + index, sparse)
            copy_file(fresh, dst / "oldroot" / deep / name)
        write_data(dst / "unrelated.txt", 1024, 9, sparse)

    elif scenario == "file-rename":
        pairs = (
            ("linux-distro-latest.iso", "linux-distro-1.0.iso"),
            ("δίσκος-backup.img", "δίσκος-old.img"),
            ("archive-current.tar", "archive-prev.tar"),
        )
        for index, (new, old) in enumerate(pairs):
            fresh = src / "newroot" / deep / new
            write_data(fresh, size, 2 + index, sparse)
            copy_file(fresh, dst / "oldroot" / deep / old)

    elif scenario == "moved-edited":
        pairs = (
            ("report-v2.dat", "report-v1.dat"),
            ("レポート-v2.txt", "レポート-v1.txt"),
            ("data-v2.bin", "data-v1.bin"),
        )
        for index, (new, old) in enumerate(pairs):
            similar(dst / "oldroot" / deep / old,
                    src / "newroot" / deep / new, size, 3 + index, sparse)

    elif scenario == "coincidental":
        for index, name in enumerate(("a.dat", "б.dat", "c.dat")):
            for side, seed in ((src / "newroot", 4 + index),
                               (dst / "oldroot", 14 + index)):
                path = side / deep / name
                write_data(path, size, seed, sparse)
                os.utime(path, (MTIME, MTIME))

    elif scenario == "restructure":
        for directory in ("d1", "d2", "d3"):
            nested = deep / directory
            for index, name in enumerate(("one.dat", "два.dat", "three.dat")):
                fresh = src / "new" / nested / name
                write_data(fresh, size // 2, 20 + index, sparse)
                copy_file(fresh, dst / "old" / nested / name)

    elif scenario == "mixed":
        for index, name in enumerate(("moved1.dat", "moved2.dat", "移動3.dat")):
            fresh = src / "new" / deep / name
            write_data(fresh, size, 30 + index, sparse)
            copy_file(fresh, dst / "old" / deep / name)
        pairs = (
            ("note-v2.txt", "note-v1.txt"),
            ("ログ-v2.dat", "ログ-v1.dat"),
            ("tab-v2.bin", "tab-v1.bin"),
        )
        for index, (new, old) in enumerate(pairs):
            similar(dst / "old" / deep / old, src / "new" / deep / new,
                    size // 4, 40 + index, sparse)
        for index, name in enumerate(("fresh1.dat", "свежий2.dat", "fresh3.dat")):
            write_data(src / "new" / deep / name, size // 4, 50 + index, sparse)
        for index, name in enumerate(("stale1.dat", "устаревший2.dat", "stale3.dat")):
            write_data(dst / "old" / deep / name, size // 16, 60 + index, sparse)
    else:
        raise SystemExit(f"unknown scenario: {scenario}")


def checksum_file(directory: Path) -> list[tuple[str, str, int]]:
    rows = []
    for path in sorted(directory.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(directory)
        rows.append((sha256(path), relative.as_posix(), path.stat().st_size))
    return rows


def write_manifest(scenario: str, root: Path, sparse: bool, src: Path,
                   dst: Path) -> None:
    base = root / scenario
    lines = [
        f"scenario: {scenario}",
        f"source: {src}",
        f"destination: {dst}",
        f"mode: {'sparse (smoke test)' if sparse else 'dense /dev/urandom'}",
        f"mtimes: {'whole seconds' if WHOLE_SECONDS else 'non-zero nanoseconds'}",
        "",
        "Source files (sha256, relative path, size):",
    ]
    source_rows = checksum_file(src)
    lines += [f"{digest}  {name}  {size}" for digest, name, size in source_rows]
    lines += ["", "Destination files (sha256, relative path, size):"]
    destination_rows = checksum_file(dst)
    lines += [f"{digest}  {name}  {size}" for digest, name, size in destination_rows]
    lines += [
        "", "Suggested rsync command:",
        f"rsync -a --stats {src}/ {dst}/",
        "", "For qpy-rsync: pass src/ and dst/ with --dir-pair, then compare",
        "and synchronize from the GUI. Mirror deletes destination-only files.",
    ]
    (base / "manifest.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    for name, rows in (("src.sha256", source_rows), ("dst.sha256", destination_rows)):
        (base / name).write_text(
            "\n".join(f"{digest}  {path}" for digest, path, _size in rows) + "\n",
            encoding="utf-8",
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", help="directory to create fixtures in "
                        "(default: mktemp -d under TMPDIR)")
    parser.add_argument("--size-mb", type=int, default=4,
                        help=f"base file size in MiB, max {MAX_SIZE_MB} (default: 4)")
    parser.add_argument("--sparse", action="store_true",
                        help="sparse deterministic files for quick UI smoke tests")
    parser.add_argument("--whole-seconds", action="store_true",
                        help="whole-second mtimes instead of nanosecond mtimes")
    parser.add_argument("scenarios", nargs="*", choices=SCENARIOS,
                        help="scenarios to create (default: all)")
    args = parser.parse_args()
    global WHOLE_SECONDS
    WHOLE_SECONDS = args.whole_seconds

    if not 1 <= args.size_mb <= MAX_SIZE_MB:
        raise SystemExit(f"--size-mb must be between 1 and {MAX_SIZE_MB}")
    root = Path(args.root) if args.root else Path(
        tempfile.mkdtemp(prefix="qpy-rsync-ui-fixtures-"))
    root.mkdir(parents=True, exist_ok=True)
    size = args.size_mb << 20
    selected = args.scenarios or SCENARIOS
    for scenario in selected:
        base = root / scenario
        shutil.rmtree(base, ignore_errors=True)
        src, dst = base / "src", base / "dst"
        src.mkdir(parents=True)
        dst.mkdir(parents=True)
        build(scenario, src, dst, size, args.sparse)
        write_manifest(scenario, root, args.sparse, src, dst)
        print(f"{scenario}: {src}  {dst}")

    print(f"\nROOT={root}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
