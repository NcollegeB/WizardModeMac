#!/bin/sh
# Run a Python script with the Deimos runtime inside the official Wizard101 bottle.
# DEIMOS_RUNTIME and WIZARD101_APP override the default locations (used by the app bundle).
# Everything is inside main() so the shell has read the whole file before it runs anything.
main() {
    HERE="$(cd "$(dirname "$0")" && pwd)"
    ROOT="$(cd "$HERE/../.." && pwd)"
    APP="${WIZARD101_APP:-/Applications/Wizard101.app}"
    RUNTIME="${DEIMOS_RUNTIME:-$ROOT/.build/deimos-runtime}"
    # -E: macOS sed has no \| in basic expressions, so the old pattern matched nothing.
    for v in $(env | sed -nE 's/^((CX_|WINE|DYLD_)[^=]*)=.*/\1/p'); do unset "$v"; done
    export CX_BOTTLE_PATH="$HOME/Library/Application Support/Wizard101/Bottles"
    export WINEDEBUG=-all MVK_CONFIG_LOG_LEVEL=0
    # The bundled interpreter cannot start with a regular file as stdout, so output always goes through a pipe.
    # DEIMOS_STDIN=pass hands our stdin to the interpreter (used once, for the login the app reads from the Keychain).
    if [ "${DEIMOS_STDIN:-}" = pass ]; then
        "$APP/Contents/SharedSupport/wizard101/Wizard101/wine" --bottle wizard101 "$RUNTIME/pyrun.exe" "$@" 2>&1 | cat
    else
        "$APP/Contents/SharedSupport/wizard101/Wizard101/wine" --bottle wizard101 "$RUNTIME/pyrun.exe" "$@" < /dev/null 2>&1 | cat
    fi
}
main "$@"; exit
