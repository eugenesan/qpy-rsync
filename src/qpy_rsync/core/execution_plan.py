from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import zlib
from typing import Iterable

from qpy_rsync.backend.diagnostics import timed
from qpy_rsync.backend.destination_sizes import (
    build_destination_size_index,
    deleted_size,
    destination_size,
)

from .changes import (
    Change,
    ChangeAction,
    ChangeDecision,
    ChangeDecisions,
    ObjectKind,
)
from .models import SyncProfile


@dataclass(slots=True, frozen=True)
class PlanItem:
    path: str
    action: ChangeAction
    comparison_action: ChangeAction
    kind: ObjectKind
    included: bool
    destructive: bool
    size: int | None = None
    # A decision-only delete: the item is still present on the source during
    # Compare, so the sync must hide it there with a sender-side rule.
    synthetic_delete: bool = False
    # The destination size used for the Update differential and Keep total.
    destination_size: int | None = None

    @property
    def identity(self) -> tuple[str, ChangeAction, ObjectKind]:
        return (self.path, self.comparison_action, self.kind)


@dataclass(slots=True, frozen=True)
class PlanSummary:
    included: int
    excluded: int
    modified: int
    retained_destination_only: int
    destructive: int
    creates: int
    updates: int
    metadata: int
    deletions: int
    deleted_size: int = 0
    backup_enabled: bool = False
    total_size: int = 0
    # The size of every included item, whether or not its content is
    # transferred. This is the number the overview shows as "Selected".
    included_size: int = 0
    # Per-action sizes for the overview statistics strip.
    created_size: int = 0
    updated_delta: int = 0
    metadata_size: int = 0
    kept_size: int = 0


@dataclass(slots=True, frozen=True)
class ExecutionPlan:
    profile_fingerprint: str
    source_operand: str
    destination_operand: str
    items: tuple[PlanItem, ...]
    summary: PlanSummary
    # Mirror/delete mode: a retained destination-only item is touched.
    deletes: bool = False
    decision_signature: str = ""
    # A cheap content fingerprint used to reuse generated rsync filter rules
    # when a rebuilt plan has exactly the same items and decisions.
    items_fingerprint: str = ""
    # Order-independent fingerprint of the selectable comparison items, used
    # to skip rebuilding two 500k-element sets in check_plan_freshness().
    comparison_signature: str = ""

    @property
    def included_items(self) -> tuple[PlanItem, ...]:
        return tuple(item for item in self.items if item.included)


def _item_fingerprint(item: PlanItem) -> int:
    """The order-independent contribution of one item to the plan digest."""
    digest = sha256()
    digest.update(item.path.encode("utf-8"))
    digest.update(item.action.value.encode("utf-8"))
    digest.update(item.kind.value.encode("utf-8"))
    digest.update(b"1" if item.included else b"0")
    if item.synthetic_delete:
        digest.update(b"D")
    return int.from_bytes(digest.digest(), "big")


def plan_items_fingerprint(items: Iterable[PlanItem]) -> str:
    """Fingerprint plan contents; the filter-text cache keys on this value.

    The first part is an order-sensitive digest of the item identities: the
    generated filter rules depend on the order of the rows. The second part is
    the XOR of the per-item flags, so an incremental patch can fold out the
    old items and fold in the new ones instead of hashing half a million rows
    on every decision.
    """
    order = sha256()
    digest = 0
    for item in items:
        order.update(item.path.encode("utf-8"))
        order.update(item.action.value.encode("utf-8"))
        order.update(item.kind.value.encode("utf-8"))
        digest ^= _item_fingerprint(item)
    return f"{order.hexdigest()}:{digest.to_bytes(32, 'big').hex()}"


def patch_plan_items_fingerprint(
    fingerprint: str, changes: Iterable[tuple[PlanItem, PlanItem]]
) -> str:
    """Apply ``(old, new)`` item replacements to a plan fingerprint in O(changes)."""
    order, separator, digest_hex = fingerprint.partition(":")
    digest = int(digest_hex, 16) if separator and digest_hex else 0
    for old, new in changes:
        digest ^= _item_fingerprint(old)
        digest ^= _item_fingerprint(new)
    return f"{order}:{digest.to_bytes(32, 'big').hex()}"


