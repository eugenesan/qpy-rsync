# Qt → qpy backport queue

Purpose: track fixes, additions and behaviour changes made in **qt-rsync** that
are not yet in **qpy-rsync** and may be backported later. This is a working
queue, not a promise: items marked "intentional divergence" are deliberately
not planned.

Update this file when a Qt behaviour changes, when an item is ported, or when
a decision is made not to port it. Keep IDs stable; mark completed items with
the qpy commit that closed them.

Baseline for this list:
- qt-rsync `master` at `70eac44` (release `0.4.3` plus live-output follow-ups)
- qpy-rsync `main` at `6c4145f` (release `0.4.2` plus the C1–C46 backports
  below)

## Queue

| ID | Priority | Status | Item | Qt source | qpy gap |
|---|---|---|---|---|---|
| C8 | High | Done (c4a58c3) | Remote runs must not require askpass/display | `backend/Command.cpp` `askpassEnvironment` | `backend/ssh_askpass.py` raises when no helper/display and forces `SSH_ASKPASS_REQUIRE=force` |
| C1 | High | Done (061ba3c) | Journal rsync's final `total size is … speedup is …` line | `core/Parser.cpp` `kSummaryPrefixes` | `backend/sync_progress.py` `_SUMMARY_PREFIXES` lacks the lowercase prefix |
| C14 | Medium | Done (fba1690) | Raw rsync log independent of session journal | `ui/MainWindow.cpp` `refreshDiagnosticsSettings` | queue claim was outdated: Qt also gates raw logging on `logging/enabled` |
| C4 | Medium | Done (09aad27) | Exit "Save profile" prompt: Cancel and no double confirmation | `ui/MainWindow.cpp` `askSaveProfile` | `gui/main_window.py` exit prompt has only Save / Save As / Don't Save |
| C3 | Medium | Done (5d3ac86) | Configurable journal-size warning (default 1024 MB) | `ui/SettingsDialog.cpp` `logging/size_warning_mb` | `gui/main_window.py` `_check_log_size` hardcodes 1 GB |
| C6 | Medium | Done (b6b8ab3) | "Comparing… building file list" + first-read/first-record diagnostics | `ui/MainWindow.cpp` `countCompareRecords`, `readStdout` | `gui/main_window.py` shows a plain "Comparing..." and has no one-time timing lines |
| C5 | Medium | Done (b1faffc) | One diagnostics knob plus `--debug`, retire `logging/debug` and env gates | `app/StartupOptions.cpp`, `ui/SettingsDialog.cpp` | two settings plus `QPY_RSYNC_DEBUG/TIMING/PROFILE/PERF_LOG` gates |
| C7 | Medium | Done (ac20b05) | `--rsync-path` + `advanced/rsync_program` (local rsync executable) | `core/Command.cpp` `resolveRsyncProgram` | `backend/rsync_command.py` hardcodes `rsync`; no CLI or setting |
| C11 | Low-Med | Done (b90997e) | Journal a diagnostic for unsupported profile schema / unparseable JSON | `core/Storage.cpp` `profileFromJson` diagnostic | `storage/profile_store.py` defaults silently; only a modal on parse failure |
| C2 | Low | Done (4daf387) | `FileLock` destructor releases the lock on abnormal teardown | `core/Storage.h` `~FileLock` | `storage/instance_lock.py` has `release()` but no `__del__` |
| C9 | Low-Med | Done (534ab04) | Log naming `<profile>-journal.log` / `<profile>-rsync.log`; drop `logging/file` and `--log-file` | `core/Paths.cpp`, `ui/SettingsDialog.cpp`, `app/StartupOptions.cpp` | `app-*.log` / `rsync-*.log`, editable log path and `--log-file` remain |
| C10 | Low | Done (adc1f8d) | One `<temp>/qt-rsync.<PID>/` root for rules, spools, diff staging and reports | `core/Paths.cpp`, `ui/MainWindow.cpp` | random-suffix `tempfile` files, no PID root, no mismatch report files |
| C15 | Medium | Done (abfb8a4) | Toolbar: Profiles left of Filters, Edit Profile button, Log left of Settings, backup actions in Profiles menu | `ui/MainWindow.cpp` `4d6439a` | `gui/main_window.py` keeps Filters → Profiles, has no Edit button, standalone Backup button |
| C16 | Low-Med | Done (4ecccd2) | Journal header `Journal of profile: <name> [modified]` with file-path tooltip; profile-aware Edit tooltip | `ui/MainWindow.cpp` `b60ffbe`, `2a6b805` | no journal header; profile marker only on Profiles button |
| C17 | Medium | Done (ebd69c3) | Unchanged matching: symlink `link -> target` normalization, skip metadata-only changes when pruning ancestors, expand folds when Show Unchanged turns on | `core/Parser.cpp`, `ui/MainWindow.cpp` `df3675b`, `bdbd998` | `backend/inventory.py` keys by decorated path and prunes from all changes; folds retained |
| C18 | Low | Done (b657c52) | `--debug` diagnostics for unchanged filter (prune counts/paths) and loaded-vs-visible NoChange rows | `ui/MainWindow.cpp` `bdbd998`, `747843e` | no equivalent debug lines |
| C19 | Medium | Done (8122b33) | `--dir-pair` isolated temp profile based on default settings | `ui/MainWindow.cpp` `df3675b` | `gui/main_window.py` rebaselines the restored recent profile |
| C20 | Low | Done (4481989) | Discard temp profile on profile switch, but only after the new profile is locked | `ui/MainWindow.cpp` `bdbd998`, `7733855` | temp JSON/lock/logs linger after switching |
| C21 | High | Done (317afbc) | Collapse excluded-directory decision rules to one wildcard per top-level folder | `core/Plan.cpp` `decisionFilterLines` | `backend/decision_filters.py` still writes `P`/`-` per excluded descendant; a large excluded folder creates a huge rule list |
| C22 | Medium | Done (889f895) | Per-profile `--fuzzy-tree` / Both, capability probe, startup version/capability journal, tree-basis advisory aggregate and blocks stat | `core/Command.cpp`, `core/RsyncCapabilities.cpp`, `core/Parser.cpp`, `ui/ProfileEditorDialog.cpp` | profile has only a `fuzzy` boolean; `qpy_rsync` passes only `--fuzzy`, has no probe/fallback or tree-basis parsing |
| C23 | Medium | Done (64e2c22) | External-tool journal capture and terminal-window launch | `core/ExternalTools.*`, `ui/MainWindow.cpp` `launchTool` | `services/external_tools.py` stores only name/command/options/enabled and launches detached; no output capture or terminal |
| C24 | Medium | Done (46e7c9f) | Settings **Defaults** resets only the current tab; completion sounds off by default | `ui/SettingsDialog.cpp` `resetGeneral`/`resetLogging`/...; `sound/enabled` | `_reset_defaults()` resets all settings and turns sound on; `sound/enabled` defaults to true |
| C25 | Low-Med | Done (72402b8) | Journal operation navigation buttons, yellow command starts, seconds-only faded timestamps | `ui/MainWindow.cpp` journal header/`appendJournalLine` | no journal header buttons; timestamp/severity styling differs |
| C26 | Low | Done (67c0dcc) | **Open File in a Directory** through the freedesktop FileManager1 D-Bus service | `ui/MainWindow.cpp` reveal helper | qpy opens the containing directory directly; no reveal-file call |
| C27 | Low | Done (9ee30c2) | Context menu/diff-tool parity: Enter/Alt+Enter menu, P/F/R/O/D/Del/X/C/E keys, directory flags, fixed diff row that can diff folders | `ui/ComparisonView.cpp`, `ui/SettingsDialog.cpp` | qpy has its own context menu and separate diff command, not the fixed Tools row/directory semantics |
| C28 | Low | Done (95948db+7ccd578) | Hold Shift for 400 ms to show the focused row’s tooltip | `ui/ComparisonView.cpp` event filter/timers | no keyboard-held tooltip equivalent |
| C29 | Low | Done (085f6d5) | Review-dialog dry-run instead of synchronizing, per-run raw-log review, and a fresh journal header after Clear Log | `ui/SyncDialog.cpp`, `ui/MainWindow.cpp` | no review dry-run/per-run log option; clear log does not write a fresh header |
| C30 | Low | Done (fba47f2) | Tab/Shift+Tab pane cycling and search-origin focus restore | `ui/ComparisonView.cpp`, `ui/MainWindow.cpp` | qpy has search shortcuts and native focus preservation; verify before porting the Tab cycle |
| C31 | Medium | Done (4b8cc3f) | Live rsync output window and log viewer (standalone dialogs) | `ui/RsyncOutputWindow.*`, `ui/MainWindow.cpp` `0e702ef` | no live tail window; journal shows summaries only |
| C32 | Low-Med | Done (fbfd547) | Dependent close-only dialog windows | `ui/MainWindow.cpp` dialog setup `8239dcd` | PySide dialogs can be maximized/minimized over the main window |
| C33 | Low-Med | Done (066c38f) | Overview stats sizes and net destination Δ in the Total row | `ui/StatsBar.*`, `ui/OverviewPane.cpp` `439f114` | stats strip shows delete size only |
| C34 | Medium | Done (17b3092) | Size-format settings, italic units, two formatters, app-wide tooltip width rule | `core/Units.*`, `ui/SettingsDialog.cpp` `439f114` | one size formatter, no settings |
| C35 | Medium | Done (9e49a84, 4b8cc3f) | Log-live search, unanchored glob patterns, optional regex search | `ui/RsyncOutputWindow.*` `bb753a8` | anchored glob search; verify viewer search |
| C36 | Medium/Low | Done (0733bb6) | Persist splitters, overview/column widths and dialog sizes, with reset | `ui/MainWindow.cpp` geometry save `8a0633b` | verify restore-time caps and gates |
| C37 | Low | Done (1ad7942, d23e4a2) | Decisions header arrow marker, tooltip/roles, stats-strip height, real pane splitter | `ui/ComparisonView.cpp` `657f7a7`, `4597343` | splitter already present; header text/tooltip/glyph remain |
| C38 | Low | Done (e75bdbc) | Undo/reset selection restore, Decisions-pane pointer focus, Ctrl+9 directories-only inversion | `ui/MainWindow.cpp`, `ui/ComparisonView.cpp` `657f7a7` | verify each against hybrid/legacy views |
| C39 | Medium | Done (66ba29e) | Overview signed Delta column, lazy per-directory sorting, column visibility/fit, expanded folder context menu | `ui/OverviewPane.*`, `model/DataStore.h` `f4db970` | four columns (Folder/Share/Items/Size), recursive `_sort_all()`, minimal folder menu (Exclude/Restore/Use as/Exclude via Filter) |
| C40 | Medium | Done (d3ccdff) | Shortcut remap (F2 Filters, F3 Profiles, F6 Layouts, F7 Logs) and keyed Profiles/Logs/Layouts menus | `ui/MainWindow.cpp` `KeyedMenu` `83cd271` | F2 Save / F3 Load, F6 Inventory/Show Unchanged, F7 Filters, F9 Synchronize; no single-key menu accelerators |
| C41 | Medium | Done (6450001) | Dock the log/live viewer in the comparison area; shared main-window search; live output on by default | `ui/MainWindow.cpp` `ensureEmbeddedLogWindow`, `ui/RsyncOutputWindow.*` `396b1f2` (extends C31) | standalone `QDialog` viewers with their own search row; live-output checkbox unchecked by default |
| C42 | Medium | Done (25a3683) | Validate `--fuzzy-tree` during Compare as well as sync; direct local probe; remote cache reset | `core/RsyncCapabilities.cpp`, `core/Command.cpp` `9dbf23d` (extends C22) | sync-only gating; `--help`-text probe; compare sends no `--fuzzy-tree` |
| C43 | Low-Med | Done (85ee6d8) | Live-output header entry navigation in tail mode; follow-scroll tracks scrollbar range changes | `ui/RsyncOutputWindow.cpp` `a204cb1` (fixes C31) | `begin_run()` hides nav buttons; newest line can end up clipped below the horizontal scrollbar |
| C44 | Low-Med | Done (d79813f) | Journal ignores rsync backup notices; tree-basis summary drops per-file sample lines | `core/Parser.cpp` `isRsyncBackupLine`, `ui/MainWindow.cpp` `9d7f5d1` | `is_rsync_summary_line()` journals `backed up …` lines whose path contains error/failed/warning; `TreeBasisSummary` still emits up to 3 `old => new (kind)` samples |
| C45 | Low | Done (795e7c0) | Block opening a log viewer while docked live output is active; disabled Log menu entries carry a working tooltip | `ui/MainWindow.cpp` `liveOutputUsesLogViewer`, `QMenu::setToolTipsVisible` `9d7f5d1` | separate live/viewer windows today, so no append-into-log bug yet; menu tooltips are not enabled (`setToolTipsVisible` absent) |
| C46 | Medium | Done (51ebb11) | Settings Tools tab: diff tool as the fixed first row with full flags, `tools/diff/*` storage | `ui/SettingsDialog.cpp` Tools tab, `core/ExternalTools.cpp` `loadDiffTool`/`saveDiffTool` (C27 follow-up) | separate diff-command text field; diff name/options/enabled/directories/journal/terminal not configurable or stored |

