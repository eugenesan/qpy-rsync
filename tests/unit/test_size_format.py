"""Size format settings and the tooltip width rule (C34)."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QLabel, QWidget

from qpy_rsync.core.units import (
    SizeFormatSettings,
    apply_size_format_settings,
    format_size_journal,
    format_size_parts,
    format_size_signed_ui,
    format_size_signed_ui_rich,
    format_size_ui,
    format_size_ui_rich,
    size_format_settings,
    split_size_unit,
)
from qpy_rsync.storage.settings import app_settings


@pytest.fixture(autouse=True)
def reset_size_settings():
    settings = size_format_settings()
    saved = SizeFormatSettings(**{
        "binary": settings.binary,
        "decimals": settings.decimals,
        "max_length": settings.max_length,
        "space": settings.space,
        "italic_units": settings.italic_units,
    })
    yield
    settings.binary = saved.binary
    settings.decimals = saved.decimals
    settings.max_length = saved.max_length
    settings.space = saved.space
    settings.italic_units = saved.italic_units


def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_size_format_defaults_and_length_rule() -> None:
    settings = size_format_settings()
    settings.binary = False
    settings.decimals = 2
    settings.max_length = 4
    settings.space = True
    settings.italic_units = False
    assert format_size_ui(240026) == "240 KB"
    assert format_size_ui(1536) == "1.54 KB"
    assert format_size_ui(999) == "999 B"

    settings.binary = True
    settings.decimals = 1
    settings.max_length = 5
    assert format_size_ui(240026) == "234.4 KiB"
    assert format_size_ui(1536) == "1.5 KiB"

    settings.decimals = 2
    settings.max_length = 3
    assert format_size_ui(240026) == "234 KiB"
    settings.decimals = 1
    assert format_size_ui(1023 * 1024) == "1.0 MiB"

    settings.binary = False
    settings.decimals = 0
    settings.max_length = 5
    settings.space = False
    assert format_size_ui(240026) == "240KB"
    assert format_size_ui(1536) == "2KB"

    # The journal formatter follows only the binary/decimal choice.
    assert format_size_journal(240026) == "240.0 KB"
    settings.binary = True
    assert format_size_journal(240026) == "234.4 KiB"

    settings.binary = True
    settings.decimals = 1
    settings.max_length = 5
    settings.space = True
    assert format_size_signed_ui(1000) == "+1000 B"
    assert format_size_signed_ui(-24) == "-24 B"
    assert format_size_signed_ui(0) == "0 B"

    settings.italic_units = True
    assert format_size_ui_rich(1536) == "1.5 <i>KiB</i>"
    assert format_size_signed_ui_rich(-1536) == "-1.5 <i>KiB</i>"
    settings.italic_units = False
    assert format_size_ui_rich(1536) == "1.5 KiB"
    assert split_size_unit("+1.5 KiB") == ("+1.5 ", "KiB")
    assert split_size_unit("240KB") == ("240", "KB")


def test_size_settings_are_read_from_app_settings() -> None:
    settings = app_settings()
    settings.clear()
    settings.setValue("sizes/binary", True)
    settings.setValue("sizes/decimals", 1)
    settings.setValue("sizes/max_length", 5)
    settings.setValue("sizes/space", False)
    settings.setValue("sizes/italic_units", True)
    loaded = apply_size_format_settings(settings)
    assert loaded.binary is True
    assert loaded.decimals == 1
    assert loaded.max_length == 5
    assert loaded.space is False
    assert loaded.italic_units is True
    assert format_size_ui(1536) == "1.5KiB"
    # Legacy max_digits key is honoured as length + 1 for the point.
    settings.remove("sizes/max_length")
    settings.setValue("sizes/max_digits", 4)
    assert apply_size_format_settings(settings).max_length == 5
    settings.clear()


def test_tooltips_follow_the_app_width_rule() -> None:
    application = app()
    application.processEvents()
    from qpy_rsync.gui.tooltips import tooltip_width, wrap_tooltip_text

    wrapped = wrap_tooltip_text(
        "Off by default: the source is listed only when you ask to show "
        "unchanged items. Turn on to list source and destination together "
        "after each compare, so showing unchanged needs no extra rsync work."
    )
    lines = wrapped.split("\n")
    assert 1 <= len(lines) <= 2
    metrics = application.fontMetrics()
    for line in lines:
        assert metrics.horizontalAdvance(line) <= tooltip_width()
    assert wrapped.endswith("\u2026")

    from qpy_rsync.gui.overview import StatisticsBar

    stats = StatisticsBar()
    stats.set_summary(None)
    labels = stats.findChildren(QLabel)
    tip = stats.toolTip()
    assert "size differential" in tip
    assert "signed" not in tip
    assert "\u2212" not in tip
    assert len(tip.split("\n")) == 5
    assert "<" not in tip
    for label in labels:
        assert label.toolTip() == ""
    stats.close()


def test_italic_size_painting_does_not_crash() -> None:
    from qpy_rsync.core.changes import Change, ChangeAction, ObjectKind
    from qpy_rsync.gui.flat_comparison_view import FlatComparisonView
    from qpy_rsync.gui.overview import OverviewPane

    application = app()
    settings = size_format_settings()
    settings.italic_units = True
    view = FlatComparisonView()
    view.set_changes(
        [Change("f.txt", ChangeAction.CREATE, ObjectKind.FILE, ">f", size=1536)]
    )
    view.show()
    pane = OverviewPane()
    pane.set_changes(view.model.changes, "src")
    pane.show()
    application.processEvents()
    view.close()
    pane.close()
    application.processEvents()
