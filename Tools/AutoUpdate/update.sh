#!/bin/bash
# Keeps ~/Applications/WizardModeMac.app on the latest main (asked for by the user on 2026-11-26:
# "auto update it in applications whenever I merge a pr"). A LaunchAgent runs it every 15 minutes
# (install.sh).
#
#   update.sh              fetch main; build and test a new commit when no engine or game runs;
#                          install it when the app is closed too
#   update.sh --install    install the build that is ready (the app's "Install and reopen")
#   update.sh --rollback   put the previous version back (the app's "Go back to the previous version")
#
# A build is installed only after the repository's own tests pass (scripts/test-all.sh). A build
# whose tests fail is never installed and is not tried again until main moves. The copy it
# replaces is kept, and --rollback swaps it back; the version left behind is then skipped until
# main moves past it. The window reads state.json to show what the updater is doing.
#
# Everything is inside main() so bash has read the whole file before it runs anything: a new
# copy of this file can replace it while it runs.
main() {
set -uo pipefail
home="$HOME/Library/Application Support/WizardModeMac/updater"
repo="$home/repo"
log="$home/update.log"
testlog="$home/test.log"
app="${WIZARDMODE_INSTALLED_APP:-$HOME/Applications/WizardModeMac.app}"
run="$HOME/Library/Application Support/WizardModeMac/run"
ready="$home/WizardModeMac.app.ready"
previous="$home/WizardModeMac.app.previous"
export PATH="/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin:$PATH"
mkdir -p "$home"
mode="${1:-}"
case "$mode" in ""|--install|--rollback) ;; *) echo "usage: update.sh [--install|--rollback]" >&2; return 2 ;; esac
if [ -z "$mode" ]; then exec >>"$log" 2>&1; fi

take_lock || { [ -n "$mode" ] && echo "The updater is busy; try again in a few minutes."; return 1; }

case "$mode" in
    --install) install_ready "the app asked for it"; return $? ;;
    --rollback) roll_back; return $? ;;
esac

if [ ! -d "$repo/.git" ]; then
    say "no clone at $repo; run install.sh"
    return 0
fi
cd "$repo" || return 0
git fetch -q origin main || { say "fetch failed"; return 0; }
want=$(git rev-parse origin/main)
have=$(read_file installed-commit)

if [ "$want" = "$have" ]; then
    rm -rf "$ready"; rm -f "$home/ready-commit"
    write_state upToDate "This is the latest version."
    return 0
fi
if [ "$want" = "$(read_file held-commit)" ]; then
    write_state held "Staying on this version: ${want:0:7} was rolled back. The next change on main installs as usual." "$want"
    return 0
fi
if [ "$want" = "$(read_file failed-commit)" ]; then
    # Not tried again until main moves: the same commit fails the same way.
    return 0
fi

if [ "$want" != "$(read_file ready-commit)" ] || [ ! -d "$ready" ]; then
    # Building and testing take a few minutes of the processor; not while the game is played.
    if reason=$(busy_running); then
        write_state waiting "Update ${want:0:7} builds once $reason has stopped." "$want"
        return 0
    fi
    build_and_test "$want" || return 0
fi

if [ -n "$(app_running)" ] || reason=$(busy_running); then
    write_state ready "Update ${want:0:7} is ready. It installs when the app is closed, or press Install and reopen." "$want"
    return 0
fi
install_ready "the app was closed"
}

say() { echo "$(date -u +%FT%TZ) $*" >>"$log"; }

read_file() { cat "$home/$1" 2>/dev/null || true; }

# One run at a time: the LaunchAgent's and the app's buttons share the clone and the copies.
take_lock() {
    local lock="$home/lock" other
    if ! mkdir "$lock" 2>/dev/null; then
        other=$(cat "$lock/pid" 2>/dev/null || true)
        if [ -n "$other" ] && kill -0 "$other" 2>/dev/null; then return 1; fi
        rm -rf "$lock"
        mkdir "$lock" 2>/dev/null || return 1
    fi
    echo $$ >"$lock/pid"
    trap 'rm -rf "$home/lock"' EXIT
}

# Process checks. WIZARDMODE_UPDATER_PROCESSES names a file to search instead of the process list
# (the updater's own tests use it, so they run the same while the real app is open).
running() {
    if [ -n "${WIZARDMODE_UPDATER_PROCESSES:-}" ]; then
        grep -q -- "$1" "$WIZARDMODE_UPDATER_PROCESSES" 2>/dev/null
    else
        pgrep -f -- "$1" >/dev/null
    fi
}

app_running() {
    running "WizardModeMac.app/Contents/MacOS/WizardModeMac" && echo "the app"
}

# Prints what is running when the engine or the game is, else fails.
busy_running() {
    if running "pyrun.exe"; then echo "the engine"; return 0; fi
    if [ -f "$run/status.json" ] && python3 - "$run/status.json" <<'PY'
import json, sys, time
d = json.load(open(sys.argv[1]))
sys.exit(0 if d.get("phase") != "stopped" and time.time() - d.get("updated", 0) < 30 else 1)
PY
    then echo "the engine"; return 0; fi
    if running "WizardGraphicalClient"; then echo "the game"; return 0; fi
    return 1
}

