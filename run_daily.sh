#!/usr/bin/env bash
# Daily job scrape + archive the HTML/JSON report (Linux / macOS).
#
# This is the cross-platform counterpart to run_daily.ps1. Run it manually:
#   ./run_daily.sh
# or from cron (see the README "Scheduling" section), e.g. daily at 08:00:
#   0 8 * * *  /path/to/job-scraper/run_daily.sh
#
# Each run is saved into its own dated folder under $OUT_DIR:
#   $OUT_DIR/YYYY-MM-DD/JobReport_YYYY-MM-DD.html  (+ .json, + run.log)
# and a top-level latest.html always points at the most recent run.

set -uo pipefail

# --- Configure these for your machine -------------------------------------
PYTHON="${PYTHON:-python3}"                       # or a venv: ./.venv/bin/python
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"   # this script's dir = repo root
OUT_DIR="${OUT_DIR:-$HOME/job-scraper-reports}"   # where dated reports are archived
# --------------------------------------------------------------------------

STAMP="$(date +%Y-%m-%d)"
RUN_DIR="$OUT_DIR/$STAMP"
mkdir -p "$RUN_DIR"
LOG="$RUN_DIR/run.log"

echo "==== $(date '+%Y-%m-%d %H:%M:%S') starting ====" >> "$LOG"

cd "$REPO"
"$PYTHON" -m job_scraper >> "$LOG" 2>&1

# The app writes a dated report per run under output/reports/; grab the newest.
SRC_HTML="$(ls -t "$REPO"/output/reports/report_*.html 2>/dev/null | head -1)"
SRC_JSON="$(ls -t "$REPO"/output/last_run_*.json 2>/dev/null | head -1)"

if [[ -n "$SRC_HTML" && -f "$SRC_HTML" ]]; then
    cp -f "$SRC_HTML" "$RUN_DIR/JobReport_$STAMP.html"
    cp -f "$SRC_HTML" "$OUT_DIR/latest.html"        # top-level shortcut
    echo "saved $STAMP/JobReport_$STAMP.html" >> "$LOG"
else
    echo "WARNING: no report_*.html found - scrape may have failed (see above)" >> "$LOG"
fi
[[ -f "$SRC_JSON" ]] && cp -f "$SRC_JSON" "$RUN_DIR/JobReport_$STAMP.json"

echo "==== done ====" >> "$LOG"
