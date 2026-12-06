# X11 UI/correctness checks

A separate, manual procedure for checking the real GUI against realistic
directory pairs. It is **not** part of `./qpy-rsync-test.sh`: the hermetic suite
must pass first, then these checks are run on an X11 display. The fixture and
verification ideas come from rsync's `tests/extensive-testing-plan.md` and
qt-rsync's `docs/fuzzy-tree-gui-testing.md`; all fuzzy-tree-specific steps are
deliberately omitted.

Everything created here is disposable and lives under
`/tmp/qpy-rsync-ui-check/`. **The `mirror` variant is write-capable and deletes
destination-only files. Never point it at real data.**

## Prerequisites

```sh
DISPLAY=:0 xdotool getdisplaygeometry       # use a working display
command -v xdotool import                    # X11 automation / screenshots
./qpy-rsync-test.sh -q                       # hermetic suite must be green
```

`xdotool` is used to confirm the display is reachable; the checks themselves
are guided manual steps, with `import -window root shot.png` available when a
screenshot helps.

## One check

```sh
./tools/ui-check/run-ui-check.sh dir-move update
./tools/ui-check/run-ui-check.sh dir-move mirror
./tools/ui-check/run-ui-check.sh moved-edited update --size-mb 8
./tools/ui-check/run-ui-check.sh file-rename mirror --sparse --keep
```

Each invocation:

1. generates a fresh fixture via `make-fixtures.py`;
2. copies it into an isolated working directory;
3. writes isolated `XDG_CONFIG_HOME` / `XDG_STATE_HOME` / `XDG_CACHE_HOME`
   under the run root, with logging and raw rsync output enabled, so the real
   profiles, logs and locks are untouched;
4. launches `./qpy-rsync.sh --dir-pair src dst --mode MODE --compare` on X11;
5. prints the manual GUI checklist;
6. after the GUI closes, verifies the trees and greps the journal/raw log.

`--keep` preserves the working directory; otherwise it is removed. The report
is written to `<run>/reports/<scenario>-<mode>.txt`.

## Fixture scenarios

`make-fixtures.py` uses dense `/dev/urandom` or `--sparse` data, at least three
directory levels, three candidates per case, UTF-8 names (Greek, Cyrillic,
Japanese, Chinese) and fixed non-zero nanosecond mtimes (`--whole-seconds`
changes them to whole seconds). Each scenario has `src/`, `dst/`,
`manifest.txt`, `src.sha256` and `dst.sha256` (usable with `sha256sum -c`).

| Scenario | What it exercises |
|---|---|
| `dir-move` | three identical files move to a new tree; one unrelated destination file |
| `file-rename` | three renamed files with no content change |
| `moved-edited` | three moved and edited files with similar content |
| `coincidental` | same name, size and second but unrelated content |
| `restructure` | nine files moved between three directories |
| `mixed` | clean moves, edits, new files and stale destination files together |

The runner checks that the source tree is byte-for-byte unchanged and contains
exactly the manifest files, and that every pre-existing destination file is
either unchanged (Update) or absent (Mirror). New destination files are
expected. It does **not** assert rsync's internal basis/delta behaviour: those
are rsync-level concerns, not qpy UI correctness.

## Manual GUI checklist

The runner prints these steps; this list explains what each one proves:

- **Comparison complete**, with the expected differences in both panes: the
  parser and plan still agree with the fixture after real rsync output.
- **Ctrl+8** inversion: only unchanged rows remain, and they are read-only.
- **Tab / Shift+Tab** cycle Source → Decisions → Destination; **Ctrl+F** /
  **Ctrl+G** search and **Esc** restore the originating pane and row.
- **Held Shift** for ~400 ms shows the focused row's tooltip; other keys or
  pointer movement dismiss it.
- **Enter** opens the row menu; P/F/R copy path/name/relative path, D opens the
  directory, X filters, Del deletes on sync, C/E collapse/expand all.
- **Journal header buttons** jump to start / previous operation / next
  operation / end; command lines are yellow and timestamps show whole seconds.
- **Synchronize (F8)** review dialog: command, counts and decision rules match
  the selected plan. Tick **Dry run instead of synchronizing** first: the
  journal should show the command and summary with no file changes; then run
  the real synchronization.
- Post-sync comparison and `STATE synchronization-completed` in the journal.

## Evidence

After the GUI closes, inspect:

```sh
J="$ENV/cache/qpy-rsync/app-*.log"
RAW="$ENV/cache/qpy-rsync/rsync-*.log"
grep -E 'Comparison complete|STATE synchronization-completed' $J
grep -c '|qpy-rsync|' $RAW        # itemized records, raw output was enabled
sha256sum -c "$WORK/src.sha256"   # run from "$WORK/src"
```

`check-results.py` reports the source/destination file counts and fails on any
unexpected change. The runner's report stores the same evidence.

## Filesystem repetition (optional)

Run each scenario once on a tmpfs/ext4-class root (`TMPDIR=/tmp`) and, when a
reflink mount is available, once there (`TMPDIR=/mnt/xfs`). Set
`QPY_RSYNC_UI_ROOT` per root so the runs stay separate. The comparison and
correctness expectations are the same on both: only rsync's transfer strategy
differs, which is outside the qpy UI's contract.

## Cleanup

The runner removes its run directory unless `--keep` was passed. Fixtures
generated directly with `make-fixtures.py` live under
`${TMPDIR}/qpy-rsync-ui-fixtures-*`; remove them when done. Nothing in the
source trees is modified by this procedure.