Items C12/C13 below are recorded as intentional divergences, not open work.

## Details

### C8 — Remote runs must not require askpass/display (High)

Qt: `askpassEnvironment()` (`src/core/Command.cpp`) clears `error`, passes
through only a user-provided executable `SSH_ASKPASS`, forwards non-empty
session variables (`DISPLAY`, `XAUTHORITY`, `WAYLAND_DISPLAY`,
`XDG_RUNTIME_DIR`, `DBUS_SESSION_BUS_ADDRESS`, `DESKTOP_STARTUP_ID`), never
searches `PATH`, never sets `SSH_ASKPASS_REQUIRE=force`. `ProcessSpec::error`
is now only for an invalid configured rsync program. Qt commit `b9ceaaf`.

qpy: `discover_askpass()` searches PATH and `askpass_environment()` raises
`ValueError` when no helper or no graphical display is found, even for
key-only/agent setups (`src/qpy_rsync/backend/ssh_askpass.py:8-72`). This
surfaces as "Invalid location" or "Synchronization blocked".

Scope: rewrite `ssh_askpass.py` to pass-through-only; update
`backend/rsync_command.py`, `docs/design.md`, `CHANGELOG.md`, and adapt
`tests/unit/test_ssh_askpass.py` / `test_command.py`.

### C1 — Final rsync stats line (High, trivial)

Qt: added `"total size is "` to `kSummaryPrefixes` in
`src/core/Parser.cpp`; regression assertion in `tests/test_core.cpp`.
Qt commit `4dfc3cf`.

qpy: `src/qpy_rsync/backend/sync_progress.py:23-41` has `"Speedup is"` but
not `"total size is "`, so rsync's final stats line is filtered out of the
journal by `services/sync_service.py`.

Scope: add the prefix and one case in `tests/unit/test_sync_progress_parser.py`.

### C14 — Raw rsync log (Medium, verified no gap)

