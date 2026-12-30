"""The profile editor: transfer, preservation, backup, policy and filters."""

from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import QRect, QUrl, Qt
from PySide6.QtGui import QDesktopServices, QFontMetrics
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizePolicy,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from qpy_rsync.core.enums import ConflictPolicy, DeleteTiming, SyncMode, WholeFileMode
from qpy_rsync.core.models import FilterRule, PreservationOptions, SyncProfile, TransferOptions

from .filter_editor import FilterEditorWidget
from .dialog_state import apply_saved_dialog_size
from .icons import folder_open_icon, open_icon
from .window_hints import apply_close_only_hints

SECTIONS = ("options", "preservation", "backup", "filters")

_FUZZY_GENERAL_TOOLTIP = (
    "Choose how rsync finds a similar basis file before transfer. --fuzzy "
    "looks only in the file's own directory. --fuzzy-tree searches the whole "
    "destination tree and needs a patched rsync; the startup journal reports "
    "whether the selected binary supports it and its extended/link variants. "
    "Both tries the tree first and falls back to --fuzzy; it is rarely needed "
    "because the tree search also covers the same directory, except when a "
    "same-directory basis is more than 4x smaller or larger (for example a "
    "rotating log) or alternate basis trees are configured. Selecting --fuzzy "
    "or Both forces Delete timing to After so a same-directory basis survives "
    "until the end; the destination can temporarily hold about twice its data "
    "(plus backups). --fuzzy-tree alone keeps the selected delete timing and "
    "defers only deletion of bases it uses. The separate --fuzzy-tree-link "
    "checkbox opts into inode sharing. The whole-file selector is independent. "
    "Hover each option for its details."
)
_FUZZY_OPTION_TOOLTIPS = (
    "Off: no fuzzy basis search; no --fuzzy or --fuzzy-tree option is passed.",
    "--fuzzy: look for a basis file only in the same directory. Forces Delete "
    "timing to After so the basis survives until the end; the destination can "
    "temporarily hold about twice its data (plus backups). Does not need a "
    "patched rsync.",
    "--fuzzy-tree: search the whole destination tree for a basis and detect "
    "moved or renamed files. Needs a patched rsync; the startup journal "
    "reports extended/link support. Keeps the selected Delete timing and "
    "defers only deletion of bases it uses. The --fuzzy-tree-link checkbox "
    "can opt into inode sharing.",
    "Both: try the whole-tree --fuzzy-tree search first and fall back to "
    "same-directory --fuzzy. Rarely needed because the tree search also "
    "covers the same directory, except when a same-directory basis is more "
    "than 4x smaller or larger (for example a rotating log) or alternate "
    "basis trees are configured. Forces Delete timing to After and can "
    "temporarily hold about twice the data (plus backups).",
)


def _combo(values, current):
    combo = QComboBox()
    for value in values:
        combo.addItem(value.value.replace("_", " ").capitalize(), value)
    index = combo.findData(current)
    if index >= 0:
        combo.setCurrentIndex(index)
    return combo


def _rsync_tip(widget, option: str, explanation: str) -> None:
    widget.setToolTip(f"{option}\n{explanation}")


class _FuzzyBasisCombo(QComboBox):
    """Keep the popup highlight on the currently selected fuzzy basis."""

    def showPopup(self) -> None:
        index = self.currentIndex()
        if index >= 0:
            model_index = self.model().index(index, 0)
            self.view().setCurrentIndex(model_index)
            self.view().scrollTo(model_index)
        super().showPopup()


