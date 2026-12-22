import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtGui import QIcon, QPalette, QPixmap
from PySide6.QtWidgets import QApplication

from qpy_rsync.gui import icons


def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _themed_icon() -> QIcon:
    pixmap = QPixmap(16, 16)
    pixmap.fill()
    return QIcon(pixmap)


def test_compare_icon_prefers_the_refresh_structure_theme_icon(monkeypatch) -> None:
    app()
    calls: list[str] = []
    original = icons.QIcon.fromTheme

    def from_theme(name: str) -> QIcon:
        calls.append(name)
        return _themed_icon() if name == "refreshstructure-symbolic" else QIcon()

    monkeypatch.setattr(icons.QIcon, "fromTheme", staticmethod(from_theme))
    assert not icons.compare_icon().isNull()
    monkeypatch.setattr(icons.QIcon, "fromTheme", original)
    assert calls[0] == "refreshstructure-symbolic"


def test_app_menu_icon_prefers_the_open_menu_theme_icon(monkeypatch) -> None:
    app()
    calls: list[str] = []
    original = icons.QIcon.fromTheme

    def from_theme(name: str) -> QIcon:
        calls.append(name)
        return _themed_icon() if name == "open-menu-symbolic" else QIcon()

    monkeypatch.setattr(icons.QIcon, "fromTheme", staticmethod(from_theme))
    icons.app_menu_icon.cache_clear()
    try:
        assert not icons.app_menu_icon().isNull()
    finally:
        icons.app_menu_icon.cache_clear()
        monkeypatch.setattr(icons.QIcon, "fromTheme", original)
    assert calls == ["open-menu-symbolic"]


def test_app_menu_fallback_is_not_a_faded_grey() -> None:
    app()
    assert icons._menu_fallback_color() == QApplication.palette().color(
        QPalette.ColorRole.WindowText
    )


def test_action_toolbar_icons_prefer_qt_theme_names(monkeypatch) -> None:
    app()
    calls: list[str] = []
    original = icons.QIcon.fromTheme
    sentinel = _themed_icon()

    def from_theme(name: str) -> QIcon:
        calls.append(name)
        return sentinel

    for function in (
        icons.excluded_icon,
        icons.unchanged_icon,
        icons.directories_icon,
    ):
        function.cache_clear()
    monkeypatch.setattr(icons.QIcon, "fromTheme", staticmethod(from_theme))
    try:
        assert icons.excluded_icon() is sentinel
        assert icons.unchanged_icon() is sentinel
        assert icons.directories_icon() is sentinel
    finally:
        for function in (
            icons.excluded_icon,
            icons.unchanged_icon,
            icons.directories_icon,
        ):
            function.cache_clear()
        monkeypatch.setattr(icons.QIcon, "fromTheme", original)
    assert calls == [
        "show-menu-symbolic",
        "auto-transition-symbolic",
        "folder-edit-sign-decrypted-symbolic",
    ]


def test_toggle_icon_layers_check_and_badge() -> None:
    app()
    base = icons.preserve_icon()
    checked = icons.toggle_icon(base, on=True)
    both = icons.toggle_icon(base, on=True, present=True)
    badged = icons.toggle_icon(base, present=True)

    def image(icon):
        return icon.pixmap(64, 64).toImage()

    assert image(checked) != image(base)
    assert image(both) != image(checked)
    assert image(badged) != image(base)
    assert image(both) != image(badged)


def test_profile_icon_prefers_the_bookmark_toolbar_theme_icon(monkeypatch) -> None:
    app()
    calls: list[str] = []
    original = icons.QIcon.fromTheme

    def from_theme(name: str) -> QIcon:
        calls.append(name)
        return _themed_icon() if name == "bookmark-toolbar-symbolic" else QIcon()

    monkeypatch.setattr(icons.QIcon, "fromTheme", staticmethod(from_theme))
    try:
        assert not icons.profile_icon().isNull()
        assert not icons.profile_icon(loaded=True).isNull()
    finally:
        monkeypatch.setattr(icons.QIcon, "fromTheme", original)
    assert calls[0] == "bookmark-toolbar-symbolic"
