import os
from pathlib import Path
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QPlainTextEdit

from qpy_rsync.core.changes import Change, ChangeAction, ChangeDecisions, ObjectKind
from qpy_rsync.core.enums import EndpointKind, SyncMode
from qpy_rsync.core.execution_plan import build_execution_plan
from qpy_rsync.core.models import BackupOptions, Endpoint, SyncProfile
from qpy_rsync.gui.sync_confirmation import SyncConfirmationDialog, confirmation_summary


def app() -> QApplication:
    return QApplication.instance() or QApplication([])


def profile() -> SyncProfile:
    return SyncProfile(
        "confirm",
        Endpoint(EndpointKind.LOCAL, "/src/"),
        Endpoint(EndpointKind.LOCAL, "/dst/"),
        backup=BackupOptions(directory="/recovery"),
    )


def test_confirmation_summary_contains_verified_counts() -> None:
    item = profile()
    plan = build_execution_plan(
        item,
        [
            Change("new", ChangeAction.CREATE, ObjectKind.FILE, ">f+++++++++"),
            Change("old", ChangeAction.DELETE, ObjectKind.FILE, "*deleting"),
        ],
        ChangeDecisions(),
    )
    summary = confirmation_summary(item, plan)
    assert summary.source == "/src/"
    assert summary.destination == "/dst/"
    assert summary.included == 2
    assert summary.destructive == 1
    assert summary.backup == "/recovery"


def test_confirmation_is_ready_without_an_extra_acknowledgement() -> None:
    application = app()
    item = profile()
    plan = build_execution_plan(
        item,
        [Change("new", ChangeAction.CREATE, ObjectKind.FILE, ">f+++++++++")],
        ChangeDecisions(),
    )
    dialog = SyncConfirmationDialog(item, plan)
    summary = confirmation_summary(item, plan)
    assert dialog.confirm_button.isEnabled()
    assert dialog.live_output_checkbox.isChecked()
    assert dialog.live_output_requested()
    assert dialog.confirm_button.text() == "Synchronize Now"
    # The fingerprint moved into the header; the old text box is gone.
    assert dialog.heading.text() == (
        "Review selected synchronization "
        f"(fingerprint: {summary.fingerprint})"
    )
    assert dialog.command is not None
    assert dialog.rules_label.text() == "Decision rules"
    assert dialog.details.font().bold()
    assert "verified second dry run" not in dialog.details.text()
    # The stats are a plain grid with two label/value pairs per row.
    assert [[label.text() for label in row] for row in dialog.stats_labels] == [
        ["Included", "1", "Create", "1"],
        ["Total size", "0 B", "Update", "0"],
        ["Unchecked", "0", "Metadata", "0"],
        ["Retained in Destination", "0", "Delete", "0"],
    ]
    # Backup settings live with the endpoints, not in the statistics grid.
    assert dialog.backup_label.toolTip() == "/recovery"
    assert "Nested protection" not in dialog.path_labels
    assert all(
        label.text() not in {"Backup", "Nested protection"}
        for row in dialog.stats_labels
        for label in row
    )
    command = dialog.command.toPlainText()
    assert dialog.command.isReadOnly()
    assert dialog.rules.isReadOnly()
    assert (
        dialog.command.lineWrapMode()
        == dialog.command.LineWrapMode.WidgetWidth
    )
    assert (
        dialog.rules.lineWrapMode()
        == dialog.rules.LineWrapMode.NoWrap
    )
    assert (
        dialog.command.wordWrapMode()
        == dialog.command.wordWrapMode().WrapAtWordBoundaryOrAnywhere
    )
    assert command.startswith("rsync ")
    assert "--itemize-changes" in command
    assert "--dry-run" not in command
    assert "/src/" in command and "/dst/" in command
    dialog.close()
    application.processEvents()


def test_confirmation_command_keeps_the_ssh_authority() -> None:
    application = app()
    item = SyncProfile(
        "ssh",
        Endpoint(EndpointKind.SSH, "/src/", host="example.org", user="alice"),
        Endpoint(EndpointKind.LOCAL, "/dst/"),
    )
    plan = build_execution_plan(
        item,
        [Change("new", ChangeAction.CREATE, ObjectKind.FILE, ">f+++++++++")],
        ChangeDecisions(),
    )
    dialog = SyncConfirmationDialog(item, plan)
    command = dialog.command.toPlainText()
    assert "alice@example.org:/src/" in command
    dialog.close()
    application.processEvents()


def test_confirmation_command_uses_the_real_filter_path() -> None:
    application = app()
    item = profile()
    plan = build_execution_plan(
        item,
        [Change("new", ChangeAction.CREATE, ObjectKind.FILE, ">f+++++++++")],
        ChangeDecisions(),
    )
    filter_path = Path("/tmp/qpy-rsync-plan-test.rules")
    dialog = SyncConfirmationDialog(item, plan, filter_path=filter_path)
    command = dialog.command.toPlainText()
    assert str(filter_path) in command
    assert "<temporary decision filter>" not in command
    assert dialog.rules_label.text() == (
        "Decision rules, used by Verify and Synchronize "
        f"({filter_path.name})"
    )
    assert str(filter_path) in dialog.rules_label.toolTip()
    dialog.close()
    application.processEvents()


