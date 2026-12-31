"""Live rsync output window and log viewer (C31/C35)."""

from __future__ import annotations

import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QCheckBox, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QToolButton

from qpy_rsync.gui.output_window import RsyncOutputWindow, viewer_display_line


def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def _wait_for(predicate, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        app().processEvents()
        if predicate():
            return
        time.sleep(0.01)
    app().processEvents()
    assert predicate()


def _answer_modal_button(
    text: str,
    seen: list[str] | None = None,
    tooltips: list[str] | None = None,
):
    """Click a button in the next modal QMessageBox when it appears."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QMessageBox

    def poll() -> None:
        for widget in QApplication.topLevelWidgets():
            if not isinstance(widget, QMessageBox) or not widget.isVisible():
                continue
            for button in widget.buttons():
                if button.text().replace("&", "") == text:
                    if seen is not None:
                        seen.append(button.text().replace("&", ""))
                    if tooltips is not None:
                        tooltips.append(button.toolTip())
                    timer.stop()
                    button.click()
                    return

    timer = QTimer()
    timer.setInterval(10)
    timer.timeout.connect(poll)
    timer.start()
    return timer


def test_viewer_shows_journal_and_rsync_logs(tmp_path) -> None:
    from qpy_rsync.backend.rsync_command import ITEM_SEPARATOR

    app()
    journal = tmp_path / "journal.log"
    journal.write_text(
        "\n===== qpy-rsync session 2026-12-06T13:00:00.000-07:00 =====\n"
        "2026-12-06T13:00:01.000-07:00 $ rsync --dry-run -- src/ dst/\n"
        "2026-12-06T13:00:02.000-07:00 detail one\n"
        "2026-12-06T13:00:03.000-07:00 $ rsync --itemize-changes src/ dst/\n"
        "2026-12-06T13:00:04.000-07:00 backed up b.txt to b.txt~\n",
        encoding="utf-8",
    )
    rsync_log = tmp_path / "rsync.log"
    rsync_log.write_text(
        "[qt-rsync:synchronization:start] 2026-12-06T13:00:03.000-07:00\n"
        f">f+++++++++{ITEM_SEPARATOR}1{ITEM_SEPARATOR}t{ITEM_SEPARATOR}b.txt\n"
        "backed up b.txt to b.txt~\n"
        "[qt-rsync:synchronization:finish] 2026-12-06T13:00:14.040-07:00 "
        "[finished in 11.04s]\n",
        encoding="utf-8",
    )
    viewer = RsyncOutputWindow()
    viewer.show_log_file("journal log", str(journal))
    viewer.show()
    app().processEvents()
    assert viewer.is_viewer_mode()
    assert viewer.width() == 900
    text = viewer.text()
    assert "$ rsync --dry-run" in text
    assert "backed up b.txt to b.txt~" in text
    assert "2026-12-06T13:00:01" not in text
    follow = viewer.findChild(QCheckBox, "rsync-output-follow")
    assert follow is not None and follow.isVisible() and not follow.isChecked()
    reload_button = viewer.findChild(QPushButton, "log-viewer-reload")
    assert reload_button is not None and reload_button.isVisible()
    start = viewer.findChild(QToolButton, "log-viewer-start")
    previous = viewer.findChild(QToolButton, "log-viewer-prev-entry")
    next_button = viewer.findChild(QToolButton, "log-viewer-next-entry")
    end = viewer.findChild(QToolButton, "log-viewer-end")
    assert start and previous and next_button and end
    assert start.isVisible() and next_button.isVisible()
    view = viewer.findChild(QPlainTextEdit, "rsync-output-view")
    start.click()
    assert "qpy-rsync session" in view.textCursor().block().text()
    next_button.click()
    assert "$ rsync --dry-run" in view.textCursor().block().text()
    next_button.click()
    assert "$ rsync --itemize-changes" in view.textCursor().block().text()
    previous.click()
    assert "$ rsync --dry-run" in view.textCursor().block().text()
    end.click()

    viewer.show_log_file("rsync log", str(rsync_log))
    app().processEvents()
    assert ">f+++++++++ b.txt" in viewer.text()
    assert "[qt-rsync:synchronization:finish]" in viewer.text()
    assert "[finished in 11.04s]" in viewer.text()

    # New lines appended to the file arrive through the poll timer.
    with rsync_log.open("a", encoding="utf-8") as handle:
        handle.write("appended line\n")
    _wait_for(lambda: "appended line" in viewer.text())
    viewer.close()
    app().processEvents()


def test_log_viewer_search_patterns_and_shortest_glob(tmp_path) -> None:
    from qpy_rsync.storage.settings import app_settings

    app()
    settings = app_settings()
    settings.clear()
    settings.setValue("search/regex", False)
    path = tmp_path / "basis.log"
    path.write_text(
        "found tree basis: /x/.config/y/.config (link)\n"
        "unrelated line\n"
        "verified tree basis: /mnt/iso/ubuntu.iso\n",
        encoding="utf-8",
    )
    viewer = RsyncOutputWindow()
    viewer.show_log_file("rsync log", str(path))
    edit = viewer.findChild(QLineEdit, "log-search-edit")
    status = viewer.findChild(QLabel, "log-search-status")
    view = viewer.findChild(QPlainTextEdit, "rsync-output-view")
    assert edit and status and view
    assert status.isHidden()
    edit.setText("basis:*conf")
    _wait_for(lambda: status.text() == "1/1")
    assert view.textCursor().selectedText() == "basis: /x/.conf"
    assert view.textCursor().position() == view.textCursor().selectionStart()

    edit.setText("basis:*.iso")
    _wait_for(lambda: status.text() == "1/1")
    edit.setText("basis:*")
    edit.setText("basis:*iso")
    _wait_for(lambda: status.text() == "1/1")
    settings.setValue("search/regex", True)
    edit.setText(r"basis:.*\.iso")
    _wait_for(lambda: status.text() == "1/1")
    edit.setText("(unclosed")
    _wait_for(lambda: status.text() == "no match")
    settings.setValue("search/regex", False)
    settings.clear()
    viewer.close()
    app().processEvents()


def test_log_viewer_handles_a_large_log(tmp_path) -> None:
    from qpy_rsync.backend.rsync_command import ITEM_SEPARATOR

    app()
    path = tmp_path / "big.log"
    with path.open("w", encoding="utf-8") as handle:
        handle.write(
            f">f+++++++++{ITEM_SEPARATOR}100{ITEM_SEPARATOR}t{ITEM_SEPARATOR}first-file.bin\n"
        )
        for index in range(1, 120000):
            handle.write(
                f">f+++++++++{ITEM_SEPARATOR}100{ITEM_SEPARATOR}t{ITEM_SEPARATOR}dir/file{index}.bin\n"
            )
        handle.write(
            f">f+++++++++{ITEM_SEPARATOR}100{ITEM_SEPARATOR}t{ITEM_SEPARATOR}last-file.bin\n"
        )
    started = time.monotonic()
    viewer = RsyncOutputWindow()
    viewer.show_log_file("rsync log", str(path))
    assert time.monotonic() - started < 4.0
    loaded = viewer.text()
    assert ">f+++++++++ last-file.bin" in loaded
    assert "first-file.bin" not in loaded
    assert "dir/file1.bin" not in loaded or len(loaded.splitlines()) <= 8001
    viewer.close()
    app().processEvents()


def test_live_tail_collapses_progress_and_colours_lines() -> None:
    from PySide6.QtGui import QTextBlock
    from qpy_rsync.backend.rsync_command import ITEM_SEPARATOR

    app()
    window = RsyncOutputWindow()
    window.begin_run("synchronization", "rsync --itemize-changes -- src/ dst/")
    app().processEvents()
    window.append_live_lines(
        [
            f">f+++++++++{ITEM_SEPARATOR}1{ITEM_SEPARATOR}t{ITEM_SEPARATOR}b.txt",
            "found tree basis: old/b.txt => b.txt (copy)",
            "backed up b.txt to b.txt~",
            "      500  50%  1.00MB/s    0:00:01 (xfr#1, to-chk=1/2)",
            "     1000 100%  1.00MB/s    0:00:00 (xfr#1, to-chk=0/2)",
            "sent 1 bytes  received 1 bytes",
        ]
    )
    window._flush_live_batch()
    app().processEvents()
    text = window.text()
    assert text.startswith("$ rsync --itemize-changes")
    assert ">f+++++++++ b.txt" in text
    assert "found tree basis:" in text
    assert "backed up b.txt to b.txt~" in text
    # Both progress updates collapse onto one, the latest one.
    assert "to-chk=1/2" not in text
    assert "to-chk=0/2" in text
    window.finish_run("Complete")
    finished = window.text()
    assert "[qt-rsync:synchronization:start]" in finished
    assert "[qt-rsync:synchronization:finish]" in finished
    assert "[finished in " in finished
    assert "--- Complete ---" not in finished

    document = window.view.document()

    def colour(marker: str) -> str:
        block = document.begin()
        while block.isValid():
            if marker in block.text():
                iterator = block.begin()
                while not iterator.atEnd():
                    fragment = iterator.fragment()
                    if fragment.isValid() and fragment.text().strip():
                        return (
                            fragment.charFormat()
                            .foreground()
                            .color()
                            .name()
                            .lower()
                        )
                    iterator += 1
            block = block.next()
        return ""

    # Live tail mode uses the same header navigation as the log viewer.
    for button in (
        window.nav_start,
        window.nav_prev,
        window.nav_next,
        window.nav_end,
    ):
        assert button.isVisible() or not button.isHidden()
    window.nav_start.click()
    assert "$ rsync" in window.view.textCursor().block().text()
    window.nav_end.click()
    assert "[qt-rsync:synchronization:finish]" in (
        window.view.textCursor().block().text()
    )
    assert colour(">f+++++++++ b.txt") == "#208020"
    assert colour("found tree basis:") != ""
    assert colour("backed up") != ""
    window.close()
    app().processEvents()


def test_sync_service_passes_every_line_to_the_live_tail() -> None:
    from qpy_rsync.core.enums import EndpointKind
    from qpy_rsync.core.models import Endpoint, SyncProfile
    from qpy_rsync.services.sync_service import SyncService

    app()
    from types import SimpleNamespace

    seen: list[str] = []
    service = SyncService(runner=SimpleNamespace())
    service.on_live_line = seen.append
    service._handle_line(">f+++++++++|qpy-rsync|1|qpy-rsync||qpy-rsync|b.txt")
    service._handle_line("      500  50%  1.00MB/s    0:00:01 (xfr#1, to-chk=1/2)")
    service._handle_line("sent 1 bytes  received 1 bytes")
    assert len(seen) == 3
    assert "b.txt" in seen[0]


def test_live_follow_scroll_survives_horizontal_scrollbar_batch() -> None:
    application = app()
    window = RsyncOutputWindow()
    window.resize(480, 220)
    window.show()
    application.processEvents()
    window.begin_run("sync", "rsync")
    lines = ["long-line " + "x" * 5000]
    lines.extend(f"line {index}" for index in range(120))
    window.append_lines(lines)
    application.processEvents()
    bar = window.view.verticalScrollBar()
    assert bar.value() == bar.maximum()
    last = window.view.document().lastBlock()
    assert last.isValid()
    cursor = window.view.cursorRect(window.view.textCursor())
    del cursor
    from PySide6.QtGui import QTextCursor

    rect = window.view.cursorRect(QTextCursor(last))
    assert rect.bottom() <= window.view.viewport().height()
    window.close()
    application.processEvents()


def test_embedded_viewer_docked_search_and_close_signal(tmp_path) -> None:
    from PySide6.QtWidgets import QStackedWidget, QWidget

    app()
    path = tmp_path / "rsync.log"
    path.write_text("first needle line\nsecond line\n", encoding="utf-8")
    stack = QStackedWidget()
    stack.addWidget(QWidget())
    viewer = RsyncOutputWindow(stack, embedded=True)
    closed: list[bool] = []
    states: list[bool] = []
    viewer.closed.connect(lambda: closed.append(True))
    viewer.search_state_changed.connect(lambda: states.append(True))
    stack.addWidget(viewer)
    stack.setCurrentWidget(viewer)
    viewer.show_log_file("rsync log", str(path), rsync_logging_disabled=True)
    app().processEvents()
    assert viewer.is_embedded()
    assert viewer.path_label.text() == "Log: rsync.log"
    assert not viewer.log_disabled_label.isHidden()
    assert viewer.search_edit.isHidden()
    viewer.set_docked_search_query("needle")
    app().processEvents()
    assert viewer.docked_search_count() == 1
    assert states
    viewer.step_docked_search(1, False)
    assert viewer.docked_search_status() == "1/1"
    viewer.close()
    app().processEvents()
    assert closed == [True]


def test_retain_all_keeps_every_live_line() -> None:
    app()
    viewer = RsyncOutputWindow()
    viewer.begin_run("synchronization", "")
    # Default caps trim to the newest lines (anti-freeze); the first line
    # of a 15k-line run is gone.
    viewer.append_lines([f"line {i}" for i in range(15000)])
    app().processEvents()
    assert "line 0" not in viewer.text()
    assert viewer.view.document().blockCount() <= 10000

    viewer.set_retain_all(True)
    viewer.begin_run("synchronization", "")
    viewer.append_lines([f"line {i}" for i in range(15000)])
    app().processEvents()
    assert "line 0" in viewer.text()
    assert "line 14999" in viewer.text()
    assert viewer.view.document().blockCount() > 10000
    viewer.set_retain_all(False)
    viewer.close()
    app().processEvents()


def test_closing_only_copy_viewer_asks_for_confirmation() -> None:
    app()
    viewer = RsyncOutputWindow()
    viewer.set_retain_all(True)
    viewer.begin_run("synchronization", "")
    viewer.append_line("some output")
    viewer.show()
    app().processEvents()

    seen: list[str] = []
    _answer_modal_button("Cancel", seen)
    viewer.close()
    app().processEvents()
    assert viewer.isVisible()
    assert "some output" in viewer.text()
    _answer_modal_button("Discard", seen)
    viewer.close()
    app().processEvents()
    assert not viewer.isVisible()
    assert seen == ["Cancel", "Discard"]


def test_closing_only_copy_viewer_can_save_to_profile_log(tmp_path) -> None:
    app()
    log_path = tmp_path / "profile-rsync.log"
    viewer = RsyncOutputWindow()
    viewer.set_retain_all(True)
    viewer.set_save_target(log_path)
    viewer.begin_run("synchronization", "rsync src/ dst/")
    viewer.append_line("some output")
    viewer.show()
    app().processEvents()

    seen: list[str] = []
    tooltips: list[str] = []
    _answer_modal_button("Save", seen, tooltips)
    viewer.close()
    app().processEvents()
    assert not viewer.isVisible()
    assert seen == ["Save"]
    assert "profile's rsync log" in tooltips[0]
    assert str(log_path) in tooltips[0]
    assert "some output" in log_path.read_text(encoding="utf-8")
    assert not viewer.holds_only_copy()


def test_live_output_save_button_appends_to_profile_log(tmp_path) -> None:
    app()
    log_path = tmp_path / "profile-rsync.log"
    log_path.write_text("earlier block\n", encoding="utf-8")
    viewer = RsyncOutputWindow()
    viewer.set_retain_all(True)
    viewer.set_save_target(log_path)
    viewer.begin_run("synchronization", "rsync src/ dst/")
    viewer.append_line("some output")
    viewer.show()
    app().processEvents()

    assert "profile's rsync log" in viewer.save_button.toolTip()
    assert str(log_path) in viewer.save_button.toolTip()
    viewer.save_button.click()
    app().processEvents()
    content = log_path.read_text(encoding="utf-8")
    assert content.startswith("earlier block\n\n")
    assert "[qt-rsync:synchronization:start]" in content
    assert "some output" in content
    assert not viewer.holds_only_copy()
    viewer.close()
    app().processEvents()


def test_closing_embedded_only_copy_keeps_comparison_until_confirmed() -> None:
    from PySide6.QtWidgets import QStackedWidget, QWidget

    app()
    stack = QStackedWidget()
    stack.addWidget(QWidget())
    viewer = RsyncOutputWindow(stack, embedded=True)
    stack.addWidget(viewer)
    stack.setCurrentWidget(viewer)
    closed: list[bool] = []
    viewer.closed.connect(lambda: closed.append(True))
    viewer.set_retain_all(True)
    viewer.begin_run("synchronization", "")
    viewer.append_line("some output")
    stack.show()
    app().processEvents()

    _answer_modal_button("Cancel")
    viewer.close_button.click()
    app().processEvents()
    assert closed == []
    assert stack.currentWidget() is viewer

    _answer_modal_button("Discard")
    viewer.close_button.click()
    app().processEvents()
    assert closed == [True]


def test_large_retained_live_output_formats_visible_blocks_lazily() -> None:
    app()
    viewer = RsyncOutputWindow()
    viewer.set_retain_all(True)
    viewer.resize(900, 300)
    viewer.begin_run("synchronization", "rsync src/ dst/")
    viewer.show()
    app().processEvents()
    lines = [f">f+++++++++ file{i}.txt" for i in range(2500)]
    lines.append("     1000 100%  1.00MB/s  0:00:00 (xfr#1, to-chk=0/1)")
    viewer.append_lines(lines)
    app().processEvents()
    viewer._scroll_to_bottom_if_following()
    viewer._format_visible_blocks()
    assert "file0.txt" in viewer.text()
    assert "file2499.txt" in viewer.text()
    # The progress line starts with spaces (not an itemized code), so
    # the block keeps the palette's default colour.
    assert "to-chk=1/1" not in viewer.text()
    assert "to-chk=0/1" in viewer.text()

    def colour_of(marker: str) -> str:
        block = viewer.view.document().begin()
        while block.isValid():
            if marker in block.text():
                it = block.begin()
                while not it.atEnd():
                    fragment = it.fragment()
                    if fragment.isValid() and fragment.text().strip():
                        return (
                            fragment.charFormat()
                            .foreground()
                            .color()
                            .name()
                            .lower()
                        )
                    it += 1
            block = block.next()
        return ""

    assert colour_of("file2499.txt") == "#208020"
    # Scrolling up formats the newly visible blocks on demand.
    viewer.view.verticalScrollBar().setValue(0)
    app().processEvents()
    viewer._format_visible_blocks()
    assert colour_of("file0.txt") == "#208020"
    viewer.set_retain_all(False)
    viewer.close()
    app().processEvents()


def test_fuzzy_tree_capability_lines_use_supported_warning_colours() -> None:
    from PySide6.QtGui import QPalette

    from qpy_rsync.gui.output_window import log_line_format

    app()
    palette = QPalette()
    for option in ("--fuzzy-tree", "--fuzzy-tree-extended", "--fuzzy-tree-link"):
        supported = log_line_format(
            f"Local rsync {option}: supported", palette, []
        )
        assert supported.foreground().color().name().lower() == "#15803d"
        unsupported = log_line_format(
            f"Local rsync {option}: not supported", palette, []
        )
        assert unsupported.foreground().color().name().lower() == "#b45309"
    fallback = log_line_format(
        "Remote rsync lacks --fuzzy-tree-link; repeating without inode sharing.",
        palette,
        [],
    )
    assert fallback.foreground().color().name().lower() == "#b45309"
