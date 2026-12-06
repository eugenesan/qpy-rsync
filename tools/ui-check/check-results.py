#!/usr/bin/env python3
"""Verify the outcome of one qpy-rsync UI correctness run.

The source tree must be byte-for-byte unchanged and contain exactly the
files from the fixture manifest. Destination files from the manifest must be
either unchanged or (in Mirror mode) absent. New destination files are fine:
that is what synchronization creates.

Usage:
    check-results.py --manifest PATH --src DIR --dst DIR --mode update|mirror
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path
import sys


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_sections(manifest: Path) -> tuple[dict[str, str], dict[str, str]]:
    source: dict[str, str] = {}
    destination: dict[str, str] = {}
    section = None
    for raw in manifest.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line == "Source files (sha256, relative path, size):":
            section = source
            continue
        if line == "Destination files (sha256, relative path, size):":
            section = destination
            continue
        if not line:
            section = None
            continue
        if line.startswith("Suggested") or line.startswith("For qpy-rsync"):
            section = None
            continue
        if section is None:
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        section[parts[1]] = parts[0]
    return source, destination


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--src", type=Path, required=True)
    parser.add_argument("--dst", type=Path, required=True)
    parser.add_argument("--mode", choices=("update", "mirror"), required=True)
    args = parser.parse_args()

    source, destination = read_sections(args.manifest)
    problems: list[str] = []

    current_source = {
        path.relative_to(args.src).as_posix()
        for path in args.src.rglob("*") if path.is_file()
    }
    for name, digest in sorted(source.items()):
        path = args.src / name
        if not path.is_file():
            problems.append(f"source missing: {name}")
        elif sha256(path) != digest:
            problems.append(f"source changed: {name}")
    for name in sorted(current_source - set(source)):
        problems.append(f"unexpected new source file: {name}")

    deleted = 0
    unchanged = 0
    for name, digest in sorted(destination.items()):
        path = args.dst / name
        if not path.is_file():
            if args.mode == "mirror":
                deleted += 1
                continue
            problems.append(f"destination file lost in Update: {name}")
        elif sha256(path) != digest:
            problems.append(f"pre-existing destination file changed: {name}")
        else:
            unchanged += 1

    new_files = sum(
        1 for path in args.dst.rglob("*")
        if path.is_file()
        and path.relative_to(args.dst).as_posix() not in destination
    )
    print(f"source files verified: {len(source)}")
    print(f"destination files unchanged: {unchanged}")
    print(f"destination files removed: {deleted} (mode {args.mode})")
    print(f"new destination files: {new_files}")
    if problems:
        for problem in problems:
            print(f"FAIL: {problem}")
        return 1
    print("PASS: source intact; pre-existing destination data untouched")
    return 0


if __name__ == "__main__":
    sys.exit(main())