The earlier claim that Qt's raw log is independent of the session journal was
**incorrect**. At Qt `a2ddbc3`, `refreshDiagnosticsSettings()` computes
`rsyncLogEnabledBySettings = !noLogFileForLaunch && logging/enabled &&
logging/rsync_output`; ADR-015 documents the same gate. qpy's
`_write_session_log()` returning early when logging is disabled is therefore
equivalent. The review dialog may temporarily enable raw logging for one run
in both implementations (Qt `restoreRawRsyncLogging`, qpy's per-run flag).

No code change. Keep this entry for provenance only.

### C4 — Exit Save prompt (Medium)

Qt: `askSaveProfile()` adds an explicit **Cancel** (`RejectRole`); window
close is treated as Cancel and the app stays open. Choosing Save writes
directly, so the manual Save confirmation is not shown twice. Qt commits
`a8b484d`, `fcbb29b`.

qpy: manual Save already matches; the exit prompt
(`gui/main_window.py:6319-6381`) has Save / Save As / Don't Save and Escape
maps to Don't Save, so closing the dialog discards changes.

Scope: add Cancel, return without saving, keep Don't Save as default/escape;
update one offscreen close test.

### C3 — Configurable journal-size warning (Medium)

Qt: Advanced spinner `logging/size_warning_mb` (default **1024**, range
1–1000000); one warning per opened log, reset on open/Clear Log. Qt commit
`c637581`.

qpy: `_check_log_size()` hardcodes `1_000_000_000` and says "1 GB".

Scope: add spinner to `settings_dialog.py`, read/write the key, replace the
hardcoded threshold and message, update one settings test.

### C6 — Compare status and first-output diagnostics (Medium/Low)

Qt: `"Comparing... building file list"` until the first itemized record;
final stdout tail is fed through the same counter; with diagnostics enabled,
journals `rsync <label>: first stdout read after N ms` and `rsync dry run:
first itemized record after N ms`. Qt commits `4bd518b`, `9792efc`.

qpy: plain `"Comparing..."`, count updates only every 1000 changes, no
one-time timing lines.

Scope: status text + `_comparison_items()`; optional diagnostics in
`services/compare_service.py`; two tests.

### C5 — Single diagnostics knob and `--debug` (Medium)

Qt: one Advanced checkbox "Include diagnostics in the session log" backed by
`logging/timing`; `logging/debug` is no longer read/written; `--debug` sets
the effective flag for one launch without saving. Qt commit `a71f233`.

qpy: two settings, env gates in `backend/diagnostics.py`, no `--debug`.

Scope: CLI flag in `app.py`, merge settings, update `settings_dialog.py`,
keep env vars as aliases for compatibility, update `docs/debugging.md` and
2–3 tests.

### C7 — Selectable local rsync executable (Medium)

Qt: `--rsync-path PATH` (also `--rsync-path=PATH`), Advanced field
`advanced/rsync_program`, `resolveRsyncProgram()` with `~/` expansion and
validation, threaded through every command builder and both command previews.
Qt commit `a02eef3`.

qpy: `backend/rsync_command.py` hardcodes `rsync`.

Scope: thread a `rsync_program` parameter through builders, add CLI +
setting, update call sites (including `sync_confirmation.py`) and tests.
The Qt `--build-dir` script option is not applicable to qpy.

### C11 — Profile load diagnostic in the journal (Low-Med)

Qt: `profileFromJson()`/`loadProfile()` return an optional diagnostic;
`applyLoadedProfile()` journals it once. No values are converted or migrated.
Qt commit `b9ceaaf`.

qpy: parse failures only show a modal; unsupported schema defaults silently.

Scope: return a diagnostic string from `profile_store.py`, journal it from
`main_window.py`, one test.

### C2 — Lock destructor (Low)

Qt: `~FileLock() { release(); }` so abnormal teardown cannot leave a stale
lock. qpy releases explicitly in `closeEvent` but has no `__del__`.

Scope: add `__del__` to `storage/instance_lock.py`.

### C9 — Log naming and ownership (Low-Med)

Qt: `<profile>-journal.log`, `<profile>-rsync.log`, sanitized profile name,
raw log lines tagged with the rsync run label, `logging/file` and `--log-file`
removed, Clear Log truncates both. Qt commit `cca86ec`.

qpy: `app-*.log` / `rsync-*.log`, editable log path, `--log-file`, no run
labels.

Scope: rename helpers, drop the path edit and CLI option, add run labels,
update docs/tests. Existing logs are not migrated.

Done in `534ab04`: logs are `<profile>-journal.log` / `<profile>-rsync.log`,
the editable log path and `--log-file` were removed, and raw rsync output
frames each run with `[qt-rsync:<run>:start]` / `:finish` markers. Existing
logs are not migrated.

### C10 — PID temp root (Low)

Qt: `<temp>/qt-rsync.<PID>/{plan.rules, rsync-<n>, diff/, reports}` created
with the window and removed recursively at exit; verification mismatch
reports are written there and opened by "Show Details...".

qpy: random `tempfile` names; mismatch is dialog/journal only.

Scope: add a temp-root helper, route rules/staging through it, optionally
report files, clean up on close.

Done in `adc1f8d`: decision rules and diff staging live under
`<temp>/qt-rsync.<PID>/` through a refcounted helper (`core/temp_paths.py`).
qpy uses QProcess pipes rather than spool files, so no `rsync-<n>` spools or
mismatch-report files are created.

### C15 — Toolbar and profile-menu layout (Medium)

Qt (`4d6439a`): Profiles sits left of Filters; an **Edit Profile** button with
`bookmark-edit-symbolic` sits to its right; the Log menu is immediately left of
Settings; the Backup button was removed and its “Open backup location” /
“Configure backup dir” entries live in the Profiles menu below “Open profiles
directory”. Qt test `toolbarOrderAndLocationStaleness` pins the order.

qpy (`gui/main_window.py:675-781`): order is Filters → Profiles → layout; no Edit
button; standalone Backup button with its own menu (`:717-733`, `:2056-2096`);
Profiles menu has no backup entries. `gui/icons.py` has no profile-edit icon.

Scope: `gui/main_window.py` toolbar assembly, Profiles menu, tooltip refresh;
`gui/icons.py` new themed icon; one offscreen order/menu test. Keep F4.

### C16 — Journal header and profile-aware tooltip (Low-Med)

Qt (`b60ffbe`, `2a6b805`): a QLabel above the journal styled like the overview
header reads `Journal of profile: <name>` plus ` modified` when the profile or
comparison is stale; tooltip lists journal and profile filenames. The Edit
Profile button's tooltip is `Edit profile: <name> … Shortcut: F4`.

qpy: only a `(changed)` marker on the Profiles button
(`gui/main_window.py:2412-2421`); no journal header, no path tooltip.

Scope: `gui/main_window.py` header widget + refresh hook on log/profile/stale
changes; one offscreen test. Can be ported independently of C15.

### C17 — Unchanged matching correctness (Medium)

Qt: `parseInventory()` accepts lowercase `l` and splits `link -> target` into
`linkTarget` (`core/Parser.cpp:412-445`); `parseListingMetadata()` strips the
same arrow so cache keys match (`ui/MainWindow.cpp:212-225`); ancestor pruning
skips `UpdateMetadata`/`NoChange` changes (`ui/MainWindow.cpp:2340-2365`);
`setShowUnchanged()` expands folded ancestors (`ComparisonView.cpp:302-310`).

qpy: `backend/inventory.py:72-82` accepts `l` but keys the whole
`link -> target` string and never sets a link target; `:120-125` prunes against
all changes including metadata-only ones; `_populate_unchanged()`
(`gui/main_window.py:4893-4918`) does not expand folds. `flat_change_model.py`
strips arrows only for itemized symlink changes, not inventory rows.

Scope: `backend/inventory.py`, `gui/flat_change_model.py`, `gui/main_window.py`,
tests in `tests/unit/test_inventory.py` / `test_main_window_offscreen.py`.

### C18 — Debug diagnostics for unchanged matching (Low)

Qt journals, only with diagnostics enabled, `DEBUG unchanged filter:
changed=N ancestor=N not-in-destination=N kept=N; pruned: …; kept: …` and
`DEBUG unchanged rows: N loaded, N visible; hidden: …`.

qpy has only `timed("inventory.matching")` (`backend/inventory.py:166`).
Low priority; can use existing `diagnostics.enabled()` until C5 lands.

### C19 — `--dir-pair` isolated temp profile (Medium, candidate)

Qt (`df3675b`): CLI locations create a temp copy of `default.json` (or built-in
defaults), lock only the temp file, leave `profile/current_path` untouched, and
discard/promote through the existing temp lifecycle.

qpy (`gui/main_window.py:1027-1037`): applies CLI values to the restored recent
profile and rebaselines `_baseline_profile`, so no exit prompt appears — but an
explicit Save still overwrites the real profile, and backup/mode/filters still
come from that profile. Not currently listed as an intentional divergence.

Scope: startup path + `_make_temp_profile`/`_discard_temp_profile` helpers
(`:2547-2666`), one offscreen test.

### C20 — Temp profile cleanup on switch (Low)

Qt discards the temp profile (file, lock, logs) when switching profiles, but
only after the new profile is successfully locked (`7733855`), so a failed lock
does not destroy the active temp session.

qpy `_prepare_profile_path()` (`gui/main_window.py:2580-2615`) clears temp
bookkeeping without deleting the artifacts. Scope: profile-switch helper, test.

### C21 — Collapse excluded-directory decision rules (High)

Qt (`src/core/Plan.cpp`, `decisionFilterLines`): identifies the top-level
excluded directories, emits one `P /dir/***` and one `- /dir/***` for each,
and skips the per-descendant rules. Included overrides underneath still get
their `+` traversal/include rules first, so rsync’s first-match behaviour is
unchanged. This removed the huge filter files that made large runs hang.
Qt commit `7a59c29`; test `excludedDirectoryUsesOneWildcardRule`.

qpy (`backend/decision_filters.py:37-65`): still iterates every excluded plan
item and appends one `P`/`-` pair per descendant. A big excluded folder can
produce thousands of rules and the same slow rsync run.

Scope: port the top-level-directory calculation and the skip in the final
loop; keep the existing include-override logic; add the 200-descendant test
to `tests/unit/test_decision_filters.py`.

### C22 — Per-profile `--fuzzy-tree` / Both (Medium, optional)

Qt: `SyncProfile.transfer` carries `fuzzy` and `fuzzy_tree`; the profile
editor offers Off, `--fuzzy`, `--fuzzy-tree`, Both. The sync command adds
`--fuzzy-tree --info=copy1` only when the local capability probe supports it
(cached `--help` keyed by path/size/mtime), retries once without the flag
when a remote push reports `unknown option`, and journals the resolved binary,
`rsync --version`, capability and tree-basis aggregate. Compare/Verify are
unchanged. Qt commits `3c7d510`, `6ed1495`, `d711e92`, `fb89145`.

qpy: only a `fuzzy` checkbox and `--fuzzy` in `backend/rsync_command.py`;
no `fuzzy_tree`, no capability probe or remote fallback, and no parser for
`found/verified tree basis` advisory lines. This is only useful with the
patched rsync fork; keep it optional.

Scope: profile field + editor combo, command builder flag, capability helper,
startup journal lines, advisory parser aggregate, and tests. Reuse Qt’s
`docs/fuzzy-tree-gui-testing.md`.

Done in `889f895`: `transfer.fuzzy_tree`, the Fuzzy basis combo, sync-only
capability-gated `--fuzzy-tree --info=copy1`, one-time remote retry without
the flag, startup program/version/capability journal lines, and the
`Tree basis:` aggregate (including the blocks-touched summary prefix).

### C23 — External-tool journal capture and terminal launch (Medium)

Qt: each `ExternalTool` has `journal` and `terminal` flags (plus table
columns). Journal mode runs the tool with `QProcess`, merges stdout/stderr,
prefixes each line with the tool name and journals the exit status. Terminal
mode launches through `x-terminal-emulator`, Konsole, xfce4-terminal,
gnome-terminal, xterm, kitty or Alacritty. Terminal disables output capture.
Qt commit `7a59c29`; test `externalToolRunsInTerminal`.

qpy: `services/external_tools.py` stores only `name`, `command`, `options`
and `enabled`; the GUI starts commands detached with no captured output and
no terminal wrapper.

Scope: fields and persistence, tools editor/table, main-window launcher;
reuse qpy’s journal append API for captured lines; tests for journal output
and a fake terminal.

### C24 — Settings Defaults per tab, sounds off by default (Medium/Low)

Qt: Settings → Defaults resets only the active tab (General, Logging, Tools
or Advanced); other tabs keep their edits. The General reset clears **Play a
sound**. Completion/warning sounds default to off in the setting, settings
reads and the app; an explicit `sound/enabled=true` keeps them on.
Qt commit `fdf61e8` (folded into 0.4.1).

qpy: one `_reset_defaults()` asks “Reset all settings…?” and only resets the
sound checkbox (to true) and action colours; `sound/enabled` defaults to
true.

Scope: per-tab reset methods in `gui/settings_dialog.py`, change the default
to false in the three settings reads and the dialog, add one default/reset
test. This is independent of C3/C5.

### C25 — Journal navigation and operation styling (Low-Med)

Qt: journal header buttons jump to beginning, previous operation, next
operation and end; operations are `$ ` commands. Command starts are yellow,
timestamps are rounded to seconds and faded, and forward/backward jumps put
the operation’s first visual line at the top (wrapped commands included).
Qt commits `ce72c85`, `4327afa`, `7ea0b9a`, `99f1968` (folded into 0.4.1).

qpy: no journal header buttons; command/timestamp styling is different and
there is no operation navigation.

Scope: header widget + block search, scrollbar positioning via visual line
numbers, journal format changes, and tests. Port only if qpy’s journal pane is
still the primary log surface.

### C26 — Reveal a compared file through FileManager1 (Low)

Qt: **Open File in a Directory** uses
`org.freedesktop.FileManager1.ShowItems` over QtDBus and falls back to
opening the parent directory. qpy currently opens the containing directory.

Scope: small D-Bus helper with the same fallback; one UI test is optional.

### C27 — Context menu and diff-tool parity (Low)

Qt: the compare-pane menu opens with Enter/Alt+Enter and supports
P/F/R/O/D/Del/X/C/E/Esc; tools have **Allowed on directories**, up to nine
direct shortcuts and an overflow submenu. The diff tool is the fixed first
row of the Tools table, can be disabled/renamed/configured and can diff
folders. Qt commit `524e787`, `d63f0eb`, `5e786c6`.

qpy: has a context menu and a separate diff command, but not the same key
map, directory flags or fixed Tools row. Port only if UI parity is wanted;
this is larger than the other low items.

### C28 — Held-Shift focused tooltip (Low)

Qt: holding Shift for 400 ms shows the focused row’s tooltip; any other key
or pointer event cancels the pending wait, and it closes on key release after
10 s. Qt commit `25587fa`, `6790365`.

qpy: no keyboard-held tooltip. Scope: event filter plus two timers, or skip
as a Qt-only convenience.

### C29 — Review dry run, per-run log review, Clear Log header (Low)

Qt: the review dialog can run the synchronization command with `--dry-run`
and stop; **Review the rsync log afterwards** temporarily enables raw logging
for that run; Clear Log writes a fresh journal header with profile, program,
version and capability. Dry run is inserted after the `setsid --wait` wrapper.
Qt commit `5ed0707`/`7a59c29` (0.4.x; remote placement fix included).

qpy: no review-dialog dry-run or per-run raw-log option; Clear Log truncates
without a fresh header. Scope depends on whether qpy keeps its verification
model (see intentional divergences).

### C30 — Tab pane cycling and search-origin focus (Low, verify)

Qt: Tab/Shift+Tab cycle Source → Decisions → Destination; Ctrl+G/Ctrl+Shift+G
jump to a match and hand focus to the pane where the search began; Esc in the
search field restores that pane and row. Qt commit `524e787`, `c50603f`.

qpy already has the search shortcuts and native focus preservation; verify
whether Tab cycling and the Esc origin restore are missing before adding
code. Add one offscreen test if ported.

### C31 — Live rsync output window and log viewer overhaul (Medium)

Qt (`88bfc9d`, `0d9cf4d`, `3f34012`, `acce727`, `fa5e573`): the review
dialog gained **Show live rsync output** — a modeless tail window for
both dry runs and real syncs, showing readable itemized lines
(`<code> <path>`) with progress updates collapsed onto one line and
operation colors (create/update/metadata/delete decision colors,
commands yellow, backups pink, tree-basis matches blue; `--info=backup1`
when backups are enabled). The Log menu's **View journal/rsync log**
reuses the same window in viewer mode: journal timestamps dropped,
itemized records formatted readably, entry navigation (beginning,
previous/next entry, end), Reload, Follow tail, polling for appended
lines with truncation reload, and at most the last 8,000 lines. Two
freeze fixes matter for big runs: lines are batched per spool tick
(painting off during insert, one coalesced follow-scroll, no wrap
layout, cheapest field-split formatting, oversized bursts keep the
newest 2,000 lines with a skipped marker), and viewer loads/polls are
capped and bulk-trimmed instead of feeding a 16 MB tail into the
block-capped document line by line. Tests:
`syncLiveOutputWindowTailsRuns`, `syncLiveOutputHandlesManyLines`,
`logViewerShowsJournalAndRsyncLogs`, `logViewerHandlesLargeLog`.

qpy: no live-output tail window (verify against the current sync
dialog); the journal shows summaries only. Scope: a modeless
`QPlainTextEdit` tail fed from the rsync process's stdout in batches
with the same caps, a "Show live output" review checkbox, `--info=backup1`
when backups are on, and a viewer mode over the two log files with
polling/navigation. Sizeable; port only if the live tail is wanted.

### C32 — Dependent close-only dialog windows (Low-Med)

Qt (`88f7b4f`, `66eba99`): every dialog (log viewer, live output, sync
review, settings, editors, prompts) is a dependent transient window
with close-only decoration — minimize/maximize hints are stripped and
any maximize/minimize state change is instantly reverted by an event
filter, because KWin draws those buttons regardless of hints and WM
shortcuts bypass them; a maximized transient dialog overrode the main
window's controls and restored at invented geometries. The reused
viewer window also clears stale maximized/minimized flags on reopen
without showing (the `showNormal()`-on-hidden-widget trap). Tests:
`dialogsOfferCloseButtonOnly`, `logViewerReopenAfterMaximizeKeepsGeometry`.

qpy: same Qt window behaviour applies to PySide dialogs. Scope: strip
`WindowMinMaxButtonsHint` in dialog constructors plus a small
state-change filter; the viewer reopen guard if qpy reuses a viewer
window. Small.

### C33 — Overview stats sizes and net Δ (Low-Med)

Qt (`177c885`, `a072bf0`, `5e8ecf2`): the stats strip shows a size for
every action — Create total size, Update signed differential
(new − old), Delete total, Metadata total, Keep total — formatted
`62 +698.5 KiB` style with `⁞` separators, and the estimated net
destination size change Δ = new − deleted + Σ(new − old) moved into
the overview tree's Total root row (`Total - Δ ...`). Counts follow the
existing Visual/Sync row selection. Test
`overviewStatsShowSizesAndChange`.

qpy: verify the current strip (delete size only, per the queue's
earlier notes). Scope: accumulate the five sums in the stats recount
and render them, plus the Δ label in the Total row; reuse the existing
size formatter. Independent of C34.

### C34 — Size-format settings and app-wide tooltip rule (Medium)

Qt (`a072bf0`, `5e8ecf2`, `1e33e42`, `393d253`, `2f4dd68`): Settings →
General → Size format: binary (KiB, 1024) vs decimal (KB, 1000) units,
decimal places (default 2, range 0–3), a number-length limit (default
4, counting the decimal point) that *cuts decimals first* and promotes
to the next unit only when the whole part alone is too long
(145.4 KB at length 3 stays `145 KB`), an optional space between number
and unit, and italic units (drawn italic in panes/tree/strip). Defaults
changed to decimal/2 places/length 4. The unit base applies everywhere
including journal/log text, which otherwise keeps the historical
one-decimal format; the other options are UI-only, so there are two
formatters (UI and journal). Separately, every plain-text tooltip now
follows one rule via a global event filter: at most 40% of the app
window width, per paragraph at most two lines, then elided (rich-text
tooltips are pre-wrapped the same way). Tests: `sizeFormatSettingsApply`,
`toolTipsFollowAppWidthRule`.

qpy: one size formatter, no settings. Scope: settings group, the two
formatters, italic-unit rich variants for labels plus split-draw
delegates for size columns, and the tooltip filter in the app entry
point. Medium because the formatter is touched everywhere sizes print.

### C35 — Search patterns, optional regex, log-viewer search (Medium)

Qt (`b1d0147`, `ab3918d`, `6a25aba`, `f9c75ff`): the log viewer/live
window gained a search field mirroring the main window's (prev/next
buttons, `k/N` status, 250 ms debounce, highlighting, Enter/Shift+Enter,
Ctrl+F/G/Shift+G, matches refreshed as lines are appended). Both
searches understand shell globs with substring semantics (`*` also
matches spaces and slashes; `basis:*conf` ends at the first "conf" —
glob `*` is non-greedy — and jumping puts the caret at the match
start). The main window's whole-name anchored Qt wildcard conversion
was replaced by the same unanchored converter. Settings → General
gained opt-in **Use regular expressions in search** (default off; regex
can be slow on big trees/logs, invalid expressions match nothing);
regex matches against name vs path follows the existing slash rule.
Tests: `logViewerSearchFindsMatches`, `searchPatternsAndRegex`,
`logViewerGlobMatchIsShortest`.

