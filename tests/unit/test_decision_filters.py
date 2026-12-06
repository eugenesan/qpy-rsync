from pathlib import Path

from qpy_rsync.backend.decision_filters import decision_filter_lines, temporary_decision_filter
from qpy_rsync.core.changes import Change, ChangeAction, ChangeDecision, ChangeDecisions, ObjectKind
from qpy_rsync.core.enums import EndpointKind
from qpy_rsync.core.execution_plan import build_execution_plan
from qpy_rsync.core.models import Endpoint, SyncProfile


def plan():
    profile = SyncProfile("plan", Endpoint(EndpointKind.LOCAL, "/src/"), Endpoint(EndpointKind.LOCAL, "/dst/"))
    changes = [
        Change("docs", ChangeAction.UPDATE_METADATA, ObjectKind.DIRECTORY, ".d...p....."),
        Change("old.txt", ChangeAction.DELETE, ObjectKind.FILE, "*deleting"),
    ]
    decisions = ChangeDecisions(); decisions.reconcile(changes)
    decisions.set("docs", ChangeDecision.EXCLUDE); decisions.set("old.txt", ChangeDecision.EXCLUDE)
    return build_execution_plan(profile, changes, decisions)


def test_excluded_directory_and_delete_filters() -> None:
    assert decision_filter_lines(plan()) == [
        "- /docs/***", "P /old.txt", "- /old.txt"
    ]


def test_temporary_filter_is_private_and_removed() -> None:
    with temporary_decision_filter(plan()) as path:
        assert path.exists()
        assert path.stat().st_mode & 0o777 == 0o600
    assert not path.exists()

def test_included_child_overrides_excluded_directory() -> None:
    profile = SyncProfile("plan", Endpoint(EndpointKind.LOCAL, "/src/"), Endpoint(EndpointKind.LOCAL, "/dst/"))
    changes = [
        Change("docs", ChangeAction.UPDATE_METADATA, ObjectKind.DIRECTORY, ".d...p....."),
        Change("docs/keep.txt", ChangeAction.UPDATE_CONTENT, ObjectKind.FILE, ">f.st......"),
    ]
    decisions = ChangeDecisions(); decisions.reconcile(changes)
    decisions.set("docs", ChangeDecision.EXCLUDE)
    decisions.set("docs/keep.txt", ChangeDecision.INCLUDE)
    lines = decision_filter_lines(build_execution_plan(profile, changes, decisions))
    assert lines[:2] == ["+ /docs/", "+ /docs/keep.txt"]
    assert "- /docs/***" in lines

def test_retained_destination_only_is_protected_but_selected_delete_is_open() -> None:
    from qpy_rsync.core.enums import SyncMode

    profile = SyncProfile("plan", Endpoint(EndpointKind.LOCAL, "/src/"), Endpoint(EndpointKind.LOCAL, "/dst/"))
    mirror = SyncProfile("plan", Endpoint(EndpointKind.LOCAL, "/src/"), Endpoint(EndpointKind.LOCAL, "/dst/"))
    mirror.transfer.sync_mode = SyncMode.MIRROR
    change = Change("extra.txt", ChangeAction.DESTINATION_ONLY, ObjectKind.FILE, "*deleting")
    retained = build_execution_plan(mirror, [change], ChangeDecisions())
    assert decision_filter_lines(retained) == ["P /extra.txt", "- /extra.txt"]
    # Without deletion nothing touches the retained item: no rules are needed.
    update = build_execution_plan(profile, [change], ChangeDecisions())
    assert decision_filter_lines(update) == []
    decisions = ChangeDecisions(); decisions.set("extra.txt", ChangeDecision.INCLUDE)
    selected = build_execution_plan(mirror, [change], decisions)
    assert decision_filter_lines(selected) == []


def test_excluded_directory_uses_one_wildcard_rule() -> None:
    from qpy_rsync.core.enums import SyncMode

    changes = [
        Change("big", ChangeAction.DESTINATION_ONLY, ObjectKind.DIRECTORY, ".d...p....."),
    ]
    changes.extend(
        Change(f"big/f{index}.bin", ChangeAction.DESTINATION_ONLY, ObjectKind.FILE, "*deleting")
        for index in range(200)
    )
    changes.append(Change("big/sub", ChangeAction.DESTINATION_ONLY, ObjectKind.DIRECTORY, ".d...p....."))
    changes.append(Change("big/sub/deep.bin", ChangeAction.DESTINATION_ONLY, ObjectKind.FILE, "*deleting"))
    decisions = ChangeDecisions(); decisions.reconcile(changes)
    decisions.set("big", ChangeDecision.EXCLUDE)
    mirror = SyncProfile("plan", Endpoint(EndpointKind.LOCAL, "/src/"), Endpoint(EndpointKind.LOCAL, "/dst/"))
    mirror.transfer.sync_mode = SyncMode.MIRROR
    mirror_plan = build_execution_plan(mirror, changes, decisions)
    assert decision_filter_lines(mirror_plan) == ["P /big/***", "- /big/***"]

    # In Update there is nothing to protect, but a source-side excluded tree
    # still needs one wildcard rule.
    source = [
        Change("big", ChangeAction.CREATE, ObjectKind.DIRECTORY, "cd+++++++++"),
    ]
    source.extend(
        Change(f"big/f{index}.bin", ChangeAction.CREATE, ObjectKind.FILE, ">f+++++++++")
        for index in range(200)
    )
    source_decisions = ChangeDecisions(); source_decisions.reconcile(source)
    source_decisions.set("big", ChangeDecision.EXCLUDE)
    profile = SyncProfile("plan", Endpoint(EndpointKind.LOCAL, "/src/"), Endpoint(EndpointKind.LOCAL, "/dst/"))
    update_plan = build_execution_plan(profile, source, source_decisions)
    assert decision_filter_lines(update_plan) == ["- /big/***"]


def test_nested_excluded_directories_collapse_to_top_level_only() -> None:
    changes = [
        Change("big", ChangeAction.CREATE, ObjectKind.DIRECTORY, "cd+++++++++"),
        Change("big/sub", ChangeAction.CREATE, ObjectKind.DIRECTORY, "cd+++++++++"),
        Change("big/sub/deep.bin", ChangeAction.CREATE, ObjectKind.FILE, ">f+++++++++"),
    ]
    decisions = ChangeDecisions(); decisions.reconcile(changes)
    decisions.set("big", ChangeDecision.EXCLUDE)
    profile = SyncProfile("plan", Endpoint(EndpointKind.LOCAL, "/src/"), Endpoint(EndpointKind.LOCAL, "/dst/"))
    lines = decision_filter_lines(build_execution_plan(profile, changes, decisions))
    assert lines == ["- /big/***"]
