from __future__ import annotations

from dataclasses import dataclass

from qpy_rsync.core.changes import Change, ChangeAction, ObjectKind

from .rsync_command import ITEM_SEPARATOR
from .sync_progress import parse_sync_progress


class RsyncParseError(ValueError):
    """Raised when controlled rsync output does not match our contract."""


_TYPE_MAP = {
    "f": ObjectKind.FILE,
    "d": ObjectKind.DIRECTORY,
    "L": ObjectKind.SYMLINK,
    "D": ObjectKind.DEVICE,
    "S": ObjectKind.SPECIAL,
}


@dataclass(slots=True)
class ParseResult:
    changes: list[Change]
    diagnostics: list[str]


def _action(code: str, *, delete_enabled: bool) -> ChangeAction:
    if code.startswith("*deleting"):
        return ChangeAction.DELETE if delete_enabled else ChangeAction.DESTINATION_ONLY
    if len(code) < 11:
        raise RsyncParseError(f"Invalid itemized code: {code!r}")
    attrs = code[2:]
    if "+" in attrs:
        return ChangeAction.CREATE
    # A leading transfer marker means rsync is sending or receiving the item,
    # i.e. its content is being written, even when only the modification time
    # differs. Attribute-only differences never carry such a marker.
    if code[0] in {">", "<", "c", "h"}:
        return ChangeAction.UPDATE_CONTENT
    if any(char not in {".", " "} for char in attrs):
        return ChangeAction.UPDATE_METADATA
    return ChangeAction.NO_CHANGE


def without_progress_prefix(code: str) -> str:
    """Drop an rsync progress prefix that ran into an itemized code.

    When the source is remote, rsync prints deletion records right after a
    progress update without ending the line, e.g.
    ``23,633,524   0% 22.01GB/s 0:00:00 (xfr#1044, to-chk=0/141820)*deleting``.
    Recognized narrowly, like qt-rsync: the prefix ends with ``-chk=N/M)``.
    """
    width = 11
    if len(code) <= width:
        return code
    prefix = code[:-width].strip()
    if not prefix or not prefix.endswith(")"):
        return code
    open_index = prefix.rfind("(")
    if open_index < 0:
        return code
    if "-chk=" not in prefix[open_index:]:
        return code
    return code[-width:]


def _is_itemized_code(code: str) -> bool:
    """Whether a field holds an rsync itemized code.

    Rsync writes eleven characters for an itemized change, and
    "*deleting" for a deletion. Anything else means the line was mixed up
    with another output, and reading it as a change would report the wrong
    action.
    """
    if code.startswith("*deleting"):
        return True
    return len(code) == 11


def _kind(code: str) -> ObjectKind:
    if code.startswith("*deleting"):
        return ObjectKind.UNKNOWN
    return _TYPE_MAP.get(code[1] if len(code) > 1 else "", ObjectKind.UNKNOWN)


def looks_like_itemized_record(line: str) -> bool:
    """Whether a raw rsync line is a complete itemized record (Qt parity).

    Used before journal summary/severity checks so an itemized record whose
    path happens to contain "error", "failed" or "warning" (for example a
    `*deleting` line) is not journalled as a summary.
    """
    text = line.rstrip("\r\n")
    if not text or ITEM_SEPARATOR not in text:
        return False
    parts = text.split(ITEM_SEPARATOR)
    if len(parts) != 4:
        return False
    code = without_progress_prefix(parts[0]).strip()
    deleting = code.startswith("*deleting")
    if not code or (not deleting and len(code) != 11):
        return False
    if not deleting:
        size = parts[1].strip()
        if not size.isdigit():
            return False
    path = parts[3].strip()
    return bool(path) and path not in {".", "./"}


def parse_record(line: str, *, delete_enabled: bool = True) -> Change | None:
    line = line.rstrip("\r\n")
    if not line:
        return None
    if ITEM_SEPARATOR not in line:
        # Rsync can emit non-record informational lines. Keep these out of the
        # change model; callers may display them as diagnostics.
        return None
    parts = line.split(ITEM_SEPARATOR, 3)
    if len(parts) != 4:
        raise RsyncParseError(f"Expected four output fields, got {len(parts)}")
    code, size_text, modified_time, name_and_link = parts
    code = without_progress_prefix(code)
    if not _is_itemized_code(code):
        raise RsyncParseError(f"Invalid itemized code: {code!r}")
    if ITEM_SEPARATOR in name_and_link:
        raise RsyncParseError("Field separator appears in filename; record is ambiguous")
    if "\x00" in name_and_link:
        raise RsyncParseError("NUL in rsync output is unsupported")
    deleting_record = code.startswith("*deleting")
    size: int | None
    if deleting_record:
        # Rsync fabricates zero/epoch placeholders for deletion records; they
        # are not destination metadata and must not be displayed as such.
        size = None
        modified_time = ""
    elif size_text.strip().isdigit():
        size = int(size_text.strip())
    else:
        raise RsyncParseError(f"Invalid size field: {size_text!r}")

    link_target = None
    path = name_and_link
    marker = " -> "
    if _kind(code) is ObjectKind.SYMLINK and marker in name_and_link:
        path, link_target = name_and_link.split(marker, 1)
    if code.startswith("h") and " => " in path:
        # Hard-link records name the created file first, then the first
        # link it shares the inode with: "path => first-link". With
        # --fuzzy-tree every tree-basis link match arrives this way, so
        # keeping the suffix would invent a bogus "a => b" path (and
        # folders) in the comparison.
        path = path.split(" => ", 1)[0]
    # The compared folder itself is reported as "." or "./" by rsync. It is
    # the root of the comparison, not an item inside it.
    if path in {".", "./"}:
        return None
    if not path:
        raise RsyncParseError("Empty change path")

    action = _action(code, delete_enabled=delete_enabled)
    kind = _kind(code)
    if deleting_record:
        kind = ObjectKind.DIRECTORY if path.endswith("/") else ObjectKind.FILE
    reason = describe_itemized(code)
    return Change(path, action, kind, code, size, modified_time or None, link_target, reason)


def parse_output(text: str, *, strict: bool = True, delete_enabled: bool = True) -> ParseResult:
    changes: list[Change] = []
    diagnostics: list[str] = []
    for line_number, line in enumerate(text.splitlines(), 1):
        try:
            change = parse_record(line, delete_enabled=delete_enabled)
        except RsyncParseError as exc:
            if strict:
                raise RsyncParseError(f"line {line_number}: {exc}") from exc
            diagnostics.append(f"line {line_number}: {exc}")
            continue
        if change is None:
            if line.strip() and parse_sync_progress(line) is None:
                diagnostics.append(line)
        else:
            changes.append(change)
    return ParseResult(changes, diagnostics)


def describe_itemized(code: str) -> str:
    if code.startswith("*deleting"):
        return "destination-only object will be deleted"
    if len(code) < 11:
        return "unrecognized rsync action"
    attrs = code[2:11]
    reasons: list[str] = []
    labels = (
        (0, "checksum/value"),
        (1, "size"),
        (2, "modification time"),
        (3, "permissions"),
        (4, "owner"),
        (5, "group"),
        (6, "ACL"),
        (7, "extended attributes"),
    )
    if "+" in attrs:
        return "new object"
    for position, label in labels:
        if position < len(attrs) and attrs[position] not in {".", " "}:
            reasons.append(label)
    return ", ".join(reasons) if reasons else "rsync reported a change"
