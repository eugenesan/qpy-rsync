from __future__ import annotations

import os
import subprocess
import threading
import time
from copy import deepcopy
from dataclasses import dataclass
from typing import Callable, Iterable

from qpy_rsync.backend.diagnostics import debug, timed
from qpy_rsync.core.endpoints import Endpoint
from qpy_rsync.core.changes import Change, ChangeAction, ObjectKind
from qpy_rsync.core.models import SyncProfile

from .rsync_command import build_inventory_spec


@dataclass(slots=True, frozen=True)
class InventoryEntry:
    """One listed object with the metadata rsync reported for it."""

    kind: ObjectKind
    size: int | None = None
    modified_time: str | None = None
    # rsync lists symlinks as "link -> target". The key is the link name; the
    # target is kept so an unchanged row can show it like an itemized row.
    link_target: str | None = None


def _parse_size(text: str) -> int | None:
    """Parse the size column, which rsync groups with commas."""
    try:
        return int(text.replace(",", ""))
    except ValueError:
        return None


def _parse_time(date: str, time: str) -> str:
    """Format the timestamp like the itemized output of a comparison."""
    return f"{date}-{time}"


class InventoryCancelled(Exception):
    """Raised when a listing is stopped because its task was cancelled."""


def _cancel_kwargs(
    cancel_event: threading.Event | None,
) -> dict[str, threading.Event]:
    return {"cancel_event": cancel_event} if cancel_event is not None else {}


def inventory_paths(
    endpoint: Endpoint,
    profile: SyncProfile | None = None,
    progress: Callable[[int], None] | None = None,
    *,
    cancel_event: threading.Event | None = None,
) -> dict[str, InventoryEntry]:
    operand = endpoint.rsync_operand()
    if not operand.endswith("/"):
        operand += "/"
    environment = None
    if profile is None:
        command = ["rsync", "-r", "--list-only", "--", operand]
    else:
        spec = build_inventory_spec(profile, endpoint)
        command = spec.argv()
        environment = os.environ.copy()
        environment.update(spec.environment)
    with timed("rsync.inventory_list", operand=operand, endpoint=endpoint.kind.value):
        process = subprocess.Popen(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            env=environment,
        )
        watcher: threading.Thread | None = None
        if cancel_event is not None:
            def stop_on_cancel() -> None:
                while process.poll() is None:
                    if cancel_event.wait(0.1):
                        try:
                            process.terminate()
                        except OSError:
                            return
                        deadline = time.monotonic() + 3.0
                        while (
                            process.poll() is None
                            and time.monotonic() < deadline
                        ):
                            time.sleep(0.05)
                        if process.poll() is None:
                            try:
                                process.kill()
                            except OSError:
                                pass
                        return

            watcher = threading.Thread(target=stop_on_cancel, daemon=True)
            watcher.start()
        paths: dict[str, InventoryEntry] = {}
        assert process.stdout is not None
        try:
            for line in process.stdout:
                if cancel_event is not None and cancel_event.is_set():
                    break
                # split(None, 4) keeps the trailing newline inside the last field,
                # so drop it first; everything else stays a single split call.
                parts = line.rstrip("\r\n").split(None, 4)
                if len(parts) < 5:
                    continue
                mode = parts[0]
                if mode[0] not in "-dlcpsDL":
                    # "sending ..." / "sent ..." summary lines.
                    continue
                path = parts[4].rstrip("/")
                if not path or path in (".", "./"):
                    continue
                kind = ObjectKind.FILE
                link_target: str | None = None
                if mode[0] in "lL":
                    kind = ObjectKind.SYMLINK
                    arrow = path.find(" -> ")
                    if arrow >= 0:
                        link_target = path[arrow + 4 :]
                        path = path[:arrow]
                elif mode[0] in "dD":
                    kind = ObjectKind.DIRECTORY
                if not path:
                    continue
                paths[path] = InventoryEntry(
                    kind=kind,
                    size=_parse_size(parts[1]),
                    modified_time=f"{parts[2]}-{parts[3]}",
                    link_target=link_target,
                )
                if progress is not None and len(paths) % 500 == 0:
                    progress(len(paths))
        finally:
            if process.stdout is not None:
                process.stdout.close()
            process.wait()
            if watcher is not None:
                watcher.join(timeout=0.2)
        if cancel_event is not None and cancel_event.is_set():
            raise InventoryCancelled()
    if progress is not None:
        progress(len(paths))
    return paths