qpy: main-window search exists (see C30) but verify glob anchoring and
viewer search absence. Scope: shared glob→regex converter (non-greedy
`*`), regex mode flag read at search time, viewer search row with the
same debounce/status/shortcut behaviour.

### C36 — Size persistence: splitters, columns, dialogs (Medium/Low)

Qt (`61828ab`, `8b46e2b`, `4342ae9`, `5433a40`, `eabc398`, `7a02377`):
the overview pane width now persists at any chosen size (the restore
path no longer caps the saved split at 480px on every startup — that
cap was meant as a one-time shrink); quitting in the wide/focus layout
no longer overwrites the journal/overview split with a one-element
list (it is only saved/restored in the normal layout, and the
remembered overview width seeds every layout). Overview-tree and
comparison-pane column widths persist as plain INI int lists (name
columns still refit to the pane). Name columns are also clamped to the
*viewport* width on resize/first layout and refit deferred after
restores, so a too-wide restored column can't leave a permanent
horizontal scrollbar (the destination pane's own vertical scrollbar
narrows its viewport). Dialog sizes persist on hide and restore on
open (positions stay centered), with a **Reset window and dialog
sizes** button in Settings → General clearing all saved geometry.
Tests: `overviewWidthPersistsAcrossRuns`,
`overviewWidthSurvivesWideLayoutRestart`, `columnWidthsPersistAcrossRuns`,
`dialogSizesPersistAndReset`, `destinationColumnsRefitOnShrink`.

