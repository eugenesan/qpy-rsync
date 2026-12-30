from __future__ import annotations

from bisect import bisect_left
from copy import deepcopy
from dataclasses import asdict, replace
import shlex
import shutil
import time
import os
import re
import subprocess
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import (
    QEvent,
    QPoint,
    QProcess,
    QRect,
    QSize,
    QTimer,
    Qt,
    QUrl,
)
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFont,
    QKeySequence,
    QPainter,
    QPalette,
    QPolygon,
    QShortcut,
    QTextBlockUserData,
    QTextCharFormat,
    QTextCursor,
)
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QSizePolicy,
    QStyle,
    QStyleOptionToolButton,
    QStylePainter,
    QToolButton,
    QToolTip,
    QTreeView,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from qpy_rsync import __version__ as APP_VERSION
from qpy_rsync.backend.decision_filters import temporary_decision_filter
from qpy_rsync.backend.destination_sizes import (
    build_destination_size_index,
    deleted_size,
    destination_size,
)
from qpy_rsync.backend.diagnostics import (
    clean_qt_noise,
    debug,
    debug_timing,
    enabled as diagnostics_enabled,
    native_timing,
    set_debug_enabled,
    set_timing_enabled,
    set_timing_sink,
    timed,
)
from qpy_rsync.backend.inventory import (
    InventoryResult,
    gather_destination_metadata,
    gather_source_paths,
    unfiltered_profile,
)
from qpy_rsync.backend.process_runner import ProcessState
from qpy_rsync.backend.rsync_capabilities import (
    clear_cache as clear_rsync_capability_cache,
    fuzzy_tree_baseline_filter_refused,
    fuzzy_tree_capabilities,
    rejected_fuzzy_tree_option,
    resolved_program,
    version_line,
)
from qpy_rsync.backend.tree_basis import (
    TreeBasis,
    TreeBasisSummary,
    parse_tree_basis_line,
)
from qpy_rsync.backend.sync_progress import is_rsync_summary_line, parse_sync_progress
from qpy_rsync.backend.rsync_command import (
    build_compare_spec,
    build_inventory_spec,
    build_sync_spec,
    current_rsync_program,
    set_rsync_program,
)
from qpy_rsync.backend.rsync_filters import filter_text_to_rules, shorten_filter_text
from qpy_rsync.backend.rsync_parser import looks_like_itemized_record
from qpy_rsync.core.changes import Change, ChangeAction, ChangeDecision, ObjectKind
from qpy_rsync.core.endpoints import parse_endpoint
from qpy_rsync.storage.profile_store import (
    load_profile,
    profile_from_json,
    profile_to_json,
    save_profile,
)
from qpy_rsync.storage.instance_lock import FileLock, LockBusy
from qpy_rsync.storage.plain_state import ints_to_text, text_to_ints
from qpy_rsync.storage.settings import app_settings, profiles_directory


_PAUSE_TOOLTIP = (
    "Pause the running rsync operation.\n"
    "The transfer is suspended and continues with the same button.\n"
    "For a remote endpoint the connection stays open and the transfer\n"
    "resumes where it stopped."
)
_RESUME_TOOLTIP = "Continue the paused rsync operation.\n\nShortcut: F11"

_COMPARE_TOOLTIP = (
    "Compare Source and Destination using an rsync dry run.\n"
    "No files are changed.\n"
    "For SSH endpoints this connects to the remote host, so the remote "
    "host must be reachable and credentials must be available."
)
_STALE_STATE_TEXT = "Stale comparison — click Compare to refresh"

_RIGHT_CLICK_HINT = "Right-click for more options."
_FILTER_STORE_HINT = (
    "Filter rules belong to the current profile. "
    "Save or Save As... to keep them for the next session."
)
_COMPARE_PREVIEW_MARKER = "compare rsync preview: "
_VERIFY_PREVIEW_MARKER = "verify rsync preview: "

_VERIFY_TOOLTIP = (
    "Optional diagnostic: check the selected decisions against the plan.\n"
    "Synchronization does not depend on this check.\n"
    "When no checkbox decisions were changed after the comparison, the\n"
    "latest comparison is reused immediately.\n"
    "Otherwise a second rsync dry run checks the selected subset; that run\n"
    "can be cancelled.\n"
    "For SSH endpoints the dry run connects to the remote host again, so the\n"
    "remote host must be reachable and credentials must be available."
)


def with_shortcut(tooltip: str, shortcut: str) -> str:
    """Add the keyboard shortcut of the matching menu action to a tooltip."""
    if not shortcut:
        return tooltip
    return f"{tooltip}\n\nShortcut: {shortcut}"


def vertical_separator() -> QFrame:
    """A thin line that groups the controls of a row."""
    line = QFrame()
    line.setFrameShape(QFrame.Shape.VLine)
    line.setFrameShadow(QFrame.Shadow.Plain)
    line.setFixedWidth(1)
    line.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
    return line


class _MenuToolButton(QToolButton):
    """A tool button with a small chevron marking its attached menu."""

    def paintEvent(self, event: object) -> None:  # noqa: N802
        super().paintEvent(event)  # type: ignore[arg-type]
        painter = QPainter(self)
        colour = self.palette().color(QPalette.ColorRole.Text)
        painter.setPen(colour)
        painter.setBrush(colour)
        x, y = 2, self.height() - 9
        triangle = QPolygon(
            [QPoint(x, y), QPoint(x + 5, y), QPoint(x + 2, y + 5)]
        )
        painter.drawPolygon(triangle)
        painter.end()


