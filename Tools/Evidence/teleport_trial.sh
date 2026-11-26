#!/bin/sh
# Alternate the teleport experiment between the hook and direct placement, relaunching and
# logging in again whenever the game is lost, and collect one RESULT line per run.
# usage: Tools/Evidence/teleport_trial.sh [rounds] [minutes per run] [results file]
# Results go to WM_EVIDENCE_DIR (default ~/Documents/wm-live-shots) unless a file is given.
main() {
    HERE="$(cd "$(dirname "$0")" && pwd)"
    ROOT="$(cd "$HERE/../.." && pwd)"
    ROUNDS="${1:-2}"; MINUTES="${2:-5}"
    EVIDENCE="${WM_EVIDENCE_DIR:-$HOME/Documents/wm-live-shots}"
    RESULTS="${3:-$EVIDENCE/teleport-trial.txt}"
    export WM_EVIDENCE_DIR="$EVIDENCE"  # the probe writes its action trail there
    APP="$ROOT/.build/WizardModeMac.app/Contents/MacOS/WizardModeMac"
    mkdir -p "$(dirname "$RESULTS")"
    i=0
    while [ "$i" -lt "$ROUNDS" ]; do
        for mode in hook place hop; do
            log_in
            echo "$(date -u +%H:%M:%S) start mode=$mode" >> "$RESULTS"
            out="$("$ROOT/Tools/DeimosRuntime/run-engine.sh" Tools/Probes/probe_teleports.py "$MINUTES" 2.5 3000 "$mode" 2>&1 \
                | tee -a "$RESULTS.full" | grep -E "^RESULT|pulled back|attached|Error|error")"
            echo "$out" | sed "s/^/$(date -u +%H:%M:%S) /" >> "$RESULTS"
            # A lost or frozen game is closed, so the next run starts from a fresh login.
            echo "$out" | grep -q -E "outcome=(client_died|no_client)" && { pkill -f WizardGraphicalClient.exe; sleep 5; }
            echo "$out" | grep -q "^RESULT" || { pkill -f WizardGraphicalClient.exe; sleep 5; }
            sleep 10
        done
        i=$((i + 1))
    done
    echo "$(date -u +%H:%M:%S) done" >> "$RESULTS"
}

log_in() {
    # A live game with a window counts as logged in; otherwise the engine logs in and detaches.
    if [ -n "$(swift_window)" ]; then return; fi
    pkill -f WizardGraphicalClient.exe; sleep 3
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

swift_window() {
    BIN="$EVIDENCE/.gamewindow"  # built by live_shots.sh
    [ -x "$BIN" ] && "$BIN"
}

main "$@"; exit
