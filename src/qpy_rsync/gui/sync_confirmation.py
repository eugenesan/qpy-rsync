from __future__ import annotations

import shlex
from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QEvent, QRect, Qt, Signal
from PySide6.QtGui import QFontDatabase, QFontMetrics, QTextOption
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from qpy_rsync.backend.decision_filters import filter_text
from qpy_rsync.backend.rsync_command import build_sync_argv
from qpy_rsync.core.backup_paths import backup_summary
from qpy_rsync.core.changes import ChangeAction
from qpy_rsync.core.units import format_size
from qpy_rsync.core.execution_plan import ExecutionPlan
from qpy_rsync.core.models import SyncProfile

from .dialog_state import apply_saved_dialog_size
from .window_hints import apply_close_only_hints


@dataclass(slots=True, frozen=True)
class ConfirmationSummary:
    source: str
    destination: str
    included: int
    excluded: int
    retained_destination_only: int
    destructive: int
    creates: int
    updates: int
    metadata: int
    deletions: int
    total_size: int
    included_size: int
    backup: str
    nested_protection: str
    fingerprint: str

def confirmation_summary(profile: SyncProfile, plan: ExecutionPlan) -> ConfirmationSummary:
    backup = backup_summary(profile)
    backup_text = backup.directory if backup.enabled and backup.directory else "Disabled"
    if not backup.enabled:
        protection = "Not required"
    elif backup.protects_nested_tree:
        protection = "Enabled"
    elif backup.nested_in_source or backup.nested_in_destination:
        protection = "DISABLED for nested backup directory"
    else:
        protection = "Not required"
    summary = plan.summary
    return ConfirmationSummary(
        source=plan.source_operand,
        destination=plan.destination_operand,
        included=summary.included,
        excluded=summary.excluded,
        retained_destination_only=summary.retained_destination_only,
        destructive=summary.destructive,
        creates=summary.creates,
        updates=summary.updates,
        metadata=summary.metadata,
        deletions=summary.deletions,
        total_size=summary.total_size,
        included_size=summary.included_size,
        backup=backup_text,
        nested_protection=protection,
        fingerprint=plan.profile_fingerprint[:12],
    )


