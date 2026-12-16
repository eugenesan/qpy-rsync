"""The app-wide tooltip width rule.

Every plain-text tooltip is wrapped at hover time to at most 40% of the
active window's width (clamped to 240..1600 px), each paragraph spanning at
most two lines, further text elided with an ellipsis. Rich-text tooltips are
left to Qt's own wrapping.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QFontMetrics, QHelpEvent
from PySide6.QtWidgets import QApplication, QToolTip, QWidget


def tooltip_width() -> int:
    window = QApplication.activeWindow()
    base = window.width() if window is not None else 800
    return max(240, min(base * 2 // 5, 1600))


def wrap_tooltip_text(text: str, max_lines: int = 2) -> str:
    if not text:
        return ""
    metrics = QFontMetrics(QApplication.font())
    width = tooltip_width()
    remaining = text.strip()
    lines: list[str] = []
    while remaining and len(lines) < max_lines:
        take = len(remaining)
        while take > 0 and metrics.horizontalAdvance(remaining[:take]) > width:
            take -= 1
        if take <= 0:
            take = 1
        if take < len(remaining):
            best = take
            for index in range(take, 0, -1):
                character = remaining[index - 1]
                if character.isspace() or character in "/\\":
                    best = index
                    break
            take = best
        lines.append(remaining[:take].strip())
        remaining = remaining[take:].strip()
        if len(lines) == max_lines and remaining:
            lines[-1] = metrics.elidedText(
                lines[-1] + " " + remaining,
                Qt.TextElideMode.ElideRight,
                width,
            )
    return "\n".join(lines)


class ToolTipWrapFilter(QObject):
    """Apply the tooltip rule to every widget's plain-text tooltip."""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() != QEvent.Type.ToolTip:
            return super().eventFilter(watched, event)
        if not isinstance(watched, QWidget):
            return False
        text = watched.toolTip()
        if not text or "<" in text:
            return False
        help_event = event if isinstance(event, QHelpEvent) else None
        if help_event is None:
            return False
        wrapped_lines: list[str] = []
        for paragraph in text.split("\n"):
            if not paragraph.strip():
                wrapped_lines.append("")
            else:
                wrapped_lines.extend(wrap_tooltip_text(paragraph).split("\n"))
        QToolTip.showText(
            help_event.globalPos(),
            "\n".join(wrapped_lines),
            watched,
        )
        return True