class _KeyedMenu(QMenu):
    """A menu whose actions also answer to single-key presses (Qt C40).

    Bound actions show the key as a trailing tabbed hint in their text.
    Esc closes the menu; a submenu action opens its submenu instead of
    triggering.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._key_actions: dict[str, object] = {}

    @staticmethod
    def _normalize(key: str) -> str:
        name = str(key).upper()
        return name[4:] if name.startswith("KEY_") else name

    def bind_key(self, key: str, action) -> None:
        self._key_actions[self._normalize(key)] = action

    def clear_keys(self) -> None:
        self._key_actions.clear()

    def add_keyed_action(self, text: str, key: str):
        action = self.addAction(f"{text}\t{self._normalize(key)}")
        self.bind_key(key, action)
        return action

    def keyPressEvent(self, event) -> None:  # noqa: N802
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            event.accept()
            return
        try:
            name = Qt.Key(event.key()).name
        except (TypeError, ValueError):
            name = str(event.key())
        action = self._key_actions.get(self._normalize(name))
        if action is not None and action.isEnabled():
            if action.menu() is not None:
                self.setActiveAction(action)
                from PySide6.QtGui import QKeyEvent

                self.keyPressEvent(
                    QKeyEvent(
                        event.type(),
                        Qt.Key.Key_Right,
                        Qt.KeyboardModifier.NoModifier,
                    )
                )
            else:
                action.trigger()
                self.close()
            event.accept()
            return
        super().keyPressEvent(event)


class _IndicatorToolButton(QToolButton):
    """A checkable toggle drawn plain: the icon carries the state."""

    def paintEvent(self, event: object) -> None:  # noqa: N802
        painter = QStylePainter(self)
        option = QStyleOptionToolButton()
        self.initStyleOption(option)
        option.state &= ~QStyle.StateFlag.State_On
        if not self.isDown():
            option.state |= QStyle.StateFlag.State_Raised
        painter.drawComplexControl(QStyle.ComplexControl.CC_ToolButton, option)


class _PreviewBlockData(QTextBlockUserData):
    """Marks the single journal block that holds a command preview."""


def iter_document_blocks(document: object):
    """Yield every block of a QTextDocument, oldest first."""
    block = document.begin()  # type: ignore[attr-defined]
    while block.isValid():
        yield block
        block = block.next()


def _inventory_result(payload: object) -> InventoryResult:
    """Read the outcome of an inventory run."""
    if isinstance(payload, InventoryResult):
        return payload
    # Older callers deliver a plain list of unchanged items.
    return InventoryResult(
        unchanged=list(payload),  # type: ignore[call-overload]
        destination_metadata={},
    )
from qpy_rsync.core.enums import (
    ConflictPolicy,
    DeleteTiming,
    EndpointKind,
    Severity,
    SyncMode,
)
from qpy_rsync.core.backup_paths import resolve_backup, resolved_backup_path
from qpy_rsync.core.execution_gate import ExecutionGate, ExecutionGateState
from qpy_rsync.core.temp_paths import acquire_temp_root, release_temp_root
from qpy_rsync.core.units import (
    apply_size_format_settings,
    format_size,
    format_size_journal,
)
from qpy_rsync.core.execution_plan import (
    ExecutionPlan,
    PlanItem,
    build_execution_plan,
    check_plan_freshness,
    decision_signature,
    patch_plan_items_fingerprint,
    plan_items_fingerprint,
    profile_fingerprint,
)
from qpy_rsync.core.models import (
    BackupOptions,
    Endpoint,
    FilterRule,
    PreservationOptions,
    SyncProfile,
    TransferOptions,
)
from qpy_rsync.core.validation import validate_profile
from qpy_rsync.services.backup_inspection import inspect_backup_directory
from qpy_rsync.services.compare_service import CompareResult, CompareService
from qpy_rsync.services.diff_tool_service import (
    DiffTool,
    DiffToolError,
    build_diff_request,
)
from qpy_rsync.services.external_tools import (
    ExternalTool,
    build_terminal_invocation,
    ExternalToolError,
    ToolContext,
    build_tool_command,
    item_context,
    load_diff_tool,
    load_tools,
    save_diff_tool,
    save_tools,
)
from qpy_rsync.services.inventory_service import InventoryService
from qpy_rsync.services.plan_validation_service import (
    PlanValidationResult,
    PlanValidationService,
    compare_plan_to_changes,
)
from qpy_rsync.services.sounds import play_completion_sound
from qpy_rsync.services.sync_service import SyncResult, SyncService

from .action_colours import load_colours, save_colours, set_current_colours
from .action_filters import ActionFilterBar
from .controls import CONTROL_ICON_SIZE, CONTROL_SIZE
from .flat_comparison_view import FlatComparisonView
from .icons import (
    cancel_icon,
    compare_icon,
    filters_icon,
    inventory_toggle_icon,
    preserve_icon,
    layout_mode_icon,
    backup_icon,
    folder_add_icon,
    folder_open_icon,
    cloud_download_icon,
    cloud_upload_icon,
    log_file_icon,
    open_icon,
    pause_icon,
    save_icon,
    profile_edit_icon,
    profile_icon,
    restore_defaults_icon,
    settings_icon,
    swap_icon,
    synchronize_icon,
    verify_icon,
)
from .overview import OverviewPane
from .dialog_state import apply_saved_dialog_size
from .filter_editor import FilterEditorDialog
from .window_hints import apply_close_only_hints
from .backup_settings import decode_backup, encode_backup
from .sync_confirmation import SyncConfirmationDialog

LAYOUT_MODES = (
    ("normal", "Normal"),
    ("focus", "Compare only"),
    ("wide", "Compare with overview"),
)

if TYPE_CHECKING:
    from qpy_rsync.app import StartupOptions


class MainWindow(QMainWindow):
    def __init__(self, startup_options: "StartupOptions | None" = None) -> None:
        super().__init__()
        apply_size_format_settings()
        # Command-line locations or overrides on a selected --profile get a
        # private profile based on the chosen base; the restored recent profile
        # and the base profile are neither locked nor modified (Qt C19).
        startup_profile = (
            str(getattr(startup_options, "profile", "") or "").strip()
            if startup_options is not None
            else ""
        )
        has_dir_pair = bool(
            startup_options is not None
            and startup_options.source is not None
            and startup_options.destination is not None
        )
        has_profile_overrides = bool(
            startup_options is not None
            and (
                startup_options.backup is not None
                or startup_options.mode is not None
            )
        )
        self._cli_temp_profile = bool(
            has_dir_pair or (startup_profile and has_profile_overrides)
        )
        self._startup_debug = bool(
            startup_options is not None and getattr(startup_options, "debug", False)
        )
        self.setWindowTitle("qpy-rsync")
        self.resize(1280, 800)
        self._service = CompareService(self)
        self._service.on_started = self._comparison_started
        self._service.on_finished = self._comparison_finished
        self._service.on_error = self._comparison_error
        self._service.on_cancelled = self._comparison_cancelled
        self._service.on_log = self._append_rsync_log
        self._service.on_diagnostic = self._append_log
        self._service.on_progress = self._comparison_progress
        self._service.on_transient = self._append_transient_log
        self._service.on_items = self._comparison_items
        self._service.on_fuzzy_unavailable = (
            lambda: setattr(self, "_fuzzy_tree_unavailable", True)
        )
        self._service.on_fuzzy_extended_unavailable = (
            lambda: setattr(self, "_fuzzy_tree_extended_unavailable", True)
        )
        self._service.on_fuzzy_link_unavailable = (
            lambda: setattr(self, "_fuzzy_tree_link_unavailable", True)
        )
        self._service.on_tree_basis = self._record_tree_basis
        self._active_profile: SyncProfile | None = None
        self._profile_path: Path | None = None
        self._profile_lock: FileLock | None = None
        self._temp_profile = False
        self._temp_profile_path: Path | None = None
        self._temp_log_paths: tuple[Path, Path] = ()
        self._startup_abort = False
        self._temp_root = acquire_temp_root()
        self._profile_transfer = TransferOptions()
        self._profile_preservation = PreservationOptions()
        self._profile_conflict = ConflictPolicy.OVERRIDE
        self._comparison_profile: SyncProfile | None = None
        self._current_plan: ExecutionPlan | None = None
        self._plan_stale: bool = False
        self._plan_paths: list[str] = []
        self._plan_item_indices: list[int] = []
        self._plan_items: dict[str, object] = {}
        self._plan_changes: dict[str, object] = {}
        self._last_excluded_paths: set[str] = set()
        self._last_explicit_decisions: tuple[tuple[str, ChangeDecision], ...] = ()
        self._validated_plan: ExecutionPlan | None = None
        self._verified_plan: ExecutionPlan | None = None
        self._baseline_plan: ExecutionPlan | None = None
        self._execution_gate = ExecutionGate()
        self._plan_validation = PlanValidationService(self)
        self._plan_validation.on_started = self._plan_validation_started
        self._plan_validation.on_finished = self._plan_validation_finished
        self._plan_validation.on_error = self._plan_validation_error
        self._plan_validation.on_cancelled = self._plan_validation_cancelled
        self._plan_validation.on_log = self._append_rsync_log
        self._plan_validation.on_spec = self._log_spec
        self._plan_validation.on_transient = self._append_transient_log
        self._inventory_service = InventoryService(self)
        self._inventory_service.progress.connect(self._inventory_progress)
        self._inventory_service.finished.connect(self._inventory_finished)
        self._inventory_service.failed.connect(self._inventory_failed)
        # A separate, lighter listing fills in the size and the date of the
        # objects that exist only on the destination.
        self._metadata_service = InventoryService(
            self, gather=gather_destination_metadata
        )
        self._metadata_service.finished.connect(self._metadata_finished)
        # A failed listing emits `failed`, never `finished`. Without this
        # handler the busy bar and "Gathering destination metadata..." stay up
        # forever after any rsync error (missing rsync, bad SSH, bad args).
        self._metadata_service.failed.connect(self._metadata_failed)
        # Optional preload: list the source alongside the metadata so a later
        # Show unchanged needs no rsync at all.
        self._source_preload_service = InventoryService(
            self, gather=gather_source_paths
        )
        self._source_preload_service.finished.connect(
            self._source_preload_finished
        )
        self._source_preload_token = 0
        self._cached_source_paths: object | None = None
        self._showing_unchanged = False
        self._decisions_preserved = False
        self._unchanged_loaded = False
        self._metadata_token = 0
        self._inventory_token = 0
        self._inventory_pending_key: object | None = None
        self._inventory_cache_key: object | None = None
        self._inventory_cache: list[object] | None = None
        self._dialog_filter_context: object | None = None
        self._sync_dialog = None
        # The tools the user may run on an item, and the fixed diff tool.
        self._external_tools: list[ExternalTool] = load_tools()
        self._diff_tool: ExternalTool = load_diff_tool()
        # The colours that mark the actions of the comparison.
        self._action_colours = load_colours()
        set_current_colours(self._action_colours)
        self._diff_staging_directories: list[Path] = []
        self._last_backup_message: tuple[str, str] | None = None
        self._last_changed_changes: list[object] = []
        self._tree_basis_summary = TreeBasisSummary()
        self._fuzzy_tree_requested = False
        self._fuzzy_tree_extended_requested = False
        self._fuzzy_tree_link_requested = False
        self._fuzzy_tree_retried_stages: set[str] = set()
        self._fuzzy_tree_unavailable = False
        self._fuzzy_tree_extended_unavailable = False
        self._fuzzy_tree_link_unavailable = False
        self._sync_retry_dry_run = False
        self._sync_retry_plan = None
        self._sync_retry_filter_path = None
        self._sync_service = SyncService(self)
        self._sync_service.on_tree_basis = self._record_tree_basis
        self._sync_service.on_started = self._sync_started
        self._sync_service.on_finished = self._sync_finished
        self._sync_service.on_error = self._sync_error
        self._sync_service.on_stdout = self._append_sync_line
        self._sync_service.on_stderr = self._append_sync_line
        self._sync_service.on_progress = self._sync_progress
        self._sync_service.on_spec = self._sync_spec
        self._sync_service.on_live_line = self._append_live_line
        self._sync_service.on_transient = self._append_transient_log
        self._live_output_requested = False
        self._live_output_window = None
        self._viewer_window = None
        self._embedded_log_window = None
        self._log_instead_of_comparison = True
        self._log_replaces_comparison = False
        self._log_viewer_instead_action = None
        self._sync_dry_run = False
        self._last_plan_summary: str | None = None
        self._verify_state = "idle"
        self._filters: list[FilterRule] = []
        self._filters_text: str = ""
        self._sound_enabled = False
        self._search_regex = False
        self._backup = BackupOptions()
        self._hovered_action = "compare"
        # The command preview is a transient, marked journal entry. Specs are
        # kept here so hovering Compare and Verify can swap the single entry.
        self._compare_spec: object | None = None
        self._verify_spec: object | None = None
        self._preview_verify = False
        self._preview_requested = False
        self._operation_active = False
        # Locations used by the last comparison. Changing them makes the
        # visible comparison stale; restoring them brings the old state back.
        self._location_baseline: tuple[str, str] | None = None
        self._location_stale = False
        self._location_saved_state: dict[str, object] | None = None
        self._suppress_location_stale = False
        # Only a confirmed synchronization picks this up from the dialog.
        # A direct _sync_finished() call has no dialog to opt in.
        self._compare_after_sync = False
        self._closing = False
        self._layout_mode = "normal"
        # The overview keeps this width in both Normal and Wide layouts.
        self._wide_overview_width: int = 460
        self._overview_min_width: int | None = None
        self._log_file_enabled = True
        self._log_file_path = self._default_log_file_path("app")
        self._log_initialized = False
        self._log_handle = None
        self._rsync_log_path = self._default_log_file_path("rsync")
        self._rsync_log_handle = None
        self._log_size_warned = False
        self._log_size_warning_mb = 1024
        self._native_tooltip_hold = QTimer(self)
        self._native_tooltip_hold.setSingleShot(True)
        self._native_tooltip_hold.setInterval(400)
        self._native_tooltip_hold.timeout.connect(self._show_native_focused_tooltip)
        self._native_tooltip_expire = QTimer(self)
        self._native_tooltip_expire.setSingleShot(True)
        self._native_tooltip_expire.timeout.connect(self._hide_native_tooltip)
        self._rsync_pending: list[str] = []
        self._rsync_run_label = ""
        self._last_rsync_label = ""
        self._rsync_header_written = False
        self._last_phase_started: float | None = None
        self._rsync_started_at: dict[str, float] = {}
        self._log_buffer: list[str] = []
        self._bulk_logging = False
        self._bulk_rsync = False
        self._bulk_record_count = 0
        # QPY_RSYNC_PROFILE=1 sends timing lines to stderr and the session log.
        set_timing_sink(self._append_log)
        self._log_flush_timer = QTimer(self)
        self._log_flush_timer.setSingleShot(True)
        self._log_flush_timer.setInterval(100)
        self._log_flush_timer.timeout.connect(self._flush_log)
        self._stale_summary_timer = QTimer(self)
        self._stale_summary_timer.setSingleShot(True)
        self._stale_summary_timer.setInterval(100)
        self._stale_summary_timer.timeout.connect(self._refresh_estimated_summary)
        # A destination listing can hang on a remote/NFS tree. Without a
        # watchdog the status stays "Comparing..." forever after the beep.
        self._metadata_watchdog = QTimer(self)
        self._metadata_watchdog.setSingleShot(True)
        self._metadata_watchdog.setInterval(60000)
        self._metadata_watchdog.timeout.connect(self._metadata_timeout)
        settings = app_settings()
        self._verification_enabled = settings.value(
            "verification/enabled", False, type=bool
        )
        self._verification_rsync = settings.value(
            "verification/rsync", False, type=bool
        )
        self._preserve_decisions = settings.value(
            "decisions/preserve", True, type=bool
        )
        self._detect_inherited_conflicts = settings.value(
            "decisions/detect-inherited", False, type=bool
        )
        self._rsync_output_logging = settings.value(
            "logging/rsync_output", False, type=bool
        )
        self._rsync_log_compare = settings.value(
            "logging/rsync_compare", True, type=bool
        )
        self._rsync_log_metadata = settings.value(
            "logging/rsync_metadata", True, type=bool
        )
        self._rsync_log_synchronization = settings.value(
            "logging/rsync_synchronization", True, type=bool
        )
        self._rsync_log_verification = settings.value(
            "logging/rsync_verification", True, type=bool
        )
        self._timing_logging = settings.value(
            "logging/timing", False, type=bool
        )
        # One diagnostics knob; --debug only overrides it for this launch.
        self._debug_for_launch = bool(
            getattr(self, "_startup_debug", False)
        )
        set_debug_enabled(self._timing_logging or self._debug_for_launch)
        set_timing_enabled(self._timing_logging or self._debug_for_launch)
        self._metadata_two_pass = settings.value(
            "advanced/dest_metadata_two_pass", False, type=bool
        )
        self._inventory_preload = settings.value(
            "advanced/inventory_preload", False, type=bool
        )
        # Native Qt views are now the default. The setting selects the legacy
        # Python view; the old hybrid_view key is migrated for compatibility.
        legacy_python = settings.value(
            "advanced/python_view", False, type=bool
        )
        if settings.contains("advanced/hybrid_view"):
            legacy_python = not settings.value(
                "advanced/hybrid_view", True, type=bool
            )
            settings.remove("advanced/hybrid_view")
            settings.setValue("advanced/python_view", legacy_python)
            settings.sync()
        if os.environ.get("QPY_PYTHON_VIEW", "") == "1":
            legacy_python = True
        if os.environ.get("QPY_HYBRID_VIEW", "") == "1":
            legacy_python = False
        self._legacy_python = legacy_python
        self._hybrid_enabled = not legacy_python
        self._metadata_service.set_gather_option(
            "two_pass", self._metadata_two_pass
        )
        self._last_compare_locations: tuple[str, str] | None = None
        self._last_compare_filters: str = ""
        self._preserve_for_compare = True
        self._preserve_reason = ""
        self._preserve_before_force: bool | None = None
        self._mode_generated_stale = False
        self._cancel_requested = False
        self._sync_generated_stale = False
        self._metadata_pending = False
        self._comparison_announced = False
        self._compare_generation = 0
        self._active_compare_generation = 0
        self._last_compare_count = 0
        self._next_compare_locations: tuple[str, str] | None = None
        self._next_compare_filters: str = ""
        self._build_ui()
        self._plan_exec_hint: object | None = None
        self._skip_next_plan_rebuild = False
        self._hybrid_view: object | None = None
        self._hybrid_originals: dict = {}
        if self._hybrid_enabled:
            self._enable_hybrid_view()
        self._restore_window_state()
        auto_loaded = False
        if self._cli_temp_profile:
            profile_loaded = False
        elif startup_profile:
            profile_loaded = self._restore_named_profile(startup_profile)
        else:
            profile_loaded = self._restore_recent_profile()
            auto_loaded = profile_loaded
        if not profile_loaded:
            self._restore_backup()
        self._restore_logging_settings()
        if auto_loaded:
            self._append_log(
                f"Profile loaded automatically: {self._profile_name()}",
                severity="info",
            )
        if self._cli_temp_profile and startup_options is not None:
            self._open_startup_temporary_profile(startup_options)
        filter_directories = app_settings().value(
            "comparison/filter-directories", False, type=bool
        )
        self.action_filters.directory_filter_box.blockSignals(True)
        self.action_filters.directory_filter_box.setChecked(filter_directories)
        self.action_filters.directory_filter_box.blockSignals(False)
        self.comparison.set_filter_directories(filter_directories)
        self._sound_enabled = app_settings().value(
            "sound/enabled", False, type=bool
        )
        self._search_regex = app_settings().value(
            "search/regex", False, type=bool
        )
        self._update_verification_visibility()
        self._update_startup_status()
        try:
            self._baseline_profile = self._profile()
        except ValueError:
            self._baseline_profile = None
        self._refresh_profile_marker()

    def _build_backup_panel(self) -> None:
        """Build the backup settings shown in the Settings dialog."""
        self._backup_panel = QWidget(self._config_holder)
        layout = QFormLayout(self._backup_panel)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addRow("", self.enable_backup)
        layout.addRow("Backup directory", self.backup_edit)
        layout.addRow("", self.backup_browse)
        layout.addRow("", self.protect_backup)
        note = QLabel(
            "Uncheck Enable backups to disable backups without clearing the "
            "backup directory. The toolbar button opens the configured "
            "directory."
        )
        note.setWordWrap(True)
        layout.addRow("", note)
        self._backup_panel.setVisible(False)

    def _build_log_panel(self) -> None:
        """Build the logging settings shown in the Settings dialog."""
        self._log_panel = QWidget(self._config_holder)
        layout = QFormLayout(self._log_panel)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addRow("", self.log_file_checkbox)
        note = QLabel(
            "The journal and raw rsync log are named after the current "
            "profile in the XDG cache directory. The toolbar button opens "
            "the journal."
        )
        note.setWordWrap(True)
        layout.addRow("", note)
        self._log_panel.setVisible(False)

    def _build_ui(self) -> None:
        root = QWidget(self)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(3, 2, 3, 2)
        layout.setSpacing(3)

        self.source_edit = QLineEdit()
        self.destination_edit = QLineEdit()
        endpoint_placeholder = "Local: /path or ~/path    SSH: [user@]host:/absolute/path"
        self.source_edit.setPlaceholderText(endpoint_placeholder)
        self.destination_edit.setPlaceholderText(endpoint_placeholder)
        endpoint_help = (
            "Local examples: /home/alice/data or ~/data\n"
            "SSH examples: server:/srv/data or alice@server:/srv/data\n"
            "SSH host aliases from ~/.ssh/config are supported. At most one endpoint may be remote."
        )
        self.source_edit.setToolTip(endpoint_help)
        self.destination_edit.setToolTip(endpoint_help)

        self.comparison = FlatComparisonView()
        self.comparison.model.preserve_decisions = self._preserve_decisions
        self.comparison.diff_requested.connect(self._open_diff_tool)
        self.comparison.decision_changed.connect(self._on_decision_changed)
        self.comparison.model.history_changed.connect(self._update_decision_actions)
        self.comparison.stale_changed.connect(self._update_stale_indicators)
        self.comparison.changes_updated.connect(self._overview_updated)
        self.comparison.reset_exclusions_requested.connect(self._reset_exclusions)
        self.comparison.tool_requested.connect(self._run_external_tool)
        self.comparison.set_external_tools(self._external_tools)
        self.comparison.set_diff_tool(self._diff_tool)
        self.comparison.sort_changed.connect(self._comparison_sorted)

        if hasattr(self.comparison, "filter_requested"):
            self.comparison.filter_requested.connect(self._add_filter_phrase)
        self.comparison.delete_filter_requested.connect(self._add_filter_phrase)
        self.comparison.delete_requested.connect(self._mark_delete_from_ui)
        self.comparison.use_as_location_requested.connect(self._use_as_location)
        self.comparison.controls.setParent(root)

        controls = QHBoxLayout()
        controls.setSpacing(4)
        # Swap sits to the left of the sync mode selector.
        self.swap_button = QToolButton()
        self.swap_button.setIcon(swap_icon())
        self.swap_button.setToolTip("Swap Source and Destination")
        self.swap_button.setAccessibleName("Swap Source and Destination")
        controls.addWidget(self.swap_button)
        self.sync_mode = QComboBox()
        self.sync_mode.addItem("Update", SyncMode.UPDATE)
        self.sync_mode.addItem("Mirror", SyncMode.MIRROR)
        self.sync_mode.addItem("New Only", SyncMode.NEW_ONLY)
        self.sync_mode.setToolTip(
            "Mode selection\n"
            "Update: copy new and changed items; keep destination-only items.\n"
            "Mirror: make Destination match Source, including deletions.\n"
            "New Only: copy missing items; do not update or delete existing items.\n\n"
            "Shortcut: F12 cycles the methods"
        )
        controls.addWidget(self.sync_mode)
        self.compare_button = QToolButton()
        self.compare_button.setIcon(compare_icon())
        self.compare_button.setToolTip(_COMPARE_TOOLTIP)
        self.compare_button.setAccessibleName("Compare")
        self.cancel_button = QToolButton()
        self.cancel_button.setIcon(cancel_icon())
        self.cancel_button.setToolTip("Cancel the running operation")
        self.cancel_button.setAccessibleName("Cancel the running operation")
        self.cancel_button.setEnabled(False)
        self.pause_button = QToolButton()
        self.pause_button.setIcon(pause_icon())
        self.pause_button.setEnabled(False)
        self.pause_button.setCheckable(True)
        self.pause_button.setToolTip(_PAUSE_TOOLTIP)
        self.pause_button.setAccessibleName("Pause the running operation")
        self.inventory_after_compare_button = _IndicatorToolButton()
        self.inventory_after_compare_button.setIcon(inventory_toggle_icon())
        self.inventory_after_compare_button.setCheckable(True)
        self.inventory_after_compare_button.setToolTip(
            "Run an inventory after every comparison.\n"
            "The inventory lists Source and Destination and adds the unchanged\n"
            "items to the comparison, so they are shown together with the\n"
            "changed ones. The unchanged button then reuses this result\n"
            "instead of running the inventory a second time.\n\n"
            "Green check: on.\n"
            "Blue badge: the current comparison has its inventory."
        )
        self.inventory_after_compare_button.setAccessibleName(
            "Inventory after comparison"
        )
        self.validate_plan_button = QToolButton()
        self.validate_plan_button.setIcon(verify_icon())
        self.validate_plan_button.setToolTip(_VERIFY_TOOLTIP)
        self.validate_plan_button.setAccessibleName("Verify Decisions")
        self.synchronize_button = QToolButton()
        self.synchronize_button.setIcon(synchronize_icon())
        self.synchronize_button.setAccessibleName("Synchronize")
        self.synchronize_button.setToolTip(
            "Open the review dialog: the exact rsync commands, the decision "
            "rules and the counts. Verify the selected decisions there, then "
            "synchronize. With verification required (Settings > Advanced), "
            "Synchronize Now waits for a successful Verify."
        )
        self.synchronize_button.setEnabled(False)
        self.validate_plan_button.setEnabled(False)
        self.filters_button = QToolButton()
        self.filters_button.setIcon(filters_icon())
        self.filters_button.setToolTip(
            "Edit the filter rules stored in the current profile. "
            "Save the profile to keep them."
        )
        self.filters_button.setAccessibleName("Filters")
        self.profile_menu = _KeyedMenu(self)
        self.profile_menu.aboutToShow.connect(self._update_profile_menu)
        self.profile_button = _MenuToolButton()
        self.profile_button.setIcon(profile_icon())
        self.profile_button.setToolTip(f"Manage profiles\n{_RIGHT_CLICK_HINT}")
        self.profile_button.setAccessibleName("Manage Profiles")
        self.profile_button.setMenu(self.profile_menu)
        self.profile_button.setPopupMode(
            QToolButton.ToolButtonPopupMode.InstantPopup
        )
        # Backwards-compatible aliases for the buttons this one replaces.
        self.load_profile_button = self.profile_button
        self.save_profile_button = self.profile_button
        self.unload_profile_button = self.profile_button
        self.profile_edit_button = QToolButton()
        self.profile_edit_button.setIcon(profile_edit_icon())
        self.profile_edit_button.setAccessibleName("Edit Profile")
        self.profile_edit_button.setToolTip(
            "Edit the current profile\n\nShortcut: F4"
        )
        self.profile_edit_button.clicked.connect(self._edit_profile)
        self.layout_menu = _KeyedMenu(self)
        self.layout_menu.aboutToShow.connect(self._refresh_layout_button)
        self.layout_actions: dict[str, object] = {}

        for (mode, label), key in zip(
            LAYOUT_MODES, ("N", "C", "O"), strict=True
        ):
            action = self.layout_menu.add_keyed_action(label, key)
            action.setCheckable(True)
            action.triggered.connect(
                lambda _checked=False, m=mode: self._set_layout_mode(m)
            )
            self.layout_actions[mode] = action
        self.layout_menu.addSeparator()
        self._log_viewer_instead_action = self.layout_menu.add_keyed_action(
            "Log viewer instead of comparison", "L"
        )
        self._log_viewer_instead_action.setCheckable(True)
        self._log_viewer_instead_action.setChecked(True)
        self._log_viewer_instead_action.setToolTip(
            "Show the live output or log viewer in the comparison area "
            "instead of a separate window. The comparison is hidden, not "
            "destroyed, and Close brings it back."
        )
        self._log_viewer_instead_action.toggled.connect(
            self._set_log_instead_of_comparison
        )
        self.layout_menu.addSeparator()
        self._legacy_python_action = self.layout_menu.add_keyed_action(
            "Legacy Python views", "V"
        )
        self._legacy_python_action.setCheckable(True)
        self._legacy_python_action.setToolTip(
            "Use the original Python comparison views instead of the "
            "native Qt views. Switching back rebuilds the Python model; "
            "decisions and the plan stay in Python either way. The same "
            "choice is in Settings > Advanced."
        )
        self._legacy_python_action.triggered.connect(
            lambda checked=False: self._set_legacy_python_views(bool(checked))
        )
        self.layout_button = QToolButton()
        self.layout_button.setIcon(layout_mode_icon())
        self.layout_button.setToolTip("Compare layout")
        self.layout_button.setAccessibleName("Compare layout")
        self.layout_button.setMenu(self.layout_menu)
        self.layout_button.setPopupMode(
            QToolButton.ToolButtonPopupMode.InstantPopup
        )
        self.backup_open = self._external_open_button(
            "backup-open-button",
            backup_icon(),
            "Open the backup directory",
            None,
            menu_button=True,
        )
        self.log_file_open = self._external_open_button(
            "log-open-button",
            log_file_icon(),
            "Open the journal",
            None,
            menu_button=True,
        )
        self._configure_open_button_menu(self.backup_open, "backup")
        self._configure_open_button_menu(self.log_file_open, "logging")
        self.settings_button = QToolButton()
        self.settings_button.setIcon(settings_icon())
        self.settings_button.setToolTip("Settings\n\nShortcut: Ctrl+,")
        self.settings_button.setAccessibleName("Settings")
        self.settings_button.clicked.connect(self._edit_settings)

        for button in (
            self.swap_button,
            self.compare_button,
            self.inventory_after_compare_button,
            self.validate_plan_button,
            self.synchronize_button,
            self.cancel_button,
            self.pause_button,
            self.profile_button,
            self.profile_edit_button,
            self.filters_button,
            self.layout_button,
            self.backup_open,
            self.log_file_open,
            self.settings_button,
        ):
            button.setFixedSize(CONTROL_SIZE, CONTROL_SIZE)
            button.setIconSize(QSize(CONTROL_ICON_SIZE, CONTROL_ICON_SIZE))
        self.inventory_after_compare_button.toggled.connect(
            self._inventory_after_compare_changed
        )
        controls.addWidget(self.compare_button)
        self.preserve_button = _IndicatorToolButton()
        self.preserve_button.setObjectName("preserve-decisions")
        self.preserve_button.setAccessibleName("Preserve decisions")
        self.preserve_button.setCheckable(True)
        self.preserve_button.setChecked(self._preserve_decisions)
        self.preserve_button.setIconSize(
            QSize(CONTROL_ICON_SIZE, CONTROL_ICON_SIZE)
        )
        self.preserve_button.setFixedSize(CONTROL_SIZE, CONTROL_SIZE)
        self.preserve_button.toggled.connect(self._preserve_toggled)
        self._update_preserve_button()
        controls.addWidget(self.preserve_button)
        controls.addWidget(self.inventory_after_compare_button)
        controls.addWidget(vertical_separator())
        # The Verify button lives in the Synchronize dialog (Qt parity); the
        # toolbar widget is kept hidden for state/icon compatibility.
        self.validate_plan_button.setVisible(False)
        for widget in (
            self.synchronize_button,
            self.cancel_button,
            self.pause_button,
            None,
            self.profile_button,
            self.profile_edit_button,
            self.filters_button,
        ):
            if widget is None:
                # A line between the operations and the rest of the toolbar.
                controls.addWidget(vertical_separator())
            else:
                controls.addWidget(widget)
        controls.addWidget(vertical_separator())
        controls.addWidget(self.comparison.controls, 1)
        # The layout switch sits inside the comparison toolbar, immediately
        # to the left of the application menu button.
        comparison_layout = self.comparison.controls.layout()
        comparison_layout.setSpacing(4)
        comparison_layout.insertWidget(
            comparison_layout.indexOf(self.comparison.menu_button),
            self.layout_button,
        )
        # Settings sits immediately to the left of the layout button, and
        # the Log menu immediately to the left of Settings.
        comparison_layout.insertWidget(
            comparison_layout.indexOf(self.layout_button),
            self.settings_button,
        )
        comparison_layout.insertWidget(
            comparison_layout.indexOf(self.settings_button),
            self.log_file_open,
        )
        layout.addLayout(controls)
        self._controls_layout = controls

        locations = QHBoxLayout()
        source_panel = self._location_panel("Source", self.source_edit, trailing=True)
        self.action_filters = ActionFilterBar(self)
        self.action_filters.changed.connect(self._apply_action_filters)
        self.action_filters.overview_sync_toggled.connect(
            self._overview_sync_toggled
        )
        self.action_filters.excluded_toggled.connect(self._apply_show_excluded)
        self.action_filters.reset_exclusions_requested.connect(self._reset_exclusions)
        # Trigger the action rather than calling the view directly: hybrid
        # mode swaps the action's slot for its own decision handler.
        self.action_filters.undo_requested.connect(
            lambda: self.undo_decision_action.trigger()
        )
        self.action_filters.directory_filter_toggled.connect(
            self._filter_directories_changed
        )
        self.action_filters.unchanged_toggled.connect(self._apply_inventory_mode)
        self.action_filters.conflicts_toggled.connect(
            self.comparison.model.set_conflicts_only
        )
        self._update_conflict_ui()
        self.show_unchanged = self.action_filters.unchanged_box
        destination_panel = self._location_panel("Destination", self.destination_edit)
        # The direction line above the checkboxes names both sides, so the
        # Source and Destination glyphs are not needed.
        # The action filters sit on their own; the Source and Destination
        # glyphs above them were redundant, so the row is just the filters.
        filter_column = QWidget(self)
        filter_column_layout = QVBoxLayout(filter_column)
        filter_column_layout.setContentsMargins(0, 0, 0, 0)
        filter_column_layout.setSpacing(0)
        filter_column_layout.addWidget(
            self.action_filters, 0, Qt.AlignmentFlag.AlignBottom
        )
        locations.addWidget(source_panel, 40)
        locations.addWidget(filter_column, 0, Qt.AlignmentFlag.AlignBottom)
        locations.addWidget(destination_panel, 40)
        layout.addLayout(locations)
        self._locations_layout = locations

        splitter = QSplitter(Qt.Orientation.Vertical)
        self.main_splitter = splitter
        splitter.splitterMoved.connect(self._main_splitter_moved)
        self.comparison_stack = QStackedWidget(splitter)
        self.comparison_stack.addWidget(self.comparison)
        splitter.addWidget(self.comparison_stack)
        self.log_panel = QWidget(self)
        log_panel = self.log_panel
        log_layout = QHBoxLayout(log_panel)
        log_layout.setContentsMargins(0, 0, 0, 0)
        log_layout.setSpacing(4)
        log_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.log_splitter = log_splitter
        log_splitter.splitterMoved.connect(self._log_splitter_moved)
        log_splitter.setChildrenCollapsible(False)
        log_column = QWidget(self)
        log_layout_column = QVBoxLayout(log_column)
        log_layout_column.setContentsMargins(0, 0, 0, 0)
        log_layout_column.setSpacing(2)
        self.state_label = QLabel("State:")
        self.state_label.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        # The state is shown in a read-only field that uses the background of
        # the window, so it does not look like another black text box.
        self.status_edit = QLineEdit()
        self.status_edit.setReadOnly(True)
        self.status_edit.setFrame(False)
        self.status_edit.setCursorPosition(0)
        self.status_edit.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed
        )
        self.status_edit.setObjectName("status-edit")
        self._apply_status_style("")
        self.journal_header = QLabel("Journal of profile: none")
        self.journal_header.setObjectName("journal-header")
        self.journal_header.setStyleSheet(
            "QLabel { background: transparent; color: palette(text); "
            "border: none; padding: 0; }"
        )
        header_bar = QWidget(log_column)
        header_bar.setObjectName("journal-header-bar")
        header_bar.setFixedHeight(20)
        header_bar.setStyleSheet(
            "QWidget#journal-header-bar { background: palette(button); "
            "border-bottom: 1px solid palette(mid); }"
        )
        header_row = QHBoxLayout(header_bar)
        header_row.setContentsMargins(4, 0, 2, 0)
        header_row.setSpacing(1)
        header_row.addWidget(self.journal_header, 1)
        from PySide6.QtWidgets import QStyle

        for name, tip, pixmap, slot in (
            ("journal-start", "Jump to the beginning of the journal",
             QStyle.StandardPixmap.SP_MediaSkipBackward, self._jump_journal_to_start),
            ("journal-prev-operation", "Jump to the previous operation",
             QStyle.StandardPixmap.SP_ArrowUp,
             lambda: self._jump_journal_to_operation(-1)),
            ("journal-next-operation", "Jump to the next operation",
             QStyle.StandardPixmap.SP_ArrowDown,
             lambda: self._jump_journal_to_operation(1)),
            ("journal-end", "Jump to the end of the journal",
             QStyle.StandardPixmap.SP_MediaSkipForward, self._jump_journal_to_end),
        ):
            button = QToolButton(header_bar)
            button.setObjectName(name)
            button.setAccessibleName(tip)
            button.setToolTip(tip)
            button.setAutoRaise(True)
            button.setIcon(QApplication.style().standardIcon(pixmap))
            button.setIconSize(QSize(14, 14))
            button.setFixedSize(20, 20)
            button.clicked.connect(slot)
            header_row.addWidget(button)
        log_layout_column.addWidget(header_bar)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        # The Journal box absorbs the extra room of its pane. The header keeps
        # its natural height so no gap opens up between the label and the box.
        self.log.setMinimumHeight(32)
        self.log.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        # The command preview is a temporary entry in the journal, and the
        # progress bar lives in the status bar. The journal takes the whole
        # left pane instead of sharing it with a separate preview widget.
        log_layout_column.addWidget(self.log, 1)
        log_splitter.addWidget(log_column)
        # The overview summarises the comparison next to the journal.
        self.overview = OverviewPane(self)
        self._overview_min_width = self.overview.minimumWidth()
        self.overview.folder_activated.connect(self._overview_folder_activated)
        self.overview.exclusion_requested.connect(self._exclude_path)
        self.overview.restore_requested.connect(self._restore_path)
        self.overview.filter_requested.connect(self._add_filter_phrase)
        self.overview.use_as_location_requested.connect(self._use_as_location)
        self.overview.open_directory_requested.connect(
            self._overview_open_directory
        )
        self.overview.diff_requested.connect(self._overview_diff)
        self.overview.tool_requested.connect(self._overview_tool)
        self.overview.delete_filter_requested.connect(self._add_filter_phrase)
        self.overview.delete_requested.connect(self._mark_delete_from_ui)
        self.overview.undo_requested.connect(self._overview_undo)
        self.overview.reset_decision_requested.connect(self._overview_reset_decision)
        self.overview.pane_local_lookup = self._overview_pane_local
        self.overview.external_tools_lookup = lambda: self._external_tools
        self.overview.diff_tool_lookup = lambda: self._diff_tool
        self.overview.can_undo_lookup = (
            lambda: self.comparison.model.decision_history.can_undo
        )
        self.overview.explicit_decision_lookup = (
            lambda path: self.comparison.model.decisions.explicit(path)
        )
        self.overview.decidable_lookup = self._overview_decidable
        self._install_navigation_shortcuts()
        log_splitter.addWidget(self.overview)
        log_splitter.setStretchFactor(0, 1)
        log_splitter.setStretchFactor(1, 0)
        log_splitter.setSizes([800, 460])
        log_layout.addWidget(log_splitter, 1)
        splitter.addWidget(log_panel)
        splitter.setSizes([500, 280])
        layout.addWidget(splitter, 1)

        # The logging and backup settings are shown in the Settings dialog.
        # The widgets live here so their state and signals stay with the
        # window; the dialog only reparents them while it is open.
        self._config_holder = QWidget(self)
        self._config_holder.setVisible(False)

        self.backup_edit = QLineEdit()
        self.backup_edit.setPlaceholderText("Empty disables backups")
        self.backup_browse = QPushButton("Browse...")
        self.enable_backup = QCheckBox("Enable backups")
        self.enable_backup.setChecked(False)
        self.protect_backup = QCheckBox("Protect nested backups")
        self.protect_backup.setChecked(True)
        self._build_backup_panel()

        self.log_file_checkbox = QCheckBox("Enable logging")
        self.log_file_checkbox.setChecked(True)
        self._build_log_panel()

        self.setCentralWidget(root)
        self.statusBar().setSizeGripEnabled(False)
        self.statusBar().addWidget(self.state_label)
        self.statusBar().addWidget(self.status_edit, 1)
        # A permanent, fixed-width progress bar keeps progress out of the
        # journal pane without shifting the status text when it appears.
        self.progress_bar = QProgressBar(self.statusBar())
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setTextVisible(True)
        self.progress_bar.setFormat("%p%")
        self.progress_bar.setFixedWidth(self._progress_bar_width(self.width()))
        self.progress_bar.setVisible(False)
        self.statusBar().addPermanentWidget(self.progress_bar)
        self._build_menus()
        self._build_menu_button()

        self.compare_button.clicked.connect(self._compare)
        self.sync_mode.currentIndexChanged.connect(self._sync_mode_changed)
        self.cancel_button.clicked.connect(self._cancel_active_operation)
        self.pause_button.clicked.connect(self._toggle_pause)
        self.validate_plan_button.clicked.connect(self._validate_selected_plan)
        self.synchronize_button.clicked.connect(self._show_sync_confirmation)
        self.swap_button.clicked.connect(self._swap_endpoints)
        self.filters_button.clicked.connect(self._edit_filters)
        self.backup_browse.clicked.connect(self._browse_backup)
        for button, action in (
            (self.compare_button, "compare"),
            (self.validate_plan_button, "verify"),
            (self.synchronize_button, "synchronize"),
        ):
            button.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
            button.installEventFilter(self)
            button.setProperty("previewAction", action)
        for button, shortcut in (
            (self.compare_button, "F5"),
            (self.synchronize_button, "F8"),
            (self.cancel_button, "F10"),
            (self.pause_button, "F11"),
            (self.filters_button, "F2"),
        ):
            button.setToolTip(with_shortcut(button.toolTip(), shortcut))
        self.profile_button.setToolTip(
            with_shortcut(
                f"Manage profiles\n{_RIGHT_CLICK_HINT}", "F3"
            )
        )
        self.destination_edit.returnPressed.connect(self._compare_if_ready)
        self.source_edit.editingFinished.connect(self._update_command_preview)
        self.destination_edit.editingFinished.connect(self._update_command_preview)
        self.source_edit.textChanged.connect(self._endpoint_text_changed)
        self.destination_edit.textChanged.connect(self._endpoint_text_changed)
        self.backup_edit.editingFinished.connect(self._backup_changed)
        self.enable_backup.toggled.connect(self._backup_changed)
        self.protect_backup.toggled.connect(self._backup_changed)
        self.backup_edit.textChanged.connect(self._update_external_open_states)
        self._update_external_open_states()

    def apply_startup_options(self, options: "StartupOptions") -> None:
        """Apply one-launch command-line overrides after stored settings load."""
        if options.source is not None and options.destination is not None:
            self.source_edit.blockSignals(True)
            self.destination_edit.blockSignals(True)
            self.source_edit.setText(options.source)
            self.destination_edit.setText(options.destination)
            self.source_edit.blockSignals(False)
            self.destination_edit.blockSignals(False)
        if options.mode is not None:
            index = self.sync_mode.findData(options.mode)
            if index < 0:
                raise ValueError(f"Unsupported synchronization mode: {options.mode.value}")
            self.sync_mode.blockSignals(True)
            self.sync_mode.setCurrentIndex(index)
            self.sync_mode.blockSignals(False)
        if options.rsync_program is not None:
            try:
                set_rsync_program(options.rsync_program)
                clear_rsync_capability_cache()
                self._reset_fuzzy_tree_cache()
            except ValueError as exc:
                self._set_status(str(exc), "error")
        if options.logging_enabled is not None:
            self.log_file_checkbox.setChecked(options.logging_enabled)
        self._logging_settings_changed(save=False)
        if options.backup is not None:
            self.backup_edit.blockSignals(True)
            self.protect_backup.blockSignals(True)
            self.enable_backup.blockSignals(True)
            self.backup_edit.setText(options.backup)
            self.enable_backup.setChecked(bool(options.backup.strip()))
            self._backup = BackupOptions(
                directory=options.backup.strip(),
                protect_nested=self.protect_backup.isChecked(),
                enabled=bool(options.backup.strip()),
            )
            self.backup_edit.blockSignals(False)
            self.protect_backup.blockSignals(False)
            self.enable_backup.blockSignals(False)
        self._update_backup_browse_state()
        self._update_backup_status()
        self._update_command_preview()
        try:
            self._baseline_profile = self._profile()
        except ValueError:
            self._baseline_profile = None
        if options.source is not None and options.destination is not None:
            self._set_status(
                "Command-line Source and Destination loaded."
                + (" Comparison will start automatically." if options.compare else " Click Compare to continue.")
            )
        self._report_rsync_program()
        if options.compare:
            QTimer.singleShot(0, self._compare)

    def _report_rsync_program(self) -> None:
        """Journal the resolved rsync program, version and capability."""
        program = current_rsync_program()
        self._append_log(self._app_identity())
        self._append_log(f"Rsync program: {resolved_program(program)}")
        version = version_line(program)
        if version:
            self._append_log(f"rsync version: {version}")
        capabilities = fuzzy_tree_capabilities(program)
        for label, supported in (
            ("--fuzzy-tree", capabilities.tree),
            ("--fuzzy-tree-extended", capabilities.extended),
            ("--fuzzy-tree-link", capabilities.link),
        ):
            self._append_log(
                f"Local rsync {label}: "
                + ("supported" if supported else "not supported")
            )

    def _reset_fuzzy_tree_cache(self) -> None:
        """Forget the cached remote fuzzy-tree answers for this session."""
        self._fuzzy_tree_unavailable = False
        self._fuzzy_tree_extended_unavailable = False
        self._fuzzy_tree_link_unavailable = False
        self._fuzzy_tree_requested = False
        self._fuzzy_tree_extended_requested = False
        self._fuzzy_tree_link_requested = False
        self._fuzzy_tree_retried_stages = set()

    def _fuzzy_tree_flags(
        self, profile: object | None = None
    ) -> tuple[bool, bool, bool]:
        """Resolve (tree, extended, link) for the current local capabilities."""
        candidate = profile if profile is not None else self._active_profile
        if candidate is None:
            return (False, False, False)
        transfer = getattr(candidate, "transfer", None)
        if (
            transfer is None
            or not getattr(transfer, "fuzzy_tree", False)
            or getattr(self, "_fuzzy_tree_unavailable", False)
        ):
            return (False, False, False)
        capabilities = fuzzy_tree_capabilities(current_rsync_program())
        if not capabilities.tree:
            return (False, False, False)
        extended = bool(
            capabilities.extended
            and not getattr(self, "_fuzzy_tree_extended_unavailable", False)
        )
        link = bool(
            getattr(transfer, "fuzzy_tree_link", False)
            and capabilities.link
            and not getattr(self, "_fuzzy_tree_link_unavailable", False)
            and not getattr(self, "_fuzzy_tree_extended_unavailable", False)
        )
        return (True, extended, link)

    def _fuzzy_tree_enabled(self, profile: object | None = None) -> bool:
        # Whole-file is overridden by the fuzzy-tree command, not a veto.
        return self._fuzzy_tree_flags(profile)[0]

    def _record_tree_basis(self, basis: TreeBasis) -> None:
        self._tree_basis_summary.record(basis)

    def _journal_tree_basis_summary(self) -> None:
        for line in self._tree_basis_summary.journal_lines():
            self._append_log(line)
        self._tree_basis_summary.reset()

    def _build_menus(self) -> None:
        """Create the application menu with its shortcuts."""
        menu_bar = self.menuBar()

        file_menu = menu_bar.addMenu("&File")
        self._add_action(file_menu, "Load Profile...", "", self._load_profile)
        self._add_action(
            file_menu, "Save Profile", "", self._save_current_profile
        )
        self._add_action(
            file_menu, "Save Profile As...", "", self._save_profile
        )
        file_menu.addSeparator()
        self._add_action(file_menu, "Quit", "Ctrl+Q", self.close)

        edit_menu = menu_bar.addMenu("&Edit")
        self.undo_decision_action = self._add_action(
            edit_menu, "Undo Decision", "Ctrl+Z", self.comparison.undo_decision
        )
        self.redo_decision_action = self._add_action(
            edit_menu, "Redo Decision", "Ctrl+Shift+Z", self.comparison.redo_decision
        )
        self.reset_decisions_action = self._add_action(
            edit_menu, "Reset Decisions", "", self.comparison.reset_all_decisions
        )
        edit_menu.addSeparator()
        # Search shortcuts are registered as application-wide QShortcuts
        # below; a menu QAction would use WindowShortcut and be swallowed by
        # the focused editor (KDE's global menu makes this intermittent).
        self._add_action(edit_menu, "Find in List", "", self.comparison.focus_search)
        self._add_action(edit_menu, "Find Next", "", self.comparison.find_next)
        self._add_action(
            edit_menu, "Find Previous", "", self.comparison.find_previous
        )
        self._add_action(edit_menu, "Profile", "F4", self._edit_profile)
        self._add_action(edit_menu, "Settings", "Ctrl+,", self._edit_settings)

        view_menu = menu_bar.addMenu("&View")
        self.view_layout_actions: dict[str, object] = {}
        for mode, label in LAYOUT_MODES:
            action = self._add_action(
                view_menu, label, "", lambda _checked=False, m=mode: self._set_layout_mode(m)
            )
            action.setCheckable(True)
            self.view_layout_actions[mode] = action
        view_menu.addSeparator()
        self._add_action(
            view_menu, "Next layout", "Ctrl+Tab", self._cycle_layout_forward
        )
        self._add_action(
            view_menu, "Previous layout", "Ctrl+Shift+Tab", self._cycle_layout_backward
        )

        actions_menu = menu_bar.addMenu("&Decisions")
        self._add_action(
            actions_menu,
            "Reset All Decisions",
            "",
            self.comparison.reset_all_decisions,
        )
        self._add_action(
            actions_menu, "Method", "F12", self._cycle_sync_mode
        )
        actions_menu.addSeparator()
        self._add_action(actions_menu, "Compare", "F5", self._compare)
        self._add_action(actions_menu, "Inventory", "", self._toggle_inventory)
        self._add_action(actions_menu, "Filters", "", self._edit_filters)
        self.verify_action = self._add_action(
            actions_menu, "Verify Decisions", "", self._validate_selected_plan
        )
        self._add_action(
            actions_menu, "Synchronize", "F8", self._show_sync_confirmation
        )
        self._add_action(
            actions_menu, "Cancel", "F10", self._cancel_active_operation
        )
        self._add_action(actions_menu, "Pause", "F11", self._toggle_pause)
        self._update_decision_actions()
        self._update_verification_visibility()
        actions_menu.addSeparator()
        self._add_action(
            actions_menu,
            "Collapse All Folders",
            "",
            self.comparison.collapse_all,
        )
        self._add_action(
            actions_menu,
            "Expand All Folders",
            "",
            self.comparison.expand_all,
        )

        help_menu = menu_bar.addMenu("&Help")
        self._add_action(help_menu, "How-To", "F1", self._show_how_to)
        self._add_action(help_menu, "About qpy-rsync", "", self._show_about)

    def _add_action(self, menu: object, text: str, shortcut: str, slot: object) -> object:
        from PySide6.QtGui import QAction, QKeySequence

        action = QAction(text, self)
        action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(slot)  # type: ignore[arg-type]
        menu.addAction(action)  # type: ignore[attr-defined]
        return action

    def _build_menu_button(self) -> None:
        """Mirror the menu bar in a button, for desktops without a global menu."""
        menu = QMenu(self)
        for menu_action in self.menuBar().actions():
            submenu = menu_action.menu()
            if submenu is None:
                continue
            mirror = menu.addMenu(submenu.title().replace("&", ""))
            for item in submenu.actions():
                if item.isSeparator():
                    mirror.addSeparator()
                else:
                    mirror.addAction(item)
        self.comparison.menu_button.setMenu(menu)

    def _show_how_to(self) -> None:
        from .help_dialog import show_how_to

        show_how_to(self)

    def _show_about(self) -> None:
        from .about import show_about

        show_about(self)

    def _toggle_inventory(self) -> None:
        """Show or hide the unchanged items."""
        self.show_unchanged.setChecked(not self.show_unchanged.isChecked())

    def _external_open_button(
        self,
        name: str,
        icon: object,
        tooltip: str,
        slot: object | None,
        *,
        menu_button: bool = False,
    ) -> QToolButton:
        button = _MenuToolButton() if menu_button else QToolButton()
        button.setObjectName(name)
        button.setIcon(icon)  # type: ignore[arg-type]
        button.setIconSize(QSize(CONTROL_ICON_SIZE, CONTROL_ICON_SIZE))
        button.setFixedSize(CONTROL_SIZE, CONTROL_SIZE)
        button.setToolTip(tooltip)
        button.setAccessibleName(tooltip)
        if slot is not None:
            button.clicked.connect(slot)  # type: ignore[arg-type]
        return button

    def _configured_destination_is_local(self) -> bool:
        try:
            destination = parse_endpoint(self.destination_edit.text())
        except ValueError:
            return False
        return destination.kind is EndpointKind.LOCAL

    def _backup_configured(self) -> bool:
        return bool(self.backup_edit.text().strip())

    def _log_configured(self) -> bool:
        return bool(self._log_file_enabled)

    def _update_open_button_states(self) -> None:
        for edit, button in (
            (self.source_edit, getattr(self, "source_open_button", None)),
            (self.destination_edit, getattr(self, "destination_open_button", None)),
        ):
            if button is None:
                continue
            try:
                endpoint = parse_endpoint(edit.text())
                button.setEnabled(endpoint.kind is EndpointKind.LOCAL)
            except ValueError:
                button.setEnabled(False)
        # Both menu buttons stay enabled even when nothing is configured: the
        # first menu entry then opens the relevant settings instead.
        backup = getattr(self, "backup_open", None)
        if backup is not None:
            backup.setEnabled(True)
            action = "Open the backup directory" if self._backup_configured() else "Configure the backup directory"
            backup.setToolTip(f"{action}\n{_RIGHT_CLICK_HINT}\nShortcut: Ctrl+B")
            backup.setAccessibleName("Open the backup directory")
        log_button = getattr(self, "log_file_open", None)
        if log_button is not None:
            log_button.setEnabled(True)
            action = "Open the journal" if self._log_configured() else "Enable logging"
            log_button.setToolTip(
                with_shortcut(
                    "Logs\nConfigure logging.\nRight-click for more options."
                    if action == "Enable logging"
                    else "Logs\nRight-click for more options.",
                    "F7",
                )
            )
            log_button.setAccessibleName("Open the log file")

    # Older callers used this name; keep it as an alias.
    _update_external_open_states = _update_open_button_states

    def _open_path(self, path: Path, what: str) -> None:
        if not path.exists():
            message = f"{what} does not exist:\n{path}"
            self._set_status(f"{what} does not exist: {path}", "warning")
            QMessageBox.warning(self, "Location not found", message)
            return
        url = QUrl.fromLocalFile(str(path))
        if QDesktopServices.openUrl(url):
            self._append_log(f"Opened {what}: {path}")
            return
        started, _pid = QProcess.startDetached("xdg-open", [str(path)])
        if started:
            self._append_log(f"Opened {what}: {path}")
            return
        message = f"Could not open {what}:\n{path}"
        self._set_status(message, "error")
        QMessageBox.critical(self, "Could not open", message)

    def _open_location_directory(self, title: str) -> None:
        edit = self.source_edit if title == "Source" else self.destination_edit
        try:
            endpoint = parse_endpoint(edit.text())
        except ValueError as exc:
            self._set_status(str(exc), "error")
            return
        if endpoint.kind is not EndpointKind.LOCAL:
            self._set_status(
                f"The {title} directory is remote and cannot be opened locally.",
                "warning",
            )
            return
        self._open_path(Path(endpoint.path).expanduser(), f"{title} directory")

    def _open_backup_directory(self) -> None:
        if not self._backup_configured():
            self._edit_profile("backup")
            return
        try:
            profile = self._profile()
        except ValueError as exc:
            self._set_status(str(exc), "error")
            return
        if profile.destination.kind is not EndpointKind.LOCAL:
            self._set_status(
                "The backup directory is on a remote Destination and cannot "
                "be opened locally.",
                "warning",
            )
            return
        directory = resolved_backup_path(profile)
        if not directory:
            self._set_status("No backup directory is configured.", "warning")
            return
        self._open_path(Path(directory).expanduser(), "backup directory")

    def _open_profiles_directory(self) -> None:
        self._open_path(profiles_directory(), "profiles directory")

    def _open_log_file(self) -> None:
        if not self._log_configured():
            self._edit_settings("logging")
            return
        path = self._log_file_path
        if not path.exists():
            message = f"Log file does not exist:\n{path}"
            self._set_status(message, "warning")
            QMessageBox.warning(self, "Log file not found", message)
            return
        self._open_path(path, "log file")

    @staticmethod
    def _missing_local_directories(profile: SyncProfile) -> list[str]:
        missing: list[str] = []
        for title, endpoint in (
            ("Source", profile.source),
            ("Destination", profile.destination),
        ):
            if endpoint.kind is not EndpointKind.LOCAL:
                continue
            path = Path(endpoint.path).expanduser()
            if not path.exists():
                missing.append(f"{title}: {path} does not exist.")
            elif not path.is_dir():
                missing.append(f"{title}: {path} is not a directory.")
        return missing

    def _warn_missing_local_directories(
        self, missing: list[str], action: str
    ) -> None:
        detail = "\n".join(missing)
        self._set_status(f"{action} cancelled: {detail}", "warning")
        QMessageBox.warning(
            self,
            "Location not found",
            detail + "\n\nCreate the directory or choose another location.",
        )

    def _location_panel(
        self, title: str, edit: QLineEdit, *, trailing: bool = False
    ) -> QWidget:
        panel = QWidget(self)
        row = QHBoxLayout(panel)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        open_button = self._external_open_button(
            f"{title.lower()}-open-button",
            cloud_upload_icon() if title == "Source" else cloud_download_icon(),
            f"Open the {title} directory",
            lambda: self._open_location_directory(title),
        )
        if title == "Source":
            self.source_open_button = open_button
        else:
            self.destination_open_button = open_button
        row.addWidget(open_button)
        browse = QToolButton()
        browse.setIcon(folder_add_icon())
        browse.setIconSize(QSize(CONTROL_ICON_SIZE, CONTROL_ICON_SIZE))
        browse.setFixedSize(CONTROL_SIZE, CONTROL_SIZE)
        browse.setToolTip(f"Browse to {title} location")
        browse.setAccessibleName(f"Browse to {title} location")
        browse.clicked.connect(lambda: self._browse(edit))
        if title == "Source":
            self.source_browse_button = browse
        else:
            self.destination_browse_button = browse
        row.addWidget(edit, 1)
        row.addWidget(browse)
        if trailing:
            row.addWidget(vertical_separator())
        return panel

    def _path_row(self, edit: QLineEdit) -> QWidget:
        container = QWidget()
        layout = QHBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        button = QPushButton("Browse...")
        button.clicked.connect(lambda: self._browse(edit))
        layout.addWidget(edit, 1)
        layout.addWidget(button)
        return container

    @staticmethod
    def _log_directory() -> Path:
        cache_home = os.environ.get("XDG_CACHE_HOME", "").strip()
        root = Path(cache_home).expanduser() if cache_home else Path.home() / ".cache"
        return root / "qpy-rsync"

    def _profile_name(self) -> str:
        """The name used for the ad-hoc profile and for per-profile logs."""
        if self._profile_path is not None:
            return self._profile_path.stem or "default"
        return "default"

    def _default_log_file_path(self, kind: str = "app") -> Path:
        import re

        slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", self._profile_name()).strip("._") or "default"
        suffix = "journal.log" if kind == "app" else "rsync.log"
        return self._log_directory() / f"{slug}-{suffix}"

    def _update_log_paths(self) -> None:
        """App and rsync logs are kept separately, one pair per profile."""
        app_path = self._default_log_file_path("app")
        rsync_path = self._default_log_file_path("rsync")
        if app_path == self._log_file_path and rsync_path == self._rsync_log_path:
            return
        self._flush_log()
        self._close_session_log()
        self._close_rsync_log()
        self._log_file_path = app_path
        self._rsync_log_path = rsync_path
        self._log_size_warned = False
        self._refresh_journal_header()

    def _restore_logging_settings(self) -> None:
        settings = app_settings()
        self._log_file_enabled = settings.value("logging/enabled", True, type=bool)
        self._log_size_warning_mb = settings.value(
            "logging/size_warning_mb", 1024, type=int
        )
        try:
            set_rsync_program(settings.value("advanced/rsync_program", "rsync", type=str))
        except ValueError:
            set_rsync_program("rsync")
        self._update_log_paths()
        self.log_file_checkbox.blockSignals(True)
        self.log_file_checkbox.setChecked(self._log_file_enabled)
        self.log_file_checkbox.blockSignals(False)
        self._update_logging_controls()

    def _logging_settings_changed(self, _checked: bool | None = None, *, save: bool = True) -> None:
        self._flush_log()
        self._close_session_log()
        self._log_file_enabled = self.log_file_checkbox.isChecked()
        self._update_log_paths()
        self._update_logging_controls()
        self._refresh_journal_header()
        if save:
            settings = app_settings()
            settings.setValue("logging/enabled", self._log_file_enabled)
            settings.sync()

    def _update_logging_controls(self) -> None:
        self._update_external_open_states()

    @staticmethod
    def _app_identity() -> str:
        from qpy_rsync.gui.about import app_identity

        return app_identity()

    def _open_log(self, path: Path, handle):
        if handle is not None:
            return handle
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = path.open("a", encoding="utf-8")
        handle.write(
            f"\n===== qpy-rsync session {datetime.now().astimezone().isoformat()} "
            f"[{self._app_identity()}] =====\n"
        )
        handle.flush()
        return handle

    def _open_session_log(self):
        self._log_handle = self._open_log(self._log_file_path, self._log_handle)
        self._log_initialized = True
        return self._log_handle

    def _open_rsync_log(self):
        self._rsync_log_handle = self._open_log(
            self._rsync_log_path, self._rsync_log_handle
        )
        return self._rsync_log_handle

    @staticmethod
    def _close_handle(handle):
        if handle is not None:
            try:
                handle.flush()
            finally:
                handle.close()

    def _close_session_log(self) -> None:
        self._close_handle(self._log_handle)
        self._log_handle = None
        self._log_initialized = False

    def _close_rsync_log(self) -> None:
        self._flush_rsync_pending()
        self._close_handle(self._rsync_log_handle)
        self._rsync_log_handle = None

    def _write_session_log(self, text: str, *, rsync: bool = False) -> None:
        if not self._log_file_enabled:
            return
        handle = self._open_rsync_log() if rsync else self._open_session_log()
        timestamp = datetime.now().astimezone().isoformat(timespec="milliseconds")
        if rsync:
            # One start header per rsync run; the raw lines stay exactly as
            # rsync printed them (Qt ADR-015).
            if not self._rsync_header_written:
                label = self._rsync_run_label or "rsync"
                handle.write(f"[qt-rsync:{label}:start] {timestamp}\n")
                self._rsync_header_written = True
                self._last_rsync_label = self._rsync_run_label
            for line in text.splitlines() or [""]:
                handle.write(f"{line}\n")
        else:
            for line in text.splitlines() or [""]:
                handle.write(f"{timestamp} {line}\n")
        # Buffered writes avoid one fsync (and one open/close) per rsync line.
        handle.flush()
        if not rsync:
            self._check_log_size()

    def _check_log_size(self) -> None:
        if self._log_size_warned or self._log_size_warning_mb <= 0:
            return

        def size_of(path: Path) -> int:
            try:
                return path.stat().st_size
            except OSError:
                return 0

        journal = size_of(self._log_file_path)
        rsync = size_of(self._rsync_log_path)
        limit = self._log_size_warning_mb * 1024 * 1024
        if journal + rsync < limit:
            return
        self._log_size_warned = True
        self._append_log(
            f"The logs reached {self._log_size_warning_mb} MB in total "
            f"(journal {format_size_journal(journal)}, rsync log {format_size_journal(rsync)}). "
            "Old entries can be removed with the Log button's context menu "
            "entry \"Clear Log\".",
            severity="logsize",
        )

    @staticmethod
    def _browse_start_directory(value: str) -> str:
        text = value.strip()
        try:
            endpoint = parse_endpoint(text)
        except ValueError:
            endpoint = None
        if endpoint is not None and endpoint.kind is EndpointKind.SSH:
            return str(Path.home())
        candidate = Path(text or Path.home()).expanduser()
        while not candidate.exists() and candidate != candidate.parent:
            candidate = candidate.parent
        if candidate.exists() and candidate.is_file():
            candidate = candidate.parent
        return str(candidate if candidate.exists() else Path.home())

    def _browse(self, edit: QLineEdit) -> None:
        selected = QFileDialog.getExistingDirectory(self, "Select directory", self._browse_start_directory(edit.text()))
        if selected:
            edit.setText(selected + "/")

    def _browse_backup(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            "Select backup directory",
            self._browse_start_directory(self.backup_edit.text()),
        )
        if selected:
            self.backup_edit.setText(selected)
            self._backup_changed()

    def _update_backup_controls(self) -> None:
        enabled = self.enable_backup.isChecked()
        self.backup_edit.setEnabled(enabled)
        try:
            destination = parse_endpoint(self.destination_edit.text())
            local = destination.kind is EndpointKind.LOCAL
        except ValueError:
            local = False
        self.backup_browse.setEnabled(enabled and local)
        if enabled:
            try:
                self._update_nested_protection_ui(self._profile())
            except (TypeError, ValueError):
                self.protect_backup.setEnabled(False)
        else:
            self.protect_backup.setEnabled(False)
            self.protect_backup.setToolTip(
                "Enable backups to configure nested backup protection."
            )

    def _update_backup_browse_state(self) -> None:
        self._update_backup_controls()

    def _endpoint_text_changed(self) -> None:
        if not getattr(self, "_suppress_location_stale", False):
            self._reset_fuzzy_tree_cache()
        self._update_backup_browse_state()
        self._update_open_button_states()
        self._refresh_profile_marker()
        self._on_location_changed()

    def _set_location_baseline(self) -> None:
        """Remember the locations that the current comparison describes."""
        self._location_baseline = (
            self.source_edit.text(),
            self.destination_edit.text(),
        )
        self._location_stale = False
        self._location_saved_state = None
        self._set_locations_stale(False)

    def _save_location_state(self) -> None:
        plan = self._current_plan
        self._location_saved_state = {
            "stale": self.comparison.model.stale,
            "verify_state": self._verify_state,
            "plan": plan,
            "validated": self._validated_plan,
            "verified": self._verified_plan,
            "summary": self._last_plan_summary,
            "plan_stale": self._plan_stale,
            "included": plan.summary.included if plan is not None else 0,
            "gate": self._execution_gate.state,
            "preserve": self.preserve_button.isChecked(),
            "preserve_setting": self._preserve_decisions,
            "status": self.status_edit.text(),
        }

    def _restore_location_state(self) -> None:
        state = self._location_saved_state or {}
        stale = bool(state.get("stale", False))
        self.comparison.set_stale(stale)
        self._current_plan = state.get("plan")  # type: ignore[assignment]
        self._validated_plan = state.get("validated")  # type: ignore[assignment]
        self._verified_plan = state.get("verified")  # type: ignore[assignment]
        self._last_plan_summary = state.get("summary")  # type: ignore[assignment]
        self._plan_stale = bool(state.get("plan_stale", False))
        included = int(state.get("included", 0) or 0)
        gate = state.get("gate")
        self._execution_gate.comparison_ready(included=included)
        if gate is ExecutionGateState.VERIFIED and included > 0:
            self._execution_gate.verification_started()
            self._execution_gate.verification_succeeded()
        self.synchronize_button.setEnabled(
            bool(self._current_plan is not None and included > 0)
        )
        self.validate_plan_button.setEnabled(self._current_plan is not None)
        self._set_verify_state(str(state.get("verify_state", "idle")))
        preserve = bool(
            state.get("preserve", getattr(self, "_preserve_decisions", True))
        )
        self._set_preserve_checked(preserve)
        self._preserve_decisions = bool(
            state.get("preserve_setting", preserve)
        )
        self.comparison.model.preserve_decisions = self._preserve_decisions
        status = str(state.get("status", ""))
        if status:
            self._set_state(status)
        else:
            self._update_startup_status()
        self._location_saved_state = None

    def _on_location_changed(self, *, message: str | None = None) -> None:
        """Track edits of Source/Destination against the compared locations."""
        if self._suppress_location_stale or not self.comparison.model.changes:
            return
        current = (self.source_edit.text(), self.destination_edit.text())
        if self._location_baseline is None:
            self._set_location_baseline()
            return
        if current == self._location_baseline:
            if not self._location_stale:
                return
            self._location_stale = False
            self._restore_location_state()
            self._set_locations_stale(False)
            text = "Locations restored; comparison state retained."
            self._set_progress_status(text)
            self._set_status(text)
            return
        if self._location_stale:
            return
        self._save_location_state()
        self._location_stale = True
        self.comparison.set_stale(True)
        self._invalidate_plan_context()
        self._set_locations_stale(True)
        self._set_state(_STALE_STATE_TEXT, "stale")
        text = message or (
            "Stale comparison: locations changed. Compare again to refresh results."
        )
        self._set_status(text, "warning")

    def _swap_endpoints(self) -> None:
        source = self.source_edit.text()
        self.source_edit.blockSignals(True)
        self.destination_edit.blockSignals(True)
        self.source_edit.setText(self.destination_edit.text())
        self.destination_edit.setText(source)
        self.source_edit.blockSignals(False)
        self.destination_edit.blockSignals(False)
        self._reset_fuzzy_tree_cache()
        self._save_recent_profile()
        self._update_backup_browse_state()
        self._update_backup_status()
        if self.comparison.model.changes:
            self._on_location_changed(
                message=(
                    "Source and Destination were swapped. The disabled "
                    "comparison uses the old direction; click Compare to refresh."
                )
            )
        else:
            self._update_startup_status()
        self._update_command_preview()

    def _set_locations_stale(self, stale: bool) -> None:
        style = "color: #EA580C;" if stale else ""
        self.source_edit.setStyleSheet(style)
        self.destination_edit.setStyleSheet(style)

    def _apply_status_style(self, color: str) -> None:
        style = "background-color: palette(window); border: none; padding: 0px 2px;"
        if color:
            style += f" color: {color};"
        self.status_edit.setStyleSheet(style)

    @staticmethod
    def _progress_bar_width(window_width: int) -> int:
        return max(80, window_width * 15 // 100)

    def _set_progress_status(self, text: str) -> None:
        """Show transient progress in the status label, never in the journal."""
        self.status_edit.setText(text.replace("\n", " "))
        self.status_edit.setToolTip(text)
        self.status_edit.setCursorPosition(0)

    def _play_completion_sound(self, kind: str) -> None:
        """Play the completion sound when the user asked for it."""
        if not getattr(self, "_sound_enabled", False):
            return
        try:
            play_completion_sound(kind)
        except Exception:  # noqa: BLE001 - a sound must never break the sync
            pass

    def _preserve_tooltip(self) -> str:
        if self.preserve_button.isChecked():
            return (
                "Preserve decisions: ON\n"
                "When on, manual include and exclude decisions survive the "
                "next comparison, even when the reported change of an item "
                "changed.\n"
                "When off, Compare starts fresh and asks for confirmation "
                "before discarding the decisions.\n\n"
                "Green check: on.\n"
                "Blue badge: earlier decisions were carried into the current "
                "comparison."
            )
        if self.comparison.model.stale:
            return (
                "Preserve decisions: OFF (forced by a stale comparison)\n"
                "The locations, profile or filters changed, so the app turned "
                "preservation off to avoid applying old decisions to a "
                "different job.\n"
                "Click to keep the decisions anyway on the next Compare."
            )
        return (
            "Preserve decisions: OFF\n"
            "When on, manual include and exclude decisions survive the next "
            "comparison, even when the reported change of an item changed.\n"
            "When off, Compare starts fresh and asks for confirmation before "
            "discarding the decisions.\n\n"
            "Green check: on.\n"
            "Blue badge: earlier decisions were carried into the current "
            "comparison."
        )

    def _update_preserve_button(self) -> None:
        """Show the state with the same badge style as the other buttons."""
        on = self.preserve_button.isChecked()
        forced_off = not on and self.comparison.model.stale
        self.preserve_button.setIcon(
            preserve_icon(
                on=on,
                present=bool(getattr(self, "_decisions_preserved", False)),
                warning=forced_off,
            )
        )
        self.preserve_button.setToolTip(self._preserve_tooltip())

    def _update_inventory_button(self) -> None:
        """Refresh the Inventory toggle's check and loaded indicators."""
        button = getattr(self, "inventory_after_compare_button", None)
        if button is None:
            return
        button.setIcon(
            inventory_toggle_icon(
                on=button.isChecked(),
                present=bool(getattr(self, "_unchanged_loaded", False)),
            )
        )

    def _set_preserve_checked(self, checked: bool) -> None:
        self.preserve_button.blockSignals(True)
        self.preserve_button.setChecked(checked)
        self.preserve_button.blockSignals(False)
        self._update_preserve_button()

    def _preserve_toggled(self, enabled: bool) -> None:
        # A manual click overrides the automatic stale-state handling.
        self._preserve_before_force = None
        self._preserve_decisions = bool(enabled)
        self.comparison.model.preserve_decisions = self._preserve_decisions
        self._update_preserve_button()
        settings = app_settings()
        settings.setValue("decisions/preserve", self._preserve_decisions)
        settings.sync()
        self._append_log(
            "Decision preservation "
            + ("enabled" if self._preserve_decisions else "disabled")
            + "."
        )

    def _prepare_decision_preservation(self, profile: SyncProfile) -> None:
        """Decide whether this comparison may keep the existing decisions.

        A different location or a changed filter set means the decisions
        describe a different job, so they are reset even when the toolbar
        toggle is on. Those are rational, logged exceptions rather than
        software failures.
        """
        locations = (profile.source.rsync_operand(), profile.destination.rsync_operand())
        reason = ""
        if (
            self._last_compare_locations is not None
            and locations != self._last_compare_locations
        ):
            reason = "Source or Destination changed"
        elif self._last_compare_filters and self._filters_text != self._last_compare_filters:
            reason = "filter rules changed"
        # A deliberately re-checked box overrides the automatic exception.
        forced = bool(reason) and self.preserve_button.isChecked()
        self._preserve_for_compare = self._preserve_decisions and (
            not reason or forced
        )
        self._preserve_reason = "" if forced else reason
        if forced:
            self._append_log(
                f"Keeping decisions although {reason}, as requested."
            )
        self._next_compare_locations = locations
        self._next_compare_filters = self._filters_text

    def _update_conflict_ui(self) -> None:
        """Show conflict review controls only for the opt-in detection."""
        enabled = bool(self._detect_inherited_conflicts)
        self.comparison.model.conflicts_visible = enabled
        self.action_filters.conflicts_box.setVisible(enabled)
        if not enabled:
            self.action_filters.conflicts_box.setChecked(False)

    def _update_verification_visibility(self) -> None:
        """Keep Verify out of the toolbar/menu; it lives in the sync dialog.

        ``_verification_enabled`` now means verification is *required*
        before synchronizing (Qt semantics); the dialog reads it when it
        opens. The legacy toolbar button/action stay hidden for state
        compatibility.
        """
        button = getattr(self, "validate_plan_button", None)
        if button is not None:
            button.setVisible(False)
        action = getattr(self, "verify_action", None)
        if action is not None:
            action.setVisible(False)
            action.setEnabled(False)

    def _update_decision_actions(self) -> None:
        """Enable the history actions from the decision model's state."""
        history = self.comparison.model.decision_history
        self.undo_decision_action.setEnabled(history.can_undo)
        bar = getattr(self, "action_filters", None)
        if bar is not None:
            bar.set_undo_enabled(history.can_undo)
        self.redo_decision_action.setEnabled(history.can_redo)
        self.reset_decisions_action.setEnabled(
            self.comparison.model.decisions.has_explicit()
        )

    def _update_stale_indicators(self, stale: bool) -> None:
        """Use the same three-state badge as the filter and profile buttons."""
        fresh = bool(self.comparison.model.changes) and not stale
        self.compare_button.setIcon(compare_icon(info=fresh, warning=stale))
        self._update_preserve_button()
        # A stale comparison means the locations, profile or filters changed.
        # Preserving decisions across it would silently apply old choices to
        # a different job, so it turns preservation off and lights the button
        # indicator. The button stays clickable: the user may check it again
        # to force preservation despite the changed locations or filters.
        # Synchronization marks the comparison stale until the user compares
        # again; that is not a profile/location change, so it must not turn
        # Preserve Decisions off.
        sync_in_progress = (
            getattr(self, "_execution_gate", None) is not None
            and self._execution_gate.state is ExecutionGateState.EXECUTING
        ) or bool(getattr(self, "_cancel_requested", False)) or bool(
            getattr(self, "_sync_generated_stale", False)
        ) or bool(getattr(self, "_mode_generated_stale", False))
        if stale and self.preserve_button.isChecked() and not sync_in_progress:
            # Remember the user's setting so a fresh comparison can restore it.
            self._preserve_before_force = True
            self._set_preserve_checked(False)
            self._preserve_decisions = False
            self.comparison.model.preserve_decisions = False
            self._append_log(
                "Preserve decisions turned off: the comparison is stale "
                "because the locations, profile or filters changed. Check it "
                "again before Compare to keep decisions intentionally."
            )
        plan_warning = stale or self._plan_stale
        self.validate_plan_button.setIcon(
            verify_icon(
                info=self._verify_state == "verified" and not plan_warning,
                warning=plan_warning,
            )
        )
        if stale:
            self.compare_button.setToolTip(
                "STALE: this comparison no longer matches the current profile.\n"
                "Click Compare (F5) to refresh it."
            )
            self.validate_plan_button.setToolTip(
                "Compare again before Verify Decisions can run."
            )
            current = self.status_edit.text()
            if "stale" not in current.casefold():
                self._set_state(_STALE_STATE_TEXT, "stale")
            self.state_label.setStyleSheet("color: #EA580C; font-weight: bold;")
        else:
            self.compare_button.setToolTip(_COMPARE_TOOLTIP)
            self._set_verify_state(self._verify_state)
            self.state_label.setStyleSheet("")
            if self.status_edit.text() == _STALE_STATE_TEXT:
                self._update_startup_status()

    def _set_state(self, text: str, severity: str = "info") -> None:
        """Update the current operation state shown in the status bar."""
        severity = severity.lower()
        colors = {
            "warning": "#0891B2",
            "logsize": "#EA580C",
            "stale": "#EA580C",
            "error": "#B91C1C",
            "success": "#15803D",
        }
        comparison = getattr(self, "comparison", None)
        if (
            comparison is not None
            and comparison.model.stale
            and text in {"", "Ready for compare"}
        ):
            text, severity = _STALE_STATE_TEXT, "stale"
        self.status_edit.setToolTip(text)
        self._apply_status_style(colors.get(severity, ""))
        self.status_edit.setText(text.replace("\n", " "))
        # The "State:" label is orange only while the comparison is stale.
        if severity != "stale":
            self.state_label.setStyleSheet("")

    def _set_status(self, text: str, severity: str = "info") -> None:
        """Write a message to the journal; warnings do not replace the state."""
        severity = severity.lower()
        journal_text = text
        for prefix in ("Warning: ", "Error: "):
            if journal_text.startswith(prefix):
                journal_text = journal_text[len(prefix):]
                break
        self._append_log(journal_text, severity=severity)

    def _set_backup_message(self, text: str, severity: str = "info") -> None:
        if severity == "info" and text.startswith("Backups are disabled"):
            return
        shortened = text.replace("Backups are disabled.", "").strip()
        if not shortened:
            return
        key = (shortened, severity)
        if key == self._last_backup_message:
            return
        self._last_backup_message = key
        self._set_status(shortened, severity if severity != "success" else "info")

    def _update_nested_protection_ui(self, profile: SyncProfile) -> None:
        resolved = resolve_backup(profile)
        nested = bool(resolved and (resolved.nested_in_source or resolved.nested_in_destination))
        self.protect_backup.blockSignals(True)
        if not nested:
            self.protect_backup.setChecked(True)
        self.protect_backup.setEnabled(nested)
        self.protect_backup.blockSignals(False)
        self.protect_backup.setToolTip(
            "Exclude the nested backup directory from synchronization and protect it from deletion."
            if nested
            else "Protection is only needed when the backup directory is inside Source or Destination."
        )

    def _profile(self) -> SyncProfile:
        # Identity (name/id/description) is not editable in the UI; carry
        # it over from the loaded profile like qt-rsync instead of minting
        # a fresh UUID and the literal name "default" on every save. The
        # displayed name always follows the file name, as the log naming
        # already does.
        identity = getattr(self, "_baseline_profile", None) or getattr(
            self, "_active_profile", None
        )
        profile_path = getattr(self, "_profile_path", None)
        if profile_path is not None:
            name = profile_path.stem or "default"
        elif identity is not None and identity.name:
            name = identity.name
        else:
            name = "default"
        identity_fields: dict[str, object] = {}
        if identity is not None:
            if identity.profile_id:
                identity_fields["profile_id"] = identity.profile_id
            if identity.description:
                identity_fields["description"] = identity.description
        return SyncProfile(
            name=name,
            **identity_fields,
            source=parse_endpoint(self.source_edit.text()),
            destination=parse_endpoint(self.destination_edit.text()),
            filters=list(self._filters),
            filter_text=self._filters_text,
            backup=BackupOptions(
                directory=self.backup_edit.text().strip(),
                protect_nested=self.protect_backup.isChecked(),
                enabled=self.enable_backup.isChecked()
                and bool(self.backup_edit.text().strip()),
            ),
            transfer=TransferOptions(
                **{
                    **asdict(self._profile_transfer),
                    "sync_mode": SyncMode(self.sync_mode.currentData()),
                    "delete_timing": DeleteTiming(
                        self._profile_transfer.delete_timing
                    ),
                }
            ),
            preservation=PreservationOptions(**asdict(self._profile_preservation)),
            conflict_policy=self._profile_conflict,
            inventory_after_compare=self.inventory_after_compare_button.isChecked(),
        )

    def _cycle_sync_mode(self) -> None:
        """Move to the next synchronization method."""
        count = self.sync_mode.count()
        if count:
            self.sync_mode.setCurrentIndex((self.sync_mode.currentIndex() + 1) % count)

    def _sync_mode_changed(self) -> None:
        mode = self.sync_mode.currentData()
        if self.comparison.model.changes:
            # A sync mode change invalidates the comparison, but it is not a
            # location/profile change. Preserve Decisions must stay checked.
            self._mode_generated_stale = True
            try:
                self.comparison.set_stale(True)
            finally:
                self._mode_generated_stale = False
            self._invalidate_plan_context()
            self._set_status(
                "Synchronization mode changed. The visible comparison is out of date; click Compare to refresh.",
                "error" if mode is SyncMode.MIRROR else "warning",
            )
        elif mode is SyncMode.MIRROR:
            self._set_status(
                "Mirror can delete items that exist only in Destination. Click Compare and review deletions.",
                "error",
            )
        self._update_command_preview()
        self._refresh_profile_marker()

    def _edit_filters(self) -> None:
        self._edit_profile("filters")

    def _edit_profile(self, section: str = "options") -> None:
        from .profile_editor import ProfileEditorDialog

        dialog = ProfileEditorDialog(self._profile(), self, section)
        if section == "filters" and hasattr(dialog, "filter_widget"):
            from PySide6.QtWidgets import QLabel

            note = QLabel(_FILTER_STORE_HINT, dialog.filter_widget)
            note.setWordWrap(True)
            note.setObjectName("filter-storage-note")
            layout = dialog.filter_widget.layout()
            if layout is not None:
                layout.insertWidget(0, note)
        if not dialog.exec():
            return
        updated = dialog.profile()
        previous = self._profile()
        compare_changed = profile_fingerprint(previous) != profile_fingerprint(updated)
        if (
            previous.transfer.fuzzy_tree != updated.transfer.fuzzy_tree
            or previous.transfer.fuzzy_tree_link
            != updated.transfer.fuzzy_tree_link
            or previous.transfer.whole_file_mode != updated.transfer.whole_file_mode
        ):
            self._reset_fuzzy_tree_cache()
        self._profile_transfer = deepcopy(updated.transfer)
        self._profile_preservation = deepcopy(updated.preservation)
        self._profile_conflict = updated.conflict_policy
        self.inventory_after_compare_button.blockSignals(True)
        self.inventory_after_compare_button.setChecked(updated.inventory_after_compare)
        self.inventory_after_compare_button.blockSignals(False)
        self._update_inventory_button()
        self.backup_edit.setText(updated.backup.directory)
        self.protect_backup.setChecked(updated.backup.protect_nested)
        self.enable_backup.setChecked(updated.backup.enabled_flag)
        self._backup_changed()
        index = self.sync_mode.findData(updated.transfer.sync_mode)
        if index >= 0:
            self.sync_mode.setCurrentIndex(index)
        if updated.filter_text != self._filters_text:
            self._filters_text = updated.filter_text
            self._filters = filter_text_to_rules(self._filters_text)
            self._update_filter_summary(stale=True)
            self.comparison.set_stale(True)
            self._invalidate_plan_context()
            self._set_state(
                "Stale comparison: filter rules changed. Compare again to refresh results.",
                "stale",
            )
        elif compare_changed and self.comparison.model.changes:
            self.comparison.set_stale(True)
            self._invalidate_plan_context()
            self._set_state(_STALE_STATE_TEXT, "stale")
            self._set_status(
                "Profile options changed. Compare again to refresh results.",
                "warning",
            )
        self._refresh_profile_marker()

    def _configure_open_button_menu(self, button: QToolButton, section: str) -> None:
        """Give Backup/Log a button-owned menu opened by left or right click.

        A QMenu owned by the button (with InstantPopup) lets clicking the
        other button close this menu and open the right one, instead of
        accidentally triggering an action in the menu that is already open.
        """
        menu = _KeyedMenu(button) if section == "logging" else QMenu(button)
        menu.setToolTipsVisible(True)

        def add_action(text: str, key: str | None = None):
            if key is not None and section == "logging":
                return menu.add_keyed_action(text, key)
            return menu.addAction(text)

        if section == "logging":
            open_label = "Open journal log"
            first_slot = self._open_log_file
        else:
            open_label = "Open the backup directory"
            first_slot = self._open_backup_directory
        open_action = add_action(open_label, "O")
        open_action.triggered.connect(first_slot)
        open_rsync_action = None
        clear_action = None
        view_journal_action = None
        view_rsync_action = None
        if section == "logging":
            open_rsync_action = add_action("Open rsync log", "R")
            open_rsync_action.setToolTip(
                "Open <profile>-rsync.log with the default text viewer. "
                "Requires Enable logging and Log raw rsync output in "
                "Settings > Logging; --no-log-file disables it for the launch."
            )
            open_rsync_action.triggered.connect(self._open_rsync_log_file)
            menu.aboutToShow.connect(
                lambda _a=open_rsync_action: _a.setEnabled(
                    bool(self._log_file_enabled and self._rsync_output_logging)
                )
            )
            view_journal_action = add_action("View journal log", "J")
            view_journal_action.setToolTip(
                "Open the session journal in the built-in log viewer."
            )
            view_journal_action.triggered.connect(self._view_journal_log)
            view_rsync_action = add_action("View rsync log", "V")
            view_rsync_action.setToolTip(
                "Open the raw rsync log in the built-in log viewer."
            )
            view_rsync_action.triggered.connect(self._view_rsync_log)
            def _refresh_view_actions(
                _j=view_journal_action, _r=view_rsync_action
            ) -> None:
                busy = self.live_output_uses_log_viewer()
                busy_tip = (
                    "Unavailable while live output is using the log viewer."
                )
                _j.setEnabled(
                    not busy and self._log_file_path.exists()
                )
                _r.setEnabled(
                    not busy and self._rsync_log_path.exists()
                )
                _j.setToolTip(
                    busy_tip
                    if busy
                    else "Open the session journal in the built-in log viewer."
                )
                _r.setToolTip(
                    busy_tip
                    if busy
                    else "Open the raw rsync log in the built-in log viewer."
                )

            menu.aboutToShow.connect(_refresh_view_actions)
            menu.addSeparator()
            clear_action = add_action("Clear logs...", "C")
            clear_action.setToolTip(
                "Clear the journal, the raw rsync log, or both. The dialog "
                "shows both sizes; clearing stays available after logging "
                "is disabled."
            )
            clear_action.triggered.connect(self._confirm_and_clear_log)
            menu.addSeparator()
        configure_action = add_action(
            "Logging settings..." if section == "logging" else "Backup settings...",
            "S",
        )
        configure_action.triggered.connect(
            lambda _checked=False, s=section: (
                self._edit_profile("backup")
                if s == "backup"
                else self._edit_settings(s)
            )
        )
        button.setMenu(menu)
        button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        button.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        if section == "logging":
            self.log_menu = menu
            self.log_open_action = open_action
            self.log_open_rsync_action = open_rsync_action
            self.log_clear_action = clear_action
            self.log_configure_action = configure_action
            self.log_view_journal_action = view_journal_action
            self.log_view_rsync_action = view_rsync_action
        else:
            self.backup_menu = menu
            self.backup_open_action = open_action
            self.backup_configure_action = configure_action

    def _clear_logs_dialog(
        self, rsync_only: bool = False
    ) -> tuple[bool, bool] | None:
        """Choose the journal and/or raw rsync log to clear (Qt parity)."""
        from PySide6.QtWidgets import QCheckBox, QDialog, QDialogButtonBox, QLabel, QVBoxLayout

        def size_of(path: Path) -> int:
            try:
                return path.stat().st_size
            except OSError:
                return 0

        dialog = QDialog(self)
        apply_close_only_hints(dialog)
        dialog.setWindowTitle("Clear Logs")
        apply_saved_dialog_size(dialog, "clear-logs")
        dialog.setObjectName("clear-logs-dialog")
        layout = QVBoxLayout(dialog)
        note = QLabel("Choose the logs to clear. This cannot be undone.", dialog)
        note.setWordWrap(True)
        layout.addWidget(note)
        journal_box = QCheckBox(
            f"Session journal ({format_size(size_of(self._log_file_path))})",
            dialog,
        )
        journal_box.setObjectName("clear-journal-checkbox")
        journal_box.setChecked(not rsync_only)
        rsync_box = QCheckBox(
            f"Raw rsync log ({format_size(size_of(self._rsync_log_path))})",
            dialog,
        )
        rsync_box.setObjectName("clear-rsync-checkbox")
        rsync_box.setChecked(True)
        layout.addWidget(journal_box)
        layout.addWidget(rsync_box)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            dialog,
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return journal_box.isChecked(), rsync_box.isChecked()

    def _confirm_and_clear_log(self, rsync_only: bool = False) -> None:
        choices = self._clear_logs_dialog(rsync_only=rsync_only)
        if choices is None:
            return
        journal, rsync = choices
        self._clear_log(journal=journal, rsync=rsync)

    def _clear_log(
        self, *, journal: bool = True, rsync: bool = True
    ) -> None:
        """Empty the selected log files and keep logging."""
        cleared_paths: list[Path] = []
        try:
            if journal:
                self._close_session_log()
                self._log_file_path.parent.mkdir(parents=True, exist_ok=True)
                self._log_file_path.write_text("", encoding="utf-8")
                cleared_paths.append(self._log_file_path)
            if rsync:
                self._close_rsync_log()
                self._rsync_log_path.parent.mkdir(parents=True, exist_ok=True)
                self._rsync_log_path.write_text("", encoding="utf-8")
                cleared_paths.append(self._rsync_log_path)
        except OSError as exc:
            self._set_status(f"Could not clear the log files: {exc}", "error")
            return
        self._log_size_warned = False
        cleared: list[str] = []
        if journal:
            self._last_rsync_label = ""
            self._rsync_header_written = False
            name = self._profile_path.stem if self._profile_path else "none"
            self._write_session_log(
                f"Journal cleared — profile: {name}, "
                f"program: {current_rsync_program()}, {self._app_identity()}"
            )
            self._append_log(
                "Log files cleared: "
                + ", ".join(str(path) for path in cleared_paths),
                severity="info",
            )
            self._report_rsync_program()
            cleared.append("journal")
        if rsync:
            self._last_rsync_label = ""
            self._rsync_header_written = False
            cleared.append("rsync log")
        self._set_status(
            f"Cleared: {', '.join(cleared)}." if cleared else "No logs cleared."
        )

    def _ensure_embedded_log_window(self):
        if self._embedded_log_window is None:
            from .output_window import RsyncOutputWindow

            viewer = RsyncOutputWindow(self.comparison_stack, embedded=True)
            viewer.set_action_colours()
            viewer.closed.connect(self._restore_comparison_from_log)
            viewer.search_state_changed.connect(self._sync_search_ui_from_viewer)
            self.comparison_stack.addWidget(viewer)
            self._embedded_log_window = viewer
        return self._embedded_log_window

    def _show_embedded_log_window(self):
        viewer = self._ensure_embedded_log_window()
        self._log_replaces_comparison = True
        self.comparison_stack.setCurrentWidget(viewer)
        viewer.show()
        self.comparison.search_edit.setPlaceholderText("Search the log...")
        return viewer

    def _comparison_page(self):
        """The stack page holding the active comparison panes."""
        view = getattr(self, "_hybrid_view", None)
        return view.widget if view is not None else self.comparison

    def _restore_comparison_from_log(self) -> None:
        if getattr(self, "comparison_stack", None) is None:
            return
        self._log_replaces_comparison = False
        self.comparison_stack.setCurrentWidget(self._comparison_page())
        self.comparison.search_edit.setPlaceholderText("Search the list...")
        self.comparison._run_search(jump=False)

    def log_docked(self) -> bool:
        return (
            getattr(self, "_log_replaces_comparison", False)
            and getattr(self, "comparison_stack", None) is not None
            and getattr(self, "_embedded_log_window", None) is not None
            and self.comparison_stack.currentWidget()
            is self._embedded_log_window
        )

    def _advise_inspect_comparison_behind_log(self, action: str) -> None:
        """Tell the user a finished action is hidden behind the log viewer.

        The comparison was rebuilt while the docked viewer replaced it, so
        nothing on screen shows the result. Journal it in bold yellow and
        keep keyboard focus on the viewer, whose Esc closes it.
        """
        if not self.log_docked():
            return
        self._append_log(
            f"{action} finished behind the log viewer: close the log "
            "viewer to inspect the comparison view.",
            severity="attention",
        )
        viewer = self._embedded_log_window
        if viewer is not None and viewer.isVisible():
            if viewer.window() is not None:
                viewer.window().activateWindow()
            viewer.view.setFocus(Qt.FocusReason.OtherFocusReason)

    def _sync_search_ui_from_viewer(self) -> None:
        if not self.log_docked():
            return
        viewer = self._embedded_log_window
        search = self.comparison.search_edit
        has_text = bool(search.text().strip())
        count = viewer.docked_search_count()
        self.comparison.search_status.setVisible(has_text)
        self.comparison.search_previous_button.setVisible(has_text and count > 0)
        self.comparison.search_next_button.setVisible(has_text and count > 0)
        if not has_text:
            self.comparison.search_status.clear()
            return
        self.comparison.search_status.setText(viewer.docked_search_status())

    def docked_search_refresh(self, text: str, *, jump: bool = True) -> None:
        viewer = getattr(self, "_embedded_log_window", None)
        if viewer is None:
            return
        viewer.set_docked_search_query(text)
        self._sync_search_ui_from_viewer()
        if jump and text.strip() and viewer.docked_search_count() > 0:
            viewer.step_docked_search(1, False)
            self._sync_search_ui_from_viewer()

    def docked_search_step(self, direction: int, focus_result: bool) -> None:
        viewer = getattr(self, "_embedded_log_window", None)
        if viewer is None:
            return
        if viewer.docked_search_count() == 0:
            viewer.set_docked_search_query(self.comparison.search_edit.text())
            if viewer.docked_search_count() == 0:
                self._sync_search_ui_from_viewer()
                return
        viewer.step_docked_search(direction, focus_result)
        self._sync_search_ui_from_viewer()

    def _set_legacy_python_views(self, python: bool) -> None:
        """Switch between the native and legacy Python comparison views.

        Shared by Settings > Advanced and the Layouts menu toggle; asks
        first, persists ``advanced/python_view``, and falls back to the
        Python view (with a warning) if the native extension cannot load.
        """
        python = bool(python)
        if python == self._legacy_python:
            return
        if python:
            detail = (
                "The legacy Python view is kept for compatibility. "
                "Switching to it requires rebuilding its model from "
                "scratch; on a large comparison this can take minutes "
                "and the UI will be busy while it runs. No data is "
                "lost: decisions and the plan stay in Python."
            )
        else:
            detail = (
                "Switch back to the native Qt comparison views? They "
                "are the default and keep rsync, decisions, plan and "
                "validation in Python while drawing the lists and "
                "overview natively. The change applies immediately."
            )
        answer = QMessageBox.question(
            self,
            "Switch comparison view?",
            detail + "\n\nSwitch now?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        settings = app_settings()
        if answer != QMessageBox.StandardButton.Yes:
            self._refresh_layout_button()
            return
        settings.setValue("advanced/python_view", python)
        settings.sync()
        self._legacy_python = python
        self._hybrid_enabled = not python
        if python:
            self._disable_hybrid_view()
        else:
            self._enable_hybrid_view()
            if self._hybrid_view is None:
                QMessageBox.warning(
                    self,
                    "Native views unavailable",
                    "The native comparison extension is not built or "
                    "could not be loaded. The Python view stays active.",
                )
                self._legacy_python = True
                self._hybrid_enabled = False
                settings.setValue("advanced/python_view", True)
                settings.sync()
        self._refresh_layout_button()

    def _set_log_instead_of_comparison(self, on: bool) -> None:
        self._log_instead_of_comparison = bool(on)
        if not on and self._log_replaces_comparison:
            self._restore_comparison_from_log()

    def _view_journal_log(self) -> None:
        self._show_log_viewer("journal log", self._log_file_path)

    def _view_rsync_log(self) -> None:
        self._show_log_viewer("rsync log", self._rsync_log_path)

    def live_output_uses_log_viewer(self) -> bool:
        # The docked live tail and a log-file viewer share one embedded
        # window; repurposing it mid-run would append live lines into the
        # opened log (Qt C45).
        return bool(
            getattr(self, "_live_output_requested", False)
            and getattr(self, "_log_instead_of_comparison", False)
            and getattr(self, "_live_output_window", None) is not None
            and getattr(self, "_embedded_log_window", None) is not None
            and self._live_output_window is self._embedded_log_window
        )

    def _show_log_viewer(self, title: str, path: object) -> None:
        from .output_window import RsyncOutputWindow

        if not Path(path).exists():
            self._set_status(f"The {title} log has no records yet.", "warning")
            return
        if self.live_output_uses_log_viewer():
            self._set_status(
                "Cannot open a log viewer while live output is active; "
                "finish or cancel the synchronization first.",
                "warning",
            )
            return
        rsync_logging_disabled = (
            title == "rsync log" and not self._rsync_output_logging
        )
        if self._log_instead_of_comparison:
            self._show_embedded_log_window()
            self._viewer_window = self._embedded_log_window
        else:
            if self._viewer_window is None or self._viewer_window.is_embedded():
                self._viewer_window = RsyncOutputWindow(self)
                self._viewer_window.set_action_colours()
        self._viewer_window.show_log_file(
            title, str(path), rsync_logging_disabled
        )
        if self.log_docked():
            self.docked_search_refresh(self.comparison.search_edit.text())

    def _open_rsync_log_file(self) -> None:
        if not (self._log_file_enabled and self._rsync_output_logging):
            self._set_status(
                "Raw rsync logging is disabled (Settings > Logging).", "warning"
            )
            return
        if not self._rsync_log_path.exists():
            self._set_status("The rsync log has no records yet.", "warning")
            return
        self._open_path(self._rsync_log_path, "rsync log")

    def _edit_settings(self, section: str = "general") -> None:
        """Open the settings dialog on the given section."""
        from .settings_dialog import SettingsDialog

        if isinstance(section, bool):
            section = "general"
        dialog = SettingsDialog(
            self,
            holder=self._config_holder,
            log_panel=self._log_panel,
            backup_panel=self._backup_panel,
            sound_enabled=self._sound_enabled,
            search_regex=self._search_regex,
            section=str(section),
            tools=self._external_tools,
            diff_tool=self._diff_tool,
            colours=self._action_colours,
            verification_enabled=self._verification_enabled,
            verification_rsync=self._verification_rsync,
            detect_inherited_conflicts=self._detect_inherited_conflicts,
            logging_enabled=self._log_file_enabled,
            rsync_output_logging=self._rsync_output_logging,
            rsync_log_compare=self._rsync_log_compare,
            rsync_log_metadata=self._rsync_log_metadata,
            rsync_log_synchronization=self._rsync_log_synchronization,
            rsync_log_verification=self._rsync_log_verification,
            metadata_two_pass=self._metadata_two_pass,
            inventory_preload=self._inventory_preload,
            python_view=self._legacy_python,
            timing_logging=self._timing_logging,
            size_warning_mb=self._log_size_warning_mb,
            rsync_program=current_rsync_program(),
        )
        # Apply the log and backup fields the dialog may have changed.
        accepted = dialog.exec()
        if accepted:
            self.log_file_checkbox.blockSignals(True)
            self.log_file_checkbox.setChecked(dialog.logging_enabled())
            self.log_file_checkbox.blockSignals(False)
            self._logging_settings_changed()
            self._backup_changed()
            enabled = dialog.sound_enabled()
            if enabled != self._sound_enabled:
                self._sound_enabled = enabled
                settings = app_settings()
                settings.setValue("sound/enabled", enabled)
                settings.sync()
            self._search_regex = dialog.search_regex()
            settings = app_settings()
            settings.setValue("search/regex", self._search_regex)
            self._verification_enabled = dialog.verification_enabled()
            self._verification_rsync = dialog.verification_rsync()
            settings.setValue("verification/enabled", self._verification_enabled)
            settings.setValue("verification/rsync", self._verification_rsync)
            self._update_verification_visibility()
            self._detect_inherited_conflicts = (
                dialog.detect_inherited_conflicts()
            )
            settings.setValue(
                "decisions/detect-inherited", self._detect_inherited_conflicts
            )
            self._rsync_output_logging = bool(
                self._log_file_enabled and dialog.rsync_output_logging()
            )
            self._rsync_log_compare = bool(
                self._rsync_output_logging and dialog.rsync_log_compare()
            )
            self._rsync_log_metadata = bool(
                self._rsync_output_logging and dialog.rsync_log_metadata()
            )
            self._rsync_log_synchronization = bool(
                self._rsync_output_logging
                and dialog.rsync_log_synchronization()
            )
            self._rsync_log_verification = bool(
                self._rsync_output_logging and dialog.rsync_log_verification()
            )
            settings.setValue("logging/rsync_output", self._rsync_output_logging)
            settings.setValue("logging/rsync_compare", self._rsync_log_compare)
            settings.setValue("logging/rsync_metadata", self._rsync_log_metadata)
            settings.setValue(
                "logging/rsync_synchronization",
                self._rsync_log_synchronization,
            )
            settings.setValue(
                "logging/rsync_verification", self._rsync_log_verification
            )
            self._timing_logging = dialog.timing_logging()
            settings.setValue("logging/timing", self._timing_logging)
            self._log_size_warning_mb = dialog.size_warning_mb()
            settings.setValue("logging/size_warning_mb", self._log_size_warning_mb)
            settings.setValue("sizes/binary", dialog.size_binary())
            settings.setValue("sizes/decimals", dialog.size_decimals())
            settings.setValue("sizes/max_length", dialog.size_max_length())
            settings.setValue("sizes/space", dialog.size_space())
            settings.setValue("sizes/italic_units", dialog.size_italic_units())
            apply_size_format_settings(settings)
            self._apply_size_format_to_views()
            try:
                set_rsync_program(dialog.rsync_program())
                clear_rsync_capability_cache()
                self._reset_fuzzy_tree_cache()
                settings.setValue("advanced/rsync_program", current_rsync_program())
            except ValueError as exc:
                self._set_status(str(exc), "error")
            set_debug_enabled(self._timing_logging or self._debug_for_launch)
            set_timing_enabled(self._timing_logging or self._debug_for_launch)
            if self._hybrid_view is not None:
                self._hybrid_view.set_profiling(self._timing_logging)
            self._metadata_two_pass = dialog.metadata_two_pass()
            self._inventory_preload = dialog.inventory_preload()
            settings.setValue(
                "advanced/dest_metadata_two_pass", self._metadata_two_pass
            )
            settings.setValue(
                "advanced/inventory_preload", self._inventory_preload
            )
            self._metadata_service.set_gather_option(
                "two_pass", self._metadata_two_pass
            )
            settings.sync()
            self._update_verification_visibility()
            self._update_conflict_ui()
            self._set_legacy_python_views(dialog.python_view())
            self._external_tools = dialog.external_tools()
            self._diff_tool = dialog.diff_tool()
            save_tools(self._external_tools)
            save_diff_tool(self._diff_tool)
            self.comparison.set_external_tools(self._external_tools)
            self.comparison.set_diff_tool(self._diff_tool)
            self._apply_action_colours(dialog.action_colours())
        # The panels return to their holder in any case.
        self._update_external_open_states()

    def _apply_size_format_to_views(self) -> None:
        """Repaint every displayed size after the size settings changed."""
        model = getattr(self.comparison, "model", None)
        if model is not None and hasattr(model, "action_colours_changed"):
            model.action_colours_changed()
        if self._hybrid_view is not None:
            self._hybrid_view.set_size_format_settings()
            self._hybrid_view.refresh()
        if hasattr(self.overview, "model"):
            self.overview.model.layoutChanged.emit()
        if self._overview_sync_enabled() and self._current_plan is not None:
            self._apply_overview_statistics(self._current_plan.summary)
        elif model is not None and hasattr(model, "visual_summary"):
            self._apply_overview_statistics(model.visual_summary())

    def _apply_action_colours(self, colours: dict[object, str | None]) -> None:
        """Use the colours of the actions and repaint the list."""
        self._action_colours = colours
        set_current_colours(colours)
        save_colours(colours)
        self.action_filters.refresh_icons()
        self.comparison.model.action_colours_changed()
        refresh_overview = getattr(self.overview, "refresh_action_colours", None)
        if refresh_overview is not None:
            refresh_overview()
        if self._hybrid_view is not None:
            self._hybrid_view.set_action_colours()
        if self._live_output_window is not None:
            self._live_output_window.set_action_colours()
        if self._viewer_window is not None:
            self._viewer_window.set_action_colours()
        if self._embedded_log_window is not None:
            self._embedded_log_window.set_action_colours()

    def _add_filter_phrase(self, label: str, path: object) -> None:
        """Add an rsync exclude rule produced by the context menu."""
        from qpy_rsync.core.enums import FilterRuleType
        from qpy_rsync.core.models import FilterRule

        if not isinstance(path, str):
            return
        pattern = label.strip()
        if not pattern:
            return
        if pattern in [line.strip() for line in self._filters_text.splitlines()]:
            self._append_log(f"Filter already present: {pattern}", severity="warning")
            return
        self._filters_text = self._filters_text.rstrip("\n")
        prefix = "\n" if self._filters_text else ""
        self._filters_text = f"{self._filters_text}{prefix}# Added from {path}\n{pattern}"
        self._filters = filter_text_to_rules(self._filters_text)
        self._update_filter_summary(stale=True)
        self.comparison.set_stale(True)
        self._invalidate_plan_context()
        self._set_state(
            f"Stale comparison: added the filter {pattern}. "
            "Compare again to refresh the results.",
            "stale",
        )
        self._append_log(f"Added rsync filter: {pattern}", severity="info")
        self._refresh_profile_marker()

    def _use_as_location(self, path: object) -> None:
        """Narrow both endpoints to a comparison folder.

        The dialog only asks for confirmation. The profile itself is not
        saved here; the status message reminds the user to Compare again and
        to Save or Save As once the new locations are right.
        """
        if not isinstance(path, str):
            return
        from PySide6.QtWidgets import QDialog

        from qpy_rsync.gui.use_as_location_dialog import UseAsLocationDialog

        relative = path.strip().strip("/")
        if not relative or relative == ".":
            return
        dialog = UseAsLocationDialog(
            relative, self.source_edit.text(), self.destination_edit.text(), self
        )
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return

        def joined(text: str) -> str:
            base = text.strip()
            while base.endswith("/"):
                base = base[:-1]
            return f"{base}/{relative}/"

        # Setting both edits at once avoids treating one side as an isolated
        # location change. parse_endpoint (called via _endpoint_text_changed)
        # keeps SSH and local semantics intact.
        self.source_edit.blockSignals(True)
        self.destination_edit.blockSignals(True)
        self.source_edit.setText(joined(self.source_edit.text()))
        self.destination_edit.setText(joined(self.destination_edit.text()))
        self.source_edit.blockSignals(False)
        self.destination_edit.blockSignals(False)
        self._endpoint_text_changed()

        if dialog.update_filters():
            self._filters_text = shorten_filter_text(self._filters_text, relative)
            self._filters = filter_text_to_rules(self._filters_text)
            self._update_filter_summary(stale=True)
            self._refresh_profile_marker()

        self.comparison.set_stale(True)
        self._set_locations_stale(True)
        self._invalidate_plan_context()
        self._update_command_preview()
        self._append_log(f"STATE stale (locations changed to {relative})")
        self._set_state(
            f"Stale comparison: locations changed to {relative}. "
            "Compare again, then Save or Save As to persist the profile.",
            "stale",
        )

    def _mark_delete_from_ui(self, path: object) -> None:
        """Add a sync-only delete decision for an item of the comparison."""
        if not isinstance(path, str):
            return
        model = self.comparison.model
        if model.mark_delete(path):
            self._append_log(
                f"Delete decision added for {path}. The item stays in the "
                "comparison; sync hides it on the source and removes the "
                "destination copy.",
                severity="info",
            )
            if self._hybrid_view is not None:
                self._sync_native_decisions()
        else:
            self._append_log(
                f"Cannot delete {path}: it has no copy on the destination.",
                severity="warning",
            )

    # ------------------------------------------------------------------ #
    # Profile management
    # ------------------------------------------------------------------ #
    @staticmethod
    def _same_profile(a, b) -> bool:
        if a is None or b is None:
            return False
        import json

        # Compare the serialized form so enums and their string values compare
        # equal, the way they are stored in a profile.
        left = json.loads(profile_to_json(a))
        right = json.loads(profile_to_json(b))
        for key in ("profile_id", "name"):
            left.pop(key, None)
            right.pop(key, None)
        return left == right

    def _profile_is_modified(self) -> bool:
        try:
            current = self._profile()
        except (TypeError, ValueError):
            return False
        baseline = getattr(self, "_baseline_profile", None)
        if self._same_profile(current, baseline):
            return False
        if baseline is not None:
            left = current.to_dict()
            right = baseline.to_dict()
            for key in ("profile_id", "name"):
                left.pop(key, None)
                right.pop(key, None)
            for key in left:
                if left[key] != right.get(key):
                    debug_timing(
                        "profile.modified_field",
                        field=key,
                        current=repr(left[key]),
                        baseline=repr(right.get(key)),
                    )
                    break
        return True

    def _journal_scroll_to(self, cursor: QTextCursor) -> None:
        block = cursor.block()
        rect = self.log.document().documentLayout().blockBoundingRect(block)
        self.log.setTextCursor(cursor)
        bar = self.log.verticalScrollBar()
        if bar is not None:
            bar.setValue(max(0, int(rect.top()) - 4))

    def _jump_journal_to_start(self) -> None:
        cursor = self.log.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Start)
        self.log.setTextCursor(cursor)
        bar = self.log.verticalScrollBar()
        if bar is not None:
            bar.setValue(bar.minimum())

    def _jump_journal_to_end(self) -> None:
        cursor = self.log.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.log.setTextCursor(cursor)
        bar = self.log.verticalScrollBar()
        if bar is not None:
            bar.setValue(bar.maximum())

    def _jump_journal_to_operation(self, direction: int) -> None:
        if direction == 0:
            return
        document = self.log.document()
        current = self.log.textCursor().blockNumber()
        target = -1
        rows = range(current - 1, -1, -1) if direction < 0 else range(
            current + 1, document.blockCount()
        )
        for row in rows:
            text = document.findBlockByNumber(row).text()
            # Operations start with "$ " after an optional HH:MM:SS stamp.
            if re.match(r"^(?:\d{2}:\d{2}:\d{2}(?:\.\d+)?\s+)?\$ ", text):
                target = row
                break
        if target < 0:
            return
        cursor = QTextCursor(document.findBlockByNumber(target))
        cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        self._journal_scroll_to(cursor)

    def _refresh_profile_marker(self) -> None:
        loaded = self._profile_path is not None
        modified = loaded and self._profile_is_modified()
        self.profile_button.setIcon(profile_icon(loaded=loaded, modified=modified))
        name = self._profile_path.name if self._profile_path else "no profile"
        state = " (changed)" if modified else ""
        self.profile_button.setToolTip(
            with_shortcut(
                f"Manage profiles — {name}{state}\n{_RIGHT_CLICK_HINT}", "F3"
            )
        )
        self._refresh_journal_header(modified)

    def _refresh_journal_header(self, modified: bool | None = None) -> None:
        """Name the journal's profile and expose both file paths on hover."""
        if modified is None:
            modified = (
                self._profile_path is not None and self._profile_is_modified()
            )
        if self._profile_path is not None:
            name = self._profile_path.stem or "none"
        else:
            try:
                name = self._profile().name.strip() or "none"
            except (ValueError, AttributeError):
                name = "none"
        model = getattr(self, "comparison", None)
        stale = bool(getattr(getattr(model, "model", None), "stale", False))
        marker = " modified" if modified or stale else ""
        self.journal_header.setText(f"Journal of profile: {name}{marker}")
        journal = "(disabled)" if not self._log_file_enabled else str(self._log_file_path)
        profile = str(self._profile_path) if self._profile_path else "(none)"
        self.journal_header.setToolTip(f"Journal file: {journal}\nProfile file: {profile}")
        self.profile_edit_button.setToolTip(
            f"Edit profile: {name}\n\nShortcut: F4"
        )

    def _recent_profile_paths(self) -> list[Path]:
        """Profiles found in the profile folder, newest first."""
        directory = profiles_directory()
        profiles = [path for path in directory.glob("*.json") if path.is_file()]
        profiles.sort(key=lambda path: path.name)
        profiles.sort(key=lambda path: path.stat().st_mtime, reverse=True)
        return profiles[:10]

    def _remember_profile_path(self, path: Path) -> None:
        self._profile_path = path
        self._update_log_paths()
        settings = app_settings()
        if not self._temp_profile:
            settings.setValue("profile/current_path", str(path))
            settings.sync()
        self._refresh_profile_marker()

    def _release_profile_lock(self) -> None:
        if self._profile_lock is not None:
            self._profile_lock.release()
            self._profile_lock = None

    @staticmethod
    def _log_paths_for_profile_name(name: str) -> tuple[Path, Path]:
        import re

        slug = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("._") or "default"
        directory = MainWindow._log_directory()
        return directory / f"{slug}-journal.log", directory / f"{slug}-rsync.log"

    def _choose_locked_profile_option(
        self, path: Path, suggested: str
    ) -> tuple[str, object, str]:
        """Ask what to do when the requested profile is already open.

        Returns ``("quit", None, "")``, ``("temp", None, name)`` or
        ``("acquired", lock, "")``. Checking again happens inside this same
        dialog: on failure it turns the message orange and stays open.
        """
        from PySide6.QtWidgets import (
            QDialog,
            QDialogButtonBox,
            QLabel,
            QLineEdit,
            QVBoxLayout,
        )

        from qpy_rsync.storage.instance_lock import lock_pid

        outer = self

        class LockedProfileDialog(QDialog):
            def __init__(self) -> None:
                super().__init__(outer)
                apply_close_only_hints(self)
                self.setWindowTitle("Profile already open")
                labels = (
                    "Use temporary profile",
                    "Check again",
                    "Quit without changes",
                )
                # A fixed size avoids the offscreen platform plugin's
                # "propagateSizeHints" warning during layout activation.
                # Size it from the actual font so Breeze's longer labels fit.
                metrics = self.fontMetrics()
                buttons_width = (
                    sum(metrics.horizontalAdvance(text) for text in labels)
                    + 3 * 32
                    + 48
                )
                self.setFixedSize(max(buttons_width, 460), 210)
                self.acquired: object | None = None
                layout = QVBoxLayout(self)
                layout.addWidget(
                    QLabel(f"{path.name} is open in another instance.")
                )
                self.status = QLabel("")
                self.status.setStyleSheet("color: #EA580C;")
                layout.addWidget(self.status)
                layout.addWidget(QLabel("Temporary profile name:"))
                self.edit = QLineEdit(suggested, self)
                self.edit.selectAll()
                layout.addWidget(self.edit)
                buttons = QDialogButtonBox(self)
                use_temp = buttons.addButton(
                    "Use temporary profile", QDialogButtonBox.ButtonRole.ActionRole
                )
                retry = buttons.addButton(
                    "Check again", QDialogButtonBox.ButtonRole.ActionRole
                )
                quit_button = buttons.addButton(
                    "Quit without changes", QDialogButtonBox.ButtonRole.ActionRole
                )
                layout.addWidget(buttons)
                # Every button closes explicitly: role-based auto-close is
                # not consistent across supported PySide6 builds.
                use_temp.clicked.connect(lambda: self.done(1))
                retry.clicked.connect(self._check_again)
                quit_button.clicked.connect(lambda: self.done(3))

            def _check_again(self) -> None:
                lock = FileLock(path, timeout=0)
                try:
                    lock.acquire()
                except LockBusy:
                    pid = lock_pid(path)
                    self.status.setText(
                        f"Still in use by PID {pid}." if pid else "Still locked."
                    )
                    return
                self.acquired = lock
                self.done(4)

            def closeEvent(self, event: object) -> None:
                self.done(3)
                event.accept()  # type: ignore[attr-defined]

        dialog = LockedProfileDialog()
        code = dialog.exec()
        if code == 4 and dialog.acquired is not None:
            return ("acquired", dialog.acquired, "")
        if code == 1:
            return ("temp", None, dialog.edit.text().strip())
        return ("quit", None, "")

    def _resolve_named_profile(self, value: str) -> Path | None:
        """Resolve --profile PROFILE as a path or a name in the profile folder."""
        text = value.strip()
        if not text:
            return None
        candidate = Path(text).expanduser()
        if candidate.is_file():
            return candidate
        name = text if text.endswith(".json") else f"{text}.json"
        candidate = profiles_directory() / name
        return candidate if candidate.is_file() else None

    def _restore_named_profile(self, value: str) -> bool:
        path = self._resolve_named_profile(value)
        if path is None:
            self._append_log(
                f"Profile not found: {value}; using defaults.", severity="warning"
            )
            return False
        diagnostic: list[str] = []
        try:
            profile = load_profile(path, diagnostic)
        except (OSError, ValueError, KeyError, TypeError):
            self._journal_profile_diagnostic(diagnostic)
            return False
        self._journal_profile_diagnostic(diagnostic)
        if self._use_profile_path(profile, path, startup=True):
            self._apply_profile(profile)
            self._append_log(f"Profile loaded: {path}")
            return True
        return False

    def _open_default_profile(self) -> None:
        """Load default.json, creating it when missing, for editing."""
        path = profiles_directory() / "default.json"
        if not path.is_file():
            profile = SyncProfile(
                "default",
                Endpoint(EndpointKind.LOCAL, ""),
                Endpoint(EndpointKind.LOCAL, ""),
            )
            try:
                save_profile(path, profile)
            except OSError as exc:
                QMessageBox.warning(self, "Load profile", str(exc))
                return
        self._open_recent_profile(path)

    def _open_startup_temporary_profile(self, options: "StartupOptions") -> None:
        """Use an isolated temp profile for CLI options, never the recent/base one."""
        from qpy_rsync.core.endpoints import parse_endpoint

        base_value = str(getattr(options, "profile", "") or "").strip()
        original: Path | None = None
        if base_value:
            original = self._resolve_named_profile(base_value)
            if original is None and base_value not in ("default", "default.json"):
                self._append_log(
                    f"Profile not found: {base_value}; using defaults.",
                    severity="warning",
                )
        if original is None:
            original = profiles_directory() / "default.json"
        profile: SyncProfile | None = None
        if original.is_file():
            diagnostic: list[str] = []
            try:
                profile = load_profile(original, diagnostic)
            except (OSError, ValueError, KeyError, TypeError):
                self._journal_profile_diagnostic(diagnostic)
            else:
                self._journal_profile_diagnostic(diagnostic)
        if profile is None:
            profile = SyncProfile(
                "default",
                Endpoint(EndpointKind.LOCAL, ""),
                Endpoint(EndpointKind.LOCAL, ""),
            )
        if options.source is not None and options.destination is not None:
            profile.source = parse_endpoint(str(options.source))
            profile.destination = parse_endpoint(str(options.destination))
        if options.backup is not None:
            backup_directory = options.backup.strip()
            profile.backup = BackupOptions(
                directory=backup_directory,
                protect_nested=profile.backup.protect_nested,
                enabled=bool(backup_directory),
            )
        if options.mode is not None:
            profile.transfer.sync_mode = options.mode
        temp_name = f"{original.stem or 'default'}~tmp"
        target = self._make_temp_profile(profile, original, temp_name)
        if target is None:
            return
        self._apply_profile(profile)
        self._remember_profile_path(target)
        self._append_log(
            f"Command-line options use temporary profile {target.name} "
            f"based on {original.name}."
        )
        self._set_status(f"Using temporary profile: {target.name}")

    def _make_temp_profile(self, profile: object, path: Path, name: str) -> Path:
        """Create a private copy with a user-chosen name and lock it."""
        import re

        clean = re.sub(r"[^A-Za-z0-9_.-]+", "_", name).strip("._")
        if not clean:
            clean = f"{(path.stem or 'profile')}~tmp"
        if not clean.endswith(".json"):
            clean += ".json"
        stem = clean[:-5]
        # Never overwrite the locked original or collide with another open
        # temporary profile; derive a free name instead.
        temp = profiles_directory() / f"{stem}.json"
        if temp == path or FileLock(temp).lock_path.exists():
            import secrets

            stem = f"{stem}~tmp{secrets.token_hex(2)}"
        temp = profiles_directory() / f"{stem}.json"
        save_profile(temp, profile)  # type: ignore[arg-type]
        lock = FileLock(temp, timeout=0)
        try:
            lock.acquire()
        except LockBusy:
            import secrets

            temp = profiles_directory() / f"{stem}~tmp{secrets.token_hex(2)}.json"
            save_profile(temp, profile)  # type: ignore[arg-type]
            lock = FileLock(temp, timeout=0)
            lock.acquire()
        self._profile_lock = lock
        self._temp_profile = True
        self._temp_profile_path = temp
        self._temp_log_paths = self._log_paths_for_profile_name(temp.stem)
        self._append_log(
            f"Profile {path.name} is locked; using temporary copy {temp.name}."
        )
        return temp

    def _discard_temp_artifacts(
        self, temp: Path | None, log_paths: tuple[Path, Path]
    ) -> None:
        """Remove one temporary profile, its lock and its renamed logs."""
        self._flush_log()
        self._close_session_log()
        self._close_rsync_log()
        for path in log_paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        if temp is not None:
            try:
                temp.unlink(missing_ok=True)
                FileLock(temp).lock_path.unlink(missing_ok=True)
            except OSError:
                pass

    def _prepare_profile_path(
        self, profile: object, path: Path, *, startup: bool = False,
        discard_temp: bool = True,
    ) -> Path | None:
        """Lock a profile; on contention ask what to do at startup.

        The previous temporary profile is deleted only after the new target
        has been locked (or its temporary copy made). A failed lock therefore
        leaves the active CLI/temp session intact.
        """
        import secrets

        was_temp = self._temp_profile
        old_temp = self._temp_profile_path
        old_logs = self._temp_log_paths
        self._release_profile_lock()
        lock = FileLock(path, timeout=0)
        try:
            lock.acquire()
        except LockBusy:
            suggested = f"{(path.stem or 'profile')}~tmp{secrets.token_hex(3)}"
            if not startup or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
                target = self._make_temp_profile(profile, path, suggested)
                if was_temp and discard_temp:
                    self._discard_temp_artifacts(old_temp, old_logs)
                return target
            choice, acquired, name = self._choose_locked_profile_option(
                path, suggested
            )
            if choice == "quit":
                self._startup_abort = True
                return None
            if choice == "temp":
                target = self._make_temp_profile(profile, path, name)
                if was_temp and discard_temp:
                    self._discard_temp_artifacts(old_temp, old_logs)
                return target
            self._profile_lock = acquired  # type: ignore[assignment]
            self._temp_profile = False
            self._temp_profile_path = None
            self._temp_log_paths = ()
            if was_temp and discard_temp:
                self._discard_temp_artifacts(old_temp, old_logs)
            return path
        self._profile_lock = lock
        self._temp_profile = False
        self._temp_profile_path = None
        self._temp_log_paths = ()
        if was_temp and discard_temp:
            self._discard_temp_artifacts(old_temp, old_logs)
        return path

    def _finalize_temp_profile(self, target: Path) -> None:
        """Promote a temporary profile to a saved one, including its logs."""
        temp = self._temp_profile_path
        self._flush_log()
        self._close_session_log()
        self._close_rsync_log()
        if temp is not None and temp != target:
            new_paths = self._log_paths_for_profile_name(target.stem)
            for old, new in zip(self._temp_log_paths, new_paths):
                if old != new and old.exists():
                    try:
                        old.replace(new)
                    except OSError:
                        pass
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
            try:
                FileLock(temp).lock_path.unlink(missing_ok=True)
            except OSError:
                pass
        self._temp_profile = False
        self._temp_profile_path = None
        self._temp_log_paths = ()

    def _discard_temp_profile(self) -> None:
        """Remove a temporary profile and its logs when it was not saved."""
        if not self._temp_profile:
            return
        self._discard_temp_artifacts(self._temp_profile_path, self._temp_log_paths)
        self._profile_lock = None
        self._temp_profile = False
        self._temp_profile_path = None
        self._temp_log_paths = ()

    def _use_profile_path(
        self, profile: object, path: Path, *, startup: bool = False
    ) -> bool:
        target = self._prepare_profile_path(profile, path, startup=startup)
        if target is None:
            return False
        self._remember_profile_path(target)
        return True

    def _update_profile_menu(self) -> None:
        menu = self.profile_menu
        menu.clear()
        if isinstance(menu, _KeyedMenu):
            menu.clear_keys()

        def add_keyed(text: str, key: str):
            if isinstance(menu, _KeyedMenu):
                return menu.add_keyed_action(text, key)
            return menu.addAction(text)

        add_keyed("Load...", "L").triggered.connect(self._load_profile)
        add_keyed("Save", "S").triggered.connect(self._save_current_profile)
        add_keyed("Edit...", "E").triggered.connect(self._edit_profile)
        add_keyed("Filters...", "F").triggered.connect(self._edit_filters)
        menu.addSeparator()
        default_path = profiles_directory() / "default.json"
        default_action = add_keyed("Default profile", "D")
        default_action.setToolTip(str(default_path))
        default_action.setCheckable(True)
        default_action.setChecked(default_path == self._profile_path)
        default_action.triggered.connect(
            lambda _checked=False: self._open_default_profile()
        )
        recent = [
            path
            for path in self._recent_profile_paths()
            if path.name != "default.json"
        ]
        if recent:
            for index, path in enumerate(recent):
                if index < 9 and isinstance(menu, _KeyedMenu):
                    action = menu.add_keyed_action(path.name, str(index + 1))
                else:
                    action = menu.addAction(path.name)
                action.setToolTip(str(path))
                action.setCheckable(True)
                action.setChecked(path == self._profile_path)
                action.triggered.connect(
                    lambda _checked=False, p=path: self._open_recent_profile(p)
                )
        else:
            note = menu.addAction("No recent profiles")
            note.setEnabled(False)
        menu.addSeparator()
        add_keyed("Save As...", "A").triggered.connect(self._save_profile)
        add_keyed("Open profiles directory", "O").triggered.connect(
            self._open_profiles_directory
        )
        if self._backup_configured():
            add_keyed("Open backup location", "B").triggered.connect(
                self._open_backup_directory
            )
        else:
            add_keyed("Backups...", "B").triggered.connect(
                lambda _checked=False: self._edit_profile("backup")
            )
        add_keyed("New", "N").triggered.connect(self._unload_profile)

    def _confirm_discard_profile(
        self, action: str = "loading another profile"
    ) -> bool:
        """Ask what to do with unsaved changes before switching profiles.

        Temporary profiles never prompt here (Qt parity): they are discarded
        by the switch itself once the new profile is locked. Save writes
        directly, without the manual Save confirmation a second time.
        """
        if self._temp_profile or not self._profile_is_modified():
            return True
        name = self._profile_path.name if self._profile_path else "(no profile file)"
        box = QMessageBox(self)
        apply_close_only_hints(box)
        box.setWindowTitle("Save profile")
        box.setText(
            f"Profile: {name}\n\nThis profile has unsaved changes. "
            f"Save them before {action}?"
        )
        save = box.addButton("Save", QMessageBox.ButtonRole.AcceptRole)
        save_as = box.addButton("Save As...", QMessageBox.ButtonRole.ActionRole)
        discard = box.addButton(
            "Don't Save", QMessageBox.ButtonRole.DestructiveRole
        )
        cancel = box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        if self._profile_path is None:
            save.setEnabled(False)
        box.setDefaultButton(save if self._profile_path else save_as)
        box.setEscapeButton(cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked is cancel or box.result() == QMessageBox.Rejected:
            return False
        if clicked is save and self._profile_path is not None:
            try:
                save_profile(self._profile_path, self._profile())
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "Save profile", str(exc))
                return False
            self._remember_profile_path(self._profile_path)
            self._baseline_profile = self._profile()
            self._save_recent_profile()
            self._refresh_profile_marker()
            self._append_log(f"Profile saved: {self._profile_path}")
            return not self._profile_is_modified()
        if clicked is save_as:
            return bool(self._save_profile())
        return clicked is discard

    def _journal_profile_diagnostic(self, diagnostic: list[str]) -> None:
        for message in diagnostic:
            self._append_log(message)

    def _open_recent_profile(self, path: Path) -> None:
        if not self._confirm_discard_profile(f"loading {Path(path).stem}"):
            return
        diagnostic: list[str] = []
        try:
            profile = load_profile(path, diagnostic)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self._journal_profile_diagnostic(diagnostic)
            QMessageBox.warning(self, "Load profile", str(exc))
            return
        self._journal_profile_diagnostic(diagnostic)
        if self._use_profile_path(profile, Path(path)):
            self._apply_profile(profile)
            try:
                self._baseline_profile = self._profile()
            except ValueError:
                self._baseline_profile = None
            self._refresh_profile_marker()
            self._append_log(f"Profile loaded: {path}")

    def _save_current_profile(self) -> None:
        if self._profile_path is None:
            answer = QMessageBox.question(
                self,
                "Save profile",
                "No profile is open. Save the current settings as a new profile?",
            )
            if answer == QMessageBox.StandardButton.Yes:
                self._save_profile()
            return
        state = "Changed" if self._profile_is_modified() else "Unchanged"
        box = QMessageBox(self)
        apply_close_only_hints(box)
        box.setWindowTitle("Save profile")
        box.setText(
            f"Profile: {self._profile_path.name}\nState: {state}\n\n"
            "Save the current profile settings?"
        )
        save = box.addButton("Save", QMessageBox.ButtonRole.AcceptRole)
        box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(save)
        box.exec()
        if box.clickedButton() is not save:
            return
        try:
            save_profile(self._profile_path, self._profile())
        except OSError as exc:
            QMessageBox.warning(self, "Save profile", str(exc))
            return
        self._remember_profile_path(self._profile_path)
        self._baseline_profile = self._profile()
        self._save_recent_profile()
        self._refresh_profile_marker()
        if not self.comparison.model.stale:
            self._update_filter_summary(stale=False)
        self._append_log(f"Profile saved: {self._profile_path}")

    def _save_profile(self) -> bool:
        default_path = profiles_directory() / "qpy-rsync-profile.json"
        path, _selected = QFileDialog.getSaveFileName(
            self, "Save Profile", str(default_path), "JSON (*.json)"
        )
        if not path:
            return False
        was_temp = self._temp_profile
        old_temp_path = self._temp_profile_path
        old_log_paths = self._temp_log_paths
        # Save As promotes the temp profile: _finalize_temp_profile below
        # renames its logs, so do not discard those artifacts here.
        target = self._prepare_profile_path(
            self._profile(), Path(path), discard_temp=False
        )
        if target is None:
            return False
        save_profile(target, self._profile())
        if was_temp:
            # _prepare_profile_path cleared the temp bookkeeping while
            # locking the new path; restore it for the rename/cleanup pass.
            self._temp_profile = True
            self._temp_profile_path = old_temp_path
            self._temp_log_paths = old_log_paths
            self._finalize_temp_profile(target)
        self._remember_profile_path(target)
        self._save_recent_profile()
        try:
            self._baseline_profile = self._profile()
        except ValueError:
            self._baseline_profile = None
        self._refresh_profile_marker()
        if not self.comparison.model.stale:
            self._update_filter_summary(stale=False)
        self._append_log(f"Profile saved: {path}")
        return True

    def _unload_profile(self) -> None:
        if not self._confirm_discard_profile("resetting the profile"):
            return
        answer = QMessageBox.question(
            self,
            "Unload profile",
            "Reset all profile values to their defaults and forget the recent profile?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        settings = app_settings()
        settings.remove("profile/current_path")
        settings.sync()
        self._release_profile_lock()
        self._profile_path = None
        self.source_edit.clear()
        self.destination_edit.clear()
        index = self.sync_mode.findData(SyncMode.UPDATE)
        if index >= 0:
            self.sync_mode.setCurrentIndex(index)
        self.backup_edit.clear()
        self.enable_backup.setChecked(False)
        self.protect_backup.setChecked(True)
        self.inventory_after_compare_button.setChecked(False)
        self._backup = BackupOptions(directory="", protect_nested=True, enabled=False)
        self._filters = []
        self._filters_text = ""
        self._update_filter_summary(stale=False)
        self._update_backup_status()
        self._update_external_open_states()
        self._update_command_preview()
        self._update_startup_status()
        try:
            self._baseline_profile = self._profile()
        except ValueError:
            self._baseline_profile = None
        self._refresh_profile_marker()

    def _load_profile(self) -> None:
        if not self._confirm_discard_profile("loading another profile"):
            return
        path, _selected = QFileDialog.getOpenFileName(
            self, "Load Profile", str(profiles_directory()), "JSON (*.json)"
        )
        if not path:
            return
        diagnostic: list[str] = []
        try:
            profile = load_profile(Path(path), diagnostic)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self._journal_profile_diagnostic(diagnostic)
            QMessageBox.warning(self, "Load profile", str(exc))
            return
        self._journal_profile_diagnostic(diagnostic)
        if not self._use_profile_path(profile, Path(path)):
            return
        self._apply_profile(profile)
        self._baseline_profile = self._profile()
        self._refresh_profile_marker()
        self._append_log(f"Profile loaded: {path}")

    def _apply_profile(self, profile: SyncProfile) -> None:
        self._reset_fuzzy_tree_cache()
        # Loading a profile changes several widgets at once. Letting each
        # `textChanged`/`toggled` signal run does redundant settings.sync()
        # writes and plan invalidation; apply once at the end instead.
        self._location_stale = False
        self._location_saved_state = None
        self.source_edit.blockSignals(True)
        self.destination_edit.blockSignals(True)
        self.protect_backup.blockSignals(True)
        self.enable_backup.blockSignals(True)
        self.backup_edit.blockSignals(True)
        self.source_edit.setText(
            profile.source.rsync_operand()
            if profile.source.kind is EndpointKind.SSH
            else profile.source.path
        )
        self.destination_edit.setText(
            profile.destination.rsync_operand()
            if profile.destination.kind is EndpointKind.SSH
            else profile.destination.path
        )
        index = self.sync_mode.findData(profile.transfer.sync_mode)
        if index >= 0:
            self.sync_mode.setCurrentIndex(index)
        self.backup_edit.setText(profile.backup.directory)
        self.protect_backup.setChecked(profile.backup.protect_nested)
        backup_enabled = profile.backup.enabled
        self.enable_backup.setChecked(backup_enabled)
        self._backup = BackupOptions(
            directory=profile.backup.directory,
            protect_nested=profile.backup.protect_nested,
            enabled=backup_enabled,
        )
        self._filters_text = profile.filter_text
        self._filters = filter_text_to_rules(self._filters_text)
        self._profile_transfer = deepcopy(profile.transfer)
        self._profile_preservation = deepcopy(profile.preservation)
        self._profile_conflict = profile.conflict_policy
        self.inventory_after_compare_button.blockSignals(True)
        self.inventory_after_compare_button.setChecked(
            profile.inventory_after_compare
        )
        self.inventory_after_compare_button.blockSignals(False)
        self._update_inventory_button()
        self._update_filter_summary(stale=False)
        self._update_backup_status()
        self._update_external_open_states()
        self._update_command_preview()
        self._update_startup_status()
        try:
            self._baseline_profile = self._profile()
        except ValueError:
            self._baseline_profile = None

        self.source_edit.blockSignals(False)
        self.destination_edit.blockSignals(False)
        self.protect_backup.blockSignals(False)
        self.enable_backup.blockSignals(False)
        self.backup_edit.blockSignals(False)
        self._endpoint_text_changed()

    def _update_filter_summary(self, *, stale: bool = False) -> None:
        enabled = sum(1 for item in self._filters if item.enabled)
        total = len(self._filters)
        self.filters_button.setAccessibleName(f"Filters [{enabled}/{total}]")
        self.filters_button.setIcon(
            filters_icon(active=enabled > 0, stale=stale)
        )
        tooltip = (
            f"Filters [{enabled}/{total}]\n"
            f"{enabled} of {total} persistent filter rules are enabled.\n"
            "The first matching rsync rule wins.\n"
            + _FILTER_STORE_HINT
        )
        if stale:
            tooltip += (
                "\n\nSTALE: the comparison is out of date because filter rules changed. "
                "Compare again to refresh results."
            )
        self.filters_button.setToolTip(with_shortcut(tooltip, "F2"))

    def _backup_changed(self) -> None:
        self._update_backup_controls()
        directory = self.backup_edit.text().strip()
        updated = BackupOptions(
            directory=directory,
            protect_nested=self.protect_backup.isChecked(),
            enabled=self.enable_backup.isChecked() and bool(directory),
        )
        if updated == self._backup:
            self._update_backup_status()
            return
        self._backup = updated
        self._update_external_open_states()
        self._save_recent_profile()
        self._update_backup_status()
        self._validated_plan = None
        self._verified_plan = None
        self._set_verify_state("idle")
        if self._active_profile is not None and self.comparison.model.changes:
            self._active_profile.backup = BackupOptions(
                directory=updated.directory,
                protect_nested=updated.protect_nested,
                enabled=updated.enabled_flag,
            )
            for attribute in (
                "_current_plan",
                "_validated_plan",
                "_verified_plan",
                "_baseline_plan",
            ):
                plan = getattr(self, attribute, None)
                if plan is not None:
                    setattr(
                        self,
                        attribute,
                        replace(
                            plan,
                            summary=replace(
                                plan.summary,
                                backup_enabled=updated.enabled,
                            ),
                        ),
                    )
            self._show_plan_summary(log=True, update_gate=False)
        self._update_command_preview()
        self._refresh_profile_marker()

    def _update_command_preview(self) -> None:
        """Remember the Compare command used by the temporary preview."""
        if not self.source_edit.text().strip() or not self.destination_edit.text().strip():
            self._compare_spec = None
            self._clear_command_preview()
            return
        try:
            current = self._profile()
            fuzzy_tree, fuzzy_tree_extended, fuzzy_tree_link = (
                self._fuzzy_tree_flags(current)
            )
            self._compare_spec = build_compare_spec(
                current,
                fuzzy_tree=fuzzy_tree,
                fuzzy_tree_extended=fuzzy_tree_extended,
                fuzzy_tree_link=fuzzy_tree_link,
            )
        except ValueError:
            self._compare_spec = None
        # Any real change to the locations replaces a stale preview.
        self._clear_command_preview()

    def _set_verify_spec(self) -> None:
        """Remember the Verify command while its permission is checked."""
        try:
            self._verify_spec = build_compare_spec(
                self._profile(),
                filter_file=Path("<temporary decision filter>"),
            )
        except ValueError:
            self._verify_spec = None

    def _preview_blocks(self) -> list[object]:
        document = self.log.document()
        return [
            block
            for block in iter_document_blocks(document)
            if isinstance(block.userData(), _PreviewBlockData)
        ]

    def _clear_command_preview(self) -> None:
        """Remove every marked preview block from the journal."""
        document = self.log.document()
        for block in self._preview_blocks():
            cursor = QTextCursor(document)
            cursor.movePosition(QTextCursor.MoveOperation.Start)
            next_block = block.next()
            end = (
                next_block.position()
                if next_block.isValid()
                else document.characterCount() - 1
            )
            cursor.setPosition(block.position())
            cursor.setPosition(end, QTextCursor.KeepAnchor)
            cursor.removeSelectedText()
            # Removing the text can leave an empty block behind; drop the
            # marker so repeated hovers can never see a second preview.
            block.setUserData(None)

    def _show_command_preview(self) -> None:
        """Show one faded, selectable journal line with the hovered command."""
        if not self._preview_requested or self._operation_active:
            return
        spec = self._verify_spec if self._preview_verify else self._compare_spec
        if spec is None:
            # The Verify command can be requested before verification starts.
            try:
                preview_profile = self._profile()
                preview_tree, preview_extended, preview_link = (
                    self._fuzzy_tree_flags(preview_profile)
                    if not self._preview_verify
                    else (False, False, False)
                )
                spec = build_compare_spec(
                    preview_profile,
                    filter_file=(
                        Path("<temporary decision filter>")
                        if self._preview_verify else None
                    ),
                    fuzzy_tree=preview_tree,
                    fuzzy_tree_extended=preview_extended,
                    fuzzy_tree_link=preview_link,
                )
            except (ValueError, OSError):
                return
        try:
            argv = spec.argv()  # type: ignore[attr-defined]
        except (AttributeError, ValueError, OSError):
            return
        if not argv:
            return
        self._clear_command_preview()
        document = self.log.document()
        cursor = QTextCursor(document)
        cursor.movePosition(QTextCursor.MoveOperation.End)
        # No blank line when the preview being replaced left an empty journal.
        if cursor.block().length() > 1:
            cursor.insertBlock()
        text = self.log.palette().color(QPalette.ColorRole.Text)
        base = self.log.palette().color(QPalette.ColorRole.Base)
        faded = QColor.fromRgb(
            (text.red() + base.red()) // 2,
            (text.green() + base.green()) // 2,
            (text.blue() + base.blue()) // 2,
        )
        content_format = QTextCharFormat()
        content_format.setForeground(faded)
        content_format.setFontItalic(True)
        marker = (
            _VERIFY_PREVIEW_MARKER if self._preview_verify
            else _COMPARE_PREVIEW_MARKER
        )
        cursor.insertText(marker + "$ " + shlex.join(str(part) for part in argv), content_format)
        cursor.block().setUserData(_PreviewBlockData())
        self.log.setTextCursor(cursor)
        self.log.ensureCursorVisible()
        QTimer.singleShot(
            0,
            lambda: self.log.verticalScrollBar().setValue(
                self.log.verticalScrollBar().maximum()
            ),
        )

    def _set_hovered_action(self, action: str) -> None:
        self._hovered_action = action
        if action in ("compare", "verify"):
            self._preview_verify = action == "verify"
            self._preview_requested = True
            self._show_command_preview()

    def _update_backup_status(self) -> None:
        if not self.source_edit.text().strip() or not self.destination_edit.text().strip():
            return
        try:
            profile = self._profile()
            messages = [
                item for item in validate_profile(profile)
                if item.code.startswith("backup.")
            ]
            status = inspect_backup_directory(profile)
        except ValueError as exc:
            self._set_status(str(exc), "error")
            return
        self._update_nested_protection_ui(profile)
        errors = [item.message for item in messages if item.severity is Severity.ERROR]
        warnings = [item.message for item in messages if item.severity is Severity.WARNING]
        if errors:
            self._set_backup_message("Error: " + " ".join(errors) + " " + status.message, "error")
        elif warnings:
            severity = "error" if any(item.code == "backup.directory.unprotected" for item in messages) else "warning"
            self._set_backup_message("Warning: " + " ".join(warnings) + " " + status.message, severity)
        else:
            self._set_backup_message(status.message, "success" if status.nonempty is False else "info")

    def _set_verify_state(self, state: str) -> None:
        """Update the icon and the accessible label of Verify Decisions."""
        self._verify_state = state
        stale = bool(self.comparison.model.stale)
        if state == "verified":
            self.validate_plan_button.setIcon(
                verify_icon(info=True, warning=stale)
            )
            self.validate_plan_button.setAccessibleName("Decisions Verified")
            self.validate_plan_button.setToolTip(
                with_shortcut(
                    "Decisions verified. Verify again to refresh the plan.", "F8"
                )
            )
        elif state == "verifying":
            self.validate_plan_button.setIcon(verify_icon())
            self.validate_plan_button.setAccessibleName("Verifying selected decisions")
            self.validate_plan_button.setToolTip("Verifying selected decisions...")
        else:
            self.validate_plan_button.setIcon(verify_icon(warning=stale))
            self.validate_plan_button.setAccessibleName("Verify Decisions")
            self.validate_plan_button.setToolTip(_VERIFY_TOOLTIP)

    def _invalidate_plan_context(self) -> None:
        self._execution_gate.invalidate()
        self.synchronize_button.setEnabled(False)
        self._current_plan = None
        self._validated_plan = None
        self._verified_plan = None
        self._last_plan_summary = None
        self.validate_plan_button.setEnabled(False)
        self._set_verify_state("idle")

    def _on_decision_changed(self, paths: object) -> None:
        affected = set(paths) if isinstance(paths, (set, list, tuple)) else None
        self._overview_updated("decision", paths=affected)

    def _invalidate_validated_plan(self, *, mark: bool = True) -> None:
        self._validated_plan = None
        self._verified_plan = None
        # A decision edit (mark=False) has just refreshed the plan summary;
        # keep Sync available when that plan still has selected items.
        if mark:
            self.synchronize_button.setEnabled(False)
        elif self._current_plan is not None:
            self.synchronize_button.setEnabled(
                self._current_plan.summary.included > 0
            )
        self._set_verify_state("idle")
        if mark and self._active_profile is not None and self.comparison.model.changes:
            self._mark_plan_stale()

    @staticmethod
    def _item_contribution(item, included: bool) -> dict[str, int]:
        """The summary deltas of one plan item in the given state."""
        size = int(item.size or 0)
        if included:
            delta = {
                "included": 1,
                "destructive": int(item.destructive),
                "included_size": size,
                "total_size": size
                if item.action
                in {ChangeAction.CREATE, ChangeAction.UPDATE_CONTENT}
                else 0,
                "creates": int(item.action is ChangeAction.CREATE),
                "updates": int(item.action is ChangeAction.UPDATE_CONTENT),
                "metadata": int(item.action is ChangeAction.UPDATE_METADATA),
                "deletions": int(item.action is ChangeAction.DELETE),
                "created_size": size
                if item.action is ChangeAction.CREATE
                else 0,
                "updated_delta": (
                    size - int(item.destination_size or 0)
                    if item.action is ChangeAction.UPDATE_CONTENT
                    else 0
                ),
                "metadata_size": size
                if item.action is ChangeAction.UPDATE_METADATA
                else 0,
                "kept_size": 0,
                "excluded": 0,
                "retained_destination_only": 0,
            }
        else:
            delta = dict.fromkeys(
                (
                    "included",
                    "destructive",
                    "included_size",
                    "total_size",
                    "creates",
                    "updates",
                    "metadata",
                    "deletions",
                    "created_size",
                    "updated_delta",
                    "metadata_size",
                    "kept_size",
                ),
                0,
            )
            if item.comparison_action is ChangeAction.DESTINATION_ONLY:
                delta["retained_destination_only"] = 1
                delta["kept_size"] = int(item.destination_size or 0)
            else:
                delta["excluded"] = 1
        return delta

    def _update_plan_deleted_size(self) -> bool:
        """Refresh destination-dependent summary sizes after metadata."""
        plan = self._current_plan
        if plan is None or not self._plan_paths:
            return False
        metadata = self.comparison.model.destination_metadata()
        if len(self._plan_changes) != len(self.comparison.model.changes):
            return False
        index = build_destination_size_index(metadata)
        delete_paths = {
            item.path
            for item in plan.items
            if item.included and item.action is ChangeAction.DELETE
        }
        own_sizes = {
            item_path: int(
                item.destination_size
                if item.destination_size is not None
                else (item.size or 0)
            )
            for item_path, item in self._plan_changes.items()
        }
        total = 0
        for path in delete_paths:
            if any(
                ancestor in delete_paths for ancestor in self._parent_paths(path)
            ):
                continue
            change = self._plan_changes.get(path)
            if change is None:
                return False
            total += deleted_size(
                path, change.kind, index, own_sizes, delete_paths
            )
        updated_delta = 0
        kept_size = 0
        changed_items = []
        for position, item in enumerate(plan.items):
            if item.action is not ChangeAction.UPDATE_CONTENT and (
                item.comparison_action is not ChangeAction.DESTINATION_ONLY
            ):
                continue
            change = self._plan_changes.get(item.path)
            if change is None:
                continue
            dest = int(destination_size(change, index))
            if dest != item.destination_size:
                item = replace(item, destination_size=dest)
                changed_items.append((position, item))
            if item.included and item.action is ChangeAction.UPDATE_CONTENT:
                updated_delta += int(item.size or 0) - dest
            elif (
                not item.included
                and item.comparison_action is ChangeAction.DESTINATION_ONLY
            ):
                kept_size += dest
        summary = replace(
            plan.summary,
            deleted_size=total,
            updated_delta=updated_delta,
            kept_size=kept_size,
        )
        if changed_items:
            items = list(plan.items)
            for position, item in changed_items:
                items[position] = item
            self._current_plan = replace(
                plan, items=tuple(items), summary=summary
            )
        elif summary != plan.summary:
            self._current_plan = replace(plan, summary=summary)
        self._show_plan_summary(log=False)
        return True

    def _apply_plan_changes(
        self, paths: set[str], *, decisions_changed: bool = False
    ) -> bool:
        """Update the cached plan for exclusion/decision changes incrementally."""
        plan = self._current_plan
        if plan is None or not self._plan_items:
            return False
        candidates: set[int] = set()
        for path in paths:
            start = bisect_left(self._plan_paths, path)
            if start < len(self._plan_paths) and self._plan_paths[start] == path:
                candidates.add(start)
            prefix = path + "/"
            index = bisect_left(self._plan_paths, prefix)
            while index < len(self._plan_paths) and self._plan_paths[index].startswith(
                prefix
            ):
                candidates.add(index)
                index += 1
        if not candidates:
            return True
        current_excluded = set(self.comparison.excluded_paths())
        deltas: dict[str, int] = {}
        items = list(plan.items)
        patched: list[tuple[PlanItem, PlanItem]] = []
        decisions = self.comparison.model.decisions
        for position in candidates:
            path = self._plan_paths[position]
            item_index = self._plan_item_indices[position]
            item = items[item_index]
            change = self._plan_changes.get(path)
            if change is None:
                # A folder/synthesized path has no plan item of its own. Its
                # children are in `candidates`, so just skip the container
                # instead of falling back to a full 661k-item estimate.
                continue
            excluded = any(
                parent in current_excluded
                for parent in [path, *self._parent_paths(path)]
            )
            included = (
                not excluded
                and decisions.effective(change) is not ChangeDecision.EXCLUDE
            )
            if included == item.included:
                continue
            old = self._item_contribution(item, item.included)
            new = self._item_contribution(item, included)
            for key, value in old.items():
                deltas[key] = deltas.get(key, 0) - value
            for key, value in new.items():
                deltas[key] = deltas.get(key, 0) + value
            updated = replace(item, included=included)
            items[item_index] = updated
            patched.append((item, updated))
        fields = {
            key: getattr(plan.summary, key) + value
            for key, value in deltas.items()
            if hasattr(plan.summary, key) and value
        }
        summary = replace(plan.summary, **fields) if fields else plan.summary
        # The decision-filter text is cached by these fingerprints. Without
        # refreshing them, a later edit reuses the old rules and the sync
        # preview omits the new exclusions even though the toolbar shows them.
        self._current_plan = replace(
            plan,
            items=tuple(items),
            summary=summary,
            items_fingerprint=(
                patch_plan_items_fingerprint(plan.items_fingerprint, patched)
                if patched else plan.items_fingerprint
            ),
            decision_signature=decision_signature(decisions),
        )
        self._last_excluded_paths = current_excluded
        if decisions_changed:
            self._last_explicit_decisions = (
                self.comparison.model.decisions.explicit_items()
            )
        return True

    @staticmethod
    def _parent_paths(path: str) -> list[str]:
        parents: list[str] = []
        parent = path.rpartition("/")[0]
        while parent:
            parents.append(parent)
            parent = parent.rpartition("/")[0]
        return parents

    def _decisions_match(self, plan: ExecutionPlan | None) -> bool:
        """Whether today's decisions still describe the given fresh plan."""
        if plan is None or self._active_profile is None:
            return False
        signature = decision_signature(self.comparison.model.decisions)
        if plan.decision_signature != signature:
            return False
        if self._plan_comparison_unchanged:
            # Decision edits never change the comparison itself. Rebuilding a
            # 520k-element identity set here made every undo take seconds.
            profile = self._profile()
            return (
                plan.profile_fingerprint == profile_fingerprint(profile)
                and plan.source_operand == profile.source.rsync_operand()
                and plan.destination_operand == profile.destination.rsync_operand()
            )
        return check_plan_freshness(
            plan,
            self._profile(),
            self.comparison.model.changes,
            signature,
        ).fresh

    def _decisions_match_verified(self) -> bool:
        return self._decisions_match(self._verified_plan)

    def _mark_plan_stale(self) -> None:
        """Mark the plan unverified and update its summary incrementally."""
        if self._current_plan is None:
            return
        current_excluded = set(self.comparison.excluded_paths())
        excluded_change_paths = current_excluded ^ self._last_excluded_paths
        current_decisions = self.comparison.model.decisions.explicit_items()
        before = dict(self._last_explicit_decisions)
        after = dict(current_decisions)
        decision_paths = {
            path
            for path in before.keys() | after.keys()
            if before.get(path) != after.get(path)
        }
        changed = bool(excluded_change_paths or decision_paths)
        # A delete decision can introduce a plan item for an unchanged row,
        # which the incremental updater cannot do (it only edits items that
        # are already in the plan). Rebuild so the sync preview shows the
        # temporary -s rule.
        delete_touched = any(
            before.get(path) is ChangeDecision.DELETE
            or after.get(path) is ChangeDecision.DELETE
            for path in decision_paths
        )
        if changed and delete_touched:
            # Bypass the deferred rebuild flag: the sync preview must show
            # the new rule immediately.
            self._rebuild_plan_summary()
        elif changed and self._apply_plan_changes(
            excluded_change_paths | decision_paths,
            decisions_changed=bool(decision_paths),
        ):
            self._show_plan_summary(log=False)
        else:
            # Fall back to a full lightweight estimate only when the cached
            # plan cannot be updated (for example after a new inventory).
            self._stale_summary_timer.start()
        # An immediate undo may bring the decisions back to the state that
        # was verified, or to the state the comparison was made with. In
        # either case the plan is not stale. Only the verified state may
        # re-enable synchronization; a fresh comparison still needs F8.
        reference = self._verified_plan or self._baseline_plan
        if reference is not None and self._decisions_match(reference):
            was_verified = self._verified_plan is not None
            self._validated_plan = self._verified_plan
            self._plan_stale = False
            self.synchronize_button.setEnabled(
                bool(self._current_plan and self._current_plan.summary.included)
            )
            self._set_verify_state("verified" if was_verified else "idle")
            self._refresh_verify_button()
            return
        self._plan_stale = True
        self._validated_plan = None
        # A decision change makes verification invalid, but the patched plan
        # is still safe to review and sync through the confirmation dialog.
        self.synchronize_button.setEnabled(
            bool(self._current_plan and self._current_plan.summary.included)
        )
        self._set_verify_state("idle")
        self._refresh_verify_button()

    def _refresh_estimated_summary(self) -> None:
        if not self._plan_stale:
            return
        plan = self._current_plan
        if (
            plan is not None
            and plan.decision_signature
            == decision_signature(self.comparison.model.decisions)
        ):
            # The plan summary is patched incrementally on every decision;
            # reuse it instead of walking all 661k changes again.
            summary = plan.summary
        else:
            with timed("ui.estimated_summary"):
                summary = self._estimated_plan_summary()
        self._apply_overview_statistics(summary, estimate=True)
        self.validate_plan_button.setEnabled(summary.included > 0)
        # The incremental plan patch may not have been able to update the
        # cached plan (for example when a folder row was excluded). The
        # estimate still shows actionable items, so keep Sync usable.
        self.synchronize_button.setEnabled(summary.included > 0)
        self._execution_gate.selection_changed(included=summary.included)

    @staticmethod
    def _timed_modified(decisions, changes) -> int:
        with timed("plan.estimated_modified", changes=len(changes)):
            return decisions.modified_count(changes)

    def _estimated_plan_summary(self):
        """ cheap summary from the visible decisions, not an execution plan."""
        from qpy_rsync.core.execution_plan import PlanSummary

        changes = self.comparison.model.changes
        decisions = self.comparison.model.decisions
        with timed("plan.estimated_excluded"):
            excluded = set(self.comparison.excluded_paths())
        # Expand once: checking `path or any ancestor in excluded` for every
        # item used to rebuild the ancestor string chain per change.
        excluded_ancestors = set(excluded)
        for path in excluded:
            parent = path.rpartition("/")[0]
            while parent:
                excluded_ancestors.add(parent)
                parent = parent.rpartition("/")[0]
        # Siblings share the inherited decision; cache it per directory
        # instead of walking the ancestor chain again for every item.
        inherited_cache: dict[str, object] = {}
        missing = object()
        counts = dict.fromkeys(
            ("creates", "updates", "metadata", "deletions", "kept"),
            0,
        )
        included = excluded_count = destructive = 0
        total_size = included_size = deleted_size = 0
        created_size = updated_delta = metadata_size = kept_size = 0
        for change in changes:
            action = change.action
            if action in {ChangeAction.NO_CHANGE, ChangeAction.MESSAGE}:
                continue
            path = str(change.path).rstrip("/")
            if path in excluded_ancestors:
                excluded_count += 1
                continue
            parent = path.rpartition("/")[0]
            inherited = inherited_cache.get(parent, missing)
            if inherited is missing:
                inherited = decisions.inherited(parent)
                inherited_cache[parent] = inherited
            selected = inherited is not ChangeDecision.EXCLUDE
            if not selected:
                if action is ChangeAction.DESTINATION_ONLY:
                    counts["kept"] += 1
                    if change.kind is not ObjectKind.DIRECTORY:
                        kept_size += int(
                            self.comparison.model._destination_size(change) or 0
                        )
                else:
                    excluded_count += 1
                continue
            included += 1
            size = int(change.size or 0)
            included_size += size
            if action in {ChangeAction.CREATE, ChangeAction.UPDATE_CONTENT}:
                total_size += size
            if action is ChangeAction.CREATE:
                counts["creates"] += 1
                if change.kind is not ObjectKind.DIRECTORY:
                    created_size += size
            elif action is ChangeAction.UPDATE_CONTENT:
                counts["updates"] += 1
                if change.kind is not ObjectKind.DIRECTORY:
                    updated_delta += size - int(
                        self.comparison.model._destination_size(change) or 0
                    )
            elif action is ChangeAction.UPDATE_METADATA:
                counts["metadata"] += 1
                if change.kind is not ObjectKind.DIRECTORY:
                    metadata_size += size
            elif action is ChangeAction.DELETE:
                counts["deletions"] += 1
                destructive += 1
                deleted_size += int(
                    self.comparison.model._destination_size(change) or 0
                )
        return PlanSummary(
            included=included,
            excluded=excluded_count,
            modified=self._timed_modified(decisions, changes),
            retained_destination_only=counts["kept"],
            destructive=destructive,
            creates=counts["creates"],
            updates=counts["updates"],
            metadata=counts["metadata"],
            deletions=counts["deletions"],
            deleted_size=deleted_size,
            backup_enabled=bool(
                self._profile().backup.enabled if self._active_profile else False
            ),
            total_size=total_size,
            included_size=included_size,
            created_size=created_size,
            updated_delta=updated_delta,
            metadata_size=metadata_size,
            kept_size=kept_size,
        )

    def _refresh_verify_button(self) -> None:
        self._update_verification_visibility()
        # A decision edit makes the plan stale even though the comparison is
        # still fresh. Show that with the same small badge the other buttons
        # use, never by painting the whole background.
        warning = self._plan_stale or self.comparison.model.stale
        self.validate_plan_button.setIcon(
            verify_icon(info=not warning and self._verify_state == "verified", warning=warning)
        )
        self.validate_plan_button.setToolTip(
            "Plan changed — press Verify Decisions to rebuild and verify."
            if self._plan_stale
            else "Verify Decisions"
        )

    def _refresh_plan_summary(self) -> None:
        if self._skip_next_plan_rebuild:
            self._skip_next_plan_rebuild = False
            return
        with timed("ui.plan_rebuild"):
            self._rebuild_plan_summary()

    def _rebuild_plan_summary(self) -> None:
        if self._active_profile is None:
            self._current_plan = None
            self._plan_paths = []
            self._plan_item_indices = []
            self._plan_items = {}
            self._plan_changes = {}
            self._last_excluded_paths = set()
            self._last_plan_summary = None
            self.overview.set_statistics(None)
            self.validate_plan_button.setEnabled(False)
            return
        self._update_excluded_count()
        with timed("plan.build", changes=len(self.comparison.model.changes)):
            self._current_plan = build_execution_plan(
                self._active_profile,
                self.comparison.model.changes,
                self.comparison.model.decisions,
                self.comparison.model.destination_metadata(),
            )
        with timed("plan.post_index", items=len(self._current_plan.items)):
            entries = sorted(
                (item.path, index)
                for index, item in enumerate(self._current_plan.items)
            )
            self._plan_paths = [path for path, _index in entries]
            self._plan_item_indices = [index for _path, index in entries]
            self._plan_items = {
                item.path: item for item in self._current_plan.items
            }
            self._plan_changes = {
                str(change.path).rstrip("/"): change
                for change in self.comparison.model.changes
            }
        with timed("plan.state_snapshot"):
            self._last_excluded_paths = set(self.comparison.excluded_paths())
            self._last_explicit_decisions = (
                self.comparison.model.decisions.explicit_items()
            )
            self._plan_comparison_unchanged = True
            self._plan_exec_hint = self._executable_hint(
                self.comparison.model.changes
            )
        self._plan_stale = False
        self._stale_summary_timer.stop()
        self._refresh_verify_button()
        self._show_plan_summary()

    def _show_plan_summary(self, *, log: bool = True, update_gate: bool = True) -> None:
        plan = self._current_plan
        if plan is None:
            return
        summary = plan.summary
        noun = "item" if summary.included == 1 else "items"
        text = (
            f"Selected: {summary.included} {noun}, "
            f"{format_size_journal(summary.total_size)}; "
            f"new {summary.creates}, updated {summary.updates}, "
            f"metadata {summary.metadata}, "
            f"deleted {summary.deletions}; "
            f"kept {summary.retained_destination_only}, unchecked {summary.excluded}, "
            f"modified {summary.modified}, destructive {summary.destructive}; "
            f"backup {'on' if summary.backup_enabled else 'off'}"
        )
        if log and text != self._last_plan_summary:
            self._last_plan_summary = text
            self._append_log(text)
        self._apply_overview_statistics(summary)
        self.validate_plan_button.setEnabled(summary.included > 0)
        self.synchronize_button.setEnabled(summary.included > 0)
        if update_gate:
            self._execution_gate.selection_changed(included=summary.included)

    def _validate_selected_plan(self) -> None:
        if self._operation_busy():
            self._reject_overlapping_operation()
            return
        self._backup_changed()
        if self._plan_stale:
            with timed("verify.plan_rebuild"):
                self._refresh_plan_summary()
        if self._current_plan is None or self._active_profile is None:
            return
        signature = decision_signature(self.comparison.model.decisions)
        freshness = check_plan_freshness(
            self._current_plan,
            self._profile(),
            self.comparison.model.changes,
            signature,
        )
        if not freshness.fresh:
            self._validated_plan = None
            self._verified_plan = None
            QMessageBox.warning(
                self,
                "Execution plan is stale",
                "Plan validation is blocked: " + "; ".join(freshness.reasons),
            )
            return
        if self._verification_enabled and self._verification_rsync:
            # Advanced opt-in: compare rsync's live view with the reviewed
            # plan. Mismatches are warnings, handled in _plan_validation_finished.
            self._plan_validation.validate(self._active_profile, self._current_plan)
            return
        # Verify against the comparison the user actually reviewed. A second
        # rsync dry run would re-scan the live tree and report unrelated
        # changes (browser profiles, caches) as mismatches. The plan and the
        # comparison come from the same snapshot, and the decisions are
        # path-based, so checking them locally is both exact and stable.
        self._plan_validation_started()
        mismatch = compare_plan_to_changes(
            self._current_plan,
            self.comparison.model.changes,
            self.comparison.model.decisions,
        )
        self._append_log(
            "Verification used the existing comparison; no second rsync run."
        )
        self._append_log("STATE verification-reused-comparison")
        self._plan_validation_finished(
            PlanValidationResult(mismatch.valid, mismatch, "", 0)
        )

    def _stop_verification(self) -> None:
        self._plan_validation.cancel()

    def _plan_validation_started(self) -> None:
        dialog = getattr(self, "_sync_dialog", None)
        if dialog is not None:
            dialog.verification_started()
        self._start_rsync_clock("verification")
        self._begin_bulk_logging()
        self._set_verify_spec()
        self._set_hovered_action("verify")
        self._execution_gate.verification_started()
        self.synchronize_button.setEnabled(False)
        self.validate_plan_button.setEnabled(False)
        self._set_verify_state("verifying")
        self._set_operation_controls(True)
        self.progress_bar.setVisible(True)
        self.progress_bar.setValue(0)
        self._set_progress_status("Verifying selected decisions...")
        self._set_state("Verifying selected decisions...")
        self._append_log("STATE verifying-selected-decisions")

    def _plan_validation_finished(self, result: PlanValidationResult) -> None:
        if self._closing:
            return
        self._log_rsync_elapsed("verification")
        self._set_operation_controls(False)
        self.validate_plan_button.setEnabled(True)
        self._set_verify_state("idle")
        if result.valid:
            self._validated_plan = self._current_plan
            self._verified_plan = self._current_plan
            self._execution_gate.verification_succeeded()
            self.synchronize_button.setEnabled(True)
            self._set_verify_state("verified")
            if self._current_plan is not None:
                summary = self._current_plan.summary
                noun = "item" if summary.included == 1 else "items"
                self._append_log(
                    "Decisions verified, selected: "
                    f"new {summary.creates}, updated {summary.updates}, "
                    f"metadata {summary.metadata}, "
                    f"deleted {summary.deletions}; "
                    f"{summary.included} {noun}, {format_size_journal(summary.total_size)}"
                )
            self.progress_bar.setValue(100)
            self.progress_bar.setVisible(False)
            self._set_progress_status("Selected decisions verified")
            self._set_state("Selected decisions verified.", "success")
            self._append_log("STATE decisions-verified")
            self._end_bulk_logging()
            dialog = getattr(self, "_sync_dialog", None)
            if dialog is not None:
                message = (
                    f"Decisions verified ({summary.included} item(s))."
                    if self._current_plan is not None
                    else "Decisions verified."
                )
                dialog.verification_finished(
                    True, message, second_dry_run=self._verification_rsync
                )
            return
        self._validated_plan = None
        self._verified_plan = None
        self._execution_gate.verification_failed()
        self.synchronize_button.setEnabled(False)
        missing = "\n".join(
            f"Missing: {path} ({action.value}, {kind})"
            for path, action, kind in result.mismatch.missing
        )
        unexpected = "\n".join(
            f"Unexpected: {path} ({action.value}, {kind})"
            for path, action, kind in result.mismatch.unexpected
        )
        detail = "\n".join(part for part in (missing, unexpected) if part)
        self._set_progress_status("Plan validation failed")
        self.progress_bar.setVisible(False)
        self._end_bulk_logging()
        # A live tree can produce thousands of mismatches. Keep the dialog
        # bounded: the detail area scrolls and the buttons stay reachable.
        box = QMessageBox(self)
        apply_close_only_hints(box)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Verification mismatch")
        box.setText(
            "The second rsync run saw a different set of changes than the "
            "comparison you reviewed. This is expected on a live directory "
            "that changes between the two runs. Review before continuing."
        )
        box.setInformativeText(
            f"{len(result.mismatch.missing)} missing, "
            f"{len(result.mismatch.unexpected)} unexpected item(s).\n\n"
            "Re-compare close to verification to reduce the difference, or "
            "disable the rsync check in Settings > Advanced if the live "
            "tree changes too often."
        )
        if detail:
            box.setDetailedText(detail)
        dialog = getattr(self, "_sync_dialog", None)
        if dialog is not None:
            dialog.verification_finished(
                False, "Verification found a mismatch."
            )
        box.setStandardButtons(QMessageBox.StandardButton.Ok)
        for line in detail.splitlines()[:50]:
            self._append_log(line, severity="error")
        if len(detail.splitlines()) > 50:
            self._append_log("... further mismatches omitted from the journal", severity="error")
        box.exec()
        self._set_state("Verification found a mismatch.", "warning")

    def _plan_validation_cancelled(self) -> None:
        dialog = getattr(self, "_sync_dialog", None)
        if dialog is not None:
            dialog.verification_finished(False, "Verification was cancelled.")
        self._cancel_requested = False
        if self._closing:
            return
        self._log_rsync_elapsed("verification")
        self._set_operation_controls(False)
        self._validated_plan = None
        self._verified_plan = None
        if self._execution_gate.state is ExecutionGateState.VERIFYING:
            self._execution_gate.verification_failed()
        self.synchronize_button.setEnabled(False)
        self.validate_plan_button.setEnabled(self._current_plan is not None)
        self._set_verify_state("idle")
        self._set_progress_status("Verification cancelled")
        self.progress_bar.setVisible(False)
        self._set_state("Verification was cancelled.", "warning")
        self._append_log("STATE verification-cancelled")
        self._end_bulk_logging()

    def _plan_validation_error(self, message: str) -> None:
        dialog = getattr(self, "_sync_dialog", None)
        if dialog is not None:
            dialog.verification_finished(False, message)
        self._log_rsync_elapsed("verification")
        self._set_operation_controls(False)
        self._validated_plan = None
        self._verified_plan = None
        if self._execution_gate.state is ExecutionGateState.VERIFYING:
            self._execution_gate.verification_failed()
        self.synchronize_button.setEnabled(False)
        self.validate_plan_button.setEnabled(self._current_plan is not None)
        self._set_verify_state("idle")
        self._set_progress_status("Plan validation failed")
        self.progress_bar.setVisible(False)
        self._set_state("Plan validation failed.", "error")
        self._append_log(message, severity="error")
        self._end_bulk_logging()
        QMessageBox.critical(self, "Plan validation failed", message)

    @staticmethod
    def _compare_after_checkbox(dialog: object) -> QCheckBox:
        """Return the dialog's enabled-by-default re-compare checkbox.

        The checkbox lives in the confirmation dialog; adding it from here
        keeps all of the confirmation flow in one place and avoids a second
        copy if the dialog grows its own checkbox later.
        """
        for box in dialog.findChildren(QCheckBox):  # type: ignore[attr-defined]
            if "Compare again after synchronization" in box.text():
                return box
        checkbox = QCheckBox("Compare again after synchronization", dialog)
        checkbox.setObjectName("compare-after-sync")
        checkbox.setChecked(True)
        checkbox.setToolTip(
            "Run a fresh dry run as soon as the transfer completes so the "
            "comparison and overview reflect the new state."
        )
        layout = dialog.layout()  # type: ignore[attr-defined]
        if layout is not None:
            buttons = getattr(dialog, "buttons", None)
            index = layout.indexOf(buttons) if buttons is not None else -1
            if index < 0:
                index = max(0, layout.count() - 1)
            layout.insertWidget(index, checkbox)
        return checkbox

    def _show_sync_confirmation(self) -> None:
        if (
            self._operation_busy()
            or self._execution_gate.state is ExecutionGateState.CONFIRMING
            or getattr(self, "_sync_dialog", None) is not None
        ):
            self._reject_overlapping_operation()
            return
        # The backup settings and the plan are checked before the dialog
        # opens, which can take a moment on a large comparison. Show that
        # the button was heard and let the interface repaint.
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setVisible(True)
        self._set_progress_status("Preparing the synchronization...")
        self._set_state("Preparing the synchronization...")
        QApplication.processEvents()
        self._backup_changed()
        QApplication.processEvents()
        plan = self._validated_plan or self._current_plan
        if (
            plan is None
            or self._active_profile is None
            or self._execution_gate.state
            not in (ExecutionGateState.SELECTION_READY, ExecutionGateState.VERIFIED)
        ):
            self.progress_bar.setVisible(False)
            QMessageBox.warning(
                self,
                "No selected decisions",
                "Compare the locations and select at least one decision first.",
            )
            return
        with timed("plan.freshness_check", changes=len(self.comparison.model.changes)):
            freshness = check_plan_freshness(
                plan,
                self._profile(),
                self.comparison.model.changes,
            )
        self._set_progress_status("Preparing the synchronization...")
        QApplication.processEvents()
        if not freshness.fresh:
            self._invalidate_validated_plan()
            self.progress_bar.setVisible(False)
            QMessageBox.warning(
                self,
                "Selected decisions are out of date",
                "Compare again: " + "; ".join(freshness.reasons),
            )
            return
        self._execution_gate.confirmation_opened()
        self._cleanup_dialog_filter()
        filter_context = temporary_decision_filter(plan)
        filter_path = filter_context.__enter__()
        self._dialog_filter_context = filter_context
        started = False
        try:
            use_fuzzy_tree, use_fuzzy_extended, use_fuzzy_link = (
                self._fuzzy_tree_flags(self._active_profile)
            )
            verify_command = ""
            if self._verification_rsync:
                try:
                    verify_command = shlex.join(
                        [
                            str(item)
                            for item in build_compare_spec(
                                self._active_profile, filter_file=filter_path
                            ).argv()
                        ]
                    )
                except ValueError:
                    verify_command = ""
            dialog = SyncConfirmationDialog(
                self._active_profile,
                plan,
                self,
                filter_path=filter_path,
                verified=self._validated_plan is not None,
                fuzzy_tree=use_fuzzy_tree,
                fuzzy_tree_extended=use_fuzzy_extended,
                fuzzy_tree_link=use_fuzzy_link,
                required=self._verification_enabled,
                verify_command=verify_command,
                comparison_hidden=self.log_docked(),
            )
            dialog.verify_requested.connect(self._validate_selected_plan)
            dialog.stop_requested.connect(self._stop_verification)
            self._sync_dialog = dialog
            checkbox = self._compare_after_checkbox(dialog)
            accepted = bool(dialog.exec())
            self._sync_dialog = None
            self._compare_after_sync = checkbox.isChecked()
            dry_run = bool(getattr(dialog, "dry_run_requested", lambda: False)())
            self._live_output_requested = bool(
                getattr(dialog, "live_output_requested", lambda: False)()
            )
            self._sync_dry_run = dry_run
            if not accepted:
                self._live_output_requested = False
                self._execution_gate.confirmation_cancelled()
                self.synchronize_button.setEnabled(True)
                self.progress_bar.setRange(0, 100)
                self.progress_bar.setValue(0)
                self.progress_bar.setVisible(False)
                self._set_progress_status("Synchronization cancelled.")
                self._set_state("Synchronization cancelled.", "warning")
                return
            self._fuzzy_tree_requested = use_fuzzy_tree
            self._fuzzy_tree_extended_requested = use_fuzzy_extended
            self._fuzzy_tree_link_requested = use_fuzzy_link
            self._fuzzy_tree_retried_stages = set()
            self._sync_retry_dry_run = dry_run
            self._sync_retry_plan = plan
            self._sync_retry_filter_path = filter_path
            try:
                self._sync_service.synchronize(
                    self._active_profile,
                    plan,
                    filter_path=filter_path,
                    dry_run=dry_run,
                    fuzzy_tree=use_fuzzy_tree,
                    fuzzy_tree_extended=use_fuzzy_extended,
                    fuzzy_tree_link=use_fuzzy_link,
                )
                started = True
            except ValueError as exc:
                self._execution_gate.confirmation_cancelled()
                self.synchronize_button.setEnabled(True)
                self._set_state("Synchronization blocked.", "error")
                QMessageBox.critical(self, "Synchronization blocked", str(exc))
        finally:
            if not started:
                self._cleanup_dialog_filter()

    def _cleanup_dialog_filter(self) -> None:
        context = self._dialog_filter_context
        self._dialog_filter_context = None
        if context is not None:
            context.__exit__(None, None, None)  # type: ignore[attr-defined]

    def _cancel_active_operation(self) -> None:
        service = self._running_service()
        if service is None:
            return
        if service is self._metadata_service or service is self._source_preload_service:
            self._cancel_background_compare()
            return
        if service is self._inventory_service:
            self._cancel_inventory_listing()
            return
        # Give immediate feedback; the cancelled callback only arrives once
        # rsync has actually terminated, which can take a few seconds.
        self._cancel_requested = True
        self._set_operation_controls(False)
        self._set_progress_status("Cancelling...")
        self._set_state("Cancelling...", "warning")
        self._set_status("Cancelling the running operation...", "warning")
        self._append_log("STATE cancel-requested")
        service.cancel()  # type: ignore[attr-defined]

    def _cancel_background_compare(self) -> None:
        """Cancel the destination metadata or source preload listing."""
        was_metadata = bool(self._metadata_pending or self._metadata_token)
        self._metadata_service.cancel()
        self._source_preload_service.cancel()
        self._metadata_watchdog.stop()
        self._metadata_token = 0
        self._source_preload_token = 0
        self._metadata_pending = False
        self._refresh_cancel_enabled()
        if was_metadata:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)
            self.progress_bar.setVisible(False)
            self._set_progress_status("Destination metadata listing cancelled")
            self._append_log(
                "Destination metadata listing cancelled; sizes and dates are "
                "not shown.",
                severity="warning",
            )
            self._finish_comparison_status()
            self._set_state(
                f"Comparison complete: {self._last_compare_count} changed "
                "item(s); destination metadata cancelled.",
                "success",
            )
        else:
            self._set_progress_status("Source inventory preload cancelled")
            self._append_log(
                "Source inventory preload cancelled.", severity="warning"
            )

    def _cancel_inventory_listing(self) -> None:
        """Cancel the unchanged-items inventory listing."""
        self._inventory_service.cancel()
        self._inventory_token = 0
        self._inventory_pending_key = None
        self._refresh_cancel_enabled()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        self._set_progress_status("Inventory cancelled")
        self._append_log("Inventory listing cancelled.", severity="warning")
        if self.show_unchanged.isChecked():
            self._set_status(
                "Unchanged listing cancelled; showing changed items only.",
                "warning",
            )
            self._set_comparison_changes(list(self._last_changed_changes))

    def _background_task_active(self) -> bool:
        return bool(
            self._metadata_pending
            or self._metadata_token
            or self._source_preload_token
            or self._inventory_token
        )

    def _refresh_cancel_enabled(self) -> None:
        self.cancel_button.setEnabled(
            bool(getattr(self, "_operation_active", False))
            or self._background_task_active()
        )

    def _operation_busy(self) -> bool:
        """True while a sync, verify, compare or pending cancel is active."""
        return bool(
            getattr(self, "_operation_active", False)
            or getattr(self, "_cancel_requested", False)
            or self._execution_gate.state
            in (
                ExecutionGateState.VERIFYING,
                ExecutionGateState.EXECUTING,
            )
            or self._service.state
            in (ProcessState.STARTING, ProcessState.RUNNING)
        )

    def _reject_overlapping_operation(self) -> None:
        self._set_status(
            "Another operation is already running; wait for it to finish "
            "or cancel it first.",
            "warning",
        )

    def _running_service(self) -> object | None:
        """Return the service of the operation that is currently running."""
        if self._execution_gate.state is ExecutionGateState.EXECUTING:
            return self._sync_service
        if self._execution_gate.state is ExecutionGateState.VERIFYING:
            return self._plan_validation
        if self._service.state in (
            ProcessState.STARTING,
            ProcessState.RUNNING,
        ):
            return self._service
        if self._metadata_pending or self._metadata_token:
            return self._metadata_service
        if self._source_preload_token:
            return self._source_preload_service
        if self._inventory_token:
            return self._inventory_service
        return None

    def _reset_pause_button(self) -> None:
        self.pause_button.setChecked(False)
        self.pause_button.setText("Pause")
        self.pause_button.setToolTip(_PAUSE_TOOLTIP)

    def _set_operation_controls(self, enabled: bool) -> None:
        """Enable Cancel/Pause only while an rsync operation is running."""
        self._operation_active = enabled
        if enabled:
            # A running operation replaces the temporary command preview.
            self._clear_command_preview()
        self._refresh_cancel_enabled()
        self.pause_button.setEnabled(enabled)
        if not enabled:
            self._reset_pause_button()

    def _toggle_pause(self) -> None:
        """Suspend or continue the running rsync operation."""
        service = self._running_service()
        if service is None:
            self.pause_button.setChecked(False)
            return
        if self.pause_button.isChecked():
            if not service.pause():  # type: ignore[attr-defined]
                self.pause_button.setChecked(False)
                self._set_status("The operation could not be paused.", "warning")
                return
            self.pause_button.setText("Resume")
            self.pause_button.setToolTip(_RESUME_TOOLTIP)
            self._set_progress_status("Paused")
            self._set_status(
                "The rsync operation is paused. Continue it with the Pause button.",
                "warning",
            )
            self._append_log("STATE operation-paused")
            return
        if not service.resume():  # type: ignore[attr-defined]
            self._set_status("The operation could not be continued.", "warning")
            return
        self.pause_button.setText("Pause")
        self.pause_button.setToolTip(_PAUSE_TOOLTIP)
        self._set_progress_status("Continuing...")
        self._set_status("The rsync operation continues.", "info")
        self._append_log("STATE operation-resumed")

    def _set_busy_controls(self, busy: bool) -> None:
        self.compare_button.setEnabled(not busy)
        self.validate_plan_button.setEnabled(False if busy else self._current_plan is not None)
        self.synchronize_button.setEnabled(False)
        self.swap_button.setEnabled(not busy)
        self.filters_button.setEnabled(not busy)
        self.inventory_after_compare_button.setEnabled(not busy)
        self.sync_mode.setEnabled(not busy)
        self.source_edit.setEnabled(not busy)
        self.destination_edit.setEnabled(not busy)
        self.enable_backup.setEnabled(not busy)
        if busy:
            self.backup_edit.setEnabled(False)
            self.backup_browse.setEnabled(False)
            self.protect_backup.setEnabled(False)
        else:
            self._update_backup_controls()
        self._set_operation_controls(busy)

    def _retry_without_fuzzy_tree(self, message: str) -> bool:
        """Step down link -> extended -> plain -> off when a remote rejects it."""
        if (
            self._closing
            or not getattr(self, "_fuzzy_tree_requested", False)
            or self._active_profile is None
            or getattr(self, "_sync_retry_plan", None) is None
            or self._sync_retry_filter_path is None
        ):
            return False
        exit_code = int(getattr(self._sync_service, "last_exit_code", 0) or 0)
        stderr = str(getattr(self._sync_service, "last_stderr", "") or message)
        stage = rejected_fuzzy_tree_option(exit_code, stderr)
        if stage is None and fuzzy_tree_baseline_filter_refused(stderr):
            stage = "fuzzy-tree-baseline-filter"
        if stage is None or stage in self._fuzzy_tree_retried_stages:
            return False
        dry_run = bool(getattr(self, "_sync_retry_dry_run", False))
        if stage == "fuzzy-tree-link":
            if not self._fuzzy_tree_link_requested:
                return False
            self._fuzzy_tree_retried_stages.add(stage)
            self._fuzzy_tree_link_requested = False
            self._fuzzy_tree_link_unavailable = True
            self._append_log(
                "Remote rsync lacks --fuzzy-tree-link; repeating without "
                "inode sharing."
            )
            self._set_progress_status(
                "Remote rsync has no --fuzzy-tree-link; repeating "
                + ("the dry run " if dry_run else "")
                + "without inode sharing."
            )
        elif stage == "fuzzy-tree-baseline-filter":
            self._fuzzy_tree_retried_stages.add(stage)
            self._fuzzy_tree_requested = False
            self._fuzzy_tree_extended_requested = False
            self._fuzzy_tree_link_requested = False
            self._fuzzy_tree_unavailable = True
            self._append_log(
                "Remote rsync only has baseline --fuzzy-tree, which cannot "
                "be combined with filters; repeating "
                + ("the dry run " if dry_run else "")
                + "without tree matching."
            )
            self._set_progress_status(
                "Remote rsync only has baseline --fuzzy-tree; repeating "
                + ("the dry run " if dry_run else "")
                + "without tree matching."
            )
        elif stage == "fuzzy-tree-extended":
            if not self._fuzzy_tree_extended_requested:
                return False
            self._fuzzy_tree_retried_stages.add(stage)
            self._fuzzy_tree_requested = False
            self._fuzzy_tree_extended_requested = False
            self._fuzzy_tree_extended_unavailable = True
            self._fuzzy_tree_unavailable = True
            if self._fuzzy_tree_link_requested:
                self._fuzzy_tree_link_requested = False
                self._fuzzy_tree_link_unavailable = True
            self._append_log(
                "Remote rsync lacks --fuzzy-tree-extended; repeating "
                + ("the dry run " if dry_run else "")
                + "without tree matching."
            )
            self._set_progress_status(
                "Remote rsync has no --fuzzy-tree-extended; repeating "
                + ("the dry run " if dry_run else "")
                + "without tree matching."
            )
        elif stage == "fuzzy-tree":
            self._fuzzy_tree_retried_stages.add(stage)
            self._fuzzy_tree_unavailable = True
            self._fuzzy_tree_requested = False
            self._fuzzy_tree_extended_requested = False
            self._fuzzy_tree_link_requested = False
            self._append_log(
                "Remote rsync does not support tree-basis detection; "
                + ("repeating the dry run without it." if dry_run else "repeating without it.")
            )
            self._set_progress_status(
                "Remote rsync has no --fuzzy-tree; repeating "
                + ("the dry run " if dry_run else "")
                + "without it."
            )
        else:
            return False
        try:
            self._sync_service.synchronize(
                self._active_profile,
                self._sync_retry_plan,
                filter_path=self._sync_retry_filter_path,
                dry_run=dry_run,
                fuzzy_tree=self._fuzzy_tree_requested,
                fuzzy_tree_extended=self._fuzzy_tree_extended_requested,
                fuzzy_tree_link=self._fuzzy_tree_link_requested,
            )
        except Exception as exc:  # noqa: BLE001 - fall through to the real error
            self._append_log(f"Retry without fuzzy-tree failed: {exc}")
            return False
        return True

    def _sync_started(self) -> None:
        self._tree_basis_summary.reset()
        self._start_rsync_clock("synchronization")
        self._begin_bulk_logging()
        self._set_hovered_action("synchronize")
        self._execution_gate.execution_started()
        self._set_busy_controls(True)
        self.comparison.set_stale(True, block_views=True)
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self._set_progress_status("Synchronizing...")
        self._set_state("Synchronizing...")
        self._set_status("Synchronization is running. The selected decisions are applied now.", "warning")
        self._append_log("STATE synchronization-started")

    def _sync_spec(self, spec: object) -> None:
        self._log_spec(spec)
        if not self._live_output_requested:
            return
        from .output_window import RsyncOutputWindow

        if self._log_instead_of_comparison:
            self._show_embedded_log_window()
            self._live_output_window = self._embedded_log_window
        elif self._live_output_window is None or (
            self._live_output_window.is_embedded()
        ):
            self._live_output_window = RsyncOutputWindow(self)
            self._live_output_window.set_action_colours()
        argv = spec.argv() if hasattr(spec, "argv") else [str(spec)]
        title = (
            "synchronization dry run"
            if getattr(self, "_sync_dry_run", False)
            else "synchronization"
        )
        # With raw logging off the live window is the only record of the
        # run, so it must not discard early lines to the anti-freeze caps.
        self._live_output_window.set_retain_all(
            not (
                self._log_file_enabled
                and self._rsync_output_logging
                and self._rsync_log_synchronization
            )
        )
        self._live_output_window.begin_run(
            title, shlex.join([str(item) for item in argv])
        )
        if self.log_docked():
            self.docked_search_refresh(self.comparison.search_edit.text())

    def _append_live_line(self, line: str) -> None:
        if not self._live_output_requested or self._live_output_window is None:
            return
        self._live_output_window.append_live_raw(line)

    def _finish_live_output(self, status: str) -> None:
        if not self._live_output_requested:
            return
        self._live_output_requested = False
        if self._live_output_window is None:
            return
        self._live_output_window._flush_live_batch()
        self._live_output_window.finish_run(status)

    def _sync_progress(self, progress: object) -> None:
        if self._closing:
            return
        percent = getattr(progress, "percent", 0)
        completed = getattr(progress, "files_completed", 0)
        remaining = getattr(progress, "files_remaining", 0)
        self.progress_bar.setValue(int(percent))
        self._set_progress_status(
            f"Synchronizing... {int(percent)}% ({completed} items transferred, "
            f"{remaining} remaining)"
        )

    def _sync_finished(self, result: SyncResult) -> None:
        self._cleanup_dialog_filter()
        self._finish_live_output(
            "Complete" if result.exit_code == 0 else "Failed"
        )
        if self._closing:
            return
        self._log_rsync_elapsed("synchronization")
        self._journal_tree_basis_summary()
        if (
            result.exit_code == 0
            and getattr(self, "_fuzzy_tree_requested", False)
            and self._active_profile is not None
            and EndpointKind.SSH
            in {self._active_profile.source.kind, self._active_profile.destination.kind}
        ):
            retried = getattr(self, "_fuzzy_tree_retried_stages", set())
            if (
                getattr(self, "_fuzzy_tree_link_requested", False)
                and "fuzzy-tree-link" not in retried
            ):
                self._append_log("Remote rsync --fuzzy-tree-link: supported")
            elif (
                getattr(self, "_fuzzy_tree_extended_requested", False)
                and "fuzzy-tree-extended" not in retried
            ):
                self._append_log(
                    "Remote rsync --fuzzy-tree-extended: supported"
                )
            elif "fuzzy-tree" not in retried:
                self._append_log("Remote rsync --fuzzy-tree: supported")
        omitted_fuzzy_tree = bool(
            getattr(self, "_fuzzy_tree_unavailable", False)
            and self._active_profile is not None
            and getattr(self._active_profile.transfer, "fuzzy_tree", False)
        )
        self._fuzzy_tree_requested = False
        self._fuzzy_tree_extended_requested = False
        self._fuzzy_tree_link_requested = False
        self._sync_retry_filter_path = None
        self._sync_retry_plan = None
        self.progress_bar.setValue(100)
        self.progress_bar.setVisible(False)
        self._set_progress_status("Synchronization completed")
        self._execution_gate.execution_completed()
        self._append_log(
            f"STATE synchronization-completed exit_code={result.exit_code}"
        )
        self._end_bulk_logging()
        self._set_busy_controls(False)
        self._validated_plan = None
        self._verified_plan = None
        self._current_plan = None
        self._last_plan_summary = None
        # The comparison no longer describes the destination. Mark it stale
        # and leave the refresh to the user; auto-comparing used to wipe the
        # journal and hide the record of the sync that just finished.
        self._sync_generated_stale = True
        self.comparison.set_stale(True, block_views=True)
        self._sync_generated_stale = False
        self._invalidate_plan_context()
        self._set_state(_STALE_STATE_TEXT, "stale")
        self._play_completion_sound(
            "success" if result.exit_code == 0 else "error"
        )
        if result.exit_code == 0 and getattr(self, "_compare_after_sync", True):
            self._set_status(
                "Synchronization complete: comparing again.",
                "success",
            )
            self._append_log("STATE recompare-after-sync")
            QTimer.singleShot(0, self._compare)
        else:
            suffix = (
                " Remote rsync lacks --fuzzy-tree; synchronization will "
                "omit it."
                if omitted_fuzzy_tree and getattr(self, "_sync_dry_run", False)
                else ""
            )
            self._set_status(
                f"Synchronization completed with rsync status {result.exit_code}. "
                "Click Compare to refresh the comparison." + suffix,
                "success" if result.exit_code == 0 else "warning",
            )

    def _sync_error(self, message: str, cancelled: bool = False) -> None:
        self._cancel_requested = False
        if not cancelled and self._retry_without_fuzzy_tree(message):
            return
        self._finish_live_output("Cancelled" if cancelled else "Failed")
        self._fuzzy_tree_requested = False
        self._fuzzy_tree_extended_requested = False
        self._fuzzy_tree_link_requested = False
        self._sync_retry_filter_path = None
        self._sync_retry_plan = None
        self._cleanup_dialog_filter()
        if self._closing:
            return
        self._log_rsync_elapsed("synchronization")
        self._journal_tree_basis_summary()
        if self._execution_gate.state is ExecutionGateState.EXECUTING:
            if cancelled:
                self._execution_gate.execution_cancelled()
            else:
                self._execution_gate.execution_failed()
        self._append_log(
            "STATE synchronization-cancelled"
            if cancelled
            else "STATE synchronization-failed"
        )
        self._set_busy_controls(False)
        self.progress_bar.setVisible(False)
        self.comparison.set_stale(True, block_views=True)
        self._invalidate_plan_context()
        self._append_log(
            message, severity="warning" if cancelled else "error"
        )
        self._end_bulk_logging()
        self._set_state(
            "Synchronization cancelled" if cancelled else "Synchronization failed",
            "warning" if cancelled else "error",
        )
        self._set_status(
            "Synchronization was cancelled; compare again before retrying."
            if cancelled
            else "Synchronization failed; review diagnostics and compare again.",
            "error",
        )
        if not cancelled:
            QMessageBox.critical(self, "Synchronization failed", message)

    def _compare_if_ready(self) -> None:
        if self.source_edit.text().strip() and self.destination_edit.text().strip():
            self._compare()

    def _compare(self) -> None:
        compare_running = self._service.state in (
            ProcessState.STARTING,
            ProcessState.RUNNING,
        )
        if (
            (self._operation_busy() and not compare_running)
            or self._execution_gate.state is ExecutionGateState.CONFIRMING
            or getattr(self, "_sync_dialog", None) is not None
        ):
            self._reject_overlapping_operation()
            return
        if not self.preserve_button.isChecked():
            answer = QMessageBox.warning(
                self,
                "Fresh comparison",
                "Preserve decisions is off. This comparison will discard all "
                "manual include and exclude decisions. Check the box to keep "
                "them, or continue to start fresh.",
                QMessageBox.StandardButton.Ok | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if answer != QMessageBox.StandardButton.Ok:
                # The user declined a fresh comparison. Keep the existing
                # comparison browsable but make it explicit that it is stale
                # and that Compare did not start.
                self.comparison.set_stale(True, block_views=True)
                self._set_state(_STALE_STATE_TEXT, "stale")
                self._set_status(
                    "Compare cancelled: enable Preserve Decisions to keep "
                    "decisions, or click Compare to start fresh.",
                    "warning",
                )
                self._append_log("STATE comparison-cancelled-by-user")
                return
        try:
            profile = self._profile()
            use_fuzzy_tree, use_fuzzy_extended, use_fuzzy_link = (
                self._fuzzy_tree_flags(profile)
            )
            self._fuzzy_tree_requested = use_fuzzy_tree
            self._fuzzy_tree_extended_requested = use_fuzzy_extended
            self._fuzzy_tree_link_requested = use_fuzzy_link
            self._fuzzy_tree_retried_stages = set()
            spec = build_compare_spec(
                profile,
                fuzzy_tree=use_fuzzy_tree,
                fuzzy_tree_extended=use_fuzzy_extended,
                fuzzy_tree_link=use_fuzzy_link,
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid location", str(exc))
            return
        missing = self._missing_local_directories(profile)
        if missing:
            self._warn_missing_local_directories(missing, "Comparison")
            return
        self._flush_log()
        # Keep the journal: it is the running record of the session and is
        # cleared only when the user asks for that. A new Compare appends its
        # own "STATE comparing" marker below the previous operations.
        self._last_backup_message = None
        self._last_plan_summary = None
        self._compare_generation += 1
        if self._service.state in (ProcessState.STARTING, ProcessState.RUNNING):
            self._service.cancel()
        self._active_profile = profile
        self._comparison_profile = profile
        self._set_location_baseline()
        self._prepare_decision_preservation(profile)
        self._append_log("$ " + shlex.join(spec.argv()))
        self._service.compare(
            profile,
            fuzzy_tree=use_fuzzy_tree,
            fuzzy_tree_extended=use_fuzzy_extended,
            fuzzy_tree_link=use_fuzzy_link,
        )

    def _comparison_sorted(self, column: int, order: object) -> None:
        """Report the new order of the comparison."""
        labels = {
            0: "Item",
            1: "Items",
            2: "Size",
            3: "Modified",
            4: "Decisions",
            5: "Item",
            6: "Items",
            7: "Size",
            8: "Modified",
        }
        label = labels.get(int(column), "the selected column")
        direction = (
            "descending" if order == Qt.SortOrder.DescendingOrder else "ascending"
        )
        self._set_status(
            f"Sorted by {label} ({direction}). Click the header again to reverse the order.",
            "info",
        )
        self._append_log(f"STATE comparison-sorted column={column} order={direction}")

    def _overview_sync_enabled(self) -> bool:
        bar = getattr(self, "action_filters", None)
        return bool(bar is not None and bar.overview_sync())

    def _apply_overview_statistics(self, summary, *, estimate: bool = False) -> None:
        """Show plan statistics in Sync mode, visual ones in Visual mode."""
        if self._overview_sync_enabled():
            self.overview.set_statistics(summary, estimate=estimate)
            return
        model = getattr(self.comparison, "model", None)
        visual = getattr(model, "visual_summary", None)
        if visual is not None:
            self.overview.set_statistics(visual())
        else:
            self.overview.set_statistics(summary, estimate=estimate)

    def _overview_sync_toggled(self, enabled: bool) -> None:
        self.comparison.model.set_overview_sync_mode(bool(enabled))
        if self._hybrid_view is not None:
            self._hybrid_view.set_overview_sync_mode(bool(enabled))
            return
        self._overview_updated("display")
        if enabled:
            self._refresh_estimated_summary()
        else:
            self._apply_overview_statistics(None)

    def _overview_updated(
        self, kind: str = "new", paths: set[str] | None = None
    ) -> None:
        """Refresh the overview with the items the filters show."""
        root_name = ""
        if self._active_profile is not None:
            root_name = self._active_profile.source.path.rstrip("/").rsplit("/", 1)[-1]
        with timed("ui.overview_update"):
            # The comparison model collected these totals during its own
            # filter pass, so the overview never rescans the whole list.
            if kind == "new":
                self.overview.set_paths(
                    self.comparison.model.all_folder_paths(), root_name
                )
            self.overview.set_aggregates(
                self.comparison.model.overview_aggregates(), root_name
            )
            if not self._overview_sync_enabled():
                self._apply_overview_statistics(None)
            self._update_excluded_count()
        if kind == "display":
            return
        if kind == "new":
            self._refresh_plan_summary()
            self._baseline_plan = self._current_plan
            return
        self._mark_plan_stale()

    def _overview_folder_activated(self, path: str) -> None:
        """Select a folder of the overview in the tree panes."""
        if self._hybrid_view is not None:
            self._hybrid_view.select_path(path, focus=True)
        else:
            self.comparison.select_path(path)

    def _log_diff_command(self, spec: object) -> None:
        """Show the staging command before its rsync run blocks the UI."""
        self._log_spec(spec)
        self.log.repaint()
        self.status_edit.repaint()

    def _open_diff_tool(self, change: object) -> None:
        if self._active_profile is None:
            return
        path = getattr(change, "path", "")
        self._set_state(f"Preparing diff for {path}...")
        self._append_log(f"Preparing diff for {path}...")
        previous_visible = self.progress_bar.isVisible()
        previous_range = (self.progress_bar.minimum(), self.progress_bar.maximum())
        previous_value = self.progress_bar.value()
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, 0)
        self._set_progress_status("Preparing the diff tool...")
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        QApplication.processEvents()
        diff_tool = self._diff_tool
        diff_name = diff_tool.name or "Diff Tool"
        configured = diff_tool.command.strip()
        if configured:
            try:
                shlex.split(configured)
            except ValueError as exc:
                self._set_state("Diff tool unavailable", "error")
                self._set_status(
                    f"The diff tool command cannot be parsed: {exc}", "error"
                )
                QMessageBox.information(
                    self, "Diff tool unavailable", f"The command cannot be parsed: {exc}"
                )
                return
        try:
            request = build_diff_request(
                self._active_profile,  # type: ignore[arg-type]
                change,
                tool=(
                    DiffTool(name=diff_name, executable=shlex.split(configured)[0])
                    if configured
                    else None
                ),
                on_command=self._log_diff_command,
                on_log=self._append_rsync_log,
            )
        except DiffToolError as exc:
            self._set_state("Diff tool unavailable", "error")
            self._set_status(str(exc), "error")
            QMessageBox.information(self, "Diff tool unavailable", str(exc))
            return
        finally:
            QApplication.restoreOverrideCursor()
            self.progress_bar.setRange(*previous_range)
            self.progress_bar.setValue(previous_value)
            self.progress_bar.setVisible(previous_visible)
        if request.staging_directory is not None:
            self._diff_staging_directories.append(request.staging_directory)
        if configured:
            # The command of the user decides where the two files go.
            context = ToolContext(
                picked_full_path=str(request.source),
                picked_directory=str(request.source.parent),
                picked_name=request.source.name,
                other_full_path=str(request.destination),
                other_directory=str(request.destination.parent),
                other_name=request.destination.name,
                picked_endpoint=self._active_profile.source,  # type: ignore[attr-defined]
                other_endpoint=self._active_profile.destination,  # type: ignore[attr-defined]
                tool_name=diff_name,
                options=diff_tool.options,
            )
            try:
                argv = build_tool_command(
                    ExternalTool(
                        name=diff_name,
                        command=configured,
                        options=diff_tool.options,
                        is_diff=True,
                    ),
                    context,
                )
            except ExternalToolError as exc:
                self._set_state("Diff tool unavailable", "error")
                self._set_status(str(exc), "error")
                QMessageBox.information(self, "Diff tool unavailable", str(exc))
                return
            executable = argv[0]
            arguments = argv[1:]
        else:
            executable = request.tool.executable
            arguments = [str(request.source), str(request.destination)]
        argv = [executable, *arguments]
        if not self._launch_tool(diff_tool, argv, str(request.source.parent)):
            QMessageBox.information(
                self,
                "Diff tool unavailable",
                f"Could not start {executable}.",
            )
            return
        self._set_state(
            f"Opened {path} in {request.tool.name}.",  # type: ignore[attr-defined]
            "success",
        )

    def _launch_tool(
        self, tool: ExternalTool, argv: list[str], working_directory: str
    ) -> bool:
        """Run a tool honoring its journal/terminal flags (Qt ``launchTool``)."""
        self._append_log("$ " + shlex.join(argv))
        if tool.terminal:
            terminal = build_terminal_invocation(argv)
            if terminal is None:
                self._set_status(
                    "No terminal emulator found. Install x-terminal-emulator, "
                    "konsole, xfce4-terminal, gnome-terminal or xterm.",
                    "error",
                )
                return False
            try:
                subprocess.Popen(
                    terminal, cwd=working_directory or None, start_new_session=True
                )
            except OSError as exc:
                self._set_status(f"Could not start terminal: {exc}", "error")
                return False
            self._set_state(f"Started {tool.name} in a terminal.", "success")
            return True
        if tool.journal:
            try:
                result = subprocess.run(
                    argv,
                    cwd=working_directory or None,
                    capture_output=True,
                    text=True,
                    check=False,
                )
            except OSError as exc:
                self._set_status(f"Could not start {tool.name}: {exc}", "error")
                self._set_state(f"{tool.name} could not start", "error")
                return False
            for line in (result.stdout + result.stderr).splitlines():
                if line.strip():
                    self._append_log(f"{tool.name}: {line.strip()}")
            self._append_log(
                f"{tool.name} finished (normal, exit {result.returncode})"
            )
            self._set_state(f"{tool.name} finished.", "success")
            return True
        try:
            subprocess.Popen(
                argv,
                cwd=working_directory or None,
                start_new_session=True,
            )
        except OSError as exc:
            self._set_status(f"Could not start {tool.name}: {exc}", "error")
            self._set_state(f"{tool.name} could not start", "error")
            return False
        self._set_state(f"Started {tool.name}.", "success")
        return True

    def _run_external_tool(
        self, name: str, path: str, side: str, is_directory: bool
    ) -> None:
        """Run one of the tools the user configured on an item."""
        tool = next(
            (
                tool
                for tool in self._external_tools
                if tool.name == name and tool.enabled
            ),
            None,
        )
        if tool is None:
            return
        profile = self._active_profile
        if profile is None:
            self._set_status("No profile is loaded.", "error")
            return
        picked = profile.source if side == "source" else profile.destination
        other = profile.destination if side == "source" else profile.source
        context = item_context(
            path,
            is_directory=is_directory,
            picked_root=picked.path,
            other_root=other.path,
            picked_endpoint=picked,
            other_endpoint=other,
            tool_name=tool.name,
            options=tool.options,
        )
        try:
            argv = build_tool_command(tool, context)
        except ExternalToolError as exc:
            self._set_status(str(exc), "error")
            self._set_state("The tool command cannot be used", "error")
            return
        # The tool starts in the folder of the item, when that folder is on
        # this machine.
        working_directory = context.picked_directory
        if working_directory and not Path(working_directory).is_dir():
            working_directory = ""
        self._launch_tool(tool, argv, working_directory)

    def _comparison_started(self) -> None:
        self._tree_basis_summary.reset()
        self._decisions_preserved = False
        self._unchanged_loaded = False
        self._update_preserve_button()
        self._update_inventory_button()
        self._comparison_announced = False
        self._active_compare_generation = self._compare_generation
        self._start_rsync_clock("dry run")
        self._begin_bulk_logging()
        self._set_hovered_action("compare")
        self._inventory_service.cancel()
        self._inventory_token = 0
        self._inventory_pending_key = None
        # The metadata of the previous comparison no longer describes the
        # destination.
        self.comparison.set_destination_metadata({})
        # Exclusions and folds only live in memory, so a new comparison
        # starts with an empty exclusion and every folder open.
        exclusion = getattr(self.comparison.model, "exclusion", None)
        if exclusion is not None:
            exclusion.clear()
        self.comparison.clear_collapsed()
        self.action_filters.set_excluded_count(0)
        self.compare_button.setEnabled(False)
        self._set_operation_controls(True)
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self._set_state("Comparing...")
        self._set_progress_status("Comparing... building file list")
        self._append_log("STATE comparing")

    def _comparison_items(self, count: int) -> None:
        """Report how many items the dry run has found so far."""
        if self._closing:
            return
        self._set_progress_status(f"Comparing... {count:,} item(s) found")

    def _comparison_progress(self, _progress: object) -> None:
        # rsync's incremental counter has no stable total for a dry run. Its
        # values can fall when rsync revises the total, so it must not drive
        # the visible count: _comparison_items owns that label and uses the
        # monotonically growing number of parsed changes.
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setValue(0)

    def _comparison_cancelled(self) -> None:
        if self._closing:
            return
        self._cancel_requested = False
        self._log_rsync_elapsed("dry run")
        self.compare_button.setEnabled(True)
        self._set_operation_controls(False)
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setVisible(False)
        self.comparison.set_stale(True, block_views=True)
        self._set_progress_status("Comparison cancelled")
        self._set_state("Comparison cancelled", "warning")
        self._set_status("Comparison was cancelled. The previous comparison was left unchanged.", "warning")
        self._append_log("STATE comparison-cancelled")
        self._end_bulk_logging()

    def _comparison_finished(self, result: CompareResult) -> None:
        if self._closing:
            return
        if self._active_compare_generation != self._compare_generation:
            # A newer Compare was started while this one was finishing.
            return
        self._set_cached_destination(None)
        self._inventory_service.set_cached_source(None)
        self._cached_source_paths = None
        self._showing_unchanged = False
        self._last_phase_started = time.monotonic()
        self._log_rsync_elapsed("dry run")
        self._save_recent_profile()
        self.compare_button.setEnabled(True)
        self._set_operation_controls(False)
        self.progress_bar.setValue(100)
        self.progress_bar.setVisible(False)
        self._set_progress_status("Comparison completed")
        self._last_changed_changes = list(result.parsed.changes)
        self.comparison.model.preserve_decisions = getattr(
            self, "_preserve_for_compare", self._preserve_decisions
        )
        self.comparison.model.detect_inherited_conflicts = (
            self._detect_inherited_conflicts
        )
        if getattr(self, "_preserve_reason", ""):
            self._append_log(
                f"Decisions reset for this comparison: {self._preserve_reason}."
            )
        elif getattr(self, "_preserve_for_compare", False):
            self._append_log("Decisions preserved for this comparison.")
        self._last_compare_locations = getattr(
            self, "_next_compare_locations", self._last_compare_locations
        )
        self._last_compare_filters = getattr(
            self, "_next_compare_filters", self._last_compare_filters
        )
        self.comparison.source_root = self._active_profile.source.path.rstrip("/")
        self.comparison.destination_root = self._active_profile.destination.path.rstrip("/")
        self.comparison.source_is_local = (
            self._active_profile.source.kind is EndpointKind.LOCAL
        )
        self.comparison.destination_is_local = (
            self._active_profile.destination.kind is EndpointKind.LOCAL
        )
        view_started = time.monotonic()
        metadata_started = self._fetch_destination_metadata()
        self._apply_inventory_after_compare()
        self._append_log(
            f"Comparison view built in {time.monotonic() - view_started:.2f} s."
        )
        discarded = self.comparison.model.discarded_decisions
        conflicts = self.comparison.model.conflicts()
        if discarded or conflicts:
            self._append_log(
                f"{discarded} decision(s) dropped; "
                f"{len(conflicts)} still on the list need review."
            )
            self._set_status(
                "Some decisions no longer apply — review the highlighted items.",
                "warning",
            )
        self._decisions_preserved = bool(
            getattr(self, "_preserve_for_compare", self._preserve_decisions)
            and self.comparison.model.decisions.has_explicit()
        )
        self.comparison.set_stale(False)
        self._update_preserve_button()
        self._update_inventory_button()
        self._set_location_baseline()
        if self._preserve_before_force is not None:
            restore = self._preserve_before_force
            self._preserve_before_force = None
            self._set_preserve_checked(restore)
            self._preserve_decisions = restore
            self.comparison.model.preserve_decisions = restore
            settings = app_settings()
            settings.setValue("decisions/preserve", restore)
            settings.sync()
            self._append_log(
                "Preserve decisions restored after the fresh comparison."
            )
        self._update_filter_summary(stale=False)
        self._set_locations_stale(False)
        self._validated_plan = None
        self._verified_plan = None
        # comparison.set_changes() below emits changes_updated and rebuilds
        # the plan; avoid a second full rebuild here.
        for message in result.parsed.diagnostics:
            if parse_tree_basis_line(message) is None:
                self._append_log(message)
        self._journal_tree_basis_summary()
        self._last_compare_count = len(result.parsed.changes)
        if metadata_started:
            self._metadata_pending = True
            self._metadata_watchdog.start()
            self._refresh_cancel_enabled()
            self.progress_bar.setRange(0, 0)
            self._set_progress_status("Gathering destination metadata...")
        else:
            self._finish_comparison_status()
        # The beep and the "complete" state are announced by
        # _finish_comparison_status(), which runs only after the destination
        # metadata listing has finished (or failed/timed out).


    def _add_shortcut(self, key: str, slot) -> None:
        shortcut = QShortcut(QKeySequence(key), self)
        # WindowShortcut can be swallowed by the focused input/table widget;
        # these are global pane/action shortcuts and must work from anywhere.
        shortcut.setContext(Qt.ShortcutContext.ApplicationShortcut)
        shortcut.activated.connect(lambda: slot())
        self._shortcuts.append(shortcut)

    def _visible_pane_column(self, tree) -> int:
        """Return the column shown by the focused pane's own view."""
        native = self._native_pane_widgets()
        if native is not None:
            for pane, widget in enumerate(native):
                if tree is widget:
                    return (0, 4, 5)[pane]
        model = tree.model()
        if tree is getattr(self.comparison, "action", None):
            return getattr(model, "ACTION", 4)
        if tree is getattr(self.comparison, "destination", None):
            return getattr(model, "DESTINATION_NAME", 5)
        return getattr(model, "SOURCE_NAME", 0)

    def _focus_compare_pane(self, tree) -> None:
        """Focus a compare pane with a current item in a visible column.

        A QTableView that has never been clicked has no current index. Giving
        it focus alone leaves arrow keys and further shortcuts inert, and the
        first arrow press only parks the cursor on row zero without a real
        selection. Set the current item explicitly first, in the column the
        pane actually shows rather than in a hidden one.
        """
        from PySide6.QtCore import QItemSelectionModel

        model = tree.model()
        column = self._visible_pane_column(tree)
        index = tree.currentIndex()
        flags = (
            QItemSelectionModel.SelectionFlag.ClearAndSelect
            | QItemSelectionModel.SelectionFlag.Rows
        )
        if not index.isValid() and model.rowCount() > 0:
            index = model.index(0, column)
            tree.selectionModel().setCurrentIndex(index, flags)
        elif index.isValid() and index.column() != column:
            visible_index = model.index(index.row(), column)
            if visible_index.isValid():
                tree.selectionModel().setCurrentIndex(visible_index, flags)
                index = visible_index
        if index.isValid():
            tree.scrollTo(index)
        tree.setFocus()

    def _native_pane_widgets(self) -> tuple | None:
        """The native Source, Action and Destination views, left to right."""
        if getattr(self, "_hybrid_view", None) is None:
            return None
        from PySide6.QtWidgets import QTableView

        tables = sorted(
            self._hybrid_view.widget.findChildren(QTableView),
            key=lambda table: table.x(),
        )
        if len(tables) < 3:
            return None
        return tables[0], tables[1], tables[2]

    def _cycle_pane(self, direction: int) -> None:
        """Tab/Shift+Tab cycle Source -> Decisions -> Destination (C30)."""
        from PySide6.QtWidgets import QAbstractSpinBox, QComboBox, QLineEdit, QPlainTextEdit

        focus = QApplication.focusWidget()
        if isinstance(
            focus, (QLineEdit, QPlainTextEdit, QAbstractSpinBox, QComboBox)
        ):
            return
        panes = ("source", "action", "destination")
        current = -1
        for index, name in enumerate(panes):
            widget = self.comparison.source if name == "source" else (
                self.comparison.action if name == "action" else self.comparison.destination
            )
            if focus is widget:
                current = index
                break
        self._focus_named_pane(panes[(current + direction) % len(panes)])

    def _on_search_text_changed(self, text: str) -> None:
        if self.log_docked():
            return
        if not text.strip() or getattr(self, "_search_origin_valid", False):
            return
        focus = QApplication.focusWidget()
        names = ("source", "action", "destination")
        self._search_origin_pane = 1
        for index, name in enumerate(names):
            widget = getattr(self.comparison, name, None)
            if focus is widget:
                self._search_origin_pane = index
                break
        try:
            self._search_origin_path = self.comparison.selected_path(
                self._search_origin_pane
            )
        except (TypeError, AttributeError):
            self._search_origin_path = ""
        self._search_origin_valid = True

    def _restore_search_focus(self) -> None:
        if self.log_docked():
            self._search_origin_valid = False
            return
        if not getattr(self, "_search_origin_valid", False):
            return
        self._search_origin_valid = False
        path = getattr(self, "_search_origin_path", "")
        if path:
            self.comparison.select_path(path)
        self._focus_named_pane(
            ("source", "action", "destination")[getattr(self, "_search_origin_pane", 0)]
        )

    def _focus_named_pane(self, name: str) -> None:
        """Focus a comparison pane in whichever view is active."""
        if name == "overview":
            # OverviewPane.tree is a QTreeView, but NativeOverviewShim.tree
            # is a plain container whose real QTreeView child owns focus.
            widget = getattr(self.overview, "tree", self.overview)
            if not isinstance(widget, QTreeView):
                tree = widget.findChild(QTreeView)
                if tree is not None:
                    widget = tree
            widget.setFocus(Qt.FocusReason.ShortcutFocusReason)
            return
        native = self._native_pane_widgets()
        if native is not None:
            widget = {"source": native[0], "action": native[1],
                      "destination": native[2]}[name]
        else:
            widget = {
                "source": self.comparison.source,
                "action": self.comparison.action,
                "destination": self.comparison.destination,
            }[name]
        self._focus_compare_pane(widget)

    def _install_navigation_shortcuts(self) -> None:
        self._shortcuts: list[QShortcut] = getattr(self, "_shortcuts", [])
        panes = {
            self.comparison.source,
            self.comparison.destination,
            self.comparison.action,
            self.overview.tree,
        }
        for key, widget in (
            ("Ctrl+[", self.source_edit),
            ("Ctrl+]", self.destination_edit),
        ):
            self._add_shortcut(
                key,
                lambda w=widget: (
                    self._focus_compare_pane(w) if w in panes else w.setFocus()
                ),
            )
            if hasattr(widget, "setToolTip"):
                widget.setToolTip(
                    f"{widget.toolTip()} (Shortcut: {key}) (Esc ends editing)"
                )
        self._add_shortcut("Ctrl+F", self.comparison.focus_search)
        self._add_shortcut("Ctrl+G", self.comparison.find_next)
        self._add_shortcut("Ctrl+Shift+G", self.comparison.find_previous)
        self._add_shortcut("Tab", lambda: self._cycle_pane(1))
        self._add_shortcut("Shift+Tab", lambda: self._cycle_pane(-1))
        self.comparison.search_edit.textChanged.connect(self._on_search_text_changed)
        self.comparison._search_delegate = self
        for key, name in (
            ("Ctrl+W", "overview"),
            ("Ctrl+S", "source"),
            ("Ctrl+D", "destination"),
            ("Ctrl+N", "action"),
        ):
            self._add_shortcut(key, lambda n=name: self._focus_named_pane(n))
        for number in range(1, 9):
            self._add_shortcut(
                f"Alt+{number}",
                lambda n=number: self.action_filters.toggle_shortcut(n),
            )
            self._add_shortcut(
                f"Ctrl+{number}",
                lambda n=number: self.action_filters.toggle_shortcut(n, inverted=True),
            )
        self._add_shortcut("F2", self._edit_filters)
        self._add_shortcut("F3", self.profile_button.showMenu)
        self._add_shortcut("F6", self.layout_button.showMenu)
        self._add_shortcut("F7", self.log_file_open.showMenu)
        for key, button in (
            ("Ctrl+B", self.backup_open),
            ("Ctrl+L", self.log_file_open),
        ):
            self._add_shortcut(key, button.click)
            # The menu buttons include their shortcut in the state tooltip.
        self._add_shortcut("Return", self._open_current_context_menu)
        self._add_shortcut("Alt+Return", self._open_current_context_menu)
        self._add_shortcut("Ctrl+T", self._open_current_context_menu)
        for edit in (
            self.source_edit,
            self.destination_edit,
            self.comparison.search_edit,
        ):
            edit.installEventFilter(self)

    def _open_current_context_menu(self) -> None:
        from PySide6.QtWidgets import QApplication

        widget = QApplication.focusWidget()
        native = self._native_pane_widgets()
        if native is not None:
            for pane, tree in enumerate(native):
                if widget is tree or tree.isAncestorOf(widget):
                    row = tree.currentIndex().row()
                    path = self._hybrid_view.path_of_row(row)
                    rect = tree.visualRect(tree.currentIndex())
                    point = rect.center()
                    global_point = tree.viewport().mapToGlobal(point)
                    self._native_context_menu(
                        pane, path, global_point.x(), global_point.y()
                    )
                    return
            return
        for tree in (
            self.comparison.source,
            self.comparison.action,
            self.comparison.destination,
        ):
            if widget is tree or tree.isAncestorOf(widget):
                self.comparison.show_context_menu_for_current(tree)
                return

    def _filter_native_tooltip_keys(self, event_type, event) -> None:
        if event_type not in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            if event_type in (
                QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease,
                QEvent.Type.MouseButtonDblClick, QEvent.Type.MouseMove,
                QEvent.Type.Wheel, QEvent.Type.FocusOut,
            ):
                self._hide_native_tooltip()
            return
        key = getattr(event, "key", lambda: None)()
        repeat = bool(getattr(event, "isAutoRepeat", lambda: False)())
        if key == Qt.Key.Key_Shift and not repeat:
            if event_type == QEvent.Type.KeyPress:
                self._hide_native_tooltip()
                self._native_tooltip_hold.start()
            return
        if key == Qt.Key.Key_Shift and repeat:
            return
        self._hide_native_tooltip()

    def _show_native_focused_tooltip(self) -> None:
        from PySide6.QtWidgets import QToolTip

        if self._hybrid_view is None:
            return
        panes = self._native_pane_widgets()
        if panes is None:
            return
        focus = QApplication.focusWidget()
        if focus not in panes:
            return
        pane = panes.index(focus)
        index = focus.currentIndex()
        if not index.isValid():
            return
        text = self._hybrid_view.tooltip_for_pane(
            pane, index.row(), index.column()
        )
        if not text:
            return
        rect = focus.visualRect(index)
        if rect.isEmpty():
            return
        QToolTip.showText(
            focus.viewport().mapToGlobal(rect.center()), text, focus,
            QRect(), 10000,
        )
        self._native_tooltip_expire.start(10000)

    def _hide_native_tooltip(self) -> None:
        from PySide6.QtWidgets import QToolTip

        self._native_tooltip_hold.stop()
        self._native_tooltip_expire.stop()
        QToolTip.hideText()

    def eventFilter(self, watched: object, event: object) -> bool:  # noqa: N802
        try:
            if event is None:
                return super().eventFilter(watched, event)
            native_panes = self._native_pane_widgets()
            if native_panes is not None and watched in native_panes:
                self._filter_native_tooltip_keys(event.type(), event)
                return False
            if event.type() in (QEvent.Type.Enter, QEvent.Type.HoverEnter):
                action = watched.property("previewAction") if hasattr(watched, "property") else None
                if action:
                    self._set_hovered_action(str(action))
            if (
                event.type() == QEvent.Type.KeyPress
                and int(event.key()) == int(Qt.Key.Key_Escape)
            ):
                if watched is self.comparison.search_edit:
                    # Esc clears the search, restores the pane and row where
                    # it began, and returns the keyboard there (Qt C30).
                    watched.clear()
                    self._restore_search_focus()
                    return True
                if watched in (self.source_edit, self.destination_edit):
                    # End editing without consuming the key, so the main
                    # window's shortcuts work again on the next press.
                    watched.clearFocus()
                    return True
        except RuntimeError:
            # Qt may already have destroyed the watched widget during shutdown.
            return False
        return super().eventFilter(watched, event)

    def _filter_directories_changed(self, checked: bool) -> None:
        # QSettings writes are flushed on shutdown; forcing an fsync on every
        # toolbar toggle made the filter switch block on disk.
        app_settings().setValue("comparison/filter-directories", bool(checked))
        if self._hybrid_view is not None:
            self._hybrid_view.set_filter_directories(checked)
        else:
            self.comparison.set_filter_directories(checked)

    def _apply_action_filters(self, actions: object) -> None:
        selected = actions if isinstance(actions, set) else None
        self.comparison.set_action_filter(self._actions_with_unchanged(selected))

    def _actions_with_unchanged(
        self, actions: set[ChangeAction] | None
    ) -> set[ChangeAction] | None:
        """The action filter, with the unchanged items when they are shown.

        The unchanged items are not one of the action checkboxes, so the
        toggle that shows them has to allow them explicitly; otherwise they
        would disappear as soon as an action checkbox is used.
        """
        if actions is None:
            return None
        if self.show_unchanged.isChecked():
            return set(actions) | {ChangeAction.NO_CHANGE}
        return set(actions)

    def _apply_show_excluded(self, show: bool) -> None:
        """Show the excluded items, or hide them again."""
        if self._hybrid_view is not None:
            # The Python model has no rows in hybrid mode; only the native
            # store owns the visible set.
            self._hybrid_view.set_show_excluded(show)
        else:
            self.comparison.set_show_excluded(show)
        total = self.comparison.model.exclusions.count()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.progress_bar.setVisible(False)
        if show:
            self._set_progress_status(
                f"Showing {total:,} excluded item(s); they are dimmed."
            )
            self._append_log(
                f"Showing {total:,} excluded item(s).", severity="info"
            )
        else:
            self._set_progress_status(
                f"{total:,} excluded item(s) are hidden again."
                if total
                else "No items are excluded."
            )
            self._append_log(
                f"Hiding {total:,} excluded item(s) again.", severity="info"
            )

    def _reset_exclusions(self) -> None:
        """Reset every exclusion and report it."""
        count = self.comparison.model.exclusions.count()
        if not count:
            self._set_progress_status("No items are excluded.")
            return
        self.comparison.reset_exclusions()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.progress_bar.setVisible(False)
        self._set_progress_status(
            f"All {count:,} exclusion(s) are reset."
        )
        self._append_log(f"Reset {count:,} exclusion(s).", severity="info")

    def _exclude_path(self, path: str) -> None:
        """Exclude a folder or an item from the comparison."""
        if self._hybrid_view is not None:
            self._hybrid_view.set_decision_by_path(path, 2)
        elif hasattr(self.comparison, "exclude_path"):
            self.comparison.exclude_path(path)
        else:
            return
        self.action_filters.set_excluded_count(
            self.comparison.model.exclusion.count()
        )

    def _restore_path(self, path: str) -> None:
        """Restore a excluded folder or item."""
        if self._hybrid_view is not None:
            self._hybrid_view.set_decision_by_path(path, 0)
        elif hasattr(self.comparison, "restore_path"):
            self.comparison.restore_path(path)
        else:
            return
        self.action_filters.set_excluded_count(
            self.comparison.model.exclusion.count()
        )

    def _update_excluded_count(self) -> None:
        """Keep the excluded item count next to the toggle up to date."""
        exclusion = getattr(self.comparison.model, "exclusion", None)
        count = exclusion.count() if exclusion is not None else 0
        self.action_filters.set_excluded_count(count)

    def _apply_inventory_after_compare(self) -> None:
        """Gather the unchanged items when the inventory runs automatically.

        The result is cached for the comparison, so the unchanged button only
        shows the cached items instead of running the inventory again. The
        unchanged items stay hidden until the user asks for them.
        """
        if not self.inventory_after_compare_button.isChecked():
            self._apply_inventory_mode()
            return
        changed = list(self._last_changed_changes)
        if self._active_profile is None:
            return
        key = self._inventory_key(self._active_profile, changed)
        if self._inventory_cache_key == key and self._inventory_cache is not None:
            return
        if self._inventory_pending_key == key and self._inventory_token:
            return
        # The compared items are shown right away, the unchanged items
        # stay hidden until the user asks for them. A fresh comparison must
        # always feed the model: its previous change list belongs to another
        # profile and cannot be skipped just because it is non-empty.
        self._set_comparison_changes(changed)
        self._start_inventory(key, changed)

    def _apply_inventory_mode(self) -> None:
        """Show or hide the unchanged items of the current comparison.

        Showing the unchanged items runs the inventory for this comparison;
        it must not silently switch the persistent "inventory after compare"
        button on — that setting belongs to the user.
        """
        changed = list(self._last_changed_changes)
        if self._active_profile is None:
            return
        if not self.show_unchanged.isChecked():
            self._inventory_service.cancel()
            self._inventory_token = 0
            self._inventory_pending_key = None
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(0)
            self._set_progress_status("Unchanged items hidden")
            # A fresh comparison or a transition out of Show-unchanged must
            # feed the model. Native handoff skips identical path sets, so the
            # expensive Qt rebuild is already avoided in hybrid mode.
            self._set_comparison_changes(changed)
            self._showing_unchanged = False
            return
        key = self._inventory_key(self._active_profile, changed)
        if self._inventory_cache_key == key and self._inventory_cache is not None:
            self._populate_unchanged(
                changed + list(self._inventory_cache),
                len(self._inventory_cache),
            )
            return
        if self._inventory_pending_key == key and self._inventory_token:
            return
        # Show the compared items right away. The unchanged items are
        # merged in when the inventory completes, so the tree never stays
        # empty and no second comparison is needed.
        self._set_comparison_changes(changed)
        self._start_inventory(key, changed)

    def _hide_unchanged(self, changed: list[object]) -> None:
        self.show_unchanged.blockSignals(True)
        self.show_unchanged.setChecked(False)
        self.show_unchanged.blockSignals(False)
        self._set_progress_status("Unchanged items hidden")
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self._set_comparison_changes(changed)
        self._showing_unchanged = False

    def _populate_unchanged(self, changes: list[object], unchanged: int) -> None:
        """Add the unchanged items to the comparison.

        The flat list has nothing to expand, so the rows are simply added.
        """
        self._set_progress_status(
            f"Adding {unchanged:,} unchanged item(s) to the comparison..."
        )
        self.status_edit.repaint()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            # Unchanged items under a folded folder must be visible too.
            self.comparison.expand_all()
            # The filter is set before the rows are built, so the unchanged
            # items are shown right away.
            self.comparison.set_action_filter(
                set(self.action_filters.visible_actions())
                | {ChangeAction.NO_CHANGE},
                apply=False,
            )
            self._set_comparison_changes(changes)
        finally:
            QApplication.restoreOverrideCursor()
        if diagnostics_enabled():
            no_change = [
                change.path for change in changes
                if change.action is ChangeAction.NO_CHANGE
            ]
            visible_getter = getattr(self.comparison, "visible_changes", None)
            visible_paths = (
                {change.path for change in visible_getter()}
                if visible_getter is not None else None
            )
            if visible_paths is None:
                # The native view exposes a row count but not Change objects;
                # it has just been expanded, so every row is visible.
                visible = len(no_change)
                hidden: list[str] = []
            else:
                visible = sum(path in visible_paths for path in no_change)
                hidden = [path for path in no_change if path not in visible_paths][:8]
            debug(
                f"unchanged rows: {len(no_change)} loaded, {visible} visible; "
                f"hidden: {', '.join(hidden)}"
            )
        self._showing_unchanged = True
        self._unchanged_loaded = True
        self._update_inventory_button()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.progress_bar.setVisible(False)
        self._set_progress_status(self._inventory_summary(unchanged))

    def _inventory_summary(self, unchanged: int) -> str:
        return f"Showing {unchanged:,} unchanged item(s)."

    def _has_cached_destination(self) -> bool:
        getter = getattr(
            self._inventory_service, "has_cached_destination", None
        )
        return bool(getter()) if getter is not None else False

    @staticmethod
    def _executable_hint(changes) -> tuple:
        """Cheap identity check for an unchanged-only transition."""
        executable = [
            change for change in changes
            if change.action not in (ChangeAction.NO_CHANGE, ChangeAction.MESSAGE)
        ]
        if not executable:
            return (0, "", "")
        return (
            len(executable),
            str(executable[0].path).rstrip("/"),
            str(executable[-1].path).rstrip("/"),
        )

    def _set_comparison_changes(self, changes) -> None:
        """Feed the Python model, skipping row/filter work in native mode."""
        # Never skip a new handoff just because a cheap signature matches:
        # two profiles can produce the same first/last paths while differing
        # in the middle, which used to leave the new comparison stale.
        self._plan_comparison_unchanged = False
        unchanged_only = False
        if self._current_plan is not None:
            if self._executable_hint(changes) == self._plan_exec_hint:
                # Adding/removing unchanged items changes neither the plan
                # nor any decision, so skip both rebuilds.
                unchanged_only = True
                self._skip_next_plan_rebuild = True
        with timed(
            "ui.model_set_changes",
            changes=len(changes),
            skip_view=self._hybrid_view is not None,
            skip_reconcile=unchanged_only,
        ):
            self.comparison.set_changes(
                changes,
                skip_view=self._hybrid_view is not None,
                skip_directories=self._hybrid_view is not None,
                skip_reconcile=unchanged_only,
            )
        if self._hybrid_view is not None:
            if unchanged_only and len(changes) < len(self._hybrid_view._handed_paths or ()):
                self._hybrid_view.set_changes_for_unchanged(len(changes))
                return
            import os

            source = self.source_edit.text().rstrip("/")
            destination = self.destination_edit.text().rstrip("/")
            self._hybrid_view.set_root_names(
                os.path.basename(source) or "Source",
                os.path.basename(destination) or "Destination",
            )
            with timed("ui.native_handoff", changes=len(changes)):
                self._hybrid_view.set_changes(changes)

    def _enable_hybrid_view(self) -> None:
        """Replace the comparison panes with native Qt models (opt-in)."""
        from qpy_rsync.gui.native_hybrid_view import (
            NativeHybridView,
            NativeOverviewShim,
        )

        try:
            view = NativeHybridView()
        except (RuntimeError, ImportError, OSError):
            return
        self._hybrid_view = view
        view.set_profiling(self._timing_logging)
        view.set_perf_sink(native_timing)
        self._hybrid_selected_path = ""
        self._python_overview = self.overview
        shim = NativeOverviewShim(view.overview_widget, view)
        index = self.log_splitter.indexOf(self.overview)
        if index >= 0:
            self.log_splitter.replaceWidget(index, shim)
        self.overview = shim
        shim.folder_activated.connect(self._overview_folder_activated)
        shim.exclusion_requested.connect(self._exclude_path)
        shim.restore_requested.connect(self._restore_path)
        shim.filter_requested.connect(self._add_filter_phrase)
        shim.use_as_location_requested.connect(self._use_as_location)
        for pane in self._native_pane_widgets() or ():
            pane.installEventFilter(self)
        view.on_decision_changed(self._on_native_decision)
        view.on_selection_changed(self._on_native_selection)
        view.on_context_menu(self._native_context_menu)
        view.on_header_context_menu(self._native_header_menu)
        view.on_overview_context_menu(self._native_overview_context_menu)
        view.set_filter_directories(
            self.action_filters.directory_filter_box.isChecked()
        )
        view.set_overview_sync_mode(self.action_filters.overview_sync())
        view.set_size_format_settings()
        self._route_controls_to_native(view)
        view.restore_view_state()
        self._update_view_indicator()
        # The comparison panes live in the comparison stack (C41 docked log
        # viewer); swapping splitter children would leave the native widget
        # unparented and the stack showing the hidden Python panes.
        self.comparison_stack.addWidget(view.widget)
        if not self._log_replaces_comparison:
            self.comparison_stack.setCurrentWidget(view.widget)
        self.comparison.hide()
        # A live enable after a finished Compare must hand the current dataset
        # to native; otherwise the native panes are empty until the next run.
        if self._last_changed_changes:
            import os

            source = self.source_edit.text().rstrip("/")
            destination = self.destination_edit.text().rstrip("/")
            view.set_root_names(
                os.path.basename(source) or "Source",
                os.path.basename(destination) or "Destination",
            )
            view.set_changes(list(self._last_changed_changes))
            self._sync_native_decisions()
            metadata = self.comparison.model.destination_metadata()
            if metadata:
                view.set_destination_metadata(dict(metadata))
            view.set_action_filter(self.action_filters.visible_actions())
            view.set_filter_directories(
                self.action_filters.directory_filter_box.isChecked()
            )
            for folder in self.comparison.model.collapsed:
                view.set_collapsed(folder, True)
            if self._hybrid_selected_path:
                view.select_path(self._hybrid_selected_path)

    def _disable_hybrid_view(self) -> None:
        """Restore the Python comparison and overview after disabling hybrid."""
        view = self._hybrid_view
        if view is None:
            return
        for obj, name, original in self._hybrid_originals.values():
            if original is None:
                try:
                    delattr(obj, name)
                except AttributeError:
                    pass
            else:
                setattr(obj, name, original)
        self._hybrid_originals.clear()
        self.undo_decision_action.triggered.disconnect()
        self.undo_decision_action.triggered.connect(self._hybrid_undo_original)
        self.redo_decision_action.triggered.disconnect()
        self.redo_decision_action.triggered.connect(self._hybrid_redo_original)
        index = self.log_splitter.indexOf(self.overview)
        if index >= 0:
            self.log_splitter.replaceWidget(index, self._python_overview)
        self.overview = self._python_overview
        self.comparison_stack.removeWidget(view.widget)
        self.comparison.show()
        if not self._log_replaces_comparison:
            self.comparison_stack.setCurrentWidget(self.comparison)
        view.shutdown()
        self._hybrid_view = None
        self._update_view_indicator()
        if self._last_changed_changes:
            # Rebuilding the Python model/view is the expensive operation the
            # native view exists to avoid (12-23 s at 520k items). Let the
            # settings dialog close and paint a status first, then do it.
            self._set_state("Rebuilding the Python comparison view...")
            QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
            QTimer.singleShot(0, self._finish_disable_hybrid_view)

    def _finish_disable_hybrid_view(self) -> None:
        try:
            if self._closing or self._hybrid_view is not None:
                return
            if self._last_changed_changes:
                self.comparison.set_changes(list(self._last_changed_changes))
        finally:
            QApplication.restoreOverrideCursor()
            self._update_startup_status()

    def _patch_for_hybrid(self, obj: object, name: str, value: object) -> None:
        """Remember a monkey-patched method so disabling hybrid restores it."""
        key = (id(obj), name)
        if key not in self._hybrid_originals:
            self._hybrid_originals[key] = (obj, name, getattr(obj, name, None))
        setattr(obj, name, value)

    def _route_controls_to_native(self, view) -> None:
        """Reuse the existing toolbar/search controls for the native view."""
        from PySide6.QtCore import Qt

        comparison = self.comparison

        def set_path_filter(text, *_args, **_kwargs):
            value = str(text).strip()
            directories_only = value.endswith("/")
            pattern = value.rstrip("/") if directories_only else value
            glob = any(char in pattern for char in "*?[")
            view.set_pattern(
                pattern,
                glob=glob,
                directories_only=directories_only,
                include_contents=directories_only,
            )

        def set_visible_actions(actions, *_args, **_kwargs):
            view.set_action_filter(actions or ())

        def search_matches(text, *_args, **_kwargs):
            return view.search(str(text).strip())

        def sort(column, order=Qt.SortOrder.AscendingOrder, *_args, **_kwargs):
            view.set_sort(column, order == Qt.SortOrder.DescendingOrder)

        def select_path(path, *_args, **_kwargs):
            view.select_path(path)
            comparison._hybrid_selected_path = path

        def row_path(row, *_args, **_kwargs):
            return view.path_of_row(row)

        self._patch_for_hybrid(comparison, 'set_path_filter', set_path_filter)
        self._patch_for_hybrid(comparison, 'set_visible_actions', set_visible_actions)
        self._patch_for_hybrid(comparison, 'set_action_filter', set_visible_actions)
        self._patch_for_hybrid(comparison, 'search_matches', search_matches)
        self._patch_for_hybrid(comparison.model, 'search_matches', search_matches)
        self._patch_for_hybrid(comparison.model, 'path_of_row_index', row_path)
        self._patch_for_hybrid(comparison.model, "_hybrid_row_count", view.row_count)
        # Legacy callers (and view-level tests) may send Space to the hidden
        # Python view. Its event filter asks _selected_paths(); answer from
        # the native selection so the existing decision path runs.
        self._patch_for_hybrid(
            comparison, "_selected_paths",
            lambda: view.selected_paths() or (
                [getattr(comparison, "_hybrid_selected_path", "")]
                if getattr(comparison, "_hybrid_selected_path", "") else []
            ),
        )
        self._patch_for_hybrid(comparison, 'sort', sort)
        self._patch_for_hybrid(comparison, 'select_path', select_path)
        self._patch_for_hybrid(comparison, 'row_path', row_path)

        original_set_metadata = comparison.set_destination_metadata
        original_merge_metadata = comparison.merge_destination_metadata

        def set_destination_metadata(metadata, *, skip_view=False):
            # The Python view is hidden in hybrid mode; its rows are not built,
            # so a filter pass there would fail. Keep the data for the plan
            # but never ask the hidden view to rebuild.
            hidden = self._hybrid_view is not None
            original_set_metadata(metadata, skip_view=skip_view or hidden)
            if hidden:
                self._hybrid_view.set_destination_metadata(metadata, merge=False)

        def merge_destination_metadata(metadata, *, skip_view=False):
            hidden = self._hybrid_view is not None
            original_merge_metadata(metadata, skip_view=skip_view or hidden)
            if hidden:
                self._hybrid_view.set_destination_metadata(metadata, merge=True)

        self._patch_for_hybrid(comparison, 'set_destination_metadata', set_destination_metadata)
        self._patch_for_hybrid(comparison, 'merge_destination_metadata', merge_destination_metadata)

        def undo_decision(*_args, **_kwargs):
            result = original_undo()
            if result and self._hybrid_view is not None:
                self._sync_native_decisions()
            return result

        def redo_decision(*_args, **_kwargs):
            result = original_redo()
            if result and self._hybrid_view is not None:
                self._sync_native_decisions()
            return result

        original_undo = comparison.undo_decision
        original_redo = comparison.redo_decision
        self._hybrid_undo_original = original_undo
        self._hybrid_redo_original = original_redo
        self._patch_for_hybrid(comparison, 'undo_decision', undo_decision)
        self._patch_for_hybrid(comparison, 'redo_decision', redo_decision)
        self.undo_decision_action.triggered.disconnect()
        self.undo_decision_action.triggered.connect(undo_decision)
        self.redo_decision_action.triggered.disconnect()
        self.redo_decision_action.triggered.connect(redo_decision)

    def _sync_native_decisions(self) -> None:
        if self._hybrid_view is None:
            return
        from qpy_rsync.core.changes import ChangeDecision

        explicit = self.comparison.model.decisions.explicit_items()
        values = {
            path: (
                3 if decision is ChangeDecision.DELETE
                else 2 if decision is ChangeDecision.EXCLUDE else 1
            )
            for path, decision in explicit
        }
        self._hybrid_view.apply_python_decisions(values)

    def _overview_pane_local(self, pane: int) -> bool:
        try:
            profile = self._profile()
        except ValueError:
            endpoint = self.source_edit if pane == 0 else self.destination_edit
            try:
                return parse_endpoint(endpoint.text()).kind is EndpointKind.LOCAL
            except ValueError:
                return False
        endpoint = profile.source if pane == 0 else profile.destination
        return endpoint.kind is EndpointKind.LOCAL

    def _overview_decidable(self, path: str) -> bool:
        clean = str(path).rstrip("/")
        for change in self.comparison.model.changes:
            if str(change.path).rstrip("/") == clean:
                return change.action is not ChangeAction.NO_CHANGE
        return True

    def _overview_open_directory(self, pane: int, path: str) -> None:
        from qpy_rsync.services.file_reveal import reveal_file

        if self._active_profile is not None:
            root = (
                self._active_profile.source.path
                if pane == 0
                else self._active_profile.destination.path
            )
        else:
            root = (
                self.source_edit.text() if pane == 0 else self.destination_edit.text()
            )
        reveal_file(Path(root) / path)

    def _overview_diff(self, path: str) -> None:
        clean = str(path).rstrip("/")
        change = next(
            (
                item
                for item in self.comparison.model.changes
                if str(item.path).rstrip("/") == clean
            ),
            None,
        )
        if change is None:
            # Overview rows are folders, and a folder whose own metadata did
            # not change has no Change entry; Qt's openDiff resolves the
            # folder paths directly, so diff them too.
            change = Change(
                clean, ChangeAction.UPDATE_CONTENT, ObjectKind.DIRECTORY, ""
            )
        self._open_diff_tool(change)

    def _overview_tool(self, name: str, path: str, pane: int) -> None:
        self._run_external_tool(
            name, path, "source" if pane == 0 else "destination", True
        )

    def _overview_undo(self) -> None:
        # In hybrid mode the comparison's undo is patched to sync native.
        self.comparison.undo_decision()

    def _overview_reset_decision(self, path: str) -> None:
        self.comparison.model.reset_decision(str(path).rstrip("/"))
        if self._hybrid_view is not None:
            self._sync_native_decisions()

    def _native_overview_context_menu(self, path: str, x: int, y: int) -> None:
        """Folder actions for the native overview tree (shared builder)."""
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QApplication

        from qpy_rsync.gui.overview import build_overview_folder_menu

        path = str(path).rstrip("/")
        if not path:
            return
        view = self._hybrid_view
        menu = build_overview_folder_menu(
            self,
            path,
            source_local=self._overview_pane_local(0),
            destination_local=self._overview_pane_local(2),
            external_tools=self._external_tools,
            diff_name=self._diff_tool.name or "Diff Tool",
            diff_enabled=self._diff_tool.enabled,
            can_undo=bool(
                self.comparison.model.decision_history.can_undo
            ),
            explicit_decision=self.comparison.model.decisions.explicit(path),
            decidable=self._overview_decidable(path),
            expanded=bool(view is not None and view.is_collapsed(path) is False)
            if view is not None
            else False,
            on_copy=lambda text: QApplication.clipboard().setText(text),
            on_open=lambda pane: self._overview_open_directory(pane, path),
            on_diff=lambda: self._overview_diff(path),
            on_tool=lambda name, pane: self._overview_tool(name, path, pane),
            on_use_as_location=lambda: self._use_as_location(path),
            on_filter=lambda pattern: self._add_filter_phrase(pattern, path),
            on_delete_filter=lambda pattern: self._add_filter_phrase(
                pattern, path
            ),
            on_delete_sync=lambda: self._mark_delete_from_ui(path),
            on_undo=lambda: self._overview_undo(),
            on_exclude=lambda: self._exclude_path(path),
            on_remove_delete=lambda: self._overview_reset_decision(path),
            on_fold=lambda: (
                view.set_collapsed(path, not view.is_collapsed(path))
                if view is not None
                else None
            ),
            on_collapse_all=lambda: (
                view.collapse_all(True) if view is not None else None
            ),
            on_expand_all=lambda: (
                view.collapse_all(False) if view is not None else None
            ),
        )
        menu.exec(QPoint(x, y))

    def _native_context_menu(self, pane: int, path: str, x: int, y: int) -> None:
        """Full row menu for the native comparison lists."""
        from pathlib import Path

        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QApplication, QMenu

        from qpy_rsync.backend.rsync_patterns import delete_phrases_for, phrases_for

        view = self._hybrid_view
        menu = QMenu(self)
        change = next(
            (
                item
                for item in self._last_changed_changes
                if str(item.path).rstrip("/") == path
            ),
            None,
        )
        is_dir = view.is_directory(path)
        heading = menu.addAction(path or "/")
        heading.setEnabled(False)
        menu.addSeparator()
        copy_path = menu.addAction("Copy Path\tP")
        copy_path.setShortcut("P")
        copy_name = menu.addAction("Copy Filename\tF")
        copy_name.setShortcut("F")
        copy_relative = menu.addAction("Copy Relative Path\tR")
        copy_relative.setShortcut("R")
        open_file = None
        open_dir = None
        if path:
            menu.addSeparator()
            if is_dir:
                open_dir = menu.addAction("Open Directory\tD")
                open_dir.setShortcut("D")
            else:
                open_file = menu.addAction("Open File\tO")
                open_file.setShortcut("O")
                open_dir = menu.addAction("Open File in a Directory\tD")
                open_dir.setShortcut("D")

        # Tools flattened like Qt: diff first, then direct entries (keys
        # 1-9), overflow under "Open with ...".
        diff = None
        tool_actions = []
        if path:
            enabled = [
                tool
                for tool in self._external_tools
                if tool.enabled and (not is_dir or tool.directories)
            ]
            entries: list[tuple[str, object]] = []
            if (
                change is not None
                and self._diff_tool.enabled
                and (not is_dir or self._diff_tool.directories)
            ):
                entries.append(("diff", self._diff_tool.name or "Diff Tool"))
            entries.extend(("tool", tool) for tool in enabled)
            if entries:
                menu.addSeparator()
                side = "destination" if pane == 2 else "source"
                overflow_menu = None
                for position, (kind, entry) in enumerate(entries):
                    direct = position < 9
                    target = menu
                    if not direct:
                        if overflow_menu is None:
                            overflow_menu = menu.addMenu("Open with ...")
                        target = overflow_menu
                    name = str(entry) if kind == "diff" else entry.name  # type: ignore[attr-defined]
                    label = f"Open with {name}"
                    if direct:
                        key = str(position + 1)
                        label += f"\t{key}"
                    action = target.addAction(label)
                    if direct:
                        action.setShortcut(key)
                        action.setToolTip(f"Shortcut: {key}")
                    if kind == "diff":
                        diff = action
                    else:
                        action.setData((name, path, side, is_dir))
                        tool_actions.append(action)
            menu.addSeparator()

        reset_one = reset_subtree = reset_all = None
        if pane == 1 and path:
            reset_one = menu.addAction("Reset This Decision")
            reset_subtree = menu.addAction("Reset Subtree Decisions")
            reset_all = menu.addAction("Reset All Decisions")
            menu.addSeparator()

        # The virtual compared-folder row uses an internal \x01 path; it is
        # not a directory the endpoints can be narrowed to.
        use_as_location = None
        if is_dir and path and not path.startswith("\x01"):
            use_as_location = menu.addAction("Use as Source/Destination...")
            menu.addSeparator()

        filter_actions = []
        delete_filter_actions = []
        delete_sync_action = None
        if path:
            phrases = phrases_for(path, is_directory=is_dir)
            if phrases:
                filter_menu = menu.addMenu("Exclude via Filter\tX")
                filter_menu.menuAction().setShortcut("X")
                for phrase in phrases:
                    entry = filter_menu.addAction(phrase.label)
                    entry.setData(phrase.pattern)
                    filter_actions.append(entry)
            delete_menu = menu.addMenu("Delete on Destination\tDel")
            delete_menu.menuAction().setShortcut("Del")
            for phrase in delete_phrases_for(path, is_directory=is_dir):
                entry = delete_menu.addAction(phrase.label)
                entry.setData(phrase.pattern)
                delete_filter_actions.append(entry)
            delete_menu.addSeparator()
            delete_sync_action = delete_menu.addAction(
                "Decision only (apply at sync)"
            )
            menu.addSeparator()

        decision = view.decision_for_path(path)
        excluded = decision == 2
        if excluded:
            include_item = menu.addAction("Include Item")
            remove_delete = None
        elif decision == 3:
            include_item = None
            remove_delete = menu.addAction("Remove Delete Decision")
        else:
            include_item = menu.addAction("Exclude Item\tSpace")
            remove_delete = None

        menu.addSeparator()
        fold = None
        if path and is_dir:
            fold = menu.addAction(
                "Expand Folder" if view.is_collapsed(path) else "Collapse Folder"
            )
        collapse_all = menu.addAction("Collapse All Folders\tC")
        collapse_all.setShortcut("C")
        expand_all = menu.addAction("Expand All Folders\tE")
        expand_all.setShortcut("E")

        chosen = menu.exec(QPoint(x, y))
        if chosen is None:
            return
        if chosen is copy_path:
            QApplication.clipboard().setText(path)
        elif chosen is copy_name:
            QApplication.clipboard().setText(Path(path).name if path else "")
        elif chosen is copy_relative:
            QApplication.clipboard().setText(path.strip("/"))
        elif chosen is open_file or chosen is open_dir:
            from qpy_rsync.services.file_reveal import reveal_file

            root = self.source_edit.text() if pane == 0 else self.destination_edit.text()
            reveal_file(Path(root) / path)
        elif chosen is diff:
            self._open_diff_tool(change)
        elif chosen is include_item:
            view.set_decision_by_path(path, 0 if excluded else 2)
        elif chosen is reset_one:
            view.reset_decisions(path)
        elif chosen is reset_subtree:
            view.reset_decisions(path, subtree=True)
        elif chosen is reset_all:
            view.reset_decisions()
        elif chosen is fold:
            view.set_collapsed(path, not view.is_collapsed(path))
        elif chosen is collapse_all:
            view.collapse_all(True)
        elif chosen is expand_all:
            view.collapse_all(False)
        elif chosen in filter_actions:
            self._add_filter_phrase(chosen.data(), path)
        elif chosen in delete_filter_actions:
            self._add_filter_phrase(chosen.data(), path)
        elif chosen is delete_sync_action:
            self._mark_delete_from_ui(path)
        elif chosen is remove_delete:
            view.set_decision_by_path(path, 0)
        elif chosen is use_as_location:
            self._use_as_location(path)
        elif chosen in tool_actions:
            name, entry_path, side, directory = chosen.data()
            self._run_external_tool(name, entry_path, side, directory)

    def _native_header_menu(self, pane: int, x: int, y: int) -> None:
        """Checkable column editor for the native comparison headers."""
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QMenu

        from qpy_rsync.gui.flat_comparison_view import FlatComparisonView

        view = self._hybrid_view
        side = "source" if pane == 0 else "destination"
        menu = QMenu(self)
        entries = {}
        for label, column in FlatComparisonView.OPTIONAL_COLUMNS[side]:
            entry = menu.addAction(label)
            entry.setCheckable(True)
            entry.setChecked(not view.is_column_hidden(pane, column))
            entries[entry] = (label, column)
        chosen = menu.exec(QPoint(x, y))
        if chosen is None:
            return
        _label, column = entries.get(chosen, ("", -1))
        if column < 0:
            return
        hidden = not chosen.isChecked()
        view.set_column_hidden(pane, column, hidden)
        # Size and Size (bytes) are alternatives: showing one hides the other.
        size_column = 2 if pane == 0 else 7
        bytes_column = 9 if pane == 0 else 10
        if not hidden and column == bytes_column:
            view.set_column_hidden(pane, size_column, True)
        elif not hidden and column == size_column:
            view.set_column_hidden(pane, bytes_column, True)

    def _on_native_selection(self, path_id: int) -> None:
        changes = getattr(self.comparison.model, "changes", None) or self._last_changed_changes
        if 0 <= path_id < len(changes):
            self._hybrid_selected_path = str(changes[path_id].path).rstrip("/")

    def _on_native_decision(self, path_id: int, decision: int) -> None:
        """Mirror a native decision edit into Python's decision store."""
        from qpy_rsync.core.changes import ChangeDecision

        # The model keeps the normalized paths (a symlink's ``link -> target``
        # suffix lives in ``link_target``). Mirror decisions with the same key
        # the Python side uses, otherwise the native row is hidden while the
        # Python exclusion still points at the decorated path.
        changes = getattr(self.comparison.model, "changes", None) or self._last_changed_changes
        if 0 <= path_id < len(changes):
            targets = [str(changes[path_id].path).rstrip("/")]
        elif self._hybrid_view is not None:
            # Folder rows are synthesized after the change list: mirror the
            # subtree decision onto every change below that folder.
            folder = self._hybrid_view.path_of_id(path_id).rstrip("/")
            if not folder or folder.startswith("\x01"):
                return
            prefix = folder + "/"
            targets = [
                str(change.path).rstrip("/")
                for change in changes
                if str(change.path).rstrip("/").startswith(prefix)
            ]
        else:
            return
        model = self.comparison.model
        decisions = model.decisions
        before = model._snapshot()
        with timed("native.decision_mirror", paths=len(targets)):
            for path in targets:
                if decision == 3:  # Delete at sync
                    decisions.set(path, ChangeDecision.DELETE)
                elif decision == 2:  # Exclude
                    decisions.set(path, ChangeDecision.EXCLUDE)
                else:
                    decisions.reset(path)
        after = model._snapshot()
        if before != after:
            model.decision_history.record(before, after)
            model.history_changed.emit()
        model._refresh_effective_actions(set(targets))
        if self._hybrid_view is not None:
            with timed("native.decision_refresh"):
                self._hybrid_view.refresh_after_decision(path_id, decision)
        with timed("native.decision_notify"):
            self._on_decision_changed(set(targets))
        # _on_decision_changed already marks the plan stale through
        # _overview_updated; avoid a second full stale pass here.
        with timed("native.decision_validate"):
            self._invalidate_validated_plan(mark=False)

    def _set_cached_destination(self, paths: object | None) -> None:
        setter = getattr(self._inventory_service, "set_cached_destination", None)
        if setter is not None:
            setter(paths)

    def _source_preload_finished(self, token: int, extra: object) -> None:
        if self._closing or token != self._source_preload_token:
            return
        self._source_preload_token = 0
        self._refresh_cancel_enabled()
        result = _inventory_result(extra)
        self._cached_source_paths = result.source_paths
        self._inventory_service.set_cached_source(result.source_paths)
        count = len(result.source_paths or {})
        self._append_log(f"Source listing cached: {count:,} object(s).")

    def _fetch_destination_metadata(self) -> bool:
        """Start the destination listing; return whether it is still running."""
        if self._active_profile is None:
            return False
        if getattr(self.comparison.model, "exclusion", None) is None:
            return False
        # The inventory already knows the destination metadata.
        if self.inventory_after_compare_button.isChecked():
            return False
        changes = list(self._changed_changes())
        if not changes:
            return False
        listing_profile = (
            self._active_profile
            if self._metadata_two_pass
            else unfiltered_profile(self._active_profile)
        )
        self._log_spec(
            build_inventory_spec(listing_profile, listing_profile.destination)
        )
        self._metadata_token = self._metadata_service.gather(
            deepcopy(self._active_profile), changes
        )
        if self._inventory_preload:
            self._log_spec(
                build_inventory_spec(
                    self._active_profile, self._active_profile.source
                )
            )
            self._source_preload_token = self._source_preload_service.gather(
                deepcopy(self._active_profile), changes
            )
        return True

    def _changed_changes(self) -> list[object]:
        return [
            change
            for change in self._last_changed_changes
            if getattr(change, "action", None)
            is not ChangeAction.NO_CHANGE
        ]

    def _metadata_timeout(self) -> None:
        if self._closing or not self._metadata_pending:
            return
        self._metadata_service.cancel()
        self._metadata_token = 0
        self._metadata_pending = False
        self._refresh_cancel_enabled()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self._set_progress_status("Destination metadata timed out")
        self._set_status(
            "Comparison complete; destination metadata timed out.", "warning"
        )
        self._append_log(
            "Destination metadata listing timed out after 60 s.", severity="warning"
        )
        self._finish_comparison_status()

    def _metadata_failed(self, token: int, message: str) -> None:
        if self._closing or token != self._metadata_token:
            return
        self._metadata_watchdog.stop()
        self._metadata_token = 0
        was_pending = self._metadata_pending
        self._metadata_pending = False
        self._refresh_cancel_enabled()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self._set_progress_status("Destination metadata unavailable")
        self._append_log(f"Destination metadata failed: {message}", severity="warning")
        if was_pending:
            self._set_status(
                "Comparison complete; destination metadata could not be read.",
                "warning",
            )
            self._finish_comparison_status()

    def _announce_comparison_complete(self) -> None:
        if self._comparison_announced:
            return
        self._comparison_announced = True
        self._play_completion_sound("success")
        self._append_log(
            f"STATE comparison-complete changes={self._last_compare_count}"
        )
        self._end_bulk_logging()

    def _finish_comparison_status(self) -> None:
        already_announced = self._comparison_announced
        self._announce_comparison_complete()
        count = self._last_compare_count
        if self._last_phase_started is not None:
            self._append_log(
                "Comparison ready in "
                f"{time.monotonic() - self._last_phase_started:.2f} s."
            )
            self._last_phase_started = None
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(100)
        self.progress_bar.setVisible(False)
        self._set_progress_status("Comparison completed")
        self._set_state(
            f"Comparison complete: {count} changed item(s).", "success"
        )
        if not already_announced:
            self._advise_inspect_comparison_behind_log("Comparison")

    def _metadata_finished(self, token: int, extra: object) -> None:
        if self._closing or token != self._metadata_token:
            return
        self._metadata_watchdog.stop()
        self._metadata_token = 0
        was_pending = self._metadata_pending
        self._metadata_pending = False
        self._refresh_cancel_enabled()
        result = _inventory_result(extra)
        # Keep the full destination listing so a later Show-unchanged only
        # needs to enumerate the source tree.
        self._set_cached_destination(result.destination_paths)
        if not result.destination_metadata:
            if was_pending:
                self._finish_comparison_status()
            return
        with timed("metadata.merge", entries=len(result.destination_metadata)):
            self.comparison.merge_destination_metadata(
                result.destination_metadata,
                skip_view=self._hybrid_view is not None,
            )
        # The plan was first built before this asynchronous listing arrived.
        # Only the deleted-size summary depends on it, so avoid a full rebuild.
        with timed("metadata.plan"):
            if not self._update_plan_deleted_size():
                self._refresh_plan_summary()
        self._append_log(
            f"Destination metadata: {len(result.destination_metadata)} object(s)."
        )
        if was_pending:
            self._finish_comparison_status()

    def _start_inventory(self, key: object, changed: list[object]) -> None:
        """List both trees in the background."""
        if self._active_profile is not None:
            missing = self._missing_local_directories(self._active_profile)
            if missing:
                self._warn_missing_local_directories(missing, "Inventory")
                return
        self._inventory_pending_key = key
        if self._active_profile is not None:
            if self._cached_source_paths is not None:
                self._append_log(
                    "$ rsync --list-only <source> (reused from preload)"
                )
            else:
                self._log_spec(
                    build_inventory_spec(
                        self._active_profile, self._active_profile.source
                    )
                )
            if self._has_cached_destination():
                self._append_log(
                    "$ rsync --list-only <destination> (reused from metadata listing)"
                )
            else:
                self._log_spec(
                    build_inventory_spec(
                        self._active_profile, self._active_profile.destination
                    )
                )
        if self.show_unchanged.isChecked():
            self._set_progress_status(
                "Listing both trees for the unchanged items..."
            )
        else:
            self._set_progress_status("Gathering unchanged items...")
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, 0)
        self._append_log("STATE inventory-started")
        self._append_log(
            "Listing both trees to find the unchanged items, because the "
            "unchanged toggle asks for them."
            if self.show_unchanged.isChecked()
            else "Listing both trees to find the unchanged items.",
            severity="info",
        )
        self._inventory_token = self._inventory_service.gather(
            deepcopy(self._active_profile), changed
        )
        self._refresh_cancel_enabled()

    def _inventory_progress(self, token: int, phase: str, count: int) -> None:
        if self._closing or token != self._inventory_token:
            return
        if phase == "Matching":
            self._set_progress_status("Matching unchanged items...")
        else:
            self._set_progress_status(
                f"Gathering unchanged items ({phase}): {count:,} objects..."
            )

    @staticmethod
    def _inventory_key(profile: SyncProfile, changed: list[object]) -> object:
        paths = frozenset(
            str(getattr(change, "path", "")).rstrip("/") for change in changed
        )
        return (profile_fingerprint(profile), paths)

    def _inventory_finished(self, token: int, extra: object) -> None:
        if self._closing:
            return
        if token != self._inventory_token:
            return
        self._inventory_token = 0
        self._refresh_cancel_enabled()
        changed = list(self._last_changed_changes)
        if self._active_profile is None:
            return
        key = self._inventory_key(self._active_profile, changed)
        if key != self._inventory_pending_key:
            return
        result = _inventory_result(extra)
        self._set_cached_destination(result.destination_paths)
        self._inventory_cache_key = key
        self._inventory_cache = list(result.unchanged)
        self._unchanged_loaded = True
        self._update_inventory_button()
        # The listing knows the destination of every object, so the tree can
        # show its size and date.
        self.comparison.set_destination_metadata(
            result.destination_metadata,
            skip_view=self._hybrid_view is not None,
        )
        if not self.show_unchanged.isChecked():
            # When unchanged items will be added, their set_changes rebuilds
            # the plan anyway; doing it twice costs seconds on a large tree.
            self._refresh_plan_summary()
        if self.show_unchanged.isChecked():
            self._populate_unchanged(
                changed + list(result.unchanged), len(result.unchanged)
            )
        else:
            self.progress_bar.setRange(0, 100)
            self.progress_bar.setValue(100)
            self.progress_bar.setVisible(False)
        count = len(result.unchanged)
        self._set_progress_status(
            self._inventory_summary(count)
            if self.show_unchanged.isChecked()
            else f"Inventory complete: {count:,} unchanged item(s) available.",
        )
        self._append_log(
            f"STATE inventory-complete unchanged={len(result.unchanged)}"
        )
        self._advise_inspect_comparison_behind_log("Inventory")

    def _inventory_failed(self, token: int, message: str) -> None:
        if self._closing:
            return
        if token != self._inventory_token:
            return
        self._inventory_token = 0
        self._inventory_pending_key = None
        self._refresh_cancel_enabled()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self._set_progress_status("Inventory gathering failed")
        self.progress_bar.setVisible(False)
        self._append_log(f"Inventory gathering failed: {message}")
        if self.show_unchanged.isChecked():
            self._set_status(
                "Could not gather unchanged items; showing changed items only.",
                "warning",
            )
            self._set_comparison_changes(list(self._last_changed_changes))

    def _comparison_error(self, message: str) -> None:
        if self._closing:
            return
        if self._active_compare_generation != self._compare_generation:
            return
        self._log_rsync_elapsed("dry run")
        self.compare_button.setEnabled(True)
        self._set_operation_controls(False)
        self._set_progress_status("Comparison failed")
        self.progress_bar.setVisible(False)
        self._set_state("Comparison failed.", "error")
        self._append_log(message, severity="error")
        self._end_bulk_logging()
        QMessageBox.critical(self, "Comparison failed", message)

    @staticmethod
    def _rsync_run_token(label: str) -> str:
        return (
            label.lower().replace(" ", "-").replace("(", "").replace(")", "")
        )

    def _start_rsync_clock(self, label: str) -> None:
        # Attribute any buffered raw lines to the run that produced them
        # before switching to the new run's marker label.
        self._flush_rsync_pending()
        self._rsync_run_label = self._rsync_run_token(label)
        self._rsync_header_written = False
        self._rsync_started_at[label] = (time.monotonic(), datetime.now())
        self._append_log(f"rsync {label} start clock set.")

    def _log_rsync_elapsed(self, label: str) -> None:
        started = self._rsync_started_at.pop(label, None)
        if started is None:
            return
        self._flush_rsync_pending()
        monotonic_start, wall_start = started
        elapsed = time.monotonic() - monotonic_start
        wall = (datetime.now() - wall_start).total_seconds()
        token = self._rsync_run_token(label)
        if (
            self._log_file_enabled
            and self._rsync_header_written
            and token == self._rsync_run_label
        ):
            timestamp = datetime.now().astimezone().isoformat(
                timespec="milliseconds"
            )
            handle = self._open_rsync_log()
            handle.write(
                f"[qt-rsync:{token}:finish] {timestamp} "
                f"[finished in {elapsed:.2f}s]\n"
            )
            handle.flush()
            self._rsync_header_written = False
        self._append_log(
            f"rsync {label} finished in {elapsed:.2f} s "
            f"(wall {wall:.2f} s)."
        )

    def _log_spec(self, spec: object) -> None:
        argv = getattr(spec, "argv", None)
        if callable(argv):
            argv = argv()
        if argv is None:
            program = getattr(spec, "program", None)
            if program is None:
                return
            argv = [program, *getattr(spec, "arguments", ())]
        self._append_log("$ " + shlex.join([str(item) for item in argv]))

    # A journal line gets one timestamp. Diagnostics and replayed log lines can
    # already carry one (HH:mm:ss.xx or an ISO timestamp); keep that time as the
    # journal stamp instead of printing a second prefix in front of it.
    _TIMESTAMP_PREFIX = re.compile(
        r"^(?:(?P<short>\d{2}:\d{2}:\d{2}\.\d{2,6})"
        r"|(?P<iso>\d{4}-\d{2}-\d{2}[T ](?P<time>\d{2}:\d{2}:\d{2})"
        r"(?:\.(?P<fraction>\d+))?(?:Z|[+-]\d{2}:?\d{2})?))\s"
    )

    @classmethod
    def _split_timestamp(cls, line: str) -> tuple[str | None, str]:
        match = cls._TIMESTAMP_PREFIX.match(line)
        if match is None:
            return None, line
        # Keep the caller's own prefix verbatim; the journal must not add a
        # second one, and the time it recorded is the meaningful one.
        return match.group(0).rstrip(), line[match.end():]

    def _append_log(
        self,
        text: str,
        *,
        rsync: bool = False,
        severity: str = "info",
    ) -> None:
        if not text:
            return
        # A real journal entry replaces the transient command preview.
        self._clear_command_preview()
        normalized = text.rstrip("\r\n")
        if not normalized:
            return
        fallback_stamp = datetime.now().strftime("%H:%M:%S")
        for line in normalized.replace("\r", "\n").splitlines() or [""]:
            stamp, content = self._split_timestamp(line)
            self._log_buffer.append((
                content, rsync, severity.lower(), stamp or fallback_stamp
            ))
        if self._bulk_logging:
            if not self._log_flush_timer.isActive():
                self._log_flush_timer.start()
            return
        self._flush_log()

    def _flush_rsync_pending(self) -> None:
        if not self._rsync_pending:
            return
        lines = self._rsync_pending
        self._rsync_pending = []
        self._write_session_log("\n".join(lines), rsync=True)

    def _should_log_rsync_run(self) -> bool:
        """Whether the current rsync run label passes the per-run toggles."""
        label = getattr(self, "_rsync_run_label", "")
        if label == "dry-run":
            return bool(getattr(self, "_rsync_log_compare", True))
        if label in ("destination-listing", "source-listing"):
            return bool(getattr(self, "_rsync_log_metadata", True))
        if label in (
            "synchronization",
            "synchronization-retry",
            "synchronization-dry-run",
        ):
            return bool(getattr(self, "_rsync_log_synchronization", True))
        if label == "verification":
            return bool(getattr(self, "_rsync_log_verification", True))
        return True

    def _append_sync_line(self, text: str) -> None:
        """Route one sync-service line: raw log plus journal summaries.

        Qt journals rsync summary lines (the final stats block) while
        itemized records and per-file tree-basis advisories stay in the
        raw log; the Tree basis aggregate follows at sync finish.
        """
        self._append_rsync_log(text)
        cleaned = text.strip()
        if (
            cleaned
            and is_rsync_summary_line(cleaned)
            and parse_tree_basis_line(cleaned) is None
            and not looks_like_itemized_record(cleaned)
            and (self._bulk_rsync or not self._rsync_output_logging)
        ):
            self._append_log(cleaned)

    def _append_rsync_log(self, text: str) -> None:
        # Raw rsync output is opt-in: on a large tree it can reach hundreds of
        # MB per run and costs measurable time in this single-threaded path.
        if not self._rsync_output_logging or not self._should_log_rsync_run():
            return
        # A progress record is transient state. It belongs in the session log
        # (and on the progress bar), never as a journal line that outlives the
        # operation. The service already separates these; guard direct callers
        # as well so the same line cannot reach both paths.
        if parse_sync_progress(text) is not None:
            self._append_transient_log(text)
            return
        # A remote shell can inherit DISPLAY and print harmless Qt/OpenGL
        # notices that obscure real SSH failures in the journal.
        text = clean_qt_noise(text)
        if not text:
            return
        if self._bulk_logging or self._bulk_rsync:
            # Never let an itemized record reach the journal widget during a
            # bulk comparison, including late lines after the final flush.
            # Batch the raw file writes: one timestamp and one flush per
            # thousand lines instead of one per record.
            lines = text.rstrip("\r\n").splitlines()
            if lines:
                self._rsync_pending.extend(lines)
                self._bulk_record_count += len(lines)
                if len(self._rsync_pending) >= 1000:
                    self._flush_rsync_pending()
            return
        self._append_log(text, rsync=True)

    def _flush_log(self) -> None:
        if self._log_flush_timer.isActive():
            self._log_flush_timer.stop()
        if not self._log_buffer:
            return
        entries = self._log_buffer
        self._log_buffer = []
        # Every line goes to the session log. During a large comparison the
        # itemized rsync records go only there: inserting hundreds of
        # thousands of blocks into the journal widget costs minutes even when
        # batched, and the session log is the complete record.
        app_lines = [line for line, rsync, _s, _t in entries if not rsync]
        rsync_lines = [line for line, rsync, _s, _t in entries if rsync]
        if app_lines:
            self._write_session_log("\n".join(app_lines))
        if rsync_lines:
            self._write_session_log("\n".join(rsync_lines), rsync=True)
        journal_entries = [
            entry for entry in entries if not (self._bulk_rsync and entry[1])
        ]
        if self._bulk_rsync:
            self._bulk_record_count += sum(1 for entry in entries if entry[1])
        if not journal_entries:
            return
        cursor = QTextCursor(self.log.document())
        cursor.movePosition(QTextCursor.MoveOperation.End)
        if not self.log.document().isEmpty():
            cursor.insertBlock()
        time_format = QTextCharFormat()
        time_format.setForeground(QColor("#6b7280"))
        # Journal lines share the log viewer's colouring (Qt C41); explicit
        # severities keep their own colours and plain rsync lines stay grey.
        from .output_window import action_colour_list, log_line_format

        palette = self.log.palette()
        text_colour = palette.color(QPalette.ColorRole.Text)
        formats: dict[tuple[str, bool, str], QTextCharFormat] = {}
        for index, (line, rsync, severity, timestamp) in enumerate(journal_entries):
            key = (line, rsync, severity)
            content_format = formats.get(key)
            if content_format is None:
                content_format = log_line_format(
                    line, palette, action_colour_list()
                )
                if severity in (
                    "logsize",
                    "warning",
                    "error",
                    "success",
                    "attention",
                ) and (not line.startswith("$ ")):
                    content_format.setForeground(
                        self._journal_format(rsync, severity).foreground().color()
                    )
                    if severity == "attention":
                        content_format.setFontWeight(QFont.Weight.Bold)
                elif (
                    rsync
                    and content_format.foreground().color() == text_colour
                ):
                    content_format.setForeground(
                        self._journal_format(True, severity).foreground().color()
                    )
                formats[key] = content_format
            if index:
                cursor.insertBlock()
            # The journal shows whole seconds; the session log keeps the
            # full timestamp written above.
            shown = timestamp[:8] if re.match(r"^\d{2}:\d{2}:\d{2}", timestamp) else timestamp
            cursor.insertText(f"{shown} ", time_format)
            cursor.insertText(line, content_format)
        self.log.setTextCursor(cursor)
        self.log.ensureCursorVisible()

    def _journal_format(self, rsync: bool, severity: str) -> QTextCharFormat:
        content_format = QTextCharFormat()
        palette = self.log.palette()
        dark = palette.color(QPalette.ColorRole.Base).lightness() < 128
        if rsync:
            color = QColor("#cbd5e1" if dark else "#6b7280")
        elif severity == "logsize":
            color = QColor("#fb923c" if dark else "#EA580C")
        elif severity == "warning":
            color = QColor("#22d3ee" if dark else "#0891B2")
        elif severity == "error":
            color = QColor("#f87171" if dark else "#B91C1C")
        elif severity == "success":
            color = QColor("#4ade80" if dark else "#15803D")
        elif severity == "attention":
            color = QColor("#FACC15" if dark else "#A16207")
            content_format.setFontWeight(QFont.Weight.Bold)
        else:
            # Use the theme's own text colour so dark themes stay readable.
            color = palette.color(QPalette.ColorRole.Text)
        content_format.setForeground(color)
        return content_format

    def _append_transient_log(self, text: str) -> None:
        """Keep rsync progress in the session log, not in the journal."""
        if not self._rsync_output_logging:
            return
        normalized = text.rstrip("\r\n")
        if normalized:
            _stamp, content = self._split_timestamp(normalized)
            self._write_session_log(content, rsync=True)

    def _begin_bulk_logging(self) -> None:
        self._bulk_logging = True
        self._bulk_rsync = True
        self._bulk_record_count = 0

    def _end_bulk_logging(self) -> None:
        self._flush_rsync_pending()
        self._bulk_logging = False
        if self._log_flush_timer.isActive():
            self._log_flush_timer.stop()
        self._flush_log()
        count = self._bulk_record_count
        self._bulk_rsync = False
        self._bulk_record_count = 0
        if count:
            self._append_log(
                f"{count:,} rsync record(s) written to the session log."
            )

    @staticmethod
    def _legacy_recent_profile_path() -> Path:
        return Path.home() / ".local" / "share" / "qpy-rsync" / "recent-profile.json"

    def _save_recent_profile(self) -> None:
        """Only the current profile path is cached; nothing to write here."""
        return

    def _restore_recent_profile(self) -> bool:
        settings = app_settings()
        current = str(settings.value("profile/current_path", "") or "")
        if current:
            path = Path(current).expanduser()
            if path.is_file():
                diagnostic: list[str] = []
                try:
                    profile = load_profile(path, diagnostic)
                except (OSError, ValueError, KeyError, TypeError):
                    self._journal_profile_diagnostic(diagnostic)
                else:
                    self._journal_profile_diagnostic(diagnostic)
                    if self._use_profile_path(profile, path, startup=True):
                        self._apply_profile(profile)
                        return True
        legacy = self._legacy_recent_profile_path()
        if legacy.is_file():
            diagnostic: list[str] = []
            try:
                profile = load_profile(legacy, diagnostic)
            except (OSError, ValueError, KeyError, TypeError):
                self._journal_profile_diagnostic(diagnostic)
                return False
            self._journal_profile_diagnostic(diagnostic)
            target = profiles_directory() / "recent.json"
            try:
                save_profile(target, profile)
                legacy.unlink()
            except OSError:
                return False
            if self._use_profile_path(profile, target, startup=True):
                self._apply_profile(profile)
                return True
        return False

    def _save_backup(self) -> None:
        settings = app_settings()
        settings.setValue("comparison/backup", encode_backup(self._backup))
        settings.sync()

    def _restore_backup(self) -> None:
        settings = app_settings()
        payload = str(settings.value("comparison/backup", ""))
        try:
            self._backup = decode_backup(payload)
        except (KeyError, TypeError, ValueError):
            self._backup = BackupOptions()
            self._append_log("Stored backup settings were invalid and have been ignored.")
        self.backup_edit.setText(self._backup.directory)
        self.protect_backup.setChecked(self._backup.protect_nested)
        self.enable_backup.setChecked(self._backup.enabled_flag)
        self._update_backup_browse_state()
        self._update_backup_status()
        self._update_command_preview()
        try:
            self._baseline_profile = self._profile()
        except ValueError:
            self._baseline_profile = None

    def _update_startup_status(self) -> None:
        if not self.source_edit.text().strip() or not self.destination_edit.text().strip():
            self._set_state("Enter locations to compare")
            return
        try:
            missing = self._missing_local_directories(self._profile())
        except ValueError:
            missing = ["Invalid location."]
        if missing:
            self._set_state("Enter locations to compare")
            self._set_status("Missing: " + " ".join(missing), "warning")
        else:
            self._set_state("Ready for compare")

    # ------------------------------------------------------------------ #
    # Compare layout
    # ------------------------------------------------------------------ #
    def _main_splitter_moved(self, _position: int, _index: int) -> None:
        if self._layout_mode == "wide" and self.main_splitter.count() == 2:
            self._wide_overview_width = self.main_splitter.sizes()[1]

    def _log_splitter_moved(self, _position: int, _index: int) -> None:
        if self._layout_mode == "normal" and self.log_splitter.count() >= 2:
            self._wide_overview_width = self.log_splitter.sizes()[1]

    def resizeEvent(self, event: object) -> None:  # noqa: N802
        super().resizeEvent(event)  # type: ignore[arg-type]
        self.progress_bar.setFixedWidth(self._progress_bar_width(self.width()))

    @staticmethod
    def _layout_state_key(mode: str) -> str:
        return f"main-window/layout-state-{mode}"

    def _save_current_layout_state(self) -> None:
        settings = app_settings()
        settings.setValue(
            self._layout_state_key(self._layout_mode),
            ints_to_text(self.main_splitter.sizes()),
        )
        settings.sync()

    def _update_view_indicator(self, label: str | None = None) -> None:
        """Badge the layout/overview button with the active view engine."""
        hybrid = self._hybrid_view is not None
        self.layout_button.setIcon(
            layout_mode_icon(hybrid=hybrid, python=not hybrid)
        )
        if label is None:
            label = next(
                (text for mode, text in LAYOUT_MODES if mode == self._layout_mode),
                "Normal",
            )
        mode = (
            "Native Qt comparison views — orange badge on this button"
            if hybrid
            else "Python comparison views — blue badge on this button"
        )
        self.layout_button.setToolTip(
            f"View: {mode}\n"
            f"Compare layout: {label} — click to change\n"
            "Shortcut: F6\n"
            "Ctrl+Tab next, Ctrl+Shift+Tab previous"
        )

    def _refresh_layout_button(self) -> None:
        label = next(
            (text for mode, text in LAYOUT_MODES if mode == self._layout_mode),
            "Normal",
        )
        self._update_view_indicator(label)
        for mode, action in self.layout_actions.items():
            action.setChecked(mode == self._layout_mode)  # type: ignore[union-attr]
        for mode, action in getattr(self, "view_layout_actions", {}).items():
            action.setChecked(mode == self._layout_mode)  # type: ignore[union-attr]
        legacy_action = getattr(self, "_legacy_python_action", None)
        if legacy_action is not None:
            legacy_action.setChecked(bool(getattr(self, "_legacy_python", False)))

    def _cycle_layout(self, delta: int) -> None:
        names = [mode for mode, _ in LAYOUT_MODES]
        try:
            index = names.index(self._layout_mode)
        except ValueError:
            index = 0
        self._set_layout_mode(names[(index + delta) % len(names)])

    def _cycle_layout_forward(self) -> None:
        self._cycle_layout(1)

    def _cycle_layout_backward(self) -> None:
        self._cycle_layout(-1)

    def _set_layout_mode(self, mode: str, *, restore: bool = True) -> None:
        """Switch between Normal, Compare-only and Compare+overview layouts."""
        if mode not in {name for name, _ in LAYOUT_MODES}:
            mode = "normal"
        if mode == self._layout_mode and restore:
            return
        # Remember the width the overview has before it is reparented, so
        # switching layouts never changes how much room it takes. Before the
        # window is shown on restore the overview's width is not meaningful;
        # the saved split seeds it instead.
        if self.overview.isVisible() and self.overview.width() > 0:
            self._wide_overview_width = self.overview.width()
        self._save_current_layout_state()
        parent = self.centralWidget()
        # Park both widgets outside the splitters while the hierarchy changes.
        self.log_panel.setParent(parent)
        self.overview.setParent(parent)
        self.log_panel.hide()
        self.overview.hide()

        if mode == "focus":
            self.main_splitter.setOrientation(Qt.Orientation.Vertical)
            self.log_panel.setParent(parent)
            self.log_panel.hide()
        elif mode == "wide":
            self.main_splitter.setOrientation(Qt.Orientation.Horizontal)
            self.main_splitter.addWidget(self.overview)
            self.overview.setFixedWidth(self._wide_overview_width)
            self.overview.show()
        else:
            if self._overview_min_width is not None:
                self.overview.setMinimumWidth(self._overview_min_width)
            self.overview.setMaximumWidth(16777215)
            self.log_splitter.addWidget(self.overview)
            self.overview.show()
            self.main_splitter.setOrientation(Qt.Orientation.Vertical)
            self.main_splitter.addWidget(self.log_panel)
            self.log_panel.show()

        self._layout_mode = mode
        sizes = (
            text_to_ints(app_settings().value(self._layout_state_key(mode), ""))
            if restore
            else None
        )
        if sizes is not None and len(sizes) >= 2:
            self.main_splitter.setSizes(sizes)
        elif mode == "normal":
            self.main_splitter.setSizes([500, 280])
        if mode == "normal":
            width = max(200, self._wide_overview_width)
            total = max(self.log_splitter.width(), width + 100)
            self.log_splitter.setSizes([total - width, width])
            self._wide_overview_width = self.log_splitter.sizes()[1]
        elif mode == "wide":
            width = max(200, self._wide_overview_width)
            self.overview.setFixedWidth(width)
            available = max(width, self.main_splitter.width())
            self.main_splitter.setSizes([max(0, available - width), width])
        self._refresh_layout_button()
        settings = app_settings()
        settings.setValue("main-window/layout-mode", mode)
        settings.sync()

    def _restore_window_state(self) -> None:
        settings = app_settings()
        geometry = text_to_ints(settings.value("main-window/geometry"))
        if geometry is not None and len(geometry) == 4:
            self.setGeometry(QRect(*geometry))
        if settings.value("main-window/maximized", False, bool):
            self.setWindowState(self.windowState() | Qt.WindowState.WindowMaximized)
        settings.remove("command-preview/splitter")
        log_splitter = text_to_ints(settings.value("main-window/log-splitter"))
        # Seed the remembered overview width from the saved split so every
        # layout (including wide, which fixes the overview width) restores
        # the size the user chose. The saved split itself is applied verbatim
        # below in the normal layout.
        if log_splitter is not None and len(log_splitter) == 2 and log_splitter[1] > 0:
            self._wide_overview_width = log_splitter[1]
        mode = str(settings.value("main-window/layout-mode", "normal"))
        # The normal hierarchy is already in place; switching is only needed
        # for a remembered Focus or Wide mode.
        if mode != "normal":
            self._set_layout_mode(mode)
        else:
            sizes = text_to_ints(
                settings.value(self._layout_state_key("normal"), "")
            )
            if sizes is not None and len(sizes) >= 2:
                self.main_splitter.setSizes(sizes)
            else:
                self.main_splitter.setSizes([500, 280])
            if log_splitter is not None and len(log_splitter) == 2:
                self.log_splitter.setSizes(log_splitter)
            else:
                width = max(200, self._wide_overview_width)
                total = max(self.log_splitter.width(), width + 100)
                self.log_splitter.setSizes([total - width, width])
                self._wide_overview_width = self.log_splitter.sizes()[1]
        overview_columns = text_to_ints(
            settings.value("main-window/overview-columns")
        )
        if overview_columns is not None:
            self.overview.set_column_widths(overview_columns)
        self._refresh_layout_button()
        # The auto-inventory choice belongs to the profile now. Drop the old
        # global value so it cannot be mistaken for the active state.
        settings.remove("comparison/inventory-after-compare")
        settings.sync()

    def _inventory_after_compare_changed(self, checked: bool) -> None:
        """The auto-inventory choice is now part of the current profile."""
        with timed("ui.inventory_toggle", checked=checked):
            self._inventory_toggle_body(checked)

    def _inventory_toggle_body(self, checked: bool) -> None:
        self._update_inventory_button()
        self._refresh_profile_marker()
        if not checked:
            # Disabling is only a profile setting. Stop a listing already in
            # flight, but do not rebuild the view or change other toggles.
            self._inventory_service.cancel()
            self._inventory_token = 0
            self._inventory_pending_key = None
            return
        if (
            checked
            and self._active_profile is not None
            and self.comparison.model.changes
            and not self.comparison.model.stale
        ):
            # Turning the toggle on for an existing comparison starts the
            # inventory that would otherwise have run after the comparison.
            metadata_started = self._fetch_destination_metadata()
        self._apply_inventory_after_compare()

    def _shutdown_operations(self) -> None:
        """Stop every running operation before the window is destroyed."""
        self._cleanup_dialog_filter()
        for directory in self._diff_staging_directories:
            shutil.rmtree(directory, ignore_errors=True)
        self._diff_staging_directories.clear()
        for service in (self._service, self._sync_service, self._plan_validation):
            shutdown = getattr(service, "shutdown", None)
            if shutdown is None:
                continue
            try:
                shutdown()
            except RuntimeError:
                pass
        try:
            self._inventory_service.cancel()
        except RuntimeError:
            pass

    def closeEvent(self, event: object) -> None:  # noqa: N802
        # Ask before any teardown: Cancel must leave processes, the lock and
        # the session logs exactly as they were, with the window still open.
        try:
            if self._save_profile_on_exit_if_modified(
                self._profile(), getattr(self, "_baseline_profile", None)
            ):
                event.ignore()  # type: ignore[attr-defined]
                return
        except Exception:  # noqa: BLE001
            pass
        live = getattr(self, "_live_output_window", None)
        if live is not None and live.holds_only_copy():
            answer = QMessageBox.question(
                self,
                "Close live rsync output?",
                "The live rsync output contains the only copy of this run "
                "because raw rsync logging is disabled.\n\n"
                "Close the app and discard the output?",
                QMessageBox.StandardButton.Yes
                | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                event.ignore()  # type: ignore[attr-defined]
                return
            live.confirm_discard()
            live.close()
        # Stop the running rsync processes first. They are owned by the window,
        # so a process that is still running would be destroyed with it.
        self._closing = True
        self._shutdown_operations()
        settings = app_settings()
        rect = self.geometry()
        settings.setValue(
            "main-window/geometry",
            ints_to_text((rect.x(), rect.y(), rect.width(), rect.height())),
        )
        settings.setValue("main-window/maximized", self.isMaximized())
        self._save_current_layout_state()
        # Only the normal layout has the overview inside the log splitter;
        # saving its sizes in wide/focus (one or zero visible children) would
        # overwrite the good pair with a one-element list.
        if self._layout_mode == "normal":
            settings.setValue(
                "main-window/log-splitter",
                ints_to_text(self.log_splitter.sizes()),
            )
        if hasattr(self.overview, "column_widths"):
            settings.setValue(
                "main-window/overview-columns",
                ints_to_text(self.overview.column_widths()),
            )
        settings.sync()
        self.comparison.save_view_state()
        if self._hybrid_view is not None:
            self._hybrid_view.save_view_state()
            self._hybrid_view.shutdown()
        try:
            if self._temp_profile:
                if self._cli_temp_profile:
                    # A CLI/temporary session is never offered for saving on
                    # exit; Save As is the explicit promotion path.
                    self._discard_temp_profile()
                else:
                    answer = QMessageBox.question(
                        self,
                        "Save temporary profile?",
                        "This instance used a temporary profile because the "
                        "original was open elsewhere. Save it under a new name?",
                    )
                    if answer == QMessageBox.StandardButton.Yes:
                        self._save_profile()
                    else:
                        # An unsaved temporary profile and its logs leave no trace.
                        self._discard_temp_profile()
        except Exception:  # noqa: BLE001
            pass
        self._release_profile_lock()
        self._flush_log()
        self._close_session_log()
        release_temp_root()
        super().closeEvent(event)  # type: ignore[arg-type]
        from PySide6.QtWidgets import QApplication

        QApplication.instance().quit()  # type: ignore[union-attr]

    def _save_profile_on_exit_if_modified(self, current, baseline) -> bool:
        """Return True when the user cancelled the exit (keep the app open)."""
        try:
            if (
                os.environ.get("QT_QPA_PLATFORM") != "offscreen"
                and not self._temp_profile
                and baseline is not None
                and not self._same_profile(current, baseline)
            ):
                # Tell the user *what* changed instead of a generic prompt.
                current_dict = current.to_dict()
                baseline_dict = baseline.to_dict()
                changed_fields = [
                    key
                    for key in current_dict
                    if key not in {"profile_id", "name"}
                    and current_dict[key] != baseline_dict.get(key)
                ]
                reason = (
                    "Changed: " + ", ".join(sorted(changed_fields))
                    if changed_fields
                    else "Profile settings changed."
                )
                target = self._profile_path
                if target is None:
                    question = (
                        f"{reason}\n\nNo profile file is associated with these "
                        "settings yet. Save them as a new profile, or leave "
                        "them unsaved?"
                    )
                else:
                    question = (
                        f"{reason}\n\nSave the changes to {target.name}, save "
                        "them under a new name, or leave them unsaved?"
                    )
                box = QMessageBox(self)
                apply_close_only_hints(box)
                box.setWindowTitle("Save profile")
                box.setText(question)
                save = box.addButton("Save", QMessageBox.ButtonRole.AcceptRole)
                save_as = box.addButton(
                    "Save As...", QMessageBox.ButtonRole.ActionRole
                )
                discard = box.addButton(
                    "Don't Save", QMessageBox.ButtonRole.DestructiveRole
                )
                cancel = box.addButton(
                    "Cancel", QMessageBox.ButtonRole.RejectRole
                )
                box.setDefaultButton(discard)
                box.setEscapeButton(discard)
                box.exec()
                # A RejectRole button also makes the window-manager close
                # dismiss the prompt without abandoning a modal dialog.
                clicked = box.clickedButton()
                if clicked is cancel or box.result() == QMessageBox.Rejected:
                    return True
                if clicked is save_as or (clicked is save and target is None):
                    # "Save As" (and "Save" with no profile associated) uses
                    # the same Save Profile dialog and bookkeeping as the
                    # profile menu's "Save Profile As..." action.
                    self._save_profile()
                    return False
                if clicked is not save:
                    return False  # "Don't Save", Esc or closing the dialog.
                save_profile(target, self._profile())
                self._remember_profile_path(target)
                self._baseline_profile = self._profile()
                self._save_recent_profile()
                self._append_log(f"Profile saved: {target}")
                return False
        except Exception:  # noqa: BLE001
            pass
        return False
