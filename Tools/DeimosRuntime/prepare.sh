#!/bin/sh
# Build .build/deimos-runtime and .build/deimos-src from the pinned upstream checkout.
# usage: prepare.sh [path to Deimos-Wizard101 checkout]   (default: ../../work/Deimos-Wizard101)
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
UPSTREAM="${1:-$ROOT/../../work/Deimos-Wizard101}"
PIN=99194d7d053b011f2db36bcc2d2bf6635acb7d7e
[ -d "$UPSTREAM/.git" ] || { echo "Upstream checkout not found at $UPSTREAM" >&2; exit 1; }
git -C "$UPSTREAM" cat-file -e "$PIN^{commit}" || { echo "Pinned commit $PIN is missing from $UPSTREAM" >&2; exit 1; }
work="$ROOT/.build/deimos-prepare"
mkdir -p "$work"
# The release bundle and the sources both come from the pinned commit, not the working tree.
git -C "$UPSTREAM" show "$PIN:Deimos.exe" > "$work/Deimos.exe"
python3 "$HERE/build.py" "$work/Deimos.exe"
src="$ROOT/.build/deimos-src"
mkdir -p "$src.new"
git -C "$UPSTREAM" archive "$PIN" libs/wizwalker/wizwalker libs/wizsprinter/wizwalker src locale LICENSE | tar -x -C "$src.new"
if [ -d "$src" ]; then mv "$src" "$src.old.$$"; fi
mv "$src.new" "$src"
echo "$PIN" > "$src/PINNED_COMMIT"
echo "Engine runtime and sources are ready under $ROOT/.build"