def profile_fingerprint(profile: SyncProfile) -> str:
    # Fingerprint only the options that affect the compared/planned result.
    # Backup, transfer-strategy and UI-only settings must not make the plan or
    # comparison stale: they change how synchronization runs, not its items.
    value = profile.to_dict()
    transfer_keys = (
        "sync_mode",
        "delete",
        "copy_links",
        "relative",
        "checksum",
        "one_file_system",
        "ignore_times",
    )
    preservation_keys = (
        "archive",
        "hard_links",
        "acls",
        "xattrs",
        "numeric_ids",
    )
    payload = {
        "source": value.get("source"),
        "destination": value.get("destination"),
        "transfer": {
            key: value.get("transfer", {}).get(key) for key in transfer_keys
        },
        "preservation": {
            key: value.get("preservation", {}).get(key)
            for key in preservation_keys
        },
        "filters": value.get("filters", []),
        "filter_text": value.get("filter_text", ""),
    }
    return sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        .encode("utf-8")
    ).hexdigest()


def decision_signature(decisions) -> str:
    """Fingerprint the decisions that affect the execution plan."""
    return sha256(
        json.dumps(
            sorted(decisions.explicit_items()),
            sort_keys=True,
            default=str,
        ).encode("utf-8")
    ).hexdigest()


def comparison_signature(
    changes: Iterable[Change], extra_paths: frozenset[str] = frozenset()
) -> str:
    """Cheap order-independent fingerprint of the selectable changes."""
    acc = 0
    count = 0
    for change in changes:
        if not ChangeDecisions.selectable(change) and str(change.path).rstrip("/") not in extra_paths:
            continue
        key = (
            f"{str(change.path).rstrip('/')}\0"
            f"{change.action.value}\0{change.kind.value}\0"
        )
        acc ^= zlib.crc32(key.encode("utf-8"))
        count += 1
    return f"{count}:{acc:08x}"


