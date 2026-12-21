"""A short explanation of the workflow, shown from Help -> How-To."""

from __future__ import annotations

from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from qpy_rsync.gui.flat_change_model import STALE_HELP_TEXT
from qpy_rsync.gui.dialog_state import apply_saved_dialog_size
from qpy_rsync.gui.window_hints import apply_close_only_hints

HOW_TO_TEXT = """\
qpy-rsync compares two locations and only writes after you reviewed the
result.

1. Source and Destination
   Enter a local path (/home/alice/data or ~/data) or one remote path in the
   form [user@]host:/absolute/path. At most one side may be remote.

2. Method (F12)
   Update copies new and changed items and keeps items that exist only in
   the destination. Mirror makes the destination match the source, including
   deletions. New Only copies missing items and never updates or deletes.

3. Compare (F5)
   Runs rsync in dry-run mode. Nothing is written. The three panes show the
   source, the decision and the destination of every item, and the overview
   summarizes the folders. The "Preserve decisions" checkbox beside Compare
   is on by default: a new comparison keeps your manual decisions, even when
   a live directory reports a different change for an item. Uncheck it to
   force a fresh comparison; Compare will ask for confirmation because the
   decisions are discarded. A stale comparison unchecks and disables the box
   until the next Compare; check it again before that Compare to keep the
   decisions intentionally.

4. Decisions
   Each row carries a decision in the middle pane:
     +  new item             =  unchanged item (faded checkmark)
     up updated content      =  folder on both sides
     pin metadata only       x  deleted item
     arrow left  kept in destination
   Checkboxes include or exclude an item. Items that cannot be chosen, such
   as unchanged items, carry no checkbox. Edit > Undo Decision (Ctrl+Z) and
   Redo Decision (Ctrl+Shift+Z) step through your decision history; Edit >
   Reset Decisions clears it. If a decision no longer applies after a new
   comparison, the item is highlighted; the warning checkbox in the decisions
   bar filters those items and the context menu offers to accept the rsync
   default for all of them.

   Space excludes the selected item: it is temporarily left out of the sync
   and kept aside for this comparison only. The checkbox in the Decisions column
   includes or excludes it, the filter bar has a "Show excluded items" toggle,
   and its right-click menu offers "Reset All Exclusions".
   The arrow in front of a folder collapses or expands its contents in the
   list only: the sync, the totals and the overview keep every item. Left and
   Right do the same from the keyboard, and "Collapse All Folders" /
   "Expand All Folders" are in the Decisions menu. Ctrl+Up and Ctrl+Down walk
   the hierarchy instead: they move between a folder and its parent or first
   child without folding anything. Home and End jump to the first and last
   item of the list.

5. Verify Decisions (F8)
   Builds the execution plan from your selection and checks it with a second
   rsync dry run. It runs only when checkbox decisions were changed after the
   comparison; otherwise the fresh comparison is reused. Verification is the
   step that proves the plan before anything is written, and synchronization
   stays disabled until it succeeds. Use Pause (F11) to suspend a running
   dry run or transfer and Resume to continue it.

6. Synchronize (F8)
   Opens the confirmation dialog with the counts, the total size, the backup
   settings and the destructive warning. Synchronize Now writes the verified
   plan. rsync runs with the same filters that were verified, and the
   comparison is refreshed afterwards.

7. Journal
   The journal keeps the commands, the itemized records and the application
   states. rsync progress belongs to the session log file only, so the
   journal stays readable. The State field next to the journal shows the
   current state.

8. Inventory
   The Show unchanged button (or the Inventory toggle next to Compare) lists
   both trees and adds the unchanged items. The listing is cached per
   comparison, so the button never runs it twice.

9. Profiles (F3)
   The Profiles menu (F3) loads, saves and edits the whole setup in
   $XDG_CONFIG_HOME/qpy-rsync/profiles; its entries also answer to the
   single keys shown in the menu.

10. Tools
    The Tools page of the settings lists the tools that the context menu of a
    row offers. A tool is a command with placeholders:
      %a  full path of the item in the pane you clicked
      %f  its file name          %x  its extension      %b  the name without it
      %d  its directory
      %A  full path of the item in the other pane
      %F  its file name          %X  its extension      %B  the name without it
      %D  its directory
      %R  host of the other pane %U  its user           %V  "@" with a user
      %W  ":" with a host        %P  "://" when remote
      %T  the name of the tool   %O  its options        %%  a literal percent
    Examples: kate %d/%f, meld %D %d, scp %d/%f %U%V%R%W%D/%F.
    The diff tool (the first row of the same page) uses the same placeholders
    and flags; an empty command keeps the tool that the system offers.

11. Profiles
    The toolbar's Manage profiles button opens a menu with Load, Save,
    Edit, Filters, the recent profiles, Save As, Open profiles directory,
    Backups and New; F3 opens that menu, and each entry also answers to
    its single key (L/S/E/F, 1-9 for recents, A/O/B/N). Profile (F4 in the
    Edit menu) opens the editor with the Transfer, Preservation, Backup
    and Filter settings of the current profile. Filters belong to the
    profile; they are no longer kept in the application settings.

12. Keyboard shortcuts
    Ctrl+[ / Ctrl+] focus the Source / Destination location field
    Ctrl+W         focus the Overview pane
    Ctrl+S / Ctrl+D  focus the Source / Destination compare tree
    Ctrl+N          focus the Decisions column
    Alt+Enter / Ctrl+T  open the context menu of the current row
    Alt+1..8       click the numbered checkbox in the decisions bar
    Ctrl+1..8      Ctrl-click (invert) the numbered checkbox
    F2             filters
    F3             the profiles menu
    F4             edit the profile
    F5             compare
    F6             the layouts menu
    F7             the logs menu
    F8             synchronize (verify there)
    F12            cycle the synchronization method
    Ctrl+B / Ctrl+L  open the Backup directory / the log file location
    In the context menu of an item, press 1 for the diff tool or 2..9 for the
    configured external tools. Ctrl+T or Alt+Enter opens that menu, so a
    shortcut such as Ctrl+T then 1 opens the diff tool.
"""

HOW_TO_TEXT += "\n" + STALE_HELP_TEXT


class HowToDialog(QDialog):
    """A scrollable explanation of the application."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        apply_close_only_hints(self)
        self.setWindowTitle("How-To")
        self.resize(720, 620)
        apply_saved_dialog_size(self, "how-to", (720, 620))
        layout = QVBoxLayout(self)
        viewer = QPlainTextEdit()
        viewer.setObjectName("howto-text")
        viewer.setReadOnly(True)
        viewer.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        viewer.setPlainText(HOW_TO_TEXT)
        viewer.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        layout.addWidget(viewer, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


def show_how_to(parent: QWidget | None = None) -> None:
    HowToDialog(parent).exec()
