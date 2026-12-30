from pathlib import Path

from qpy_rsync.core.enums import EndpointKind
from qpy_rsync.core.models import Endpoint, SyncProfile
from qpy_rsync.storage.profile_store import load_profile, profile_from_json, save_profile


def test_profile_round_trip(tmp_path: Path) -> None:
    profile = SyncProfile(name="documents", source=Endpoint(EndpointKind.LOCAL, "/home/me/Documents/"), destination=Endpoint(EndpointKind.SSH, "/backup/Documents/", host="nas", user="me"))
    path = tmp_path / "profile.json"
    save_profile(path, profile)
    loaded = load_profile(path)
    assert loaded.name == profile.name
    assert loaded.destination.rsync_operand() == "me@nas:/backup/Documents/"
    assert loaded.profile_id == profile.profile_id


def test_profile_round_trip_derives_filters_from_the_text(tmp_path: Path) -> None:
    profile = SyncProfile(name="filters", source=Endpoint(EndpointKind.LOCAL, "/a"), destination=Endpoint(EndpointKind.LOCAL, "/b"))
    profile.filter_text = "# temporary\n*.tmp\n"
    path = tmp_path / "filters.json"
    save_profile(path, profile)
    loaded = load_profile(path)
    assert loaded.filter_text == profile.filter_text
    assert [rule.rule for rule in loaded.filters] == ["- *.tmp"]
    assert '"filter_lines"' in path.read_text(encoding="utf-8")

from qpy_rsync.core.models import BackupOptions


def test_profile_round_trip_preserves_backup_options(tmp_path: Path) -> None:
    profile = SyncProfile(
        name="backup",
        source=Endpoint(EndpointKind.LOCAL, "/a"),
        destination=Endpoint(EndpointKind.LOCAL, "/b"),
        backup=BackupOptions(directory="/recovery", protect_nested=False),
    )
    path = tmp_path / "backup.json"
    save_profile(path, profile)
    loaded = load_profile(path)
    assert loaded.schema_version == 3
    assert loaded.backup == profile.backup


def test_backup_disabled_flag_round_trips_without_clearing_directory(
    tmp_path: Path,
) -> None:
    profile = SyncProfile(
        name="backup-off",
        source=Endpoint(EndpointKind.LOCAL, "/a"),
        destination=Endpoint(EndpointKind.LOCAL, "/b"),
        backup=BackupOptions(directory="/recovery", enabled=False),
    )
    path = tmp_path / "backup-off.json"
    save_profile(path, profile)
    payload = path.read_text(encoding="utf-8")
    assert '"enabled": false' in payload
    loaded = load_profile(path)
    assert not loaded.backup.enabled
    assert loaded.backup.directory == "/recovery"
    assert loaded.backup.enabled_flag is False


def test_legacy_backup_without_enabled_flag_is_enabled(tmp_path: Path) -> None:
    path = tmp_path / "legacy-enabled.json"
    path.write_text(
        '{"name":"legacy","source":{"kind":"local","path":"/a"},'
        '"destination":{"kind":"local","path":"/b"},'
        '"backup":{"directory":"/recovery"}}',
        encoding="utf-8",
    )
    loaded = load_profile(path)
    assert loaded.backup.enabled
    assert loaded.backup.directory == "/recovery"


def test_legacy_backup_none_disables_backup(tmp_path: Path) -> None:
    path = tmp_path / "legacy-none.json"
    path.write_text(
        '{"name":"legacy","source":{"kind":"local","path":"/a"},'
        '"destination":{"kind":"local","path":"/b"},'
        '"backup":{"mode":"none","directory":"/old"}}',
        encoding="utf-8",
    )
    assert not load_profile(path).backup.enabled


def test_legacy_enabled_mode_keeps_configured_directory(tmp_path: Path) -> None:
    path = tmp_path / "legacy-both.json"
    path.write_text(
        '{"name":"legacy","source":{"kind":"local","path":"/a"},'
        '"destination":{"kind":"local","path":"/b"},'
        '"backup":{"mode":"both","directory":"/recovery"}}',
        encoding="utf-8",
    )
    loaded = load_profile(path)
    assert loaded.backup.enabled
    assert loaded.backup.directory == "/recovery"
    assert loaded.backup.protect_nested


