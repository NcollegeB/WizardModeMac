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
# Every module in Engine/ ships, so a new one needs no line here. Probes live in Tools/Probes and
# tests in Tests/EngineTests; Tests/EngineTests/test_layout.py keeps it that way.
install -m 644 Engine/*.py "$engine/Engine/"
install -m 755 Tools/DeimosRuntime/run-engine.sh Tools/DeimosRuntime/wine-run.sh "$engine/Tools/DeimosRuntime/"
rsync -a --delete .build/deimos-runtime/ "$engine/runtime/"
rsync -a --delete --exclude '__pycache__' .build/deimos-src/ "$engine/src/"
install -m 644 LICENSE NOTICE.md "$app/Contents/Resources/"
codesign --force --sign - --identifier io.github.NcollegeB.WizardModeMac "$app"
codesign --verify --strict "$app"
echo "$app"
