# WizardModeMac

WizardModeMac is a macOS port of Deimos for one wizard, from Wizard City on. Open the official Mac edition of Wizard101, pick your character, enter the world and then switch to WizardModeMac. Leave the game window open and unminimized; it keeps working while another app is in front and your pointer stays free.

## Current capabilities

WizardModeMac runs the actual Deimos v3.14.1 engine (teleport, quest targeting, combat config, dialogue handling) inside the runtime that ships with the official Mac game. See [Docs/Deimos-Engine.md](Docs/Deimos-Engine.md) for how, what differs from Deimos on Windows, and the live evidence.

| Feature | Status |
| --- | --- |
| Auto Combat | Verified live in the background. Deimos's default combat config picks and casts. |
| Auto Questing | Verified live in the background with Deimos's teleport: several Unicorn Way objectives in one unattended run. Keeps going past Wizard City (Krokotopia and on) until the game asks for a membership or crowns for an area; never uses the Spiral door itself. |
| Auto Dialogue | Verified live in the background, including accepting quests from NPCs. |
| Health | Deimos's wisp and potion logic, plus a guard that rests below 70% health. |
| Auto equip | Not in Deimos, off by default with a dry run first: wears the best gear and deck the wizard already owns, damage first; a new deck gets his cards copied into it. Gear verified live; deck swaps tested offline so far. See [Docs/Auto-Equip.md](Docs/Auto-Equip.md). |
| App window | A glossy "Aero"-style window: clear OFF/ON buttons for every option (they apply at once), a status panel with zone, quest, health, level and mana, Start and Stop, and a live activity log. |
| Activity log | Shows what the bot does as it happens: moves and teleports, casts and combat plans, quest steps, health trips, and every key, click and hook it sends to the game. It reads the engine's `run/actions.log` and `run/events.jsonl` (nothing else), folds repeats, filters by kind, searches, and scrolls by itself until you scroll up to read. |

It works by reading and writing the game client's memory, like Deimos does on Windows. That is against the game's terms of use and can get an account banned.

## Build and run

The app targets macOS 14 or later and builds with Swift 5.10 or later. The official Wizard101 app supplies the game runtime. A separate CrossOver installation is unnecessary. The engine files come from a checkout of Deimos at the pinned commit (default location `../../work/Deimos-Wizard101`).

```sh
swift test
python3 -m unittest discover -s Tests/Engine
python3 -m unittest discover -s Tests/EngineTests
Tools/DeimosRuntime/prepare.sh
./scripts/build-app.sh
open .build/WizardModeMac.app
```

Open the game, pick your wizard and enter the world, then press Start in WizardModeMac. No Screen Recording or Accessibility permission is needed. The older screen-reading prototype is still in `WizardModeCore` and reachable through `--status`, `--observe` and `--test-background-keyboard`.

The code and Deimos attribution are available under the [GPL-3.0 license](LICENSE). Screen captures and game logs stay on the Mac.

## After a game update

The bot starts the game client directly and skips the official launcher, so it never installs game updates. After KingsIsle maintenance that ships a new version, the login is accepted and then dropped ("Connection Lost!"; in `WizardClient.log` the server's `V_r…` number is newer than the one in `Bin/revision.dat`).

When that happens, open the official Wizard101 launcher once, log in there, and let it finish patching. It does not patch until you have logged in. Then close it and press Start in WizardModeMac again.

A new game version can also move the code the engine hooks into. If the engine cannot attach after an update, the hook patterns in `Engine/mac_adapter.py` and the pinned wizwalker need checking against the new build before anything else will work.
