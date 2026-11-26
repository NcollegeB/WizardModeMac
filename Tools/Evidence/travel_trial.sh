#!/bin/sh
# Walk vs hops vs jump (Tools/Probes/probe_travel.py), run after run, logging in again whenever the
# game is lost. One JSON line per leg goes to the results file; travel_summary.py sums it up.
# usage: Tools/Evidence/travel_trial.sh [runs] [routes per run] [hop] [results file] [walk|hops|jump|mixed] [seconds between hops]
# Results go to WM_EVIDENCE_DIR (default ~/Documents/wm-live-shots) unless a file is given.
main() {
    HERE="$(cd "$(dirname "$0")" && pwd)"
    ROOT="$(cd "$HERE/../.." && pwd)"
    RUNS="${1:-3}"; ROUTES="${2:-20}"; HOP="${3:-1500}"
    EVIDENCE="${WM_EVIDENCE_DIR:-$HOME/Documents/wm-live-shots}"
    RESULTS="${4:-$EVIDENCE/travel-trial.jsonl}"
    export WM_EVIDENCE_DIR="$EVIDENCE"  # the probe writes its action trail there
    mkdir -p "$(dirname "$RESULTS")"
    ONLY="${5:-mixed}"; PAUSE="${6:-1.0}"
    LOG="${RESULTS%.jsonl}.txt"
    APP="$ROOT/.build/WizardModeMac.app/Contents/MacOS/WizardModeMac"
    i=0
    while [ "$i" -lt "$RUNS" ]; do
        log_in
        echo "$(date -u +%H:%M:%S) run $i: $ROUTES routes, hop $HOP, modes $ONLY, pause $PAUSE" >> "$LOG"
        out="$("$ROOT/Tools/DeimosRuntime/run-engine.sh" Tools/Probes/probe_travel.py "$ROUTES" "$RESULTS" "$((1000 + i))" "$HOP" "$ONLY" "$PAUSE" 2>&1 \
            | tee -a "$LOG.full" | grep -E "^RESULT|attached|Error|error")"
        echo "$out" | sed "s/^/$(date -u +%H:%M:%S) /" >> "$LOG"
        # A lost game is closed (only the game's own process), so the next run starts from a fresh login.
        echo "$out" | grep -q -E "outcome=(client_died|no_client|error:ClientClosed)" && { pkill -f WizardGraphicalClient.exe; sleep 5; }
        echo "$out" | grep -q "^RESULT" || { pkill -f WizardGraphicalClient.exe; sleep 5; }
        sleep 5
        i=$((i + 1))
    done
    echo "$(date -u +%H:%M:%S) done" >> "$LOG"
}

log_in() {
    # A live game with a window counts as logged in; otherwise the engine logs in and detaches.
    if pgrep -f WizardGraphicalClient.exe > /dev/null; then return; fi
    "$APP" --engine-start questing=off combat=off dialogue=off autoLogin=on > /dev/null 2>&1
    n=0
    while [ $n -lt 60 ]; do
        sleep 5; n=$((n + 1))
        "$APP" --engine-status 2>/dev/null | grep -q "Zone:" && break
    done
    sleep 25
    "$APP" --engine-stop > /dev/null 2>&1
    n=0
    while [ $n -lt 60 ] && pgrep -f pyrun.exe > /dev/null; do sleep 4; n=$((n + 1)); done
}

main "$@"; exit
