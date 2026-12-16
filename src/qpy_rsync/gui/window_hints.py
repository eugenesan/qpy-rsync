"""Close-only decoration for the app's dependent dialog windows.

Every dialog in the app is a dependent (transient) window of the main
window, never a standalone one. Such windows must not be minimized or
maximized: a maximized transient dialog overrides the main window's
controls, has no taskbar entry of its own (closing it from the desktop
hits the app instead), and restores badly. Decoration therefore shows
only the close button; the window stays resizable by its borders
(callers set no fixed size). Apply before the window is shown.

The flags alone are not enough on KDE: KWin ignores the motif decoration
bits and draws minimize/maximize buttons for any resizable dialog, and
WM shortcuts can maximize regardless of buttons. The event filter
therefore reverts any maximize/minimize state change right away, so
functionally only the close button does anything.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QWidget


class CloseOnlyFilter(QObject):
    """Revert a maximize/minimize state change on a dependent dialog."""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.WindowStateChange and isinstance(
            watched, QWidget
        ):
            state = watched.windowState()
            if state & (
                Qt.WindowState.WindowMaximized
                | Qt.WindowState.WindowMinimized
            ):
                watched.showNormal()
        return super().eventFilter(watched, event)


def apply_close_only_hints(window: QWidget) -> None:
    """Give a dependent dialog close-only decoration.

    Call before the window is shown: changing window flags hides a
    visible widget.
    """
    flags = window.windowFlags()
    flags &= ~(
        Qt.WindowType.WindowMinMaxButtonsHint
        | Qt.WindowType.WindowContextHelpButtonHint
    )
    flags |= Qt.WindowType.WindowCloseButtonHint
    window.setWindowFlags(flags)
    window.installEventFilter(CloseOnlyFilter(window))
