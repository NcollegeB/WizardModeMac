#!/bin/bash
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
cd "$root"
swift build -c release --product WizardModeMac
bin=$(swift build -c release --show-bin-path)
app=${1:-"$root/.build/WizardModeMac.app"}
mkdir -p "$app/Contents/MacOS"
install -m 755 "$bin/WizardModeMac" "$app/Contents/MacOS/WizardModeMac"
cp scripts/Info.plist "$app/Contents/Info.plist"
codesign --force --sign - --identifier io.github.NcollegeB.WizardModeMac "$app"
codesign --verify --strict "$app"
