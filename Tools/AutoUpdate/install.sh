#!/bin/bash
# Sets up the automatic update of ~/Applications/WizardModeMac.app from main (update.sh).
# Usage: Tools/AutoUpdate/install.sh            install or refresh the LaunchAgent
#        Tools/AutoUpdate/install.sh --remove   stop and remove it
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
home="$HOME/Library/Application Support/WizardModeMac/updater"
label=io.github.NcollegeB.WizardModeMac.updater
plist="$HOME/Library/LaunchAgents/$label.plist"
if [ "${1:-}" = "--remove" ]; then
    launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
    rm -f "$plist"
    echo "removed $label"
    exit 0
fi
mkdir -p "$home" "$HOME/Library/LaunchAgents"
install -m 755 "$root/Tools/AutoUpdate/update.sh" "$home/update.sh"
if [ ! -d "$home/repo/.git" ]; then
    git clone -q "$(git -C "$root" remote get-url origin)" "$home/repo"
fi
# The pinned Windows runtime and Deimos sources are not in git; reuse this checkout's copies.
for part in deimos-runtime deimos-src; do
    if [ -d "$root/.build/$part" ] && [ ! -d "$home/repo/.build/$part" ]; then
        mkdir -p "$home/repo/.build"
        rsync -a "$root/.build/$part/" "$home/repo/.build/$part/"
    fi
done
cat >"$plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>$label</string>
    <key>ProgramArguments</key><array><string>/bin/bash</string><string>$home/update.sh</string></array>
    <key>StartInterval</key><integer>900</integer>
    <key>RunAtLoad</key><true/>
    <key>LowPriorityIO</key><true/>
    <key>Nice</key><integer>10</integer>
</dict>
</plist>
PLIST
launchctl bootout "gui/$(id -u)/$label" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$plist"
echo "installed $label: every 15 minutes, log at $home/update.log"
