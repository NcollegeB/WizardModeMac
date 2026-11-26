#!/bin/sh
# Run a Python script with the Deimos runtime inside the official Wizard101 bottle.
# DEIMOS_RUNTIME and WIZARD101_APP override the default locations (the app sets both). Without
# WIZARD101_APP the game is looked for in /Applications, then in ~/Applications.
# Everything is inside main() so the shell has read the whole file before it runs anything.
main() {
    HERE="$(cd "$(dirname "$0")" && pwd)"
    ROOT="$(cd "$HERE/../.." && pwd)"
    APP="${WIZARD101_APP:-/Applications/Wizard101.app}"
    [ -n "${WIZARD101_APP:-}" ] || [ -d "$APP" ] || APP="$HOME/Applications/Wizard101.app"
    WINE="$APP/Contents/SharedSupport/wizard101/Wizard101/wine"
    [ -x "$WINE" ] || { echo "The official Wizard101 app was not found at $APP (set WIZARD101_APP)." >&2; exit 1; }
    RUNTIME="${DEIMOS_RUNTIME:-$ROOT/.build/deimos-runtime}"
    # -E: macOS sed has no \| in basic expressions, so the old pattern matched nothing.
    for v in $(env | sed -nE 's/^((CX_|WINE|DYLD_)[^=]*)=.*/\1/p'); do unset "$v"; done
    export CX_BOTTLE_PATH="$HOME/Library/Application Support/Wizard101/Bottles"
    export WINEDEBUG=-all MVK_CONFIG_LOG_LEVEL=0
    # The Mac process the app started (run-engine.sh execs this shell): the engine reports it
    # in its status, because its own process id is a Wine one the Mac cannot look up.
    export WIZARDMODE_HOST_PID=$$
    # The bundled interpreter cannot start with a regular file as stdout, so output always goes
    # through a pipe: a named one, read by a cat this shell does not wait for. Every process
    # Wine starts gets Wine's stderr whatever it is asked, so a game the engine started kept
    # an ordinary pipe open, and the shell (which waits for both ends of a pipeline) stayed
    # for as long as the game ran: the app saw a running engine after Stop. Now this shell
    # ends with the interpreter; the cat ends when the last process holding the pipe does.
    # DEIMOS_STDIN=pass hands our stdin to the interpreter (used once, for the login the app reads from the Keychain).
    OUT="${TMPDIR:-/tmp}/wizardmode-output.$$"
    rm -f "$OUT"
    if ! mkfifo "$OUT" 2>/dev/null; then
        # No named pipe possible: the ordinary pipeline, which waits for the game too.
        if [ "${DEIMOS_STDIN:-}" = pass ]; then
            "$WINE" --bottle wizard101 "$RUNTIME/pyrun.exe" "$@" 2>&1 | cat
        else
            "$WINE" --bottle wizard101 "$RUNTIME/pyrun.exe" "$@" < /dev/null 2>&1 | cat
        fi
        exit
    fi
    cat "$OUT" &
    if [ "${DEIMOS_STDIN:-}" = pass ]; then
        "$WINE" --bottle wizard101 "$RUNTIME/pyrun.exe" "$@" > "$OUT" 2>&1
    else
        "$WINE" --bottle wizard101 "$RUNTIME/pyrun.exe" "$@" < /dev/null > "$OUT" 2>&1
    fi
    status=$?
    rm -f "$OUT"   # the open ends stay valid
    exit "$status"
}
main "$@"; exit