def build_execution_plan(
    profile: SyncProfile,
    changes: Iterable[Change],
    decisions: ChangeDecisions,
    destination_metadata: dict[str, tuple[int | None, str | None]] | None = None,
) -> ExecutionPlan:
    changes_list = list(changes)
    items: list[PlanItem] = []
    creates = updates = metadata_count = deletions = 0
    included = excluded = retained_destination_only = destructive = 0
    total_size = 0
    included_size = 0
    total_deleted = 0
    created_size = updated_delta = metadata_size = kept_size = 0
    with timed("plan.destination_index", entries=len(destination_metadata or {})):
        metadata = build_destination_size_index(destination_metadata or {})
    with timed("plan.modified_count", changes=len(changes_list)):
        modified = decisions.modified_count(changes_list)
    has_explicit = decisions.has_explicit()
    kinds: dict[str, ObjectKind] = {}
    delete_paths: set[str] = set()
    delete_sizes: dict[str, int] = {}

    with timed("plan.loop", changes=len(changes_list)):
        for change in changes_list:
            action = change.action
            decision = decisions.effective(change) if has_explicit else None
            delete_decision = decision is ChangeDecision.DELETE
            if action in {ChangeAction.NO_CHANGE, ChangeAction.MESSAGE}:
                if not delete_decision:
                    continue
            clean = str(change.path).rstrip("/")
            if delete_decision:
                selected = True
                effective_action = ChangeAction.DELETE
            else:
                selected = (
                    decision is not ChangeDecision.EXCLUDE
                    if has_explicit
                    else action is not ChangeAction.DESTINATION_ONLY
                )
                effective_action = (
                    ChangeAction.DELETE
                    if action is ChangeAction.DESTINATION_ONLY and selected
                    else action
                )
            is_destructive = selected and effective_action is ChangeAction.DELETE
            dest_size: int | None = None
            if action in (
                ChangeAction.UPDATE_CONTENT,
                ChangeAction.DESTINATION_ONLY,
            ):
                dest_size = int(destination_size(change, metadata))
            item = PlanItem(
                path=clean,
                action=effective_action,
                comparison_action=action,
                kind=change.kind,
                included=selected,
                destructive=is_destructive,
                size=change.size,
                synthetic_delete=delete_decision and action is not ChangeAction.DELETE,
                destination_size=dest_size,
            )
            items.append(item)
            if selected:
                included += 1
                destructive += int(is_destructive)
                size = int(change.size or 0)
                included_size += size
                if effective_action in {
                    ChangeAction.CREATE,
                    ChangeAction.UPDATE_CONTENT,
                }:
                    total_size += size
                if effective_action is ChangeAction.CREATE:
                    creates += 1
                    if change.kind is not ObjectKind.DIRECTORY:
                        created_size += size
                elif effective_action is ChangeAction.UPDATE_CONTENT:
                    updates += 1
                    if change.kind is not ObjectKind.DIRECTORY:
                        updated_delta += size - int(dest_size or 0)
                elif effective_action is ChangeAction.UPDATE_METADATA:
                    metadata_count += 1
                    if change.kind is not ObjectKind.DIRECTORY:
                        metadata_size += size
                elif effective_action is ChangeAction.DELETE:
                    deletions += 1
                    delete_paths.add(clean)
                    kinds[clean] = change.kind
                    # Rsync deletes carry no size of their own. Keep the size
                    # reported for the object so a missing destination listing
                    # does not make the overview show 0 B.
                    delete_sizes[clean] = int(
                        change.destination_size
                        if change.destination_size is not None
                        else (change.size or 0)
                    )
            elif action is ChangeAction.DESTINATION_ONLY:
                retained_destination_only += 1
                if change.kind is not ObjectKind.DIRECTORY:
                    kept_size += int(dest_size or 0)
            else:
                excluded += 1

    # The deleted size is the size of the selected deletions only. A deleted
    # directory contributes the sizes of the selected items below it, and its
    # children are not counted again when they are part of the same plan.
    def has_delete_ancestor(path: str) -> bool:
        parent = path.rpartition("/")[0]
        while parent:
            if parent in delete_paths:
                return True
            parent = parent.rpartition("/")[0]
        return False

    with timed("plan.deleted_sizes", paths=len(delete_paths)):
        for path in delete_paths:
            if has_delete_ancestor(path):
                continue
            total_deleted += deleted_size(
                path, kinds.get(path, ObjectKind.FILE), metadata,
                delete_sizes, delete_paths,
            )

    summary = PlanSummary(
        included=included,
        excluded=excluded,
        modified=modified,
        retained_destination_only=retained_destination_only,
        destructive=destructive,
        creates=creates,
        updates=updates,
        metadata=metadata_count,
        deletions=deletions,
        deleted_size=total_deleted,
        backup_enabled=profile.backup.enabled,
        total_size=total_size,
        included_size=included_size,
        created_size=created_size,
        updated_delta=updated_delta,
        metadata_size=metadata_size,
        kept_size=kept_size,
    )
    with timed("plan.digest"):
        signature = decision_signature(decisions)
    with timed("plan.comparison_signature", changes=len(changes_list)):
        comparable = comparison_signature(
            changes_list,
            frozenset(item.path for item in items if item.synthetic_delete),
        )
    return ExecutionPlan(
        items_fingerprint=plan_items_fingerprint(items),
        decision_signature=signature,
        profile_fingerprint=profile_fingerprint(profile),
        source_operand=profile.source.rsync_operand(),
        destination_operand=profile.destination.rsync_operand(),
        items=tuple(items),
        summary=summary,
        deletes=profile.transfer.mirror_enabled,
        comparison_signature=comparable,
    )

@dataclass(slots=True, frozen=True)
class PlanFreshness:
    fresh: bool
    reasons: tuple[str, ...]


def check_plan_freshness(
    plan: ExecutionPlan,
    profile: SyncProfile,
    changes: Iterable[Change],
    decision_signature: str | None = None,
) -> PlanFreshness:
    reasons: list[str] = []
    changes_list = list(changes)
    if plan.profile_fingerprint != profile_fingerprint(profile):
        reasons.append("profile options changed")
    if plan.source_operand != profile.source.rsync_operand():
        reasons.append("source endpoint changed")
    if plan.destination_operand != profile.destination.rsync_operand():
        reasons.append("destination endpoint changed")
    if decision_signature is not None and plan.decision_signature != decision_signature:
        reasons.append("decisions changed")
    synthetic_paths = frozenset(
        item.path for item in plan.items if item.synthetic_delete
    )
    if plan.comparison_signature and (
        plan.comparison_signature == comparison_signature(changes_list, synthetic_paths)
    ):
        # The comparison is identical; skip the two 500k-element set builds.
        pass
    else:
        existing_paths = {str(change.path).rstrip("/") for change in changes_list}
        current = {
            (change.path.rstrip("/"), change.action, change.kind)
            for change in changes_list
            if ChangeDecisions.selectable(change)
            or str(change.path).rstrip("/") in synthetic_paths
        }
        planned = {
            item.identity for item in plan.items
            if not item.synthetic_delete or item.path in existing_paths
        }
        if current != planned:
            reasons.append("comparison decisions changed")
    return PlanFreshness(not reasons, tuple(reasons))
