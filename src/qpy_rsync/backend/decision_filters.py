from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
import os
import tempfile
from typing import Iterator

from qpy_rsync.core.changes import ChangeAction, ObjectKind
from qpy_rsync.core.temp_paths import rules_path, release_temp_root
from qpy_rsync.core.execution_plan import ExecutionPlan, PlanItem


def _pattern(item: PlanItem) -> str:
    path = item.path.strip("/")
    suffix = "/***" if item.kind is ObjectKind.DIRECTORY else ""
    return f"/{path}{suffix}"


def decision_filter_lines(plan: ExecutionPlan) -> list[str]:
    lines: list[str] = []
    # Decision-only deletes keep the source file in the comparison, so the
    # sync must hide it on the sending side. A sender-side exclude is not a
    # receiver-side exclude, which means --delete removes the destination
    # copy instead of protecting it. First-match-wins, so these lead.
    for item in plan.items:
        if not item.synthetic_delete:
            continue
        path = item.path.strip("/")
        suffix = "/" if item.kind is ObjectKind.DIRECTORY else ""
        lines.append(f"-s /{path}{suffix}")
    excluded_directories = {
        item.path.strip("/")
        for item in plan.items
        if not item.included and item.kind is ObjectKind.DIRECTORY
    }
    # An included item that lives below an excluded directory needs an
    # explicit include, otherwise the exclude would hide it. A set of the
    # excluded directories makes the check linear in the number of items.
    included_overrides: list[PlanItem] = []
    for item in plan.items:
        if not item.included:
            continue
        clean = item.path.strip("/")
        # Walk the path components: an excluded ancestor makes this item an
        # override.
        parts = clean.split("/")
        for position in range(1, len(parts)):
            if "/".join(parts[:position]) in excluded_directories:
                included_overrides.append(item)
                break
    traversal: set[str] = set()
    for item in included_overrides:
        parts = item.path.strip("/").split("/")
        for position in range(1, len(parts)):
            traversal.add("/" + "/".join(parts[:position]) + "/")
    lines.extend(f"+ {path}" for path in sorted(traversal))
    lines.extend(f"+ {_pattern(item)}" for item in included_overrides)

    # Pass 4: one wildcard rule per excluded directory. Writing a rule for
    # every descendant made rsync match each file against tens of thousands
    # of patterns when a large folder was excluded. The directory wildcard
    # covers the same tree in one line; included overrides above still win
    # because rsync uses first-match-wins.
    top_level_excluded = set()
    for path in excluded_directories:
        parent = path.rpartition("/")[0]
        if not parent or parent not in excluded_directories:
            top_level_excluded.add(path)

    def under(path: str, folder: str) -> bool:
        return path == folder or path.startswith(folder + "/")

    # A broad protect rule must not hide an explicitly included deletion
    # (for example an included destination-only item nested in the folder).
    # Such a folder keeps the per-item rules.
    optimized_excluded = set()
    for folder in top_level_excluded:
        included_deletion = any(
            item.included
            and under(item.path.strip("/"), folder)
            and item.action in {ChangeAction.DELETE, ChangeAction.DESTINATION_ONLY}
            for item in plan.items
        )
        if not included_deletion:
            optimized_excluded.add(folder)

    for folder in sorted(optimized_excluded):
        needs_rule = False
        needs_protection = False
        for item in plan.items:
            if item.included or not under(item.path.strip("/"), folder):
                continue
            if not plan.deletes and item.action is ChangeAction.DESTINATION_ONLY:
                continue
            needs_rule = True
            if item.action in {ChangeAction.DELETE, ChangeAction.DESTINATION_ONLY}:
                needs_protection = True
        if not needs_rule:
            continue
        if needs_protection:
            lines.append(f"P /{folder}/***")
        lines.append(f"- /{folder}/***")

    # Pass 5: protect and exclude the remaining individual items. Items under
    # an excluded directory are already covered by its wildcard rule. Without
    # deletion (Update, New only) a destination-only item is never touched.
    for item in plan.items:
        if item.included:
            continue
        if not plan.deletes and item.action is ChangeAction.DESTINATION_ONLY:
            continue
        path = item.path.strip("/")
        if any(under(path, folder) for folder in optimized_excluded):
            continue
        pattern = _pattern(item)
        if item.action in {ChangeAction.DELETE, ChangeAction.DESTINATION_ONLY}:
            lines.append(f"P {pattern}")
        lines.append(f"- {pattern}")
    return lines


_FILTER_TEXT_CACHE: dict[tuple[str, str, str], str] = {}


def filter_text(plan: ExecutionPlan) -> str:
    """The rendered filter file, reused while the plan's contents are equal."""
    key = (plan.items_fingerprint, plan.decision_signature, plan.profile_fingerprint)
    text = _FILTER_TEXT_CACHE.get(key)
    if text is None:
        lines = decision_filter_lines(plan)
        text = "\n".join(lines) + ("\n" if lines else "")
        if len(_FILTER_TEXT_CACHE) >= 4:
            _FILTER_TEXT_CACHE.clear()
        _FILTER_TEXT_CACHE[key] = text
    return text


@contextmanager
def temporary_decision_filter(plan: ExecutionPlan) -> Iterator[Path]:
    # rules_path() acquires one reference to the session temp root; the
    # release in finally balances it. The window keeps its own reference.
    path = rules_path()
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(filter_text(plan))
            handle.flush()
            os.fsync(handle.fileno())
        yield path
    finally:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        release_temp_root()
