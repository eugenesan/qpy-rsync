from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import PurePosixPath
from os.path import expanduser
from typing import Any
from uuid import uuid4

from .enums import ConflictPolicy, DeleteTiming, EndpointKind, FilterRuleType, SyncMode, WholeFileMode


@dataclass(slots=True, frozen=True)
class Endpoint:
    kind: EndpointKind
    path: str
    host: str | None = None
    user: str | None = None

    def rsync_operand(self) -> str:
        if self.kind is EndpointKind.LOCAL:
            return expanduser(self.path)
        if not self.host:
            raise ValueError("SSH endpoint requires a host")
        authority = f"{self.user}@{self.host}" if self.user else self.host
        return f"{authority}:{self.path}"

    def display_name(self) -> str:
        return self.rsync_operand()


@dataclass(slots=True)
class PreservationOptions:
    archive: bool = True
    hard_links: bool = False
    acls: bool = False
    xattrs: bool = False
    numeric_ids: bool = False


@dataclass(slots=True)
class TransferOptions:
    sync_mode: SyncMode = SyncMode.UPDATE
    delete: bool = False  # legacy profile compatibility; migrated to sync_mode on load
    delete_timing: DeleteTiming = DeleteTiming.DURING
    fuzzy: bool = False
    # Patched-rsync whole-tree fuzzy basis (see docs/qt-backport-queue.md C22).
    fuzzy_tree: bool = False
    # Explicit opt-in inode sharing/verify-then-link (--fuzzy-tree-link).
    fuzzy_tree_link: bool = False
    copy_links: bool = False
    whole_file_mode: WholeFileMode = WholeFileMode.AUTO
    relative: bool = False
    compress: bool = False
    checksum: bool = False
    partial_dir: str = ""
    inplace: bool = False
    one_file_system: bool = False
    sparse: bool = False
    ignore_times: bool = False

    @property
    def mirror_enabled(self) -> bool:
        return SyncMode(self.sync_mode) == SyncMode.MIRROR or self.delete

    @property
    def new_only_enabled(self) -> bool:
        return SyncMode(self.sync_mode) == SyncMode.NEW_ONLY


@dataclass(slots=True, init=False)
class BackupOptions:
    directory: str = ""
    protect_nested: bool = True
    enabled_flag: bool = True

    def __init__(
        self,
        directory: str = "",
        protect_nested: bool = True,
        enabled: bool = True,
    ) -> None:
        self.directory = directory
        self.protect_nested = protect_nested
        self.enabled_flag = bool(enabled)

    @property
    def enabled(self) -> bool:
        return self.enabled_flag and bool(self.directory.strip())

    @enabled.setter
    def enabled(self, value: bool) -> None:
        self.enabled_flag = bool(value)


@dataclass(slots=True)
class FilterRule:
    rule: str
    enabled: bool = True
    rule_type: FilterRuleType = FilterRuleType.ADVANCED
    comment: str = ""


@dataclass(slots=True)
class SyncProfile:
    name: str
    source: Endpoint
    destination: Endpoint
    profile_id: str = field(default_factory=lambda: str(uuid4()))
    description: str = ""
    schema_version: int = 3
    conflict_policy: ConflictPolicy = ConflictPolicy.OVERRIDE
    preservation: PreservationOptions = field(default_factory=PreservationOptions)
    transfer: TransferOptions = field(default_factory=TransferOptions)
    backup: BackupOptions = field(default_factory=BackupOptions)
    filters: list[FilterRule] = field(default_factory=list)
    filter_text: str = ""
    inventory_after_compare: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @staticmethod
    def normalized_relative_path(path: str) -> str:
        normalized = str(PurePosixPath(path))
        if normalized == ".":
            return ""
        if normalized.startswith("../") or normalized == "..":
            raise ValueError("Relative path may not escape the synchronization root")
        return normalized
