#!/bin/bash
# Every test that needs no game: the engine's Python tests and the app's Swift tests.
# Tools/AutoUpdate/update.sh runs this before it installs a build, and installs nothing it fails.
set -uo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root" || exit 1
status=0
# The newest Python there is: Homebrew's when installed, else the system's.
python=""
for candidate in /opt/homebrew/bin/python3 /usr/local/bin/python3 python3; do
    if command -v "$candidate" >/dev/null 2>&1; then python=$candidate; break; fi
done
if [ -z "$python" ]; then
    echo "== Python tests: no python3 found"; status=1
else
    echo "== Python tests ($("$python" --version 2>&1))"
    "$python" -m unittest discover -s Tests/EngineTests || status=1
fi
# The app needs AppKit, so its tests run on macOS only.
if [ "$(uname)" = Darwin ] && command -v swift >/dev/null 2>&1; then
    echo "== Swift tests"
    swift test || status=1
else
    echo "== Swift tests skipped: they need swift on macOS"
fi
[ "$status" = 0 ] && echo "== All tests passed" || echo "== Some tests failed"
exit "$status"
