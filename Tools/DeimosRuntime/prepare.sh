#!/bin/sh
# Build .build/deimos-runtime and .build/deimos-src from the pinned upstream Deimos commit.
# usage: prepare.sh [path to a Deimos-Wizard101 checkout]
# The checkout is the path given, else DEIMOS_UPSTREAM, else .build/deimos-upstream. That last
# one is set up here when it is missing: only the pinned commit is fetched from GitHub (about
# 20 MB). Whatever else a checkout holds, only the pinned commit is used.
set -eu
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PIN=99194d7d053b011f2db36bcc2d2bf6635acb7d7e
REPO=https://github.com/Deimos-Wizard101/Deimos-Wizard101
UPSTREAM="${1:-${DEIMOS_UPSTREAM:-$ROOT/.build/deimos-upstream}}"
if ! git -C "$UPSTREAM" cat-file -e "$PIN^{commit}" 2>/dev/null; then
    if [ -n "${1:-}${DEIMOS_UPSTREAM:-}" ]; then
        echo "Pinned commit $PIN is missing from $UPSTREAM" >&2
        exit 1
    fi
    echo "Fetching Deimos $PIN from $REPO into $UPSTREAM" >&2
    mkdir -p "$UPSTREAM"
    [ -d "$UPSTREAM/.git" ] || git -C "$UPSTREAM" init -q
    git -C "$UPSTREAM" fetch -q --depth 1 "$REPO" "$PIN"
fi
work="$ROOT/.build/deimos-prepare"
mkdir -p "$work"
# The release bundle and the sources both come from the pinned commit, not the working tree.
git -C "$UPSTREAM" show "$PIN:Deimos.exe" > "$work/Deimos.exe"
python3 "$HERE/build.py" "$work/Deimos.exe"
src="$ROOT/.build/deimos-src"
rm -rf "$src.new"
mkdir -p "$src.new"
# Each licence file comes along, so the app built from these keeps every upstream notice.
git -C "$UPSTREAM" archive "$PIN" libs/wizwalker/wizwalker libs/wizwalker/LICENSE libs/wizsprinter/wizwalker libs/wizsprinter/LICENSE \
    src locale LICENSE | tar -x -C "$src.new"
# Swapped in whole, so an engine started from this checkout never reads a half-written tree;
# then the old tree is removed.
if [ -d "$src" ]; then mv "$src" "$src.old.$$"; fi
mv "$src.new" "$src"
rm -rf "$src.old.$$"
echo "$PIN" > "$src/PINNED_COMMIT"
echo "Engine runtime and sources are ready under $ROOT/.build"