class _PathLabel(QLabel):
    """A single-line path with the full value available in its tooltip."""

    def __init__(self, text: str, parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._path = text
        self.setWordWrap(False)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.setToolTip(text)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        available = max(0, self.width() - 2)
        self.setText(
            self.fontMetrics().elidedText(
                self._path, Qt.TextElideMode.ElideMiddle, available
            )
        )


class _StaticTableWidget(QTableWidget):
    """A summary table that never scrolls away from its content."""

    def wheelEvent(self, event) -> None:  # noqa: N802
        # The table is sized to its rows. Ignore the wheel so hovering over
        # it cannot shift the text by a few pixels.
        event.ignore()

    def scrollContentsBy(self, dx: int, dy: int) -> None:  # noqa: N802
        # Even a programmatic scroll must not move the summary contents.
        return None


class SyncConfirmationDialog(QDialog):
    """Final review required before write-capable synchronization."""

    verify_requested = Signal()
    stop_requested = Signal()

    def __init__(
        self,
        profile: SyncProfile,
        plan: ExecutionPlan,
        parent=None,
        *,
        filter_path: Path | None = None,
        verified: bool = False,
        fuzzy_tree: bool = False,
        required: bool = False,
        verify_command: str = "",
    ) -> None:
        super().__init__(parent)
        apply_close_only_hints(self)
        self.setWindowTitle("Review synchronization")
        self.resize(1180, 600)
        apply_saved_dialog_size(self, "sync-review", (1180, 600))
        if parent is not None:
            frame = parent.window().frameGeometry()
            self.move(frame.center().x() - self.width() // 2, frame.top() + 60)
        summary = confirmation_summary(profile, plan)
        self._required = bool(required)
        self._verified = bool(verified)
        self._verifying = False
        self._verify_command_text = verify_command or (
            "No rsync run: the selected decisions are checked against the "
            "comparison you reviewed. Enable \"Verify with a second rsync "
            "dry run\" in Settings > Advanced for a dry run with these rules."
        )

        layout = QVBoxLayout(self)
        reviewed = "verified" if verified else "selected"
        self.heading = QLabel(
            f"Review {reviewed} synchronization "
            f"(fingerprint: {summary.fingerprint})"
        )
        self.heading.setObjectName("confirmation-heading")
        self.heading.setWordWrap(True)
        self.heading.setStyleSheet("font-weight: bold;")
        layout.addWidget(self.heading)

        endpoints = QGridLayout()
        endpoints.setContentsMargins(0, 0, 0, 0)
        endpoints.setColumnStretch(1, 1)
        endpoint_rows = (
            ("Source", summary.source, "endpoint-source"),
            ("Destination", summary.destination, "endpoint-destination"),
            ("Backup", summary.backup, "endpoint-backup"),
        )
        self.path_labels: dict[str, QLabel] = {}
        for row, (title, value, object_name) in enumerate(endpoint_rows):
            name = QLabel(title)
            name.setAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            )
            path = _PathLabel(value)
            path.setObjectName(object_name)
            path.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            path.setMinimumWidth(120)
            path.setAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
            )
            endpoints.addWidget(name, row, 0)
            endpoints.addWidget(path, row, 1)
            self.path_labels[title] = path
        self.backup_label = self.path_labels["Backup"]
        layout.addLayout(endpoints)
        layout.addSpacing(8)

        body = QHBoxLayout()
        layout.addLayout(body, 1)

        # Left column: what will happen.
        left = QWidget(self)
        left.setFixedWidth(400)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(8)
        body.addWidget(left)

        stat_pairs = [
            ("Included", str(summary.included), "Create", str(summary.creates)),
            (
                "Total size",
                format_size(summary.included_size),
                "Update",
                str(summary.updates),
            ),
            ("Unchecked", str(summary.excluded), "Metadata", str(summary.metadata)),
            (
                "Retained in Destination",
                str(summary.retained_destination_only),
                "Delete",
                str(summary.deletions),
            ),
        ]
        self.stats = _StaticTableWidget(len(stat_pairs), 4)
        self.stats.setObjectName("confirmation-stats")
        self.stats.horizontalHeader().hide()
        self.stats.verticalHeader().hide()
        self.stats.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.stats.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.stats.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.stats.setWordWrap(True)
        for row, (label1, value1, label2, value2) in enumerate(stat_pairs):
            self.stats.setItem(row, 0, QTableWidgetItem(label1))
            self.stats.setItem(row, 1, QTableWidgetItem(value1))
            self.stats.setItem(row, 2, QTableWidgetItem(label2))
            self.stats.setItem(row, 3, QTableWidgetItem(value2))
        header = self.stats.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.stats.resizeRowsToContents()
        self.stats.setFixedHeight(
            self.stats.verticalHeader().length()
            + 2 * self.stats.frameWidth()
            + 2
        )
        self.stats.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.stats.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_layout.addWidget(self.stats)

        self.warning = QLabel()
        self.warning.setWordWrap(True)
        if summary.destructive:
            self.warning.setText(
                f"This plan contains {summary.destructive} destructive "
                "operation(s). Destination files will be removed."
            )
            self.warning.setStyleSheet("color: #B91C1C; font-weight: bold;")
        else:
            self.warning.setText("No destructive operations are selected.")
            self.warning.setStyleSheet("color: #15803D; font-weight: bold;")
        reserved = QFontMetrics(self.warning.font()).boundingRect(
            QRect(0, 0, 400, 100000),
            Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft,
            self.warning.text(),
        )
        self.warning.setMinimumHeight(reserved.height() + 2)
        left_layout.addWidget(self.warning)

        self.dry_run_checkbox = QCheckBox("Dry run instead of synchronizing", self)
        self.dry_run_checkbox.setObjectName("confirmation-dry-run")
        self.dry_run_checkbox.setToolTip(
            "Run the synchronization command with --dry-run and stop there. "
            "The journal and raw log show the advisory tree-basis lines, "
            "mainly useful with --fuzzy-tree; no files are written."
        )
        self.review_log_checkbox = QCheckBox(
            "Review the rsync log afterwards", self
        )
        self.review_log_checkbox.setObjectName("confirmation-review-log")
        self.review_log_checkbox.setToolTip(
            "Temporarily enable raw rsync logging for this run, without "
            "changing the saved setting, so every itemized record is written "
            "to the rsync log. --no-log-file still disables both logs for "
            "the launch."
        )
        self.live_output_checkbox = QCheckBox(
            "Show live rsync output", self
        )
        self.live_output_checkbox.setObjectName("confirmation-live-output")
        self.live_output_checkbox.setChecked(True)
        self.live_output_checkbox.setToolTip(
            "Shows live rsync output that tails the synchronization while "
            "it runs (in the comparison area when the log viewer is docked "
            "there, otherwise in a modeless window). Works for a dry run "
            "and a real synchronization. This does not require the raw "
            "rsync log setting."
        )
        self.compare_after_checkbox = QCheckBox(
            "Compare again after synchronization", self
        )
        self.compare_after_checkbox.setObjectName("compare-after-sync")
        self.compare_after_checkbox.setChecked(True)
        self.compare_after_checkbox.setToolTip(
            "Run a fresh dry run as soon as the transfer completes so the "
            "comparison and overview reflect the new state."
        )
        self.dry_run_checkbox.toggled.connect(
            lambda checked: self.compare_after_checkbox.setEnabled(not checked)
        )
        left_layout.addWidget(self.dry_run_checkbox)
        left_layout.addWidget(self.review_log_checkbox)
        left_layout.addWidget(self.live_output_checkbox)
        left_layout.addWidget(self.compare_after_checkbox)
        left_layout.addStretch(1)

        effective = deepcopy(profile)
        effective.transfer.delete = any(
            item.included and item.action is ChangeAction.DELETE
            for item in plan.items
        )
        try:
            command = shlex.join(
                build_sync_argv(
                    effective,
                    filter_file=filter_path
                    or Path("<temporary decision filter>"),
                    fuzzy_tree=fuzzy_tree,
                )
            )
        except ValueError as exc:
            command = f"Command unavailable: {exc}"
        self._sync_command_text = command
        command_panel = QWidget(self)
        command_layout = QVBoxLayout(command_panel)
        command_layout.setContentsMargins(0, 0, 0, 0)
        self.command_label = QLabel("Synchronize: rsync command", self)
        self.command_label.setObjectName("command-label")
        self.command_label.setStyleSheet("font-weight: bold;")
        command_layout.addWidget(self.command_label)
        self.command = QPlainTextEdit()
        self.command.setObjectName("command-preview")
        self.command.setReadOnly(True)
        self.command.setPlainText(command)
        self.command.setFont(
            QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        )
        self.command.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.command.setWordWrapMode(
            QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere
        )
        self.command.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.command.setToolTip(command)
        command_layout.addWidget(self.command)

        rules_panel = QWidget(self)
        rules_layout = QVBoxLayout(rules_panel)
        rules_layout.setContentsMargins(0, 0, 0, 0)
        if filter_path is not None:
            rules_title = (
                "Decision rules, used by Verify and Synchronize "
                f"({filter_path.name})"
            )
        else:
            rules_title = "Decision rules"
        self.rules_label = QLabel(rules_title)
        self.rules_label.setStyleSheet("font-weight: bold;")
        if filter_path is not None:
            self.rules_label.setToolTip(str(filter_path))
        rules_layout.addWidget(self.rules_label)
        self.rules = QPlainTextEdit()
        self.rules.setObjectName("rules-preview")
        self.rules.setReadOnly(True)
        rule_text = filter_text(plan).rstrip("\n")
        self.rules.setPlainText(
            rule_text if rule_text else "# No rules: every compared change is selected."
        )
        self.rules.setFont(
            QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)
        )
        self.rules.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        rules_tooltip = (
            "The temporary rsync filter rules that implement the selected "
            "decisions for this synchronization."
        )
        if filter_path is not None:
            rules_tooltip += f"\n{filter_path}"
        self.rules.setToolTip(rules_tooltip)
        rules_layout.addWidget(self.rules)

        self.preview_splitter = QSplitter(Qt.Orientation.Vertical, self)
        self.preview_splitter.setObjectName("confirmation-preview-splitter")
        self.preview_splitter.setChildrenCollapsible(False)
        self.preview_splitter.setHandleWidth(6)
        self.preview_splitter.addWidget(command_panel)
        self.preview_splitter.addWidget(rules_panel)
        self.preview_splitter.setStretchFactor(0, 0)
        self.preview_splitter.setStretchFactor(1, 1)
        self.preview_splitter.setSizes([120, 360])
        body.addWidget(self.preview_splitter, 1)

        verification_note = (
            "This confirmation is based on a verified second dry run. "
            if verified
            else ""
        )
        bottom = QHBoxLayout()
        self.details = QLabel(
            verification_note
            + "Confirming runs write-capable rsync for the reviewed plan; "
            "its decision filter is temporary."
        )
        self.details.setObjectName("confirmation-details")
        self.details.setWordWrap(True)
        self.details.setStyleSheet("font-weight: bold;")
        bottom.addWidget(self.details, 1)
        self.verification_state = QLabel(self)
        self.verification_state.setObjectName("verification-state")
        self.verification_state.setWordWrap(True)
        if verified:
            self.verification_state.setText("Verified.")
            self.verification_state.setStyleSheet(
                "color: #15803D; font-weight: bold;"
            )
        elif required:
            self.verification_state.setText(
                "Verification is required before synchronizing."
            )
        else:
            self.verification_state.setText("Verification is optional.")
        bottom.addWidget(self.verification_state, 1)
        self.progress = QProgressBar(self)
        self.progress.setObjectName("verification-progress")
        self.progress.setRange(0, 0)
        self.progress.setFixedWidth(120)
        self.progress.hide()
        bottom.addWidget(self.progress)
        self.verify_button = QPushButton("Verify", self)
        self.verify_button.setObjectName("verify-button")
        self.verify_button.setAutoDefault(False)
        self.verify_button.setToolTip(
            verify_command
            or "Check the selected decisions against the reviewed "
            "comparison (no rsync run)."
        )
        self.verify_button.clicked.connect(self.verify_requested.emit)
        self.verify_button.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.verify_button.installEventFilter(self)
        bottom.addWidget(self.verify_button)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel
        )
        self.confirm_button = self.buttons.button(
            QDialogButtonBox.StandardButton.Ok
        )
        self.confirm_button.setText("Synchronize Now")
        self.confirm_button.setAutoDefault(False)
        self.confirm_button.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.confirm_button.installEventFilter(self)
        self.cancel_button = self.buttons.button(
            QDialogButtonBox.StandardButton.Cancel
        )
        if self.cancel_button is not None:
            self.cancel_button.setAutoDefault(False)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        bottom.addWidget(self.buttons)
        layout.addLayout(bottom)
        self._show_command(self._required and not self._verified)
        self._refresh_buttons()

    def dry_run_requested(self) -> bool:
        return self.dry_run_checkbox.isChecked()

    def review_log_requested(self) -> bool:
        return self.review_log_checkbox.isChecked()

    def live_output_requested(self) -> bool:
        return self.live_output_checkbox.isChecked()

    def _show_command(self, verify: bool) -> None:
        if verify:
            self.command_label.setText("Verify")
            self.command.setPlainText(self._verify_command_text)
        else:
            self.command_label.setText("Synchronize: rsync command")
            self.command.setPlainText(self._sync_command_text)
        self.command.setToolTip(self.command.toPlainText())

    def _refresh_buttons(self) -> None:
        self.verify_button.setEnabled(not self._verifying)
        self.confirm_button.setEnabled(
            not self._verifying and (not self._required or self._verified)
        )
        self.dry_run_checkbox.setEnabled(not self._verifying)
        self.compare_after_checkbox.setEnabled(
            not self._verifying and not self.dry_run_checkbox.isChecked()
        )
        self.progress.setVisible(self._verifying)
        if self.cancel_button is not None:
            self.cancel_button.setText(
                "Stop" if self._verifying else "Cancel"
            )
            self.cancel_button.setToolTip(
                "Stop the verification."
                if self._verifying
                else "Close without synchronizing."
            )

    def verification_started(self) -> None:
        self._verifying = True
        self.verification_state.setText("Verifying the selected decisions...")
        self.verification_state.setStyleSheet("")
        self._refresh_buttons()

    def verification_finished(
        self, valid: bool, message: str = "", *, second_dry_run: bool = False
    ) -> None:
        self._verifying = False
        self._verified = bool(valid)
        if valid:
            self.verification_state.setText(message or "Decisions verified.")
            self.verification_state.setStyleSheet(
                "color: #15803D; font-weight: bold;"
            )
            note = (
                "This confirmation is based on a verified second dry run. "
                if second_dry_run
                else "This confirmation is based on decisions verified "
                "against the reviewed comparison. "
            )
            self.details.setText(
                note
                + "Confirming runs write-capable rsync for the reviewed "
                "plan; its decision filter is temporary."
            )
            self._show_command(False)
        else:
            self.verification_state.setText(
                message or "Verification failed."
            )
            self.verification_state.setStyleSheet(
                "color: #B91C1C; font-weight: bold;"
            )
        self._refresh_buttons()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802
        if event is not None and event.type() == QEvent.Type.HoverEnter:
            if watched is self.verify_button:
                self._show_command(True)
            elif watched is self.confirm_button:
                self._show_command(False)
        elif event is not None and event.type() == QEvent.Type.HoverLeave:
            if watched in (self.verify_button, self.confirm_button):
                self._show_command(self._required and not self._verified)
        return super().eventFilter(watched, event)  # type: ignore[arg-type]

    def reject(self) -> None:
        if self._verifying:
            self.stop_requested.emit()
            return
        super().reject()