qpy: verify what already persists (window geometry reportedly does).
Scope: remove any restore-time caps, gate the log-splitter save on the
normal layout, persist header section sizes and dialog sizes with the
same save-on-hide helper, add the reset button. All plain INI int
lists, no binary state.

### C37 — Decisions header marker and painting (Low)

Qt (`0ddc1a5`, `c3d664f`, `06330f5`, `330530a`, `eabc398`, `d2134c1`,
`83ed4c0`, `19a91e3`, `1b46fb9`, `e84daef`): the Decisions column header
is a centered heavy-arrow marker (`🠲`, U+1F832) in a fixed 58px pane,
tinted bold orange while decisions are modified; the word and a brief
explanation live in its tooltip, which now also states
changed/unchanged and how many decisions differ from the default (the
header shows no count — the excluded toggle and the overview already
show it). The arrow glyph needs a symbol-font fallback (Noto Sans
Symbols 2) in the header font and in the bold modified-state font.
The panes now live in a real `QSplitter` like qpy's own compare view
(thin groove handles delimit the column groups and can be dragged to
rebalance source/destination; the decisions pane stays fixed), and
the header is outline-less — earlier custom painting/overlay
separators for the lone section were removed once the splitter
handles delimited the pane. Tests: `decisionsHeaderFollowsEachDecision`,
`decisionsTooltipIsInformative`, `startupControlsAndDialogDefaults`,
`comparisonPanesHaveSpacing`.