@dataclass(slots=True, frozen=True)
class InventoryResult:
    """The outcome of one inventory run.

    The unchanged objects are the ones that both trees share. The metadata of
    the destination is kept for every listed object, so the tree can also
    show the size and the date of the changed items.
    """

    unchanged: list[Change]
    destination_metadata: dict[str, tuple[int | None, str | None]]
    # The full destination listing, retained so a later inventory can list
    # only the source instead of both trees. None for the plain inventory.
    destination_paths: dict[str, InventoryEntry] | None = None
    source_paths: dict[str, InventoryEntry] | None = None


def gather_inventory(
    profile,
    changed: Iterable[Change],
    progress: Callable[[str, int], None] | None = None,
    destination_paths: dict[str, InventoryEntry] | None = None,
    source_paths: dict[str, InventoryEntry] | None = None,
    *,
    cancel_event: threading.Event | None = None,
) -> InventoryResult:
    """List both trees and report the unchanged objects and the metadata.

    Pass cached ``destination_paths`` and/or ``source_paths`` to reuse listings
    taken earlier; only the missing side is enumerated by rsync.
    """
    changed_paths = {change.path.rstrip("/") for change in changed}
    ancestor_paths = set()
    for change in changed:
        # A timestamp-only change (or an already-unchanged row) says nothing
        # about the tree below it and must not hide untouched ancestors from
        # Show Unchanged.
        if change.action in (ChangeAction.UPDATE_METADATA, ChangeAction.NO_CHANGE):
            continue
        parts = change.path.rstrip("/").split("/")
        for index in range(1, len(parts)):
            ancestor_paths.add("/".join(parts[:index]))
    source_progress = (
        (lambda count: progress("Source", count)) if progress is not None else None
    )
    destination_progress = (
        (lambda count: progress("Destination", count))
        if progress is not None
        else None
    )
    # The two listings are independent rsync processes. subprocess waits
    # release the GIL, so running them together roughly halves the wall time
    # on big trees without adding threads that touch the same data.
    from concurrent.futures import ThreadPoolExecutor

    def list_destination():
        with timed("inventory.destination_listing"):
            return inventory_paths(
                profile.destination, profile, destination_progress,
                **_cancel_kwargs(cancel_event),
            )

    def list_source():
        with timed("inventory.source_listing"):
            return inventory_paths(
                profile.source, profile, source_progress,
                **_cancel_kwargs(cancel_event),
            )

    need_destination = destination_paths is None
    need_source = source_paths is None
    if need_destination or need_source:
        with ThreadPoolExecutor(max_workers=2) as pool:
            destination_future = pool.submit(list_destination) if need_destination else None
            source_future = pool.submit(list_source) if need_source else None
            if destination_future is not None:
                destination_paths = destination_future.result()
            if source_future is not None:
                source_paths = source_future.result()
    if destination_paths is None or source_paths is None:
        return InventoryResult(unchanged=[], destination_metadata={})
    destination_paths = dict(destination_paths)
    source_paths = dict(source_paths)
    if progress is not None:
        progress("Matching", 0)
    unchanged: list[Change] = []
    pruned_changed = pruned_ancestor = pruned_missing = 0
    pruned_examples: list[str] = []
    kept_examples: list[str] = []
    with timed("inventory.matching", paths=len(destination_paths)):
      shared = source_paths.keys() & destination_paths.keys()
      total = len(shared)
      for count, path in enumerate(sorted(shared)):
          if progress is not None and count % 50000 == 0:
              progress("Matching", count)
          if path in changed_paths:
              pruned_changed += 1
              if len(pruned_examples) < 8:
                  pruned_examples.append(path)
              continue
          if path in ancestor_paths:
              pruned_ancestor += 1
              if len(pruned_examples) < 8:
                  pruned_examples.append(path)
              continue
          if path not in destination_paths:
              pruned_missing += 1
              continue
          source = source_paths[path]
          destination = destination_paths[path]
          if len(kept_examples) < 8:
              kept_examples.append(path)
          unchanged.append(
              Change(
                  path,
                  ChangeAction.NO_CHANGE,
                  source.kind,
                  "=",
                  size=source.size,
                  modified_time=source.modified_time,
                  link_target=source.link_target,
                  destination_size=destination.size,
                  destination_time=destination.modified_time,
              )
          )
    debug(
        "unchanged filter: "
        f"changed={pruned_changed} ancestor={pruned_ancestor} "
        f"not-in-destination={pruned_missing} kept={len(unchanged)}; "
        f"pruned: {', '.join(pruned_examples)}; "
        f"kept: {', '.join(kept_examples)}"
    )
    metadata = {
        path: (entry.size, entry.modified_time)
        for path, entry in destination_paths.items()
    }
    return InventoryResult(
        unchanged=unchanged,
        destination_metadata=metadata,
        destination_paths=destination_paths,
        source_paths=source_paths,
    )


