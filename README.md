# WizardModeMac

WizardModeMac is a macOS port of Deimos for one wizard in Wizard City. Open the official Mac edition of Wizard101, pick your character, enter the world and then switch to WizardModeMac. Leave the game window open and unminimized; it keeps working while another app is in front and your pointer stays free.

## Current capabilities

WizardModeMac runs the actual Deimos v3.14.1 engine (teleport, quest targeting, combat config, dialogue handling) inside the runtime that ships with the official Mac game. See [Docs/Deimos-Engine.md](Docs/Deimos-Engine.md) for how, what differs from Deimos on Windows, and the live evidence.

| Feature | Status |
| --- | --- |
| Auto Combat | Verified live in the background. Deimos's default combat config picks and casts. |
| Auto Questing | Verified live in the background with Deimos's teleport: several Unicorn Way objectives in one unattended run. Stays in Wizard City and stops at the Spiral door. |
| Auto Dialogue | Verified live in the background, including accepting quests from NPCs. |
| Health | Deimos's wisp and potion logic, plus a guard that rests below 70% health. |
| App window | Live toggles for Questing, Combat and Dialogue, a status readout, Start and Stop. |

It works by reading and writing the game client's memory, like Deimos does on Windows. That is against the game's terms of use and can get an account banned.

## Build and run

The app targets macOS 14 or later and builds with Swift 5.10 or later. The official Wizard101 app supplies the game runtime. A separate CrossOver installation is unnecessary. The engine files come from a checkout of Deimos at the pinned commit (default location `../../work/Deimos-Wizard101`).

```sh
swift test
python3 -m unittest discover -s Tests/Engine
Tools/DeimosRuntime/prepare.sh
./scripts/build-app.sh
open .build/WizardModeMac.app
```

Open the game, pick your wizard and enter the world, then press Start in WizardModeMac. No Screen Recording or Accessibility permission is needed. The older screen-reading prototype is still in `WizardModeCore` and reachable through `--status`, `--observe` and `--test-background-keyboard`.

The code and Deimos attribution are available under the [GPL-3.0 license](LICENSE). Screen captures and game logs stay on the Mac.
