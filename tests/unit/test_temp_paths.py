"""One PID root for rules, diff staging and reports."""

from __future__ import annotations

from pathlib import Path
import os
import tempfile

from qpy_rsync.core.temp_paths import (
    acquire_temp_root,
    current_temp_root,
    diff_directory,
    release_temp_root,
    root_path,
    rules_path,
)


def test_root_is_named_after_the_process(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    assert root_path() == Path(tmp_path) / f"qt-rsync.{os.getpid()}"


def test_root_is_removed_when_the_last_reference_is_released(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    first = acquire_temp_root()
    second = acquire_temp_root()
    rules = rules_path()
    diff = diff_directory()
    assert rules.parent == first
    assert rules.name == "plan.rules"
    assert diff.parent == first
    rules.touch()
    assert rules_path() != rules
    release_temp_root()  # the second allocation is no longer needed
    assert current_temp_root() == first

    release_temp_root()
    assert first.exists()  # other references are still held
    while current_temp_root() is not None:
        release_temp_root()
    assert not second.exists()


def test_decision_filter_lives_under_the_temp_root(tmp_path, monkeypatch) -> None:
    from qpy_rsync.backend.decision_filters import temporary_decision_filter
    from qpy_rsync.core.changes import Change, ChangeAction, ChangeDecisions, ObjectKind
    from qpy_rsync.core.enums import EndpointKind
    from qpy_rsync.core.execution_plan import build_execution_plan
    from qpy_rsync.core.models import Endpoint, SyncProfile

    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    profile = SyncProfile(
        "temp",
        Endpoint(EndpointKind.LOCAL, "/src/"),
        Endpoint(EndpointKind.LOCAL, "/dst/"),
    )
    change = Change("old.txt", ChangeAction.DELETE, ObjectKind.FILE, "*deleting")
    plan = build_execution_plan(profile, [change], ChangeDecisions())
    with temporary_decision_filter(plan) as path:
        assert path.parent.name == f"qt-rsync.{os.getpid()}"
        assert path.name == "plan.rules"
        assert path.exists()
    assert not path.exists()
    assert not root_path().exists()
