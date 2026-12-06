import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
from types import SimpleNamespace

import qpy_rsync.services.file_reveal as module


def test_reveal_uses_filemanager1_show_items(monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(argv, **_kwargs):
        calls.append(argv)
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    assert module.reveal_file(Path("/tmp/item.txt")) is True
    assert calls[0][:3] == ["gdbus", "call", "--session"]
    assert "org.freedesktop.FileManager1.ShowItems" in calls[0]
    assert "file:///tmp/item.txt" in calls[0][-2]


def test_reveal_falls_back_to_the_parent_directory(monkeypatch) -> None:
    from PySide6.QtCore import QUrl

    def fake_run(_argv, **_kwargs):
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(module.subprocess, "run", fake_run)
    opened: list[str] = []
    monkeypatch.setattr(
        "PySide6.QtGui.QDesktopServices.openUrl",
        staticmethod(lambda url: opened.append(url.toString()) or True),
    )
    assert module.reveal_file(Path("/tmp/item.txt")) is True
    assert opened == [QUrl.fromLocalFile("/tmp").toString()]


def test_reveal_falls_back_when_gdbus_is_missing(monkeypatch) -> None:
    def missing(*_args, **_kwargs):
        raise FileNotFoundError("gdbus")

    monkeypatch.setattr(module.subprocess, "run", missing)
    opened: list[str] = []
    monkeypatch.setattr(
        "PySide6.QtGui.QDesktopServices.openUrl",
        staticmethod(lambda url: opened.append(url.toString()) or True),
    )
    assert module.reveal_file(Path("/tmp/item.txt")) is True
    assert opened