def gather_source_paths(
    profile,
    _changed: Iterable[Change] | None = None,
    progress: Callable[[str, int], None] | None = None,
    *,
    cancel_event: threading.Event | None = None,
) -> InventoryResult:
    """List only the source, to be held until a user asks for unchanged items."""
    callback = (
        (lambda count: progress("Source", count)) if progress is not None else None
    )
    with timed("inventory.source_listing"):
        paths = inventory_paths(
            profile.source, profile, callback, **_cancel_kwargs(cancel_event)
        )
    return InventoryResult(
        unchanged=[],
        destination_metadata={},
        source_paths=paths,
    )


def unchanged_changes(profile, changed: Iterable[Change]) -> list[Change]:
    """Return the objects that both trees share unchanged."""
    return gather_inventory(profile, changed).unchanged


def unfiltered_profile(profile: SyncProfile) -> SyncProfile:
    """A profile copy with filters dropped, keeping the remote-shell settings."""
    copy = deepcopy(profile)
    copy.filters = []
    return copy


def gather_destination_metadata(
    profile,
    changed: Iterable[Change],
    progress: Callable[[str, int], None] | None = None,
    two_pass: bool = False,
    *,
    cancel_event: threading.Event | None = None,
) -> InventoryResult:
    """List the destination only, for the size and date of its objects.

    A comparison reports the source metadata, so an object that exists only
    on the destination arrives with no size and no date. One listing of the
    destination fills both in.
    """
    callback = (
        (lambda count: progress("Destination", count)) if progress is not None else None
    )
    # rsync reports source metadata for changes, so the destination columns
    # need one listing of every changed path that exists there. CREATE items
    # are excluded: by definition they have no destination counterpart.
    # Listing only deletions used to be faster, but it made every other
    # destination size show as zero, which is worse.
    paths: set[str] = set()
    for change in changed:
        if change.action is ChangeAction.CREATE:
            continue
        clean = str(change.path).rstrip("/")
        if not clean:
            continue
        paths.add(clean)
        parent = clean.rpartition("/")[0]
        while parent:
            paths.add(parent + "/")
            parent = parent.rpartition("/")[0]
    if not paths:
        return InventoryResult(unchanged=[], destination_metadata={})

    # One unfiltered listing is enough: rsync checks filter rules per path,
    # so a pattern per changed item would be quadratic. A filtered listing
    # followed by a second unfiltered one for the misses used to cost two
    # rsync runs (and two SSH handshakes on remote endpoints). Keep the
    # profile object so the remote-shell argument survives, just drop its
    # filters. The Advanced setting controls two_pass.
    unfiltered = deepcopy(profile)
    unfiltered.filters = []
    with timed("inventory.destination_listing"):
        entries = inventory_paths(
            profile.destination, profile if two_pass else unfiltered, callback,
            **_cancel_kwargs(cancel_event),
        )
    metadata = {
        path: (entry.size, entry.modified_time)
        for path, entry in entries.items()
        if path in paths
    }
    if two_pass:
        missing = paths - metadata.keys()
        if missing:
            extra = inventory_paths(
                profile.destination, unfiltered, callback,
                **_cancel_kwargs(cancel_event),
            )
            for path, entry in extra.items():
                if path in missing:
                    metadata[path] = (entry.size, entry.modified_time)
    return InventoryResult(
        unchanged=[],
        destination_metadata=metadata,
        destination_paths=entries if not two_pass else None,
    )
