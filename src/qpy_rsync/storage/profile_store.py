from __future__ import annotations

import json
import os
import tempfile
from dataclasses import fields, is_dataclass
from enum import Enum
from pathlib import Path
from typing import Any

from qpy_rsync.backend.rsync_filters import filter_text_to_rules
from qpy_rsync.core.enums import (
    ConflictPolicy,
    DeleteTiming,
    EndpointKind,
    SyncMode,
    WholeFileMode,
)
from qpy_rsync.core.models import BackupOptions, Endpoint, PreservationOptions, SyncProfile, TransferOptions


def _jsonable(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if is_dataclass(value):
        return {field.name: _jsonable(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, list):
        return [_jsonable(item) for item in value]
    return value


def profile_to_json(profile: SyncProfile) -> str:
    """Serialize a profile with the filter text as a list of lines.

    Storing the editor text as ``filter_lines`` keeps it human-editable and
    avoids backslash-n escapes in the JSON file. The derived ``filters`` list
    is rebuilt from those lines when the profile is loaded.

    The byte format matches qt-rsync's ``QJsonDocument::Indented`` writer
    (four-space indent, sorted keys, raw UTF-8, no legacy ``delete`` flag,
    empty endpoint host/user omitted) so a profile saved by either app
    diffs cleanly in the other.
    """
    data = _jsonable(profile)
    text = str(data.pop("filter_text", ""))
    data.pop("filters", None)
    data["filter_lines"] = text.split("\n")
    transfer = data.get("transfer")
    if isinstance(transfer, dict):
        # Legacy Boolean, migrated to sync_mode on load; qt-rsync has no
        # such field and a stored false would only churn the file.
        transfer.pop("delete", None)
        # Keep the old Boolean for older builds; the new mode is authoritative.
        transfer["whole_file"] = (
            transfer.get("whole_file_mode") == WholeFileMode.WHOLE.value
        )
    backup = data.get("backup")
    if isinstance(backup, dict):
        enabled = backup.pop("enabled_flag", True)
        directory = str(backup.get("directory") or "")
        # A profile with no backup path cannot have backups enabled.
        backup["enabled"] = bool(enabled) and bool(directory.strip())
    for endpoint_key in ("source", "destination"):
        endpoint = data.get(endpoint_key)
        if isinstance(endpoint, dict):
            for field_name in ("host", "user"):
                if not endpoint.get(field_name):
                    endpoint.pop(field_name, None)
    return json.dumps(
        data, indent=4, ensure_ascii=False, sort_keys=True
    ) + "\n"


def save_profile(path: Path, profile: SyncProfile) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = profile_to_json(profile)
    descriptor, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent, text=True)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, path)
    except BaseException:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass
        raise


_PARSE_DIAGNOSTIC = (
    "Could not parse the profile; using current defaults. "
    "Use Save As to write a valid profile."
)


def profile_from_json(payload: str, diagnostic: list[str] | None = None) -> SyncProfile:
    try:
        data = json.loads(payload)
    except (ValueError, TypeError):
        if diagnostic is not None:
            diagnostic.append(_PARSE_DIAGNOSTIC)
        raise
    if not isinstance(data, dict):
        if diagnostic is not None:
            diagnostic.append(_PARSE_DIAGNOSTIC)
        raise ValueError("Profile JSON must be an object")
    return _profile_from_dict(data, diagnostic)


def load_profile(path: Path, diagnostic: list[str] | None = None) -> SyncProfile:
    try:
        payload = path.read_text(encoding="utf-8")
    except OSError:
        if diagnostic is not None:
            diagnostic.append(_PARSE_DIAGNOSTIC)
        raise
    profile = profile_from_json(payload, diagnostic)
    if not profile.name:
        # The UI derives the profile name from the file name; match it
        # when a file (e.g. hand-written) carries no name of its own.
        profile.name = path.stem
    return profile


def _profile_from_dict(raw: dict[str, Any], diagnostic: list[str] | None = None) -> SyncProfile:
    version = raw.get("schema_version", 1)
    if version != 3 and diagnostic is not None:
        diagnostic.append(
            f"Profile uses schema version {version}; unsupported fields were "
            "ignored. Use Save or Save As to write the current format."
        )
    source = Endpoint(kind=EndpointKind(raw["source"]["kind"]), path=raw["source"]["path"], host=raw["source"].get("host"), user=raw["source"].get("user"))
    destination = Endpoint(kind=EndpointKind(raw["destination"]["kind"]), path=raw["destination"]["path"], host=raw["destination"].get("host"), user=raw["destination"].get("user"))
    preservation = PreservationOptions(**raw.get("preservation", {}))
    transfer_raw = raw.get("transfer", {}).copy()
    if "delete_timing" in transfer_raw:
        transfer_raw["delete_timing"] = DeleteTiming(transfer_raw["delete_timing"])
    if "sync_mode" in transfer_raw:
        transfer_raw["sync_mode"] = SyncMode(transfer_raw["sync_mode"])
    else:
        transfer_raw["sync_mode"] = (
            SyncMode.MIRROR if transfer_raw.get("delete", False) else SyncMode.UPDATE
        )
    # The stored legacy Boolean is consumed by migration and must not override mode.
    transfer_raw["delete"] = False
    legacy_whole_file = transfer_raw.pop("whole_file", False)
    if "whole_file_mode" in transfer_raw:
        transfer_raw["whole_file_mode"] = WholeFileMode(
            transfer_raw["whole_file_mode"]
        )
    else:
        transfer_raw["whole_file_mode"] = (
            WholeFileMode.WHOLE if legacy_whole_file else WholeFileMode.AUTO
        )
    transfer = TransferOptions(**transfer_raw)
    backup_raw = raw.get("backup", {}).copy()
    backup_directory = str(backup_raw.get("directory") or "")
    backup_enabled = bool(backup_raw.get("enabled", True)) and bool(
        backup_directory.strip()
    )
    if "mode" in backup_raw:
        legacy_mode = str(backup_raw.pop("mode"))
        if legacy_mode == "none":
            backup_directory = ""
            backup_enabled = False
    backup = BackupOptions(
        directory=backup_directory,
        protect_nested=bool(backup_raw.get("protect_nested", True)),
        enabled=backup_enabled,
    )
    filter_lines = raw.get("filter_lines", [])
    filter_text = "\n".join(str(line) for line in filter_lines) if filter_lines else ""
    filters = filter_text_to_rules(filter_text)
    return SyncProfile(name=str(raw.get("name") or ""), description=raw.get("description", ""), source=source, destination=destination, profile_id=raw.get("profile_id", ""), schema_version=version, conflict_policy=ConflictPolicy(raw.get("conflict_policy", "override")), preservation=preservation, transfer=transfer, backup=backup, filters=filters, filter_text=filter_text, inventory_after_compare=bool(raw.get("inventory_after_compare", False)))
