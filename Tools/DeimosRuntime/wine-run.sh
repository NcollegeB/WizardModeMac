#!/bin/sh
# Run a Python script with the Deimos runtime inside the official Wizard101 bottle.
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
APP="/Applications/Wizard101.app"
for v in $(env | sed -n 's/^\(CX_[^=]*\|WINE[^=]*\|DYLD_[^=]*\)=.*/\1/p'); do unset "$v"; done
export CX_BOTTLE_PATH="$HOME/Library/Application Support/Wizard101/Bottles"
export WINEDEBUG=-all MVK_CONFIG_LOG_LEVEL=0
# The bundled interpreter cannot start with a regular file as stdout, so output always goes through a pipe.
"$APP/Contents/SharedSupport/wizard101/Wizard101/wine" --bottle wizard101 "$ROOT/.build/deimos-runtime/pyrun.exe" "$@" < /dev/null 2>&1 | cat
