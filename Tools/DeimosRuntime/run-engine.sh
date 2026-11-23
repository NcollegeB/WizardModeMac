#!/bin/sh
# Usage: run-engine.sh Engine/script.py [args...]; absolute unix paths in args become Z: paths.
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
win() { case "$1" in /*) printf 'Z:%s' "$1" | tr / '\\' ;; *) printf '%s' "$1" ;; esac; }
script="$1"; shift
case "$script" in /*) ;; *) script="$ROOT/$script" ;; esac
set -- "$(win "$script")" $(for a in "$@"; do win "$a"; printf '\n'; done)
exec "$HERE/wine-run.sh" "$@"