qpy: already has the splitter, so only the header text/tooltip/roles
and the arrow glyph fallback remain to port; no custom painting is
needed on either side anymore.

### C38 — Undo selection, pane pointer focus, Ctrl+9 (Low, bug fixes)

Qt (`c3d664f`): undo/redo/reset keep the selection on the affected
item instead of dropping to an invalid index — they now route through
the same affected-paths focus restore as `applyDecision` (diff the
explicit-decision hashes for undo/redo; the reset path/subtree/all keys
for resets). Clicking the Decisions pane focuses it and selects the
clicked row: the delegate consumes the press for its checkbox handling,
which previously prevented both. Ctrl+9 inverts only the directories
filter toggle (it was excluded from the generic inversion group, so it
never flipped and instead inverted everything else). Tests:
`undoRestoresSelectionAndFocus`, `decisionsPaneFocusesWithPointer`,
`ctrl9InvertsDirectoriesFilterOnly`.

qpy: verify each against the current hybrid/legacy views; these are
small, independent fixes.

### C39 — Overview Delta column, lazy sorting, column fit, folder menu (Medium)

Qt (`f4db970`): the overview tree gained a signed **Delta** column (net
destination size contribution, accumulated per folder and shown in the Total
row) with numeric descending-first sorting. Sorting is lazy per expanded
directory level (`sortExpandedFolders`) so a large collapsed tree is not
recursively sorted on every header click; the header context menu can hide
columns and all visible columns refit the viewport (hidden widths are
remembered). The folder context menu now offers copy path/filename/relative
path, open source/destination directory, diff and external tools, use as
location, exclude/delete filters, Undo (wired to the main-window undo),
reset decision, and collapse/expand actions with keyboard shortcuts; the old
restore-exclusion path was dropped and comparison panes stay fitted to the
viewport. Tests: `overviewDeltaColumnSortsAndColumnsCanBeHidden`,
`overviewSortsEachDirectoryLevel`, `overviewContextMenuAndRestoreExclusions`,
`comparisonPanesFillTheirViewport`.

qpy (`gui/overview.py`): four columns (Folder/Share/Items/Size), `_sort_all()`
recursively sorts every level on each header click, the folder menu offers
only Exclude Folder / Restore Folder / Use as Source-Destination / Exclude via
Filter, and there is no Delta accumulation or header visibility menu. Scope:
model column + per-node delta totals (note the Total-row Δ from C33 is a
separate aggregate), lazy per-level sort, header menu, expanded folder menu
with the same signals into `main_window.py`; adapt the persistence from C36
for the extra column. Port independently of C40/C41.

### C40 — Shortcut remap and keyed toolbar menus (Medium)

Done in `d3ccdff` (confirmed for porting despite the muscle-memory break).

Qt (`83cd271`): F2 opens Filters, F3 opens Profiles, F6 opens Layouts and F7
opens Logs; the old File Save/Load F2/F3, Inventory F6, Filters F7 and F9
bindings were removed. The Profiles, Logs and Layouts button menus gained
single-key accelerators via a `KeyedMenu` (Profiles: Load/Save/Edit/Filters/
1–9 recents/Save As/Open directory/Backups/New; Logs: Open/View journal/View
rsync/Clear/Settings; Layouts: Normal/Compare/Compare+Overview/Embed), shown
as a trailing tabbed key hint in the menu item text; Esc closes the menu.
The Logs button was renamed and its tooltip updated. Tests:
`menusAndShortcutsAreWired`, `menuActionsShowTheirShortcuts`,
`startupControlsAndDialogDefaults`, `toolbarOrderAndLocationStaleness`.

qpy (`gui/main_window.py`, `gui/help_dialog.py`): F2/F3 still Save/Load a
profile, F6 toggles inventory/show-unchanged, F7 opens Filters and F9
Synchronize; there is no `KeyedMenu` equivalent. Scope: remap the actions and
every tooltip/help text that quotes them, add a keyed-menu helper honouring
single-letter keys plus digits for recents, update `help_dialog.py`. Note
this intentionally breaks muscle memory from the old map; confirm before
porting.

### C41 — Docked log/live viewer in the comparison area (Medium, extends C31)

Done in `6450001`: embedded viewer in a comparison `QStackedWidget` page
(toggle in the Layouts menu, default on), shared main search while docked,
compact top toolbar with Log label/disabled note, live output on by
default, shared `log_line_format` colouring for viewer and journal.

Qt (`396b1f2`): the log viewer and live output now dock by default in a
`QStackedWidget` page replacing the comparison pane (`logInsteadOfComparison`),
sharing the main-window search bar in docked mode (standalone mode keeps a
centred toolbar search). Close or Esc restores the comparison pane. The
compact toolbar moved to the top, shows a `Log: <filename>` label, orders
Follow before Reload, marks a disabled rsync log in orange, and keeps status
text unclipped. **Show live rsync output** is on by default in the
synchronization dialog, and the journal pane now shares the log viewer's
operation/backup/tree-basis/progress/severity colouring (`LineFormat.h`),
including coloured fuzzy-tree check results. Tests:
`logViewerCanReplaceComparisonPane`, `logViewerShowsJournalAndRsyncLogs`,
`syncDialogOffersDryRunAndLogReview`.

qpy (`gui/output_window.py`, `gui/main_window.py:2474-2479,4794-4822`): the
C31 backport kept two separate standalone `RsyncOutputWindow` dialogs
(`_live_output_window`, `_viewer_window`) with their own search row, and the
live-output checkbox starts unchecked. Scope: a docked embedded variant
page in the comparison stack sharing the main-window search, Esc/Close
restore, the compact top toolbar with path/disabled-log indicator, live
output defaulting on, and routing journal colouring through the same
formatter. Sizeable; do this before C45. Keep the standalone mode.

### C42 — Remote `--fuzzy-tree` validated in Compare, direct local probe (Medium, extends C22)

Qt (`9dbf23d`): the local capability probe now validates the option directly
(`rsync --fuzzy-tree --help` succeeds), falling back to the help text only
for unusual wrappers. Compare sends `--fuzzy-tree --info=copy1` in its dry
run when supported, so a remote source **or** destination that rejects the
flag is detected then — with one retry without it — instead of only at sync
time; sync results are journaled coloured (local/remote check lines) and
the cached remote result resets when the profile, source/destination or
rsync program changes. Verify keeps its contract. Tests:
`fuzzyTreeFlagIsSyncAndCompare`, `compareRetriesWithoutFuzzyTreeWhenRemoteRejects`,
`syncJournalsRemoteFuzzyTreeSupport`, `syncDryRunRetriesWithoutFuzzyTreeWhenRemoteRejects`.

qpy (`backend/rsync_capabilities.py:54-59`, `backend/rsync_command.py`,
`services/compare_service.py:63-78`, `gui/main_window.py:1205-1217`):
`supports_fuzzy_tree()` greps `--help` text, `_fuzzy_tree_enabled()` gates
only the sync path, `build_compare_spec(profile)` takes no `fuzzy_tree`
parameter, and `_fuzzy_tree_unavailable` is cleared only on sync start —
there is no remote-endpoint probe or cache reset on location/profile
changes. Scope: direct `--fuzzy-tree --help` probe with help-text fallback,
thread `fuzzy_tree` through the compare spec and a compare retry, coloured
local/remote journal lines, cache invalidation hooks. Depends on C22 being
present (done); the sync-only path already retries once.

### C43 — Live-output navigation in tail mode and follow scrolling (Low-Med, fixes C31)

