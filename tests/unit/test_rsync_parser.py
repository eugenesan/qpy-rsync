from pathlib import Path

import pytest

from qpy_rsync.backend.rsync_parser import RsyncParseError, parse_output, parse_record
from qpy_rsync.core.changes import ChangeAction, ObjectKind

FIXTURE = Path(__file__).parents[1] / "fixtures" / "rsync_output" / "basic.txt"


def test_parses_controlled_fixture() -> None:
    result = parse_output(FIXTURE.read_text())
    assert len(result.changes) == 5
    assert result.changes[0].action is ChangeAction.CREATE
    assert result.changes[1].action is ChangeAction.UPDATE_CONTENT
    assert result.changes[2].action is ChangeAction.UPDATE_METADATA
    assert result.changes[3].kind is ObjectKind.SYMLINK
    assert result.changes[3].link_target == "target"
    assert result.changes[4].action is ChangeAction.DELETE


def test_non_record_line_becomes_diagnostic() -> None:
    result = parse_output("sending incremental file list\n")
    assert result.changes == []
    assert result.diagnostics == ["sending incremental file list"]


def test_bad_size_is_rejected() -> None:
    with pytest.raises(RsyncParseError):
        parse_record(">f+++++++++|qpy-rsync|not-a-size|qpy-rsync|time|qpy-rsync|file")


def test_separator_like_text_in_filename_is_rejected() -> None:
    with pytest.raises(RsyncParseError):
        parse_record(">f+++++++++|qpy-rsync|1|qpy-rsync|time|qpy-rsync|bad|qpy-rsync|name")


def test_preview_labels_deletion_record_destination_only_when_delete_is_disabled() -> None:
    result = parse_output(
        "*deleting  |qpy-rsync||qpy-rsync||qpy-rsync|kept.txt\n",
        delete_enabled=False,
    )
    assert result.changes[0].action is ChangeAction.DESTINATION_ONLY
    assert not result.changes[0].is_deletion


def test_deletion_placeholder_metadata_is_suppressed_and_kind_is_inferred() -> None:
    records = (
        "*deleting  |qpy-rsync|0|qpy-rsync|1969/12/31-17:00:00|qpy-rsync|old.txt\n"
        "*deleting  |qpy-rsync|0|qpy-rsync|1969/12/31-17:00:00|qpy-rsync|old-dir/\n"
    )
    result = parse_output(records, delete_enabled=False)
    old_file, old_directory = result.changes
    assert old_file.size is None and old_file.modified_time is None
    assert old_file.kind is ObjectKind.FILE
    assert old_directory.kind is ObjectKind.DIRECTORY

def test_the_compared_folder_is_not_reported_as_an_item() -> None:
    from qpy_rsync.backend.rsync_parser import parse_record

    # The folder rsync compares is reported as "." or "./", which is the
    # root of the list and not an item inside it.
    assert parse_record(".d..t......|qpy-rsync|4096|qpy-rsync|2026/11/12-00:24:14|qpy-rsync|.") is None
    assert parse_record(">f.st......|qpy-rsync|1|qpy-rsync|time|qpy-rsync|./") is None


def test_a_broken_itemized_code_is_rejected() -> None:
    import pytest

    from qpy_rsync.backend.rsync_parser import RsyncParseError

    # Rsync's progress can end up in front of a record when it shares the
    # output stream. Such a line must not be read as a metadata change.
    with pytest.raises(RsyncParseError):
        parse_record(
            "1,270,991,051 59% 1183.70GB/s 0:00:00 (xfr#9635)*deleting"
            "|qpy-rsync|0|qpy-rsync|1970/01/01 00:00:00|qpy-rsync|file.txt"
        )


def test_remote_progress_prefix_is_dropped_from_an_itemized_record() -> None:
    # rsync prints a deletion right after a progress2 counter without a
    # newline; Qt's parser strips the recognizable prefix before decoding.
    record = (
        "23,633,524   0%   22.01GB/s    0:00:00 (xfr#1044, to-chk=0/141820)"
        "*deleting  |qpy-rsync|0|qpy-rsync|1969/12/31-17:00:00|qpy-rsync|"
        "kern-nexus/artifacts/old.img"
    )
    change = parse_record(record)
    assert change is not None
    assert change.action is ChangeAction.DELETE
    assert change.path == "kern-nexus/artifacts/old.img"
    assert change.size is None
    assert parse_output(record + "\n").changes == [change]
    from qpy_rsync.backend.rsync_parser import looks_like_itemized_record

    assert looks_like_itemized_record(record)


def test_the_action_follows_the_transfer_marker() -> None:
    def action(code: str) -> str:
        change = parse_record(
            f"{code}|qpy-rsync|1|qpy-rsync|2026/11/14-21:22:50|qpy-rsync|file"
        )
        assert change is not None
        return change.action.value

    # A transfer marker means the file is being written.
    assert action(">f..t......") == "update_content"
    assert action(">f.st......") == "update_content"
    assert action(">fc..t.....") == "update_content"
    # Attribute-only differences without a transfer marker are metadata.
    assert action(".f..t......") == "update_metadata"
    assert action(".f..p......") == "update_metadata"
    # Nothing changed at all.
    assert action(".f.........") == "no_change"
    # A new file.
    assert action(">f+++++++++") == "create"


def test_hard_link_record_path_drops_first_link_suffix() -> None:
    # --fuzzy-tree link matches (and real hard links) arrive as
    # "hf+++++++++ NEW => BASIS"; only NEW is the compared item.
    record = (
        "hf+++++++++|qpy-rsync|211971|qpy-rsync|2026/12/16-14:21:59|qpy-rsync|"
        "android-nexus/configs/msm8974-kern-6.16.config => "
        "android-nexus/msm8974-kern-6.16.config"
    )
    change = parse_record(record)
    assert change is not None
    assert change.path == "android-nexus/configs/msm8974-kern-6.16.config"
    assert change.action is ChangeAction.CREATE
    assert change.size == 211971


def test_tree_basis_advisory_is_not_a_record() -> None:
    result = parse_output(
        "found tree basis: old/a.txt => new/a.txt (link)\n"
        ">f+++++++++|qpy-rsync|8|qpy-rsync|2024/01/01|qpy-rsync|new/a.txt\n"
    )
    assert [change.path for change in result.changes] == ["new/a.txt"]
    # The parser itself treats the advisory as a diagnostic line (the
    # compare service routes it to the tree-basis aggregate instead of
    # journaling it; see test_compare_service).
    assert any("tree basis" in line for line in result.diagnostics)


def test_looks_like_itemized_record_rejects_summaries_and_malformed() -> None:
    from qpy_rsync.backend.rsync_parser import looks_like_itemized_record

    assert looks_like_itemized_record(
        "*deleting  |qpy-rsync|0|qpy-rsync|1969/12/31-17:00:00|qpy-rsync|docs/error.log"
    )
    assert looks_like_itemized_record(
        ">f.st......|qpy-rsync|5|qpy-rsync|2026/12/17-18:01:00|qpy-rsync|docs/warning.txt"
    )
    assert not looks_like_itemized_record("Number of files: 5")
    assert not looks_like_itemized_record("found tree basis: a => b (copy)")
    assert not looks_like_itemized_record(">f.st......|qpy-rsync|bad|qpy-rsync||qpy-rsync|a")
