"""Size formatting shared by every view, label and log line."""

from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(slots=True)
class SizeFormatSettings:
    """Display settings for sizes (Settings → General → Size format)."""

    binary: bool = False       # KiB/MiB (1024) vs KB/MB (1000)
    decimals: int = 2          # decimal places in UI sizes
    max_length: int = 4        # number length (digits incl. point)
    space: bool = True         # space between number and unit in UI sizes
    italic_units: bool = False  # italic unit text in displayed sizes


_SETTINGS = SizeFormatSettings()


def size_format_settings() -> SizeFormatSettings:
    return _SETTINGS


def apply_size_format_settings(store: object | None = None) -> SizeFormatSettings:
    """Read the size settings from app settings into the live formatter."""
    if store is None:
        from qpy_rsync.storage.settings import app_settings

        store = app_settings()

    def _int(key: str, default: int) -> int:
        try:
            return int(store.value(key, default))  # type: ignore[attr-defined]
        except (TypeError, ValueError):
            return default

    def _bool(key: str, default: bool) -> bool:
        try:
            return bool(store.value(key, default, type=bool))  # type: ignore[attr-defined]
        except TypeError:
            return bool(store.value(key, default))  # type: ignore[attr-defined]

    binary = _bool("sizes/binary", False)
    decimals = max(0, min(3, _int("sizes/decimals", 2)))
    if store.contains("sizes/max_length"):  # type: ignore[attr-defined]
        length = _int("sizes/max_length", 4)
    elif store.contains("sizes/max_digits"):  # type: ignore[attr-defined]
        length = _int("sizes/max_digits", 4) + 1
    else:
        length = 4
    max_length = max(3, min(8, length))
    space = _bool("sizes/space", True)
    italic_units = _bool("sizes/italic_units", False)
    _SETTINGS.binary = binary
    _SETTINGS.decimals = decimals
    _SETTINGS.max_length = max_length
    _SETTINGS.space = space
    _SETTINGS.italic_units = italic_units
    return _SETTINGS


def _units(binary: bool) -> tuple[str, ...]:
    return ("B", "KiB", "MiB", "GiB", "TiB") if binary else (
        "B", "KB", "MB", "GB", "TB"
    )


def format_size_parts(
    size: int,
    *,
    binary: bool | None = None,
    decimals: int | None = None,
    max_length: int | None = None,
) -> tuple[str, str]:
    """Split a UI size into its number and unit, following the length rule.

    Decimal places are cut first; the unit is promoted only when the whole
    part alone is too long.
    """
    settings = _SETTINGS
    if binary is None:
        binary = settings.binary
    if decimals is None:
        decimals = settings.decimals
    if max_length is None:
        max_length = settings.max_length
    unit_names = _units(binary)
    base = 1024.0 if binary else 1000.0
    value = float(max(0, int(size)))
    unit = 0
    places = decimals
    while unit < 4 and value >= base:
        value /= base
        unit += 1
    while True:
        if unit == 0:
            text = str(int(value))
            if len(text) <= max_length or unit == 4:
                return text, unit_names[unit]
            value /= base
            unit += 1
            places = decimals
            continue
        scale = 10.0 ** places
        rounded = math.floor(value * scale + 0.5) / scale
        if rounded >= base and unit < 4:
            value /= base
            unit += 1
            places = decimals
            continue
        text = f"{rounded:.{places}f}"
        if len(text) <= max_length or unit == 4:
            return text, unit_names[unit]
        if places > 0:
            places -= 1
            continue
        value /= base
        unit += 1
        places = decimals


def format_size_ui(size: int) -> str:
    number, unit = format_size_parts(size)
    return number + (" " if _SETTINGS.space else "") + unit


def format_size_signed_ui(size: int) -> str:
    if size > 0:
        return "+" + format_size_ui(size)
    if size < 0:
        return "-" + format_size_ui(-size)
    return format_size_ui(0)


def format_size_ui_rich(size: int) -> str:
    number, unit = format_size_parts(size)
    text = number + (" " if _SETTINGS.space else "")
    if _SETTINGS.italic_units:
        return text + "<i>" + unit + "</i>"
    return text + unit


def format_size_signed_ui_rich(size: int) -> str:
    if size > 0:
        return "+" + format_size_ui_rich(size)
    if size < 0:
        return "-" + format_size_ui_rich(-size)
    return format_size_ui_rich(0)


def split_size_unit(text: str) -> tuple[str, str] | None:
    """Split "1.5 KiB", "240KB" or "+1.3 MB" into number and unit parts."""
    start = len(text)
    while start > 0 and text[start - 1].isalpha():
        start -= 1
    if start == len(text):
        return None
    if not any(character.isdigit() for character in text[:start]):
        return None
    return text[:start], text[start:]


def format_size(size: int | None) -> str:
    """Format a UI size; None formats as an empty string."""
    if size is None:
        return ""
    return format_size_ui(int(size))


def format_size_journal(size: int) -> str:
    """Historical one-decimal size for journal and log lines.

    Only the binary/decimal unit base follows the size settings; the UI
    options (decimals, length, space, italic) do not apply here.
    """
    binary = _SETTINGS.binary
    base = 1024.0 if binary else 1000.0
    unit_names = _units(binary)
    value = float(size)
    for index, unit in enumerate(unit_names):
        if value < base or index == 4:
            if index == 0:
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= base
    return ""


def format_signed_size(size: int) -> str:
    """Format a size change: a leading sign for nonzero add/remove amounts."""
    return format_size_signed_ui(size)
