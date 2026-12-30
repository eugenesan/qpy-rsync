from __future__ import annotations

import json

from qpy_rsync.core.models import BackupOptions


def encode_backup(options: BackupOptions) -> str:
    return json.dumps(
        {
            "directory": options.directory,
            "protect_nested": options.protect_nested,
            "enabled": options.enabled_flag,
        },
        ensure_ascii=False,
    )


def decode_backup(payload: str) -> BackupOptions:
    if not payload:
        return BackupOptions(enabled=False)
    raw = json.loads(payload)
    if not isinstance(raw, dict):
        raise ValueError("Stored backup settings must be an object.")
    directory = str(raw.get("directory", ""))
    return BackupOptions(
        directory=directory,
        protect_nested=bool(raw.get("protect_nested", True)),
        enabled=bool(raw.get("enabled", True)) and bool(directory.strip()),
    )