Qt (`a204cb1`): the header navigation buttons (beginning, previous/next
entry, end) are now visible and functional in tail mode too, and entry
tracking is maintained for appended live lines (previously only the viewer
rebuilt its entry index). Follow scrolling tracks vertical-scrollbar range
changes: when the horizontal scrollbar appears and shortens the viewport,
the pending follow scroll re-applies so the newest line stays fully above
it. Tests: `liveOutputFollowsBottomWithoutScrollbarClip` and the
navigation assertions in `syncLiveOutputWindowTailsRuns`.

qpy (`gui/output_window.py:304-358,691-...`): `begin_run()` hides all four
nav buttons in tail mode — the identical pre-fix behaviour — and the follow
scroll is a one-shot timer, so a same-batch horizontal scrollbar can leave
the last line clipped. Scope: show/track entries in tail mode (no extra
state beyond the existing poll/entry index) and re-apply the bottom scroll
on `rangeChanged` while a follow scroll is pending. Small, independent of
C41.

### C44 — Journal backup filtering and tree-basis samples (Low-Med, bug fixes)

Qt (`9d7f5d1`): `isRsyncSummaryLine()` now rejects backup notices first via
`isRsyncBackupLine()` (`backed up … to …` and `… backup_dir is …`), so they
never reach the journal even when the filename/path contains `error`,
`failed` or `warning` (the old severity-substring match journalled e.g.
`backed up error.log to /tmp/warning/error.log~`). They still appear in
live/raw logs with backup colouring. The tree-basis journal summary also
dropped its up-to-three per-file `  old => new (kind)` sample lines: only
`Tree basis: N match(es) - link …, copy …, delta …` is journalled (the
provisional-`(verify)` counting is unchanged). Tests:
`treeBasisAdvisoryLinesParse` (backup assertions),
`syncJournalsTreeBasisMatches`, `liveOutputBlocksLogViewerDuringSync`.

qpy (`backend/sync_progress.py:46-54`, `backend/tree_basis.py:28-78`):
`is_rsync_summary_line()` matches any line containing error/failed/warning
first, so the same backup lines are journalled by `sync_service.py`; and
`TreeBasisSummary` still collects `samples` and emits them from
`journal_lines()`. Scope: an `is_rsync_backup_line()` early-out plus tests,
and delete the sample tracking from `TreeBasisSummary.record()`/`journal_lines()`.
Small and independent.

### C45 — Block log viewing during docked live output; menu tooltips (Low, verify)

Done in `795e7c0`, after C41 unified the windows: Log menu view entries
disable with the "Unavailable while live output…" tooltip (menus now
`setToolTipsVisible(true)`) and direct calls report in the journal.

