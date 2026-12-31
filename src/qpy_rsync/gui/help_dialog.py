"""The Markdown How-To dialog, shown from Help -> How-To and --help."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from qpy_rsync.gui.flat_change_model import STALE_HELP_TEXT
from qpy_rsync.gui.dialog_state import apply_saved_dialog_size
from qpy_rsync.gui.window_hints import apply_close_only_hints

HOW_TO_TEXT = """\
# qpy-rsync How-To

qpy-rsync compares two locations with rsync and only writes after you have
reviewed the result.

## Command line

- `--dir-pair SOURCE DESTINATION`, `-d` (also accepted: `-dirpair`, `-dirpar`) fills the locations.
- `--profile PROFILE`, `-profile`, `-p` uses PROFILE (or `default.json`) as the base profile; `--dir-pair`, `--backup`, `--mode` and other launch options override it for this run.
- `--backup DIRECTORY` sets the backup directory; `--mode update|mirror|new-only` selects the method; `--compare` starts a comparison automatically.
- `--rsync-path PATH` selects the local rsync executable; `--no-log-file` disables both logs; `--debug` adds diagnostics; `--version` prints the version.
- `--help`, `-help` or `-h` opens this How-To dialog.
- Without `--profile`, startup options use the recent profile unless `--dir-pair` is given, which starts from `default.json` (or built-in defaults). Edit `default.json` with Profiles → Default profile.
- Command-line overrides are applied to a temporary copy and are not saved into the base profile.

## Workflow

### 1. Source and Destination

Enter a local path (`/home/alice/data` or `~/data`) or one remote path in the
form `[user@]host:/absolute/path`. At most one side may be remote. **Swap**
exchanges the two locations. Press Enter in the destination field to compare
when both sides are filled in.

### 2. Method

**Update** copies new and changed items and keeps items that exist only in the
destination. **Mirror** makes the destination match the source, including
deletions. **New Only** copies missing items and never updates or deletes.
**Method** (F12) cycles the three modes; changing it after a comparison marks
the comparison stale.

### 3. Profiles, filters and options

**Profiles** (F3) loads, saves and edits profiles in
`$XDG_CONFIG_HOME/qpy-rsync/profiles`; its entries also answer to the single
keys shown in the menu. **Default profile** (D) loads `default.json` (creating
it when missing) for editing or use as the command-line base profile. **New**
(N) resets the profile; **Save As...** (A) stores a copy; **Open profiles
directory** (O) opens the folder. **Profile** (F4) edits the current profile:
transfer options including sync mode, delete timing, fuzzy-tree modes,
whole-file handling, symlinks, filters and preservation; the **Backup** tab
has **Enable backups** (unchecking keeps the backup path while disabling and
graying out the path and protection controls; empty path also disables).
**Filters** (F2) edits the ordered rsync include/exclude rules; they belong
to the profile and are saved with it.

Compare staleness follows only compare-affecting options: changing backup,
whole-file or other transfer-strategy options keeps the current comparison
valid. Verify actions guard sensitive commands; **Cancel** (F10) stops a
running Compare, Verify or Synchronize, including metadata and inventory
listing phases; **Pause / Resume** (F11) suspends the active process. Starting
Compare, Verify or Synchronize while another operation is running or paused is
refused.

### 4. Compare

**Compare** (F5) runs `rsync --dry-run`; it writes nothing. The three panes show
the source, the decision and the destination of every item, and the overview
summarizes the folders. **Preserve** beside Compare keeps manual decisions
across the next comparison; uncheck it for a fresh comparison (Compare asks
before discarding decisions). A stale comparison unchecks and disables the box
until the next Compare.

### 5. Decisions and views

Each row carries a checkbox in the middle pane (create, update, update
metadata, delete, keep in destination; unchanged items cannot be chosen).
A folder decides for everything below it and a child can override it. Space
excludes the selected item for this comparison only. **Show excluded items**
reveals excluded rows; its menu resets all exclusions. Edit → **Undo Decision**
(Ctrl+Z), **Redo Decision** (Ctrl+Shift+Z) and **Reset Decisions** step through
or clear the decision history; a conflict checkbox filters decisions that no
longer apply.

The branch marker folds a folder in the list only; synchronization, totals and
overview keep every item. Left/Right fold/unfold; Ctrl+Up/Ctrl+Down walk the
hierarchy; Home/End jump to the first/last row. The view filter field supports
substring, shell globs and (when enabled) regular expressions; **Show
unchanged** (Inventory toggle/button) lists both trees and adds unchanged
items using the cached listing. Overview has Visual and Sync modes; the action
checkboxes filter Create/Update/Metadata/Delete/Keep and the directory filter
toggle extends filters to reported folders. The final overview toggle chooses
Visual or Sync mode.

### 6. Verify and Synchronize

