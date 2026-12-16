"""Persisted dialog sizes and the reset for saved window state.

Only the size of a dialog is remembered, never its position: dialogs keep
their centered placement, computed from the (possibly restored) size. The
size is written when the dialog hides after being shown (close of a modal
exec or modeless window), so reopening reuses the size the user last chose.
All values are plain integer lists in the INI settings file.
"""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QWidget

from qpy_rsync.storage.plain_state import ints_to_text, text_to_ints
from qpy_rsync.storage.settings import app_settings


class DialogSizeSaver(QObject):
    """Remember a dialog's size when it hides."""

    def __init__(self, name: str, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._name = name

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if event.type() == QEvent.Type.Hide and isinstance(watched, QWidget):
            width, height = watched.width(), watched.height()
            if width > 0 and height > 0:
                try:
                    settings = app_settings()
                    settings.setValue(
                        f"dialogs/{self._name}/size",
                        ints_to_text((width, height)),
                    )
                    settings.sync()
                except RuntimeError:
                    # The Qt application is shutting down and the cached
                    # QSettings backend is already gone.
                    pass
        return super().eventFilter(watched, event)


def apply_saved_dialog_size(
    dialog: QWidget,
    name: str,
    fallback: tuple[int, int] | None = None,
) -> None:
    """Size a dialog from its saved size, or ``fallback`` when none exists."""
    sizes = text_to_ints(app_settings().value(f"dialogs/{name}/size"))
    if sizes is not None and len(sizes) == 2 and sizes[0] > 0 and sizes[1] > 0:
        dialog.resize(sizes[0], sizes[1])
    elif fallback is not None:
        dialog.resize(fallback[0], fallback[1])
    dialog.installEventFilter(DialogSizeSaver(name, dialog))


# Keys the Settings reset button forgets. The comparison-view keys cover the
# Python view's plain header state, the native view reuses the same keys and
# the overview column list plus the journal/overview split live under
# main-window/.
WINDOW_STATE_KEYS = (
    "main-window/geometry",
    "main-window/maximized",
    "main-window/layout-mode",
    "main-window/layout-state-normal",
    "main-window/layout-state-wide",
    "main-window/layout-state-focus",
    "main-window/log-splitter",
    "main-window/overview-columns",
    "comparison/flat-splitter",
    "comparison/flat-source-header",
    "comparison/flat-destination-header",
    "comparison/flat-hidden-source",
    "comparison/flat-hidden-destination",
)


def reset_window_and_dialog_sizes() -> None:
    """Forget every saved window, splitter, column and dialog size."""
    settings = app_settings()
    for key in WINDOW_STATE_KEYS:
        settings.remove(key)
    for key in list(settings.allKeys()):
        if key.startswith("dialogs/"):
            settings.remove(key)
    settings.sync()