def test_command_and_rule_boxes_are_resizable_and_wrap() -> None:
    from PySide6.QtWidgets import QSizePolicy, QSplitter

    application = app()
    item = profile()
    plan = build_execution_plan(
        item,
        [Change("new", ChangeAction.CREATE, ObjectKind.FILE, ">f+++++++++")],
        ChangeDecisions(),
    )
    dialog = SyncConfirmationDialog(item, plan)
    assert isinstance(dialog.preview_splitter, QSplitter)
    assert dialog.preview_splitter.orientation() == Qt.Orientation.Vertical
    assert dialog.preview_splitter.count() == 2
    assert dialog.preview_splitter.widget(0).isAncestorOf(dialog.command)
    assert dialog.preview_splitter.widget(1).isAncestorOf(dialog.rules)
    assert dialog.command.lineWrapMode() == dialog.command.LineWrapMode.WidgetWidth
    assert dialog.rules.lineWrapMode() == dialog.rules.LineWrapMode.NoWrap
    for box in (dialog.command, dialog.rules):
        assert (
            box.sizePolicy().verticalPolicy()
            == QSizePolicy.Policy.Expanding
        )
    dialog.close()
    application.processEvents()


def test_summary_uses_a_grid_not_a_table() -> None:
    from PySide6.QtWidgets import QTableWidget

    application = app()
    item = profile()
    plan = build_execution_plan(
        item,
        [Change("new", ChangeAction.CREATE, ObjectKind.FILE, ">f+++++++++")],
        ChangeDecisions(),
    )
    dialog = SyncConfirmationDialog(item, plan)
    assert not dialog.findChildren(QTableWidget)
    dialog.show()
    application.processEvents()
    for row in dialog.stats_labels:
        for label in row:
            assert label.width() >= label.sizeHint().width()
    dialog.close()
    application.processEvents()


def test_confirmation_shows_the_decision_rule_contents() -> None:
    application = app()
    item = profile()
    # Protection rules are only needed when the run actually deletes.
    item.transfer.sync_mode = SyncMode.MIRROR
    plan = build_execution_plan(
        item,
        [
            Change(
                "extra",
                ChangeAction.DESTINATION_ONLY,
                ObjectKind.FILE,
                "*deleting",
            )
        ],
        ChangeDecisions(),
    )
    dialog = SyncConfirmationDialog(item, plan)
    text = dialog.rules.toPlainText()
    assert "P /extra" in text
    assert "- /extra" in text
    dialog.close()
    application.processEvents()


def test_confirmation_mentions_verification_only_when_it_ran() -> None:
    application = app()
    item = profile()
    plan = build_execution_plan(
        item,
        [Change("new", ChangeAction.CREATE, ObjectKind.FILE, ">f+++++++++")],
        ChangeDecisions(),
    )
    dialog = SyncConfirmationDialog(item, plan, verified=True)
    assert "Review verified synchronization" in dialog.heading.text()
    assert "verified second dry run" in dialog.details.text()
    dialog.close()
    application.processEvents()


def test_review_options_default_to_off() -> None:
    application = app()
    item = profile()
    plan = build_execution_plan(
        item,
        [Change("new", ChangeAction.CREATE, ObjectKind.FILE, ">f+++++++++")],
        ChangeDecisions(),
    )
    dialog = SyncConfirmationDialog(item, plan)
    assert dialog.dry_run_requested() is False
    assert not hasattr(dialog, "review_log_requested")
    dialog.dry_run_checkbox.setChecked(True)
    assert dialog.dry_run_requested() is True
    dialog.close()
    application.processEvents()


def test_required_verification_gates_synchronize_until_verified() -> None:
    application = app()
    item = profile()
    plan = build_execution_plan(
        item,
        [Change("new", ChangeAction.CREATE, ObjectKind.FILE, ">f+++++++++")],
        ChangeDecisions(),
    )
    dialog = SyncConfirmationDialog(item, plan, required=True)
    assert not dialog.verify_button.isHidden()
    assert not dialog.confirm_button.isEnabled()
    assert "required" in dialog.verification_state.text()
    dialog.verification_started()
    assert not dialog.verify_button.isEnabled()
    assert not dialog.progress.isHidden()
    assert dialog.cancel_button.text() == "Stop"
    dialog.verification_finished(True, "Decisions verified.", second_dry_run=True)
    assert dialog.confirm_button.isEnabled()
    assert "verified second dry run" in dialog.details.text()
    dialog.close()
    application.processEvents()


def test_optional_verification_leaves_synchronize_enabled() -> None:
    application = app()
    item = profile()
    plan = build_execution_plan(
        item,
        [Change("new", ChangeAction.CREATE, ObjectKind.FILE, ">f+++++++++")],
        ChangeDecisions(),
    )
    dialog = SyncConfirmationDialog(item, plan, required=False)
    assert dialog.confirm_button.isEnabled()
    assert dialog.verification_state.text() == "Verification is optional."
    assert not dialog.comparison_hidden_note.isVisible()
    dialog.close()
    application.processEvents()


def test_comparison_hidden_note_warns_under_the_checkboxes() -> None:
    application = app()
    item = profile()
    plan = build_execution_plan(
        item,
        [Change("new", ChangeAction.CREATE, ObjectKind.FILE, ">f+++++++++")],
        ChangeDecisions(),
    )
    dialog = SyncConfirmationDialog(item, plan, comparison_hidden=True)
    dialog.show()
    application.processEvents()
    note = dialog.comparison_hidden_note
    assert note.isVisible()
    assert "hidden behind the log viewer" in note.text()
    assert "Exit this dialog and close the log viewer" in note.text()
    assert "font-weight: bold" in note.styleSheet()
    assert note.y() > dialog.compare_after_checkbox.y()
    dialog.close()
    application.processEvents()
