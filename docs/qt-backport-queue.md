# Qt → qpy backport queue

Purpose: track fixes, additions and behaviour changes made in **qt-rsync** that
are not yet in **qpy-rsync** and may be backported later. This is a working
queue, not a promise: items marked "intentional divergence" are deliberately
not planned.

Update this file when a Qt behaviour changes, when an item is ported, or when
a decision is made not to port it. Keep IDs stable; mark completed items with
the qpy commit that closed them.

Baseline for this list:
- qt-rsync `master` at `ab68abb` (release `0.3.2`)
- qpy-rsync `main` at `717ed3f` (release `0.4.1`; documentation-only since `a77134f`)

## Queue

| ID | Priority | Status | Item | Qt source | qpy gap |
|---|---|---|---|---|---|
| C8 | High | Open | Remote runs must not require askpass/display | `backend/Command.cpp` `askpassEnvironment` | `backend/ssh_askpass.py` raises when no helper/display and forces `SSH_ASKPASS_REQUIRE=force` |
| C1 | High | Open | Journal rsync's final `total size is … speedup is …` line | `core/Parser.cpp` `kSummaryPrefixes` | `backend/sync_progress.py` `_SUMMARY_PREFIXES` lacks the lowercase prefix |
| C14 | Medium | Open | Raw rsync log independent of session journal | `ui/MainWindow.cpp` `refreshDiagnosticsSettings` | `gui/main_window.py` `_write_session_log` returns early when logging is disabled |
| C4 | Medium | Open | Exit "Save profile" prompt: Cancel and no double confirmation | `ui/MainWindow.cpp` `askSaveProfile` | `gui/main_window.py` exit prompt has only Save / Save As / Don't Save |
| C3 | Medium | Open | Configurable journal-size warning (default 1024 MB) | `ui/SettingsDialog.cpp` `logging/size_warning_mb` | `gui/main_window.py` `_check_log_size` hardcodes 1 GB |
| C6 | Medium | Open | "Comparing… building file list" + first-read/first-record diagnostics | `ui/MainWindow.cpp` `countCompareRecords`, `readStdout` | `gui/main_window.py` shows a plain "Comparing..." and has no one-time timing lines |
| C5 | Medium | Open | One diagnostics knob plus `--debug`, retire `logging/debug` and env gates | `app/StartupOptions.cpp`, `ui/SettingsDialog.cpp` | two settings plus `QPY_RSYNC_DEBUG/TIMING/PROFILE/PERF_LOG` gates |
| C7 | Medium | Open | `--rsync-path` + `advanced/rsync_program` (local rsync executable) | `core/Command.cpp` `resolveRsyncProgram` | `backend/rsync_command.py` hardcodes `rsync`; no CLI or setting |
| C11 | Low-Med | Open | Journal a diagnostic for unsupported profile schema / unparseable JSON | `core/Storage.cpp` `profileFromJson` diagnostic | `storage/profile_store.py` defaults silently; only a modal on parse failure |
| C2 | Low | Open | `FileLock` destructor releases the lock on abnormal teardown | `core/Storage.h` `~FileLock` | `storage/instance_lock.py` has `release()` but no `__del__` |
| C9 | Low-Med | Open | Log naming `<profile>-journal.log` / `<profile>-rsync.log`; drop `logging/file` and `--log-file` | `core/Paths.cpp`, `ui/SettingsDialog.cpp`, `app/StartupOptions.cpp` | `app-*.log` / `rsync-*.log`, editable log path and `--log-file` remain |
| C10 | Low | Open | One `<temp>/qt-rsync.<PID>/` root for rules, spools, diff staging and reports | `core/Paths.cpp`, `ui/MainWindow.cpp` | random-suffix `tempfile` files, no PID root, no mismatch report files |
| C15 | Medium | Open | Toolbar: Profiles left of Filters, Edit Profile button, Log left of Settings, backup actions in Profiles menu | `ui/MainWindow.cpp` `4d6439a` | `gui/main_window.py` keeps Filters → Profiles, has no Edit button, standalone Backup button |
| C16 | Low-Med | Open | Journal header `Journal of profile: <name> [modified]` with file-path tooltip; profile-aware Edit tooltip | `ui/MainWindow.cpp` `b60ffbe`, `2a6b805` | no journal header; profile marker only on Profiles button |
| C17 | Medium | Open | Unchanged matching: symlink `link -> target` normalization, skip metadata-only changes when pruning ancestors, expand folds when Show Unchanged turns on | `core/Parser.cpp`, `ui/MainWindow.cpp` `df3675b`, `bdbd998` | `backend/inventory.py` keys by decorated path and prunes from all changes; folds retained |
| C18 | Low | Open | `--debug` diagnostics for unchanged filter (prune counts/paths) and loaded-vs-visible NoChange rows | `ui/MainWindow.cpp` `bdbd998`, `747843e` | no equivalent debug lines |
| C19 | Medium | Open (candidate) | `--dir-pair` isolated temp profile based on default settings | `ui/MainWindow.cpp` `df3675b` | `gui/main_window.py` rebaselines the restored recent profile |
| C20 | Low | Open | Discard temp profile on profile switch, but only after the new profile is locked | `ui/MainWindow.cpp` `bdbd998`, `7733855` | temp JSON/lock/logs linger after switching |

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

### C14 — Raw rsync log independent of the journal (Medium)

Qt: `rawRsyncLogging = !noLogFileForLaunch && logging/rsync_output` — not
gated on `logging/enabled`; `--no-log-file` disables both logs.

qpy: `_write_session_log()` returns when logging is disabled, so "Log raw
rsync output" cannot be used on its own.

Scope: adjust `_write_session_log`, the Advanced tooltip and one test.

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

### C10 — PID temp root (Low)

Qt: `<temp>/qt-rsync.<PID>/{plan.rules, rsync-<n>, diff/, reports}` created
with the window and removed recursively at exit; verification mismatch
reports are written there and opened by "Show Details...".

qpy: random `tempfile` names; mismatch is dialog/journal only.

Scope: add a temp-root helper, route rules/staging through it, optionally
report files, clean up on close.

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

### Re-verification notes

C1 (`total size is ` prefix), C2 (`FileLock.__del__`), C3
(`logging/size_warning_mb`) and C4 (exit prompt Cancel) were re-checked at Qt
`ab68abb` / qpy `717ed3f`: all remain open and unchanged.

## Verified not a gap

- **Shell-quoted displayed commands.** Qt's `ProcessSpec::shellCommand()` is
  matched by qpy's `shlex.join(argv)` in the journal, hover preview, sync
  confirmation and CLI `--show-command`. No action.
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
  mismatch reports.** Qt-only redesign; qpy documents verification as a
  diagnostic, not a gate. Large scope — consider only with explicit product
  parity demand.
- **Overview Visual/Sync modes.** Qt-only. Large scope.
- **Qt 6.4 minimum.** Not applicable to PySide6.

## Suggested order

1. C8, C1, C14 — functional blockers / tiny wins.
2. C4, C3, C6, C5, C7, C11.
3. C2, C9, C10, C20 — hygiene, bundle with a release note about log renames.
4. C15, C16 — UI parity, only if desired.
5. C12/C13-style features — only on explicit request.