Qt (`9d7f5d1`): docked live output and a viewed log share one embedded
window, so opening View journal/rsync log during an active sync used to
append live rsync lines into the opened log. The Log menu entries are now
disabled while live output uses the viewer (tooltip: "Unavailable while
live output is using the log viewer."), direct calls are rejected with a
status message, and the menus are created with
`setToolTipsVisible(true)` — without it, disabled `QAction` tooltips never
show. Test: `liveOutputBlocksLogViewerDuringSync`.

qpy: `_live_output_window` and `_viewer_window` are separate instances
(`gui/main_window.py:451-452,2477-2479,4799`), so live lines cannot land in
a viewed log today — verify, and do not port the block unless C41 unifies
the windows. The tooltip half applies regardless: no menu calls
`setToolTipsVisible(true)`, so disabled-action tooltips (e.g. the Log menu
view actions at `gui/main_window.py:2317-2333`) are invisible. Scope if
C41 lands: the `aboutToShow` disable + guard + `setToolTipsVisible(true)`;
otherwise just enable menu tooltips.

### C46 — Settings Tools tab sync: fixed diff-tool row (Medium)

Qt: the Tools tab is one table whose first row is always the diff tool —
same Name/Command/Options/Enabled/Directories/Journal/Terminal columns
and editor dialog as the external tools; it cannot be removed, an empty
command auto-detects, and the tab caption says so. The diff tool is a
full `ExternalTool` (`isDiff`) stored under `tools/diff/*` (with the
legacy `tools/diff-command` key kept in step), its flags honoured by
both context menus and by `launchTool` (journal/terminal) when diffing.
The tool dialog is titled "Diff tool", uses diff placeholders
("empty detects the diff tool automatically"), terminal unchecks and
disables Journal, and validation warns "The diff tool needs a name.".
Defaults on the Tools tab reset to the default diff row and no tools.

qpy (before): `gui/tools_panel.py` had a separate "Diff tool command"
text field under the external-tools table; only the command string was
stored (`tools/diff-command`), the menu label was hardcoded "Diff Tool",
and its name/options/enabled/directories/journal/terminal flags could
not be set. The Tools-tab reset even wrote the literal command `diff`.

Done in `51ebb11`: `ExternalTool.is_diff`, `load_diff_tool`/
`save_diff_tool` under `tools/diff/*` (legacy key mirrored, legacy key
read as fallback), the diff row as fixed row zero of `ToolsPanel`
(same columns/order, caption, double-click edit, remove skips row 0,
dialog titles/placeholders/tooltips/terminal-Journal interlock and
Qt validation messages), Settings wiring (`diff_tool()`),
`_reset_defaults` for Tools, and honoring the flags in the legacy and
hybrid context menus, the overview folder menu (`diff_enabled`), and
diff launch via a shared `_launch_tool` (journal/terminal/detached).
`load_diff_command`/`save_diff_command` remain as wrappers. Tests:
`test_the_diff_tool_is_stored_as_a_full_tool_entry`,
`test_the_diff_tool_falls_back_to_the_legacy_command_key`,
`test_the_diff_tool_is_the_fixed_first_row`,
`test_the_diff_tool_dialog_allows_an_empty_command`,
`test_terminal_unchecks_and_disables_journal_in_the_dialog`,
`test_defaults_button_resets_the_tools_tab`.
Post-review parity fixes (`6c4145f`): independent Journal/Terminal table
flags save as checked like Qt (terminal launch takes precedence), the
placeholder warning label uses Qt's `tool-placeholder-warning` object
name, disabled external tools are not launched from the model, the
overview diff action also works for folders with no change entry, and
the README/design Tools documentation describes the fixed row and
`tools/diff/*` storage. Tests:
`test_the_diff_row_keeps_independent_journal_and_terminal_flags`,
`test_the_diff_tool_round_trips_both_journal_and_terminal_flags`,
`test_diff_tool_can_open_directories_and_journals_output`,
`test_overview_diff_handles_folder_without_a_change_entry`,
`test_a_disabled_external_tool_is_not_launched`.

## Re-verification notes

C1 (`total size is ` prefix), C2 (`FileLock.__del__`), C3
(`logging/size_warning_mb`) and C4 (exit prompt Cancel) were re-checked at Qt
`a2ddbc3` / qpy `85a1ac3`: all remain open and unchanged. (All four were
subsequently backported; see the table.)

The following Qt changes were checked for gaps and are already present in
qpy:
- **Profile switch save prompt** — qpy’s `_confirm_discard_profile()` already
  offers Save / Save As / Ignore / Cancel before Load, recent-profile and
  Reset; C4 covers only the separate exit prompt.
- **Directory metadata tooltips** — qpy’s `_tooltip_for()` takes a directory’s
  `own_change` and destination metadata, so the Qt `a2ddbc3` fix has no qpy
  gap.
- **Fuzzy delete-after rule** — qpy already forces `DeleteTiming.AFTER` when
  `transfer.fuzzy` is set; only the new `--fuzzy-tree` feature (C22) is a gap.

## Verified not a gap

- **Shell-quoted displayed commands.** Qt's `ProcessSpec::shellCommand()` is
  matched by qpy's `shlex.join(argv)` in the journal, hover preview, sync
  confirmation and CLI `--show-command`. No action.
- **Raw rsync log gating (C14).** Both implementations require
  `logging/enabled` in addition to `logging/rsync_output`; the outdated queue
  claim was corrected above.
- **Folding navigation / visible columns / Collapse All.** qpy's
  `flat_comparison_view.py` `_pane_column()`/`select_path()` and the native
  hybrid reset path already preserve visible-column focus and never fold the
  virtual root. No action.
- **NoChange action mask / inverted Show Unchanged / zero-change inventory /
  metadata-reset focus.** qpy's `_actions_with_unchanged()`,
  `_apply_inventory_mode()`, `layoutChanged` model updates and native hybrid
  focus preservation already cover these. No action.

## Intentional divergences — do not backport as-is

- **Legacy/migration shims.** Qt removed all of them because pre-1.x is
  unstable; qpy has an installed base and `tools/convert-profiles.py`. Keep
  qpy's migrations; only C11 (diagnostics) is worth porting.
- **In-dialog verification / F8 review dialog / required verification /
  mismatch reports.** Superseded after the queue was written: the Verify
  button now lives in the Synchronize dialog with Qt's required/optional
  semantics (see `af2ca29` follow-ups). Mismatch *reports* (files) remain
  Qt-only; qpy keeps the dialog/journal reporting.
- **Overview Visual/Sync modes.** Superseded: implemented in both views
  with the decisions-toolbar checkbox (see the 0.4.2 changelog entry).
- **Qt 6.4 minimum.** Not applicable to PySide6.

## Status

All action items in this queue were backported on 2026-12-06; each row above
names the commit that closed it. C14 was an outdated claim, corrected above.
The full suite passes in both view modes: 616 tests with native-hybrid views
and 616 with the legacy Python views.

Entries C31–C38 were backported on 2026-12-16 in qpy commits
`e75bdbc` (C38), `1ad7942` (C37), `fbfd547` (C32), `066c38f` (C33),
`9e49a84` (C35), `0733bb6` (C36), `17b3092` (C34) and `4b8cc3f`
(C31+C35 viewer search), covering both the legacy Python view and the
native hybrid view. Legacy Python suite: 645 passed. Hybrid suite: 640
passed with the five known pre-existing focus/hidden-mirror failures and
the known `std::bad_typeid` teardown crash.

Qt `0.4.3` (`3567473`) added C39–C45 after that backport; all are now
backported: C44 (`d79813f`), C43 (`85ee6d8`), C42 (`25a3683`), C39
(`66ba29e`), C40 (`d3ccdff`), C41 (`6450001`) and C45 (`795e7c0`). A C42
follow-up test-stub fix landed in `051e6d0`. Legacy Python suite: 661
passed. Hybrid suite: 656 passed with the five known pre-existing focus
failures and the `std::bad_typeid` teardown crash (all reproduce at
`25a3683`).
Qt commits after `0.4.3` (`09e8cc7` hard-link record parsing,
`4fc0ab5` retained live output without raw logging, `10cb39b` confirm
before closing the only-copy live output, `5371ded` batched same-format
live inserts, `70eac44` lazy colouring of large retained output) were
backported in qpy `629ea79`, `fa904c5`, `6a3939d`, `8868b93` and
`e83d44f` respectively. C46 (Tools tab sync, `51ebb11`, with parity
fixes in `6c4145f`) closes the settings-page half of C27 left open by
the earlier backports: full legacy suite 692 passed; the hybrid suite
687 passed with the same five pre-existing failures as at `e83d44f`
(verified on unmodified HEAD). Qt core suite 80 passed and UI suite 193
passed at `70eac44`. Beyond this queue, remaining work is only the
intentional divergences C12/C13, which are not planned for porting.

Pre-release UI parity fixes were then applied in both apps: the profile
button changed indicator and filter refresh, native overview delta reset
and destination metadata refresh, half-up share percentages, destination
folder totals excluding the folder listing size, coloured native stats
strip and tooltip, 85px default Size column, Qt default window/layout
sizes and spacing, native Decisions-slot clamp, action-tinted file icons,
sync review dialog label grid/icons/shared size format, Logging-tab
log-size warning in qpy, and build-commit reporting in qpy's journal and
CLI. Final test counts: qpy legacy suite 698 passed; qpy hybrid suite 693
passed with the same five pre-existing focus/hidden-mirror failures as at
the release; Qt core suite 80 passed and UI suite 194 passed.

A second real-tree verification round fixed four follow-ups: the legacy
compare Size column clamp no longer widens the 85px default (old saved
defaults migrate), journal/package builds report the git revision and
launcher real path, the profile button uses the Qt bookmark toolbar theme
icon, and remote rsync records appended after a progress2 counter are
stripped and parsed so deleted items keep their counts, sizes and deltas.
Final qpy counts: legacy suite 705 passed; hybrid suite 700 passed with the
same five pre-existing focus/hidden-mirror failures.

A third round fixed native overview sorting after incremental updates,
compacted the native stats strip to Qt's margins/spacing, and aligned
compare/sync rsync argument ordering with qt-rsync. Settings routing was
then aligned across both apps: `search/*`, `sizes/*` and `overview/*`
preferences live in `settingsrc`, and qpy's one-time `staterc`-to-`settingsrc`
key migration was removed. Final qpy counts: legacy suite 710 passed;
hybrid suite 705 passed with the same five pre-existing focus/hidden-mirror
failures.

For 0.4.5, docked-log-viewer prompts were aligned in both apps:
a finished synchronization focuses the docked pane so Esc closes it, a
compare or inventory finishing behind the viewer journals a bold yellow
close-the-viewer note, and the Sync/Verify dialog shows the same advice
under its checkboxes while the comparison is hidden. Fuzzy-tree adds
`--no-whole-file` only when the new three-way whole-file selector is set to
Force delta; Auto adds neither whole-file flag and Whole file passes
`--whole-file` (the profile editor uses a combo box and migrates legacy
`whole_file` booleans). Fuzzy-tree supports the fork's
`--fuzzy-tree-extended` and opt-in `--fuzzy-tree-link` modes with staged
remote fallback, compare cancellation
covers the metadata and inventory listing phases, a new operation is refused
while another sync/verify/compare is running or paused, and the viewer keeps
focus and answers Esc after failed runs in both apps. Remote rejection now
stops at extended (upstream baseline `--fuzzy-tree` is avoided, including
its receiver-filter refusal); the profile editor hint is fully sized and its
dropdown highlights the current
selection; and cancelled runs no longer journal spurious crash errors. The
profile editor Options tab now uses Sync for the first group, places
transfer checkboxes in a two-column grid at the top, moves Copy symlinks to
Preservation, and keeps the fuzzy hint short with detailed
dropdown/per-option tooltips. Backups can be disabled while retaining the
directory path via the new enabled flag. Compare staleness and plan
freshness follow only compare-affecting options, so backup and
transfer-strategy changes keep the comparison current. qpy counts: legacy
suite 729 passed; hybrid suite 724 passed with the same five pre-existing
failures. qt-rsync keeps 81 core and 198 UI cases.

Final 0.4.5 polish reversed the backup switch to Enable backups (keeping the
saved directory while graying out the path and protection controls), placed
Sync mode and Delete timing side by side in the Sync group, and added
`[qt-rsync:<run>:start]` / `:finish` markers with elapsed time to raw logs and
the live log viewer, replacing the old `--- Complete ---` line.
Directory-pair parsing now accepts `-d` and tolerant `-dirpair`/`-dirpar`
spellings, and Qt journals automatic profile loading once. The How-To is now a
scrollable Markdown dialog opened by F1 and `-h`/`-help`/`--help`, with
command-line usage and refreshed shortcuts/buttons; `--profile` `/` `-profile`
`/` `-p` selects a base profile overridden by other launch options in an
isolated copy; Profiles -> Default profile loads/edits `default.json`; and
empty backup paths load/save disabled, including new/reset profiles. Final
Closing the main app while live rsync output is shown also runs the
only-copy warning and keeps the app open on No. Final qpy counts: legacy
suite 755 passed; hybrid suite 750 passed with the same five pre-existing
focus/hidden-mirror failures. qt-rsync keeps 81 core and 204 UI cases.
