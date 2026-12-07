"""Parse and aggregate patched-rsync tree-basis advisory lines.

The patched rsync prints one of::

    found tree basis: OLD => NEW (link|copy|delta|verify)
    verified tree basis: OLD => NEW (link|copy)

A provisional ``(verify)`` line is superseded by a later final line for the
same destination path, so it is not counted twice.
"""

from __future__ import annotations

from dataclasses import dataclass, field

_FOUND = "found tree basis: "
_VERIFIED = "verified tree basis: "


@dataclass(slots=True, frozen=True)
class TreeBasis:
    kind: str  # link, copy, delta or verify
    old_path: str
    new_path: str
    verified: bool = False


@dataclass(slots=True)
class TreeBasisSummary:
    links: int = 0
    copies: int = 0
    deltas: int = 0
    verify: int = 0
    verify_paths: set[str] = field(default_factory=set)
    samples: list[str] = field(default_factory=list)

    def reset(self) -> None:
        self.links = self.copies = self.deltas = self.verify = 0
        self.verify_paths.clear()
        self.samples.clear()

    def record(self, basis: TreeBasis) -> None:
        sample = f"{basis.old_path} => {basis.new_path} ({basis.kind})"
        if basis.kind == "verify":
            self.verify += 1
            self.verify_paths.add(basis.new_path)
            if len(self.samples) < 3:
                self.samples.append(sample)
            return
        if basis.new_path in self.verify_paths:
            self.verify_paths.remove(basis.new_path)
            self.verify -= 1
            provisional = f"{basis.old_path} => {basis.new_path} (verify)"
            self.samples = [
                sample if entry == provisional else entry for entry in self.samples
            ]
        if basis.kind == "link":
            self.links += 1
        elif basis.kind == "copy":
            self.copies += 1
        elif basis.kind == "delta":
            self.deltas += 1
        if len(self.samples) < 3:
            self.samples.append(sample)

    @property
    def total(self) -> int:
        # Unresolved verifies were real delta bases written after verification.
        return self.links + self.copies + self.deltas + self.verify

    def journal_lines(self) -> list[str]:
        if self.total == 0:
            return []
        lines = [
            f"Tree basis: {self.total} match(es) - link {self.links}, "
            f"copy {self.copies}, delta {self.deltas + self.verify}"
        ]
        lines.extend(f"  {sample}" for sample in self.samples)
        return lines


def parse_tree_basis_line(raw: str) -> TreeBasis | None:
    line = raw.strip()
    verified = line.startswith(_VERIFIED)
    prefix = _VERIFIED if verified else _FOUND
    if not line.startswith(prefix) or not line.endswith(")"):
        return None
    tag = line.rfind(" (")
    if tag < len(prefix):
        return None
    kind = line[tag + 2 : -1]
    if kind not in ("link", "copy", "delta", "verify"):
        return None
    if verified and kind not in ("link", "copy"):
        return None
    body = line[len(prefix) : tag]
    arrow = body.rfind(" => ")
    if arrow <= 0 or arrow + 4 >= len(body):
        return None
    old, new = body[:arrow], body[arrow + 4 :]
    if not old or not new:
        return None
    return TreeBasis(kind, old, new, verified)
