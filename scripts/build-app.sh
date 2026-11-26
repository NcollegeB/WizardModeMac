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
install -m 644 Sources/WizardModeCore/Resources/OfficialWindowKeys.exe "$app/Contents/Resources/OfficialWindowKeys.exe"
install -m 755 "$bin/WizardModeMac" "$app/Contents/MacOS/WizardModeMac"
cp scripts/Info.plist "$app/Contents/Info.plist"
# The Deimos engine: our adapter scripts, the pinned upstream sources and the Windows interpreter they run on.
install -m 644 Engine/bootstrap.py Engine/mac_adapter.py Engine/autologin.py Engine/engine.py Engine/park.py Engine/screen_watch.py Engine/world_state.py Engine/travel.py Engine/stuck_policy.py Engine/idle_policy.py Engine/window_sweep.py Engine/quest_book.py Engine/zone_volumes.py Engine/worlds.py "$engine/Engine/"
install -m 644 Engine/spell_plan.py Engine/spell_training.py Engine/trainer_data.py Engine/door_map.py "$engine/Engine/"
install -m 644 Engine/gear_data.py Engine/gear_chooser.py Engine/auto_equip.py "$engine/Engine/"
install -m 644 Engine/combat_brain.py Engine/smart_combat.py "$engine/Engine/"
install -m 755 Tools/DeimosRuntime/run-engine.sh Tools/DeimosRuntime/wine-run.sh "$engine/Tools/DeimosRuntime/"
install -m 644 Engine/deck_chooser.py Engine/deck_update.py Engine/deck_adapter.py "$engine/Engine/"
rsync -a --delete .build/deimos-runtime/ "$engine/runtime/"
rsync -a --delete --exclude '__pycache__' .build/deimos-src/ "$engine/src/"
install -m 644 LICENSE NOTICE.md "$app/Contents/Resources/"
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