def test_schema_diagnostic_is_returned_without_converting(tmp_path: Path) -> None:
    import json

    payload = {
        "name": "old", "source": {"kind": "local", "path": "/a"},
        "destination": {"kind": "local", "path": "/b"},
        "schema_version": 1,
    }
    diagnostic: list[str] = []
    profile = profile_from_json(json.dumps(payload), diagnostic)
    assert profile.schema_version == 1
    assert any("schema version 1" in message for message in diagnostic)

    diagnostic.clear()
    profile_from_json(json.dumps({**payload, "schema_version": 3}), diagnostic)
    assert diagnostic == []


def test_whole_file_mode_round_trips_and_migrates_legacy_boolean(tmp_path: Path) -> None:
    from qpy_rsync.core.enums import WholeFileMode

    profile = SyncProfile(name="whole", source=Endpoint(EndpointKind.LOCAL, "/a"), destination=Endpoint(EndpointKind.LOCAL, "/b"))
    profile.transfer.whole_file_mode = WholeFileMode.DELTA
    path = tmp_path / "whole.json"
    save_profile(path, profile)
    loaded = load_profile(path)
    assert loaded.transfer.whole_file_mode is WholeFileMode.DELTA
    assert '"whole_file_mode": "delta"' in path.read_text(encoding="utf-8")
    assert '"whole_file": false' in path.read_text(encoding="utf-8")

    legacy_true = profile_from_json(
        '{"source":{"kind":"local","path":"/a"},'
        '"destination":{"kind":"local","path":"/b"},'
        '"transfer":{"whole_file":true}}'
    )
    assert legacy_true.transfer.whole_file_mode is WholeFileMode.WHOLE
    legacy_false = profile_from_json(
        '{"source":{"kind":"local","path":"/a"},'
        '"destination":{"kind":"local","path":"/b"},'
        '"transfer":{"whole_file":false}}'
    )
    assert legacy_false.transfer.whole_file_mode is WholeFileMode.AUTO


def test_parse_diagnostic_is_returned(tmp_path: Path) -> None:
    import pytest

    path = tmp_path / "broken.json"
    path.write_text("{not json", encoding="utf-8")
    diagnostic: list[str] = []
    with pytest.raises(ValueError):
        load_profile(path, diagnostic)
    assert diagnostic == [
        "Could not parse the profile; using current defaults. "
        "Use Save As to write a valid profile."
    ]


def test_writer_matches_qt_byte_format(tmp_path: Path) -> None:
    import json

    profile = SyncProfile(
        name="βήτα",
        source=Endpoint(EndpointKind.LOCAL, "/a"),
        destination=Endpoint(EndpointKind.LOCAL, "/b"),
    )
    path = tmp_path / "qtfmt.json"
    save_profile(path, profile)
    text = path.read_text(encoding="utf-8")
    data = json.loads(text)
    # Four-space indent, sorted keys, raw UTF-8 (QJsonDocument::Indented).
    assert text.startswith('{\n    "backup": {')
    assert "βήτα" in text
    assert "\\u03b2" not in text
    assert list(data) == sorted(data)
    # No legacy transfer.delete, no null endpoint host/user.
    assert "delete" not in data["transfer"]
    assert "host" not in data["source"]
    assert "user" not in data["destination"]
    assert text.endswith("}\n")


def test_qt_shaped_file_round_trips(tmp_path: Path) -> None:
    # A hand-written/qt-rsync-shaped file: no delete, no host/user keys,
    # no name field at all.
    path = tmp_path / "docs.json"
    path.write_text(
        '{\n    "source": {"kind": "local", "path": "/a"},\n'
        '    "destination": {"kind": "ssh", "path": "/b", "host": "nas"},\n'
        '    "transfer": {"sync_mode": "mirror"},\n'
        '    "filter_lines": ["- *.tmp"]\n}\n',
        encoding="utf-8",
    )
    loaded = load_profile(path)
    assert loaded.name == "docs"
    assert loaded.transfer.sync_mode.value == "mirror"
    assert not loaded.transfer.delete
    assert [rule.rule for rule in loaded.filters] == ["- *.tmp"]

def test_empty_backup_directory_is_saved_and_loaded_disabled(tmp_path: Path) -> None:
    from qpy_rsync.core.models import BackupOptions, SyncProfile

    profile = SyncProfile(
        name="empty-backup",
        source=Endpoint(EndpointKind.LOCAL, "/a"),
        destination=Endpoint(EndpointKind.LOCAL, "/b"),
        backup=BackupOptions(directory="", enabled=True),
    )
    path = tmp_path / "empty-backup.json"
    save_profile(path, profile)
    assert '"enabled": false' in path.read_text(encoding="utf-8")
    loaded = load_profile(path)
    assert loaded.backup.enabled is False
    assert loaded.backup.enabled_flag is False
