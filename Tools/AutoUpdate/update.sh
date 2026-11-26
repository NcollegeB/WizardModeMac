#!/bin/bash
# Keeps ~/Applications/WizardModeMac.app on the latest main (asked for by the user on 2026-11-26:
# "auto update it in applications whenever I merge a pr"). Run by a LaunchAgent every 15 minutes
# (install.sh). It never interrupts a running app or engine: when either is running it waits for
# the next run.
#
# What it does: fetch main into its own clone; if main moved since the last install, build the
# app from it into a temporary folder, then swap it into ~/Applications. The build signs the app
# the same way every time, so the Screen Recording grant and the saved login carry over.
set -uo pipefail
home="$HOME/Library/Application Support/WizardModeMac/updater"
repo="$home/repo"
log="$home/update.log"
app="${WIZARDMODE_INSTALLED_APP:-$HOME/Applications/WizardModeMac.app}"
run="$HOME/Library/Application Support/WizardModeMac/run"
export PATH="/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p "$home"
exec >>"$log" 2>&1
say() { echo "$(date -u +%FT%TZ) $*"; }

if [ ! -d "$repo/.git" ]; then
    say "no clone at $repo; run install.sh"
    exit 0
fi
cd "$repo" || exit 0
git fetch -q origin main || { say "fetch failed"; exit 0; }
want=$(git rev-parse origin/main)
have=$(cat "$home/installed-commit" 2>/dev/null || true)
[ "$want" = "$have" ] && exit 0

# Never while the app or an engine runs.
if pgrep -f "WizardModeMac.app/Contents/MacOS/WizardModeMac" >/dev/null || pgrep -f "pyrun.exe" >/dev/null; then
    say "main is at ${want:0:7}, but the app or an engine is running; trying again later"
    exit 0
fi
if [ -f "$run/status.json" ] && python3 - "$run/status.json" <<'PY'
import json, sys, time
d = json.load(open(sys.argv[1]))
sys.exit(0 if d.get("phase") != "stopped" and time.time() - d.get("updated", 0) < 30 else 1)
PY
then
    say "engine status is live; trying again later"
    exit 0
fi

say "building ${want:0:7} (installed: ${have:0:7})"
git checkout -q --detach "$want" || { say "checkout failed"; exit 0; }
tmp="$home/WizardModeMac.app.new"
rm -rf "$tmp"
if ! scripts/build-app.sh "$tmp" >>"$log" 2>&1; then
    say "build failed; the installed app is unchanged"
    rm -rf "$tmp"
    exit 0
fi
# Swap: the old copy is kept as .previous until the next update.
mkdir -p "$(dirname "$app")"
rm -rf "$home/WizardModeMac.app.previous"
[ -d "$app" ] && mv "$app" "$home/WizardModeMac.app.previous"
mv "$tmp" "$app"
echo "$want" >"$home/installed-commit"
say "installed ${want:0:7} at $app"
