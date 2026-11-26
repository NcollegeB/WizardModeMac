#!/bin/sh
# Screenshot the game window every INTERVAL seconds (default 60) during a live test.
# usage: Tools/Evidence/live_shots.sh [interval] [folder]   (folder: WM_EVIDENCE_DIR, else ~/Documents/wm-live-shots)
# Each shot is saved at 1280 px wide as <UTC time>.png; latest.png always points to the
# newest, and frozen.txt says how many shots in a row looked the same (a stuck wizard or
# a hung client). Stop it with Ctrl-C or by killing the process.
main() {
    HERE="$(cd "$(dirname "$0")" && pwd)"
    INTERVAL="${1:-60}"
    OUT="${2:-${WM_EVIDENCE_DIR:-$HOME/Documents/wm-live-shots}}"
    mkdir -p "$OUT"
    BIN="$OUT/.gamewindow"
    # screencapture may not write into ~/Documents; it captures to a temporary folder.
    RAW="${TMPDIR:-/tmp}/wm-live-shot.png"; TINY="${TMPDIR:-/tmp}/wm-live-shot.bmp"
    [ -x "$BIN" ] || swiftc -O -o "$BIN" "$HERE/gamewindow.swift" || exit 1
    same=0; last=""
    while :; do
        id="$("$BIN")"
        stamp="$(date -u +%Y-%m-%dT%H-%M-%SZ)"
        if [ -n "$id" ] && screencapture -x -o -l"$id" "$RAW" 2>/dev/null; then
            sips -Z 1280 "$RAW" --out "$OUT/$stamp.png" >/dev/null 2>&1
            ln -sf "$stamp.png" "$OUT/latest.png"
            sig="$(sips -z 24 40 -s format bmp "$RAW" --out "$TINY" >/dev/null 2>&1 && md5 -q "$TINY")"
            if [ "$sig" = "$last" ]; then same=$((same + 1)); else same=0; fi
            last="$sig"
            echo "$same" > "$OUT/frozen.txt"
        else
            echo "no game window" > "$OUT/frozen.txt"
        fi
        sleep "$INTERVAL"
    done
}
main "$@"; exit
