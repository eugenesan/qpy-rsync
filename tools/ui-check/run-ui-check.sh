#!/usr/bin/env bash
# Guided qpy-rsync UI/correctness check on a real X11 display.
# Adapted from the rsync/qt-rsync manual smoke procedures (no fuzzy-tree part).
set -euo pipefail

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
REPO_DIR=$(CDPATH= cd -- "$SCRIPT_DIR/../.." && pwd)

usage() {
    cat <<'EOF'
Usage: ./tools/ui-check/run-ui-check.sh SCENARIO MODE [--sparse] [--size-mb N] [--keep]

SCENARIO  dir-move | file-rename | moved-edited | coincidental | restructure | mixed
MODE      update (no deletes) | mirror (deletes destination-only files)

The runner creates an isolated XDG environment under /tmp/qpy-rsync-ui-check,
generates a source/destination fixture pair, prints the manual GUI checklist,
launches the normal GUI with --dir-pair and --compare, then verifies the
source is byte-for-byte unchanged and pre-existing destination data was not
modified. Mirror may delete those destination files.

Requires a reachable X11 display (DISPLAY, default :0) and xdotool.
Never point this at real data: the Mirror variant is write-capable.
EOF
}

SCENARIO=${1:-}
MODE=${2:-}
shift 2 2>/dev/null || true
SPARSE=()
SIZE_MB=4
KEEP=0
while [ $# -gt 0 ]; do
    case "$1" in
        --sparse) SPARSE=(--sparse); shift ;;
        --size-mb) SIZE_MB=${2:?--size-mb needs a value}; shift 2 ;;
        --keep) KEEP=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) printf 'Unknown option: %s\n' "$1" >&2; usage >&2; exit 2 ;;
    esac
done

case "$SCENARIO" in
    dir-move|file-rename|moved-edited|coincidental|restructure|mixed) ;;
    "") usage >&2; exit 2 ;;
    *) printf 'Unknown scenario: %s\n' "$SCENARIO" >&2; exit 2 ;;
esac
case "$MODE" in
    update|mirror) ;;
    *) printf 'Unknown mode: %s\n' "$MODE" >&2; exit 2 ;;
esac

export DISPLAY=${DISPLAY:-:0}
command -v xdotool >/dev/null 2>&1 || {
    printf 'xdotool is required for the X11 check.\n' >&2; exit 1;
}
xdotool getdisplaygeometry >/dev/null 2>&1 || {
    printf 'Cannot reach X11 display %s. Set DISPLAY to a working display.\n' "$DISPLAY" >&2
    exit 1
}

ROOT_BASE=${QPY_RSYNC_UI_ROOT:-/tmp/qpy-rsync-ui-check}
ROOT="$ROOT_BASE/${SCENARIO}-${MODE}-$$"
FIXTURES="$ROOT/fixtures"
WORK="$ROOT/work"
ENV="$ROOT/env"
mkdir -p "$ENV/config/qpy-rsync" "$ENV/cache" "$ENV/state" "$ROOT/reports"

printf 'Generating fixture %s (%s) under %s...\n' "$SCENARIO" "$MODE" "$ROOT"
/usr/bin/python3 "$SCRIPT_DIR/make-fixtures.py" \
    --root "$FIXTURES" --size-mb "$SIZE_MB" "${SPARSE[@]}" "$SCENARIO" \
    > "$ROOT/fixtures.log"
cp -a "$FIXTURES/$SCENARIO" "$WORK"

# Keep raw rsync output on so itemized records are available for inspection.
cat > "$ENV/config/qpy-rsync/settingsrc" <<'EOF'
[logging]
enabled=true
rsync_output=true
EOF

SRC="$WORK/src"
DST="$WORK/dst"
LOGDIR="$ENV/cache/qpy-rsync"
REPORT="$ROOT/reports/${SCENARIO}-${MODE}.txt"

cat <<EOF