**Synchronize** (F8) opens the review dialog with endpoints, counts,
destructive operations, backup configuration, decision rules and the rsync
command. **Verify** there builds the execution plan and checks it against the
reviewed comparison (or a second dry run when enabled in settings);
Verification can be required before Synchronize Now is enabled. **Synchronize
Now** writes the verified plan; **Cancel / Stop** cancels verification or the
operation. **Compare again after synchronization** is on by default; otherwise
the comparison stays stale until you press Compare. **Show live rsync output**
tails the run in a modeless/docked window; it shows the command, raw lines and
`[qt-rsync:<run>:start]` / `:finish` markers with elapsed time.

### 7. Journal, logs and backups

The journal keeps commands, summaries and application states (rsync progress
goes to the session log only); its header has start, previous/next operation
and end buttons. **Logs** (F7) opens or views the journal and raw rsync log
(with `[qt-rsync:<run>:start]` / `:finish` markers), clears either or both
logs, or opens **Logging settings**. **Backup**/open location (Ctrl+B) opens
the configured backup directory, or edits the backup profile when unset.
**Settings** (Ctrl+,) covers general, logging, backup, tools, colors and
advanced options. Logs follow the current profile name under
`$XDG_CACHE_HOME/qpy-rsync`.

## Toolbar and menu buttons

- **Swap**: exchange Source and Destination.
- **Method** selector: Update, Mirror or New Only.
- **Compare**: run the dry-run comparison.
- **Preserve**: keep manual decisions across comparisons.
- **Inventory**: run an inventory after each comparison; **Show unchanged**
  loads the unchanged rows.
- **Synchronize**: open the review/verify dialog; **Cancel** stops; **Pause**
  suspends and resumes.
- **Profiles**: Load, Save, Edit, Filters, Default profile, recent profiles,
  Save As, Open profiles directory, Backups/Open backup location, New.
- **Save** (live rsync output): append the finished output to the profile's
  raw rsync log file. Closing a live-output window or the app while it holds
  the only copy offers Save, Discard or Cancel; the Save tooltip names the
  profile log it writes to.
- **Edit Profile**, **Filters**, **Compare layout**, **Logs**, **Backup
  location**, **Settings**, and **Help → How-To**.

## Keyboard shortcuts

| Key | Action |
|---|---|
| F1 | open this How-To |
| F2 | Filters |
| F3 | Profiles menu |
| F4 | Edit current profile |
| F5 | Compare |
| F6 | Compare layout menu |
| F7 | Logs menu |
| F8 | Synchronize / review and verify |
| F10 | Cancel running operation |
| F11 | Pause / resume |
| F12 | Cycle synchronization method |
| Ctrl+[ / Ctrl+] | focus Source / Destination location |
| Ctrl+S / Ctrl+D / Ctrl+N / Ctrl+W | focus Source / Destination / Decisions / Overview pane |
| Tab / Shift+Tab | cycle focus between Source, Decisions and Destination |
| Ctrl+F | focus search/filter field |
| Ctrl+G / Ctrl+Shift+G | find next / previous; focus moves to the result |
| Alt+1..6, 8, 9 | click the numbered decision/filter checkbox |
| Ctrl+1..6, 8, 9 | invert that checkbox filter (no 7; 8 is Show unchanged, 9 directories) |
| Ctrl+Tab / Ctrl+Shift+Tab | next / previous layout |
| Ctrl+Z / Ctrl+Shift+Z | undo / redo a decision |
| Ctrl+, | Settings |
| Ctrl+B / Ctrl+L | Backup location / Logs menu |
| Space | exclude the selected item |
| Left / Right | fold/unfold a folder |
| Ctrl+Up / Ctrl+Down | move to parent / first child |
| Home / End | first / last visible item |
| Enter / Alt+Enter / Ctrl+T | open the item context menu |
| Shift (hold 400 ms) | show the focused item's tooltip |
| Ctrl+click | invert a decision filter |
| Esc | clear search, end location editing, or close the active viewer |
| Ctrl+Q | quit |

In an item context menu: **P** copy path, **F** copy filename, **R** copy
relative path, **O** open file, **D** open directory/location, **Del** delete
submenu, **X** exclude via filter, **C** collapse all, **E** expand all, and
**1–9** run the configured external tools (the diff tool is first). **Esc**
closes the menu.

## Stale comparisons

"""

HOW_TO_TEXT += STALE_HELP_TEXT + "\n"


class HowToDialog(QDialog):
    """A scrollable Markdown explanation of the application."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        apply_close_only_hints(self)
        self.setWindowTitle("How-To")
        self.resize(760, 640)
        apply_saved_dialog_size(self, "how-to", (760, 640))
        layout = QVBoxLayout(self)
        viewer = QTextBrowser()
        viewer.setObjectName("howto-text")
        viewer.setOpenExternalLinks(False)
        viewer.setMarkdown(HOW_TO_TEXT)
        layout.addWidget(viewer, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)


def show_how_to(parent: QWidget | None = None) -> None:
    HowToDialog(parent).exec()
