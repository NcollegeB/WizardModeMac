#!/bin/sh
# Usage: run-engine.sh Engine/script.py [args...]
# Absolute unix paths in the arguments become Z: paths for the Windows interpreter.
# Everything is inside main() so the shell has read the whole file before it runs
# anything: an engine can run for hours and this file may be replaced meanwhile.
main() {
    HERE="$(cd "$(dirname "$0")" && pwd)"
    ROOT="${DEIMOS_ENGINE_ROOT:-$(cd "$HERE/../.." && pwd)}"
    script="$1"; shift
    case "$script" in /*) ;; *) script="$ROOT/$script" ;; esac
    count=$#
    while [ "$count" -gt 0 ]; do
        arg="$1"; shift
        set -- "$@" "$(win "$arg")"
        count=$((count - 1))
    done
    exec "$HERE/wine-run.sh" "$(win "$script")" "$@"
}
win() { case "$1" in /*) printf 'Z:%s' "$1" | tr / '\\' ;; *) printf '%s' "$1" ;; esac; }
main "$@"; exit