build_and_test() {
    local want=$1 new="$home/WizardModeMac.app.new"
    say "building ${want:0:7} (installed: $(read_file installed-commit | cut -c1-7))"
    write_state building "Building update ${want:0:7}…" "$want"
    git checkout -q --detach "$want" || { say "checkout failed"; write_state error "Could not check out ${want:0:7}." "$want"; return 1; }
    rm -rf "$new"
    if ! scripts/build-app.sh "$new" >>"$log" 2>&1; then
        say "build failed; the installed app is unchanged"
        rm -rf "$new"
        echo "$want" >"$home/failed-commit"
        write_state buildFailed "Update ${want:0:7} did not build, so it was not installed. See update.log." "$want"
        return 1
    fi
    write_state testing "Testing update ${want:0:7}…" "$want"
    say "testing ${want:0:7}"
    if [ ! -x scripts/test-all.sh ]; then
        say "no scripts/test-all.sh in ${want:0:7}; installing without tests"
    elif ! scripts/test-all.sh >"$testlog" 2>&1; then
        say "tests failed for ${want:0:7}; the installed app is unchanged (see $testlog)"
        tail -n 20 "$testlog" >>"$log"
        rm -rf "$new"
        echo "$want" >"$home/failed-commit"
        write_state testsFailed "Update ${want:0:7} was not installed: its tests failed. See test.log." "$want"
        return 1
    fi
    rm -rf "$ready"
    mv "$new" "$ready"
    echo "$want" >"$home/ready-commit"
    say "built and tested ${want:0:7}"
    return 0
}

install_ready() {
    local want why=$1 reason
    want=$(read_file ready-commit)
    if [ -z "$want" ] || [ ! -d "$ready" ]; then echo "No update is ready."; return 1; fi
    if reason=$(busy_running); then
        echo "Stop $reason first."
        return 1
    fi
    mkdir -p "$(dirname "$app")"
    rm -rf "$previous"
    if [ -d "$app" ]; then
        mv "$app" "$previous"
        read_file installed-commit >"$home/previous-commit"
    fi
    mv "$ready" "$app"
    echo "$want" >"$home/installed-commit"
    rm -f "$home/ready-commit" "$home/held-commit"
    refresh_self "$want"
    say "installed ${want:0:7} at $app ($why)"
    write_state installed "Installed ${want:0:7}." "$want"
    echo "Installed ${want:0:7}."
}

roll_back() {
    local now back reason
    if [ ! -d "$previous" ]; then echo "There is no previous version to go back to."; return 1; fi
    if reason=$(busy_running); then echo "Stop $reason first."; return 1; fi
    now=$(read_file installed-commit)
    back=$(read_file previous-commit)
    # Swapped, so the version left can still be reached by going back again.
    rm -rf "$home/WizardModeMac.app.swap"
    if [ -d "$app" ]; then mv "$app" "$home/WizardModeMac.app.swap"; fi
    mv "$previous" "$app"
    if [ -d "$home/WizardModeMac.app.swap" ]; then mv "$home/WizardModeMac.app.swap" "$previous"; fi
    echo "$back" >"$home/installed-commit"
    echo "$now" >"$home/previous-commit"
    # The version left behind is not installed again; the next change on main is.
    if [ -n "$now" ]; then echo "$now" >"$home/held-commit"; fi
    rm -rf "$ready"; rm -f "$home/ready-commit"
    say "rolled back from ${now:0:7} to ${back:0:7}"
    write_state rolledBack "Went back to the previous version${back:+ (${back:0:7})}${now:+ from ${now:0:7}}. The next change on main installs as usual." "$now"
    echo "Went back to the previous version."
}

# The newest copy of this script, from the commit just installed, replaces the running one by a
# rename, so this run carries on with the old copy it has already read.
refresh_self() {
    local commit=$1
    [ -d "$repo/.git" ] || return 0
    if git -C "$repo" show "$commit:Tools/AutoUpdate/update.sh" >"$home/update.sh.new" 2>/dev/null && [ -s "$home/update.sh.new" ]; then
        chmod 755 "$home/update.sh.new"
        mv -f "$home/update.sh.new" "$home/update.sh"
    else
        rm -f "$home/update.sh.new"
    fi
}

# What the window shows (UpdaterState in WizardModeCore): one small JSON file, replaced whole.
write_state() {
    local state=$1 message=$2 available=${3:-}
    local previous_commit=""
    [ -d "$previous" ] && previous_commit=$(read_file previous-commit)
    python3 - "$home/state.json" "$state" "$message" "$available" "$(read_file installed-commit)" \
        "$(read_file ready-commit)" "$previous_commit" "$([ -d "$previous" ] && echo yes)" "$app" <<'PY'
import json, os, sys, time
path, state, message, available, installed, ready, previous, has_previous, app = sys.argv[1:10]
body = {"updated": time.time(), "state": state, "message": message, "app": app,
        "available": available or None, "installed": installed or None, "ready": ready or None,
        "previous": previous or None, "hasPrevious": has_previous == "yes"}
with open(path + ".tmp", "w") as f:
    json.dump(body, f)
os.replace(path + ".tmp", path)
PY
}

main "$@"; exit