===============================================================================
qpy-rsync X11 UI/correctness check
Scenario: $SCENARIO    Mode: $MODE
Source:   $SRC/
Target:   $DST/
XDG root: $ENV
Report:   $REPORT

Manual steps (do not close the GUI until synchronization has finished):
  1. Wait for "Comparison complete". Check the source and destination panes
     show the expected differences for scenario "$SCENARIO".
  2. Press Ctrl+8: only unchanged rows should remain. Press Ctrl+8 again.
  3. Tab / Shift+Tab cycle Source -> Decisions -> Destination. Ctrl+F search,
     Ctrl+G next match, Esc returns to the pane and row where search started.
  4. Hold Shift for ~400 ms on a focused row: its tooltip should appear;
     press another key or move the mouse to dismiss it.
  5. Press Enter on a row to open the context menu; P/F/R copy path/name/
     relative path, D opens the directory, X filters, Del deletes on sync,
     C/E collapse/expand all. Esc closes the menu.
  6. Use the journal header buttons to jump to the beginning / previous
     operation / next operation / end. Command lines are yellow and the
     timestamps show whole seconds.
  7. Click Synchronize (F8). Review the command, counts and decision rules.
     Tick "Dry run instead of synchronizing", run it, and check the journal:
     no files should change. Reopen Synchronize, leave the box unticked, then
     click "Synchronize Now".
  8. Wait for "Synchronization complete" / the post-sync comparison, then
     close the window so this script can verify the trees.

Safety: MODE=mirror is write-capable and removes destination-only files.
===============================================================================

Launching GUI on display $DISPLAY...
EOF

set +e
DISPLAY="$DISPLAY" \
XDG_CONFIG_HOME="$ENV/config" \
XDG_STATE_HOME="$ENV/state" \
XDG_CACHE_HOME="$ENV/cache" \
"$REPO_DIR/qpy-rsync.sh" \
    --dir-pair "$SRC/" "$DST/" --mode "$MODE" --compare
GUI_STATUS=$?
set -e

{
    printf 'scenario=%s mode=%s gui_exit=%s display=%s\n' \
        "$SCENARIO" "$MODE" "$GUI_STATUS" "$DISPLAY"
    printf 'source=%s\ndestination=%s\n' "$SRC" "$DST"
    printf '\n-- fixture verification --\n'
} > "$REPORT"

/usr/bin/python3 "$SCRIPT_DIR/check-results.py" \
    --manifest "$WORK/manifest.txt" --src "$SRC" --dst "$DST" \
    --mode "$MODE" | tee -a "$REPORT"
CHECK_STATUS=${PIPESTATUS[0]}

printf '\n-- journal evidence --\n' | tee -a "$REPORT"
if compgen -G "$LOGDIR/app-*.log" > /dev/null; then
    grep -hE 'Comparison complete|STATE synchronization-(started|completed)' \
        "$LOGDIR"/app-*.log | tail -20 | tee -a "$REPORT" || true
fi
if compgen -G "$LOGDIR/rsync-*.log" > /dev/null; then
    COUNT=$(grep -hc '|qpy-rsync|' "$LOGDIR"/rsync-*.log | paste -sd+ | bc 2>/dev/null || printf '0')
    printf 'raw itemized records: %s\n' "$COUNT" | tee -a "$REPORT"
fi
printf 'logs: %s\n' "$LOGDIR" | tee -a "$REPORT"

if [ "$KEEP" -eq 0 ]; then
    printf '\nCleaning up %s (pass --keep to inspect it).\n' "$ROOT"
    rm -rf -- "$ROOT"
else
    printf '\nKept working directory: %s\n' "$ROOT"
fi

printf 'GUI exit: %s; fixture check: %s\n' "$GUI_STATUS" "$CHECK_STATUS"
[ "$CHECK_STATUS" -eq 0 ] || exit "$CHECK_STATUS"
