#!/bin/bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
swift build -c release --product WizardModeMac
bin=$(swift build -c release --show-bin-path)
app=${1:-"$root/.build/WizardModeMac.app"}
if [ ! -f .build/deimos-runtime/pyrun.exe ] || [ ! -f .build/deimos-src/libs/wizwalker/wizwalker/__init__.py ]; then
    Tools/DeimosRuntime/prepare.sh
fi
engine="$app/Contents/Resources/DeimosEngine"
mkdir -p "$app/Contents/MacOS" "$engine/Engine" "$engine/Tools/DeimosRuntime"
install -m 755 "$bin/WizardModeMac" "$app/Contents/MacOS/WizardModeMac"
cp scripts/Info.plist "$app/Contents/Info.plist"
# The Deimos engine: our adapter scripts, the pinned upstream sources and the Windows interpreter they run on.
# Every module in Engine/ ships, so a new one needs no line here. Probes live in Tools/Probes and
# tests in Tests/EngineTests; Tests/EngineTests/test_layout.py keeps it that way.
install -m 644 Engine/*.py "$engine/Engine/"
install -m 755 Tools/DeimosRuntime/run-engine.sh Tools/DeimosRuntime/wine-run.sh "$engine/Tools/DeimosRuntime/"
rsync -a --delete .build/deimos-runtime/ "$engine/runtime/"
rsync -a --delete --exclude '__pycache__' .build/deimos-src/ "$engine/src/"
install -m 644 LICENSE NOTICE.md "$app/Contents/Resources/"
# The updater's script from this commit. The app puts it in place of an older copy (UpdaterLink).
mkdir -p "$app/Contents/Resources/AutoUpdate"
install -m 755 Tools/AutoUpdate/update.sh "$app/Contents/Resources/AutoUpdate/"
# The commit this app is built from. The window shows it (BuildInfo), and the engine reads
# build.json next to its Engine folder and reports it in its status, so the window can say when
# the running engine is another build. Written before signing, which seals Info.plist.
rm -f "$engine/build.json"
if commit=$(git -C "$root" rev-parse HEAD 2>/dev/null); then
    date=$(git -C "$root" log -1 --format=%cI HEAD)
    dirty=false
    [ -z "$(git -C "$root" status --porcelain --untracked-files=no 2>/dev/null)" ] || dirty=true
    plutil -replace WMBuildCommit -string "$commit" "$app/Contents/Info.plist"
    plutil -replace WMBuildDate -string "$date" "$app/Contents/Info.plist"
    plutil -replace WMBuildDirty -bool "$dirty" "$app/Contents/Info.plist"
    printf '{"commit": "%s", "date": "%s", "dirty": %s}\n' "$commit" "$date" "$dirty" >"$engine/build.json"
    echo "build ${commit:0:7} ($date)$([ "$dirty" = true ] && echo ', with local changes')"
fi
# macOS ties Screen Recording and the Keychain item to the app's designated requirement. An
# ad-hoc signature's default requirement is its code hash, which changes with every build: the
# switch in System Settings stays on, but it belongs to the old build and this one is refused
# (2026-11-26: watchdog.json "permission": false with the switch on). Naming the requirement
# keeps it the same from build to build, so one grant lasts. WIZARDMODE_SIGN_IDENTITY can name
# a signing certificate in the login keychain instead.
id=io.github.NcollegeB.WizardModeMac
if [ -n "${WIZARDMODE_SIGN_IDENTITY:-}" ]; then
    codesign --force --sign "$WIZARDMODE_SIGN_IDENTITY" --identifier "$id" "$app"
else
    codesign --force --sign - --identifier "$id" -r="designated => identifier \"$id\"" "$app"
fi
codesign --display -r- "$app" 2>&1 | grep designated || true
codesign --verify --strict "$app"
echo "$app"
