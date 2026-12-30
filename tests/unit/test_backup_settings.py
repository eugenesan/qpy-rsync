import pytest

from qpy_rsync.core.models import BackupOptions
from qpy_rsync.gui.backup_settings import decode_backup, encode_backup


def test_backup_settings_round_trip() -> None:
    options = BackupOptions(directory="/recovery", protect_nested=False)
    assert decode_backup(encode_backup(options)) == options


def test_backup_settings_preserve_disabled_flag() -> None:
    options = BackupOptions(
        directory="/recovery", protect_nested=False, enabled=False
    )
    assert decode_backup(encode_backup(options)) == options
    assert '"enabled": false' in encode_backup(options)


def test_empty_backup_settings_use_safe_defaults() -> None:
    options = decode_backup("")
    assert options.directory == ""
    assert options.enabled is False
    assert options.enabled_flag is False


def test_empty_directory_disables_stored_enabled_flag() -> None:
    options = decode_backup('{"directory": "", "enabled": true}')
    assert options.enabled is False
    assert options.enabled_flag is False


def test_backup_settings_reject_non_object() -> None:
    with pytest.raises(ValueError, match="object"):
        decode_backup('["/recovery"]')