class ProfileEditorDialog(QDialog):
    """Edit the settings a profile owns that the main toolbar cannot show."""

    def __init__(self, profile: SyncProfile, parent=None, section: str = "transfer") -> None:
        super().__init__(parent)
        apply_close_only_hints(self)
        self.setWindowTitle("Edit profile")
        self.resize(640, 560)
        apply_saved_dialog_size(self, "profile-editor", (640, 560))
        self._profile = deepcopy(profile)

        transfer = self._profile.transfer
        preservation = self._profile.preservation

        self.sync_mode = _combo(SyncMode, transfer.sync_mode)
        self.delete_timing = _combo(DeleteTiming, transfer.delete_timing)
        self.compress = QCheckBox("Compress data during transfer")
        self.checksum = QCheckBox("Compare files by checksum")
        self.partial_dir = QCheckBox("Keep partial files in .rsync-partial")
        self.inplace = QCheckBox("Update files in place")
        self.fuzzy_combo = _FuzzyBasisCombo(self)
        self.fuzzy_combo.setObjectName("fuzzy-combo")
        self.fuzzy_combo.addItem("Off", 0)
        self.fuzzy_combo.addItem("--fuzzy (same directory)", 1)
        self.fuzzy_combo.addItem("--fuzzy-tree (whole destination)", 2)
        self.fuzzy_combo.addItem("Both (tree first, fuzzy fallback)", 3)
        fuzzy_current = (
            3 if transfer.fuzzy and transfer.fuzzy_tree
            else 2 if transfer.fuzzy_tree
            else 1 if transfer.fuzzy
            else 0
        )
        fuzzy_index = self.fuzzy_combo.findData(fuzzy_current)
        if fuzzy_index >= 0:
            self.fuzzy_combo.setCurrentIndex(fuzzy_index)
        for option_index, option_tip in enumerate(_FUZZY_OPTION_TOOLTIPS):
            self.fuzzy_combo.setItemData(
                option_index, option_tip, Qt.ItemDataRole.ToolTipRole
            )
        self.fuzzy_combo.setMinimumHeight(self.fuzzy_combo.sizeHint().height())
        self.fuzzy_hint = QLabel("", self)
        self.fuzzy_hint.setObjectName("fuzzy-hint")
        self.fuzzy_hint.setWordWrap(True)
        self.fuzzy_hint.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Minimum
        )
        self.whole_file_mode = QComboBox(self)
        self.whole_file_mode.setObjectName("whole-file-mode")
        self.whole_file_mode.addItem(
            "Auto (rsync default, no flag)", WholeFileMode.AUTO
        )
        self.whole_file_mode.addItem(
            "Whole file (--whole-file)", WholeFileMode.WHOLE
        )
        self.whole_file_mode.addItem(
            "Force delta (--no-whole-file)", WholeFileMode.DELTA
        )
        whole_index = self.whole_file_mode.findData(transfer.whole_file_mode)
        if whole_index >= 0:
            self.whole_file_mode.setCurrentIndex(whole_index)
        self.whole_file_mode.setMinimumHeight(
            self.whole_file_mode.sizeHint().height()
        )
        self.fuzzy_tree_link = QCheckBox(
            "Share inodes for tree matches (--fuzzy-tree-link)"
        )
        self.fuzzy_tree_link.setObjectName("fuzzy-tree-link")
        self.copy_links = QCheckBox("Copy symlinks as copies")
        self.one_file_system = QCheckBox("Do not cross file-system boundaries")
        self.ignore_times = QCheckBox("Ignore modification times")
        self.sparse = QCheckBox("Transfer sparse files efficiently")
        self.inventory_after_compare = QCheckBox(
            "Fetch the unchanged inventory automatically after a comparison"
        )
        self.inventory_after_compare.setChecked(profile.inventory_after_compare)
        for checkbox, value in (
            (self.compress, transfer.compress),
            (self.checksum, transfer.checksum),
            (self.partial_dir, bool(transfer.partial_dir)),
            (self.inplace, transfer.inplace),
            (self.fuzzy_tree_link, transfer.fuzzy_tree_link),
            (self.copy_links, transfer.copy_links),
            (self.one_file_system, transfer.one_file_system),
            (self.ignore_times, transfer.ignore_times),
            (self.sparse, transfer.sparse),
        ):
            checkbox.setChecked(value)
        options_tab = QWidget(self)
        options_layout = QVBoxLayout(options_tab)
        from PySide6.QtWidgets import QGroupBox

        sync_group = QGroupBox("Sync", options_tab)
        sync_layout = QHBoxLayout(sync_group)
        sync_layout.addWidget(QLabel("Sync mode", sync_group))
        sync_layout.addWidget(self.sync_mode)
        sync_layout.addSpacing(12)
        sync_layout.addWidget(QLabel("Delete timing", sync_group))
        sync_layout.addWidget(self.delete_timing)
        sync_layout.addStretch(1)
        options_layout.addWidget(sync_group)

        behaviours_group = QGroupBox("Transfer options", options_tab)
        behaviours_layout = QVBoxLayout(behaviours_group)
        transfer_grid = QGridLayout()
        transfer_grid.setColumnStretch(0, 1)
        transfer_grid.setColumnStretch(1, 1)
        for index, checkbox in enumerate(
            (
                self.compress,
                self.checksum,
                self.partial_dir,
                self.inplace,
                self.one_file_system,
                self.ignore_times,
                self.sparse,
            )
        ):
            transfer_grid.addWidget(checkbox, index // 2, index % 2)
        behaviours_layout.addLayout(transfer_grid)
        fuzzy_row = QHBoxLayout()
        self.fuzzy_label = QLabel("Fuzzy basis:", options_tab)
        fuzzy_row.addWidget(self.fuzzy_label)
        fuzzy_row.addWidget(self.fuzzy_combo)
        fuzzy_row.addStretch(1)
        behaviours_layout.addLayout(fuzzy_row)
        behaviours_layout.addWidget(self.fuzzy_hint)
        behaviours_layout.addWidget(self.fuzzy_tree_link)
        whole_row = QHBoxLayout()
        whole_row.addWidget(QLabel("Whole-file:", options_tab))
        whole_row.addWidget(self.whole_file_mode)
        whole_row.addStretch(1)
        behaviours_layout.addLayout(whole_row)
        options_layout.addWidget(behaviours_group)

        self.archive = QCheckBox("Archive mode")
        self.hard_links = QCheckBox("Preserve hard links")
        self.acls = QCheckBox("Preserve ACLs")
        self.xattrs = QCheckBox("Preserve extended attributes")
        self.numeric_ids = QCheckBox("Keep numeric IDs")
        for checkbox, value in (
            (self.archive, preservation.archive),
            (self.hard_links, preservation.hard_links),
            (self.acls, preservation.acls),
            (self.xattrs, preservation.xattrs),
            (self.numeric_ids, preservation.numeric_ids),
        ):
            checkbox.setChecked(value)
        preservation_tab = QWidget(self)
        preservation_layout = QVBoxLayout(preservation_tab)
        for checkbox in (
            self.archive,
            self.hard_links,
            self.copy_links,
            self.acls,
            self.xattrs,
            self.numeric_ids,
        ):
            preservation_layout.addWidget(checkbox)
        preservation_layout.addStretch(1)

        self.backup_dir = QLineEdit(self._profile.backup.directory)
        self.backup_dir.setObjectName("backup-directory")
        self.backup_dir.setPlaceholderText("Empty disables backups")
        self.backup_browse = QToolButton(self)
        self.backup_browse.setIcon(open_icon())
        self.backup_browse.setToolTip("Browse for the backup directory")
        self.backup_browse.setAccessibleName("Browse backup directory")
        self.backup_browse.clicked.connect(self._browse_backup_dir)
        self.backup_open = QToolButton(self)
        self.backup_open.setIcon(folder_open_icon())
        self.backup_open.setToolTip("Open the backup directory")
        self.backup_open.setAccessibleName("Open backup directory")
        self.backup_open.clicked.connect(self._open_backup_dir)
        self.backup_dir.textChanged.connect(self._update_backup_buttons)
        backup_row = QHBoxLayout()
        backup_row.addWidget(self.backup_dir, 1)
        backup_row.addWidget(self.backup_browse)
        backup_row.addWidget(self.backup_open)
        self.enable_backup = QCheckBox("Enable backups")
        self.enable_backup.setObjectName("enable-backup")
        self.enable_backup.setChecked(self._profile.backup.enabled)
        self.enable_backup.toggled.connect(self._update_backup_controls)
        self.protect_backup = QCheckBox("Protect nested backup directory")
        self.protect_backup.setChecked(self._profile.backup.protect_nested)
        backup_tab = QWidget(self)
        backup_layout = QFormLayout(backup_tab)
        backup_layout.addRow("", self.enable_backup)
        backup_layout.addRow("Backup directory", backup_row)
        backup_layout.addRow("", self.protect_backup)
        backup_hint = QLabel(
            "Uncheck Enable backups to disable backups without clearing the "
            "directory. An empty directory also disables backups. The same "
            "directory is used by the backup toolbar button and by the profile."
        )
        backup_hint.setWordWrap(True)
        backup_layout.addRow("", backup_hint)
        self._update_backup_controls()
        self._update_backup_buttons()

        self.conflict_policy = _combo(ConflictPolicy, self._profile.conflict_policy)
        policy_group = QGroupBox("Conflict policy", options_tab)
        policy_layout = QFormLayout(policy_group)
        policy_layout.addRow("Policy", self.conflict_policy)
        policy_hint = QLabel(
            "The conflict policy controls what happens when a file changes on "
            "both sides between the comparison and the synchronization."
        )
        policy_hint.setWordWrap(True)
        policy_layout.addRow("", policy_hint)
        options_layout.addWidget(policy_group)
        comparison_group = QGroupBox("Comparison", options_tab)
        comparison_layout = QVBoxLayout(comparison_group)
        comparison_layout.addWidget(self.inventory_after_compare)
        options_layout.addWidget(comparison_group)
        options_layout.addStretch(1)

        self.filter_widget = FilterEditorWidget(
            self._profile.filters, self, text=self._profile.filter_text
        )
        self.filter_widget.editor.setObjectName("filter-editor")

        self.fuzzy_combo.currentIndexChanged.connect(self._sync_fuzzy_delete_timing)
        self._sync_fuzzy_delete_timing()
        self._apply_tooltips()

        from PySide6.QtWidgets import QTabWidget

        self.tabs = QTabWidget(self)
        self.tabs.addTab(options_tab, "Options")
        self.tabs.addTab(preservation_tab, "Preservation")
        self.tabs.addTab(backup_tab, "Backup")
        self.tabs.addTab(self.filter_widget, "Filters")
        self.show_section(section)

        self._tab_index = self.tabs.currentIndex()
        self.tabs.currentChanged.connect(self._guard_filter_tab_change)

        button_row = QHBoxLayout()
        self.defaults_button = QPushButton("Defaults", self)
        self.defaults_button.setObjectName("defaults-button")
        self.defaults_button.setToolTip(
            "Restore the built-in values of the current tab only. "
            "Other tabs keep their edits; OK applies, Cancel discards."
        )
        self.defaults_button.clicked.connect(self._reset_current_tab_defaults)
        button_row.addWidget(self.defaults_button)
        button_row.addStretch(1)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept_if_valid)
        buttons.rejected.connect(self.reject)
        button_row.addWidget(buttons)
        layout = QVBoxLayout(self)
        layout.addWidget(self.tabs, 1)
        layout.addLayout(button_row)
        self._fit_fuzzy_hint()

    def _backup_path(self) -> Path | None:
        text = self.backup_dir.text().strip()
        if not text:
            return None
        from pathlib import Path

        return Path(text).expanduser()

    def _update_backup_controls(self) -> None:
        enabled = self.enable_backup.isChecked()
        self.backup_dir.setEnabled(enabled)
        self.backup_browse.setEnabled(enabled)
        self.protect_backup.setEnabled(enabled)
        self.protect_backup.setToolTip(
            "Exclude the nested backup directory from synchronization and "
            "protect it from deletion."
            if enabled
            else "Enable backups to configure nested backup protection."
        )

    def _update_backup_buttons(self) -> None:
        path = self._backup_path()
        self.backup_open.setEnabled(path is not None and path.is_dir())

    def _browse_backup_dir(self) -> None:
        path = self._backup_path()
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Choose backup directory",
            str(path) if path is not None and path.is_dir() else "",
        )
        if chosen:
            self.backup_dir.setText(chosen)

    def _open_backup_dir(self) -> None:
        path = self._backup_path()
        if path is not None and path.is_dir():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def _fuzzy_choice(self) -> int:
        return int(self.fuzzy_combo.currentData() or 0)

    def _sync_fuzzy_delete_timing(self) -> None:
        choice = self._fuzzy_choice()
        forced = choice in (1, 3)
        if forced:
            index = self.delete_timing.findData(DeleteTiming.AFTER)
            if index >= 0:
                self.delete_timing.setCurrentIndex(index)
        self.delete_timing.setEnabled(not forced)
        tree = choice in (2, 3)
        self.fuzzy_tree_link.setEnabled(tree)
        if not tree:
            self.fuzzy_tree_link.setChecked(False)
        if choice == 1:
            hint = (
                "Searches the same directory for a basis; delete timing is "
                "forced to After."
            )
        elif choice == 2:
            hint = (
                "Searches the whole destination tree for a basis; needs "
                "patched rsync."
            )
        elif choice == 3:
            hint = "Tries the destination tree first, then the same directory."
        else:
            hint = "No fuzzy basis search."
        self.fuzzy_hint.setText(hint)
        self._fit_fuzzy_hint()

    def _fit_fuzzy_hint(self) -> None:
        """Reserve the wrapped hint height so the next row never overlaps it."""
        width = max(200, self.width() - 80)
        metrics = QFontMetrics(self.fuzzy_hint.font())
        bounds = metrics.boundingRect(
            QRect(0, 0, width, 100000),
            Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft,
            self.fuzzy_hint.text(),
        )
        height = bounds.height() + 2
        if (
            self.fuzzy_hint.minimumHeight() != height
            or self.fuzzy_hint.maximumHeight() != height
        ):
            self.fuzzy_hint.setFixedHeight(height)
            parent = self.fuzzy_hint.parentWidget()
            layout = parent.layout() if parent is not None else None
            if layout is not None:
                layout.invalidate()
        if self.layout() is not None:
            required_height = self.layout().sizeHint().height()
            if required_height > self.minimumHeight():
                self.setMinimumHeight(required_height)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._fit_fuzzy_hint()

    def _apply_tooltips(self) -> None:
        """Show the rsync option behind every setting that adds one."""
        _rsync_tip(
            self.sync_mode,
            "--delete-* / --ignore-existing",
            "Update transfers changes, Mirror also deletes destination-only "
            "items, New Only copies missing items and never updates.",
        )
        _rsync_tip(
            self.delete_timing,
            "--delete-before / --delete-during / --delete-delay / --delete-after",
            "When rsync removes destination-only items during a Mirror sync. "
            "Selecting --fuzzy or Both forces After so a same-directory basis "
            "is not removed before use.",
        )
        _rsync_tip(
            self.conflict_policy,
            "conflict policy",
            "Controls what happens when a file changes on both sides between "
            "the comparison and the synchronization.",
        )
        _rsync_tip(self.fuzzy_label, "Fuzzy basis", _FUZZY_GENERAL_TOOLTIP)
        _rsync_tip(
            self.fuzzy_combo,
            "--fuzzy / --fuzzy-tree / --fuzzy-tree-extended / --fuzzy-tree-link",
            _FUZZY_GENERAL_TOOLTIP,
        )
        for widget, option, explanation in (
            (self.compress, "--compress / --no-compress", "Compress transfer data."),
            (self.checksum, "--checksum", "Compare whole-file checksums instead of size and time. With --fuzzy-tree this lets files with whole-second timestamps be adopted without transfer after a full checksum check."),
            (
                self.partial_dir,
                "--partial-dir=.rsync-partial and --partial",
                "Keep interrupted transfers in a side folder so they can resume.",
            ),
            (self.inplace, "--inplace", "Write updated files directly instead of replacing them. With --fuzzy-tree-link, exact matches are not linked in place."),
            (
                self.whole_file_mode,
                "--whole-file / --no-whole-file",
                "Choose Auto to pass neither flag and leave rsync and fuzzy-tree defaults intact; Whole file passes --whole-file (useful for spinning disks); Force delta passes --no-whole-file (useful for local fuzzy-tree delta transfers).",
            ),
            (
                self.fuzzy_tree_link,
                "--fuzzy-tree-link",
                "Opt-in inode sharing for whole-tree fuzzy matching "
                "(--fuzzy-tree-link implies extended/tree). Exact extraneous "
                "matches can be hard-linked when --delete is active and "
                "attributes already match; same-size/same-second delta bases "
                "may be verified and then linked. Inode sharing is visible in "
                "the destination, so it is never enabled by default and is not "
                "applied to --inplace exact matches. Disabled when there is no "
                "tree-basis search.",
            ),
            (self.copy_links, "--copy-links", "Copy symlink targets as files or folders."),
            (self.one_file_system, "--one-file-system", "Do not cross mounted file-system boundaries."),
            (self.ignore_times, "--ignore-times", "Transfer files even when size and time match."),
            (self.sparse, "--sparse", "Store sequences of zeroes efficiently. With --fuzzy-tree-link this skips reflink cloning and verify-then-link, so only network transfer is saved."),
            (self.archive, "--archive", "Recurse and preserve permissions, times, links and devices."),
            (self.hard_links, "--hard-links", "Preserve hard links between files."),
            (self.acls, "--acls", "Preserve POSIX access control lists."),
            (self.xattrs, "--xattrs", "Preserve extended attributes."),
            (self.numeric_ids, "--numeric-ids", "Keep numeric owner and group IDs."),
            (self.backup_dir, "--backup and --backup-dir=DIRECTORY", "Keep replaced files in a destination-side backup folder."),
            (self.enable_backup, "--backup and --backup-dir=DIRECTORY", "Enable backups using the backup directory; unchecking keeps the path but omits --backup and --backup-dir."),
            (self.protect_backup, "P /.backup/***", "Protect the nested backup folder from deletion."),
        ):
            _rsync_tip(widget, option, explanation)

    def _reset_current_tab_defaults(self) -> None:
        """Restore the built-in values of the visible tab only."""
        index = self.tabs.currentIndex()
        if index == 0:  # Options
            self.sync_mode.setCurrentIndex(self.sync_mode.findData(SyncMode.UPDATE))
            self.delete_timing.setCurrentIndex(
                self.delete_timing.findData(DeleteTiming.DURING)
            )
            self.fuzzy_combo.setCurrentIndex(self.fuzzy_combo.findData(0))
            self.whole_file_mode.setCurrentIndex(
                self.whole_file_mode.findData(WholeFileMode.AUTO)
            )
            for box in (
                self.compress,
                self.checksum,
                self.partial_dir,
                self.inplace,
                self.fuzzy_tree_link,
                self.one_file_system,
                self.ignore_times,
                self.sparse,
                self.inventory_after_compare,
            ):
                box.setChecked(False)
            self.conflict_policy.setCurrentIndex(
                self.conflict_policy.findData(ConflictPolicy.OVERRIDE)
            )
            self._sync_fuzzy_delete_timing()
        elif index == 1:  # Preservation
            self.archive.setChecked(True)
            for box in (
                self.hard_links,
                self.copy_links,
                self.acls,
                self.xattrs,
                self.numeric_ids,
            ):
                box.setChecked(False)
        elif index == 2:  # Backup
            self.enable_backup.setChecked(False)
            self.backup_dir.setText("")
            self.protect_backup.setChecked(True)
            self._update_backup_controls()
            self._update_backup_buttons()
        elif index == 3:  # Filters
            self.filter_widget.set_text("")

    def _guard_filter_tab_change(self, index: int) -> None:
        """Do not leave the Filters tab while its rules are invalid."""
        previous = getattr(self, "_tab_index", index)
        if previous == 3 and index != 3:
            error = self.filter_widget.first_error()
            if error is not None:
                self.tabs.blockSignals(True)
                self.tabs.setCurrentIndex(previous)
                self.tabs.blockSignals(False)
                self.filter_widget.reveal_error()
                from PySide6.QtWidgets import QMessageBox

                QMessageBox.warning(
                    self,
                    "Invalid filters",
                    f"Line {error[0]}: {error[1]}\n\n"
                    "Correct the highlighted line first.",
                )
                return
        self._tab_index = index

    def show_section(self, section: str) -> None:
        try:
            index = SECTIONS.index(section)
        except ValueError:
            index = 0
        self.tabs.setCurrentIndex(index)

    def profile(self) -> SyncProfile:
        profile = deepcopy(self._profile)
        profile.transfer = TransferOptions(
            sync_mode=self.sync_mode.currentData(),
            delete_timing=self.delete_timing.currentData(),
            compress=self.compress.isChecked(),
            checksum=self.checksum.isChecked(),
            partial_dir=".rsync-partial" if self.partial_dir.isChecked() else "",
            inplace=self.inplace.isChecked(),
            fuzzy=self._fuzzy_choice() in (1, 3),
            fuzzy_tree=self._fuzzy_choice() in (2, 3),
            fuzzy_tree_link=(
                self._fuzzy_choice() in (2, 3)
                and self.fuzzy_tree_link.isChecked()
            ),
            whole_file_mode=WholeFileMode(self.whole_file_mode.currentData()),
            copy_links=self.copy_links.isChecked(),
            one_file_system=self.one_file_system.isChecked(),
            ignore_times=self.ignore_times.isChecked(),
            sparse=self.sparse.isChecked(),
        )
        profile.preservation = PreservationOptions(
            archive=self.archive.isChecked(),
            hard_links=self.hard_links.isChecked(),
            acls=self.acls.isChecked(),
            xattrs=self.xattrs.isChecked(),
            numeric_ids=self.numeric_ids.isChecked(),
        )
        from qpy_rsync.core.models import BackupOptions

        backup_directory = self.backup_dir.text().strip()
        profile.backup = BackupOptions(
            directory=backup_directory,
            protect_nested=self.protect_backup.isChecked(),
            enabled=self.enable_backup.isChecked() and bool(backup_directory),
        )
        profile.conflict_policy = self.conflict_policy.currentData()
        profile.inventory_after_compare = self.inventory_after_compare.isChecked()
        profile.filter_text = self.filter_widget.text()
        profile.filters = self.filter_widget.rules()
        return profile

    def rules(self) -> list[FilterRule]:
        return self.filter_widget.rules()

    def _accept_if_valid(self) -> None:
        error = self.filter_widget.first_error()
        if error is not None:
            self.show_section("filters")
            self.filter_widget.reveal_error()
            from PySide6.QtWidgets import QMessageBox

            QMessageBox.warning(
                self,
                "Invalid filters",
                f"Line {error[0]}: {error[1]}\n\nCorrect the highlighted line first.",
            )
            return
        self.accept()
