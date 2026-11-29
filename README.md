# WizardModeMac

WizardModeMac is a macOS port of Deimos for one wizard, from Wizard City on. Open the official Mac edition of Wizard101, pick your character, enter the world and then switch to WizardModeMac. Leave the game window open and unminimized; it keeps working while another app is in front and your pointer stays free.

## Current capabilities

WizardModeMac runs the actual Deimos v3.14.1 engine (teleport, quest targeting, combat config, dialogue handling) inside the runtime that ships with the official Mac game. See [Docs/Deimos-Engine.md](Docs/Deimos-Engine.md) for how, what differs from Deimos on Windows, and the live evidence.

| Feature | Status |
| --- | --- |
| Auto Combat | Verified live in the background. Deimos's default combat config picks and casts. |
| Auto Questing | Verified live in the background with Deimos's teleport: several Unicorn Way objectives in one unattended run. Keeps going past Wizard City (Krokotopia and on) until the game asks for a membership or crowns for an area; never uses the Spiral door itself. |
| Auto Dialogue | Verified live in the background, including accepting quests from NPCs. |
| Health | Deimos's wisp and potion logic, plus a guard that rests below 60% health, back to 70% (more where the zone's duels cost more). |
| Auto equip | Not in Deimos, on by default: wears the best gear the wizard already owns, damage first. Verified live. See [Docs/Auto-Equip.md](Docs/Auto-Equip.md). |
| App window | A glossy "Aero"-style window: clear OFF/ON buttons for every option (they apply at once), a status panel with zone, quest, health, level and mana, Start and Stop, and a live activity log. |
| Activity log | Shows what the bot does as it happens: moves and teleports, casts and combat plans, quest steps, health trips, and every key, click and hook it sends to the game. It reads the engine's `run/actions.log` and `run/events.jsonl` (nothing else), folds repeats, filters by kind, searches, and scrolls by itself until you scroll up to read. |

English game client only: the engine still matches some of the game's words as the English client shows them (button labels, quest and message box text). Places are not among them: home, hubs, doors and wisps come from the game's own files and from what the engine has seen ([Engine/places.py](Engine/places.py)).

It works by reading and writing the game client's memory, like Deimos does on Windows. That is against the game's terms of use and can get an account banned.

## Build and run

### What you need

- macOS 14 or later. It has been run on Apple silicon.
- The official Wizard101 app from wizard101.com, in `/Applications` or `~/Applications` (or set `WIZARD101_APP` to where it is). Log in once with its own launcher so it patches the game. The game's own runtime runs the engine: no CrossOver or other Wine is needed.
- The Xcode command line tools (`xcode-select --install`) for Swift 5.10 or later and clang.
- Rust (https://rustup.rs), whose bundled linker builds the engine's small Windows launcher. LLVM's `lld-link` works too.
- Python 3 and git. The first `prepare.sh` downloads the pinned Deimos commit from GitHub (about 20 MB).

### Build

```sh
Tools/DeimosRuntime/prepare.sh   # once: fetches Deimos at the pinned commit and builds the engine runtime under .build/
./scripts/build-app.sh
open .build/WizardModeMac.app
```

`prepare.sh` can also use a Deimos checkout you already have: `Tools/DeimosRuntime/prepare.sh path/to/Deimos-Wizard101` (or set `DEIMOS_UPSTREAM`). Only the pinned commit is used either way.

Open the game, pick your wizard and enter the world, then press Start in WizardModeMac. With automatic login switched on, the app starts the game and logs in by itself; the login is kept in the macOS Keychain and handed to the engine without touching a file. The engine needs no macOS permission. The optional screen watchdog (pop-ups, frozen or dead game windows) needs Screen Recording.

### Tests

```sh
swift test
pip3 install loguru lark   # once, for the combat tests
python3 -m unittest discover -s Tests/EngineTests
```

The engine tests run without the game. The combat tests also need the pinned Deimos sources from `prepare.sh` (or `DEIMOS_SRC` pointing at a Deimos checkout) and are skipped without them. A few tests compare against the installed game's data files and are skipped when the game is not installed.

`Engine/engine.py` and `Engine/mac_adapter.py` are tested too (`Tests/EngineTests/test_engine_*.py`). Imported, the engine starts nothing: it reads its default arguments with its run files in a temporary folder, and only running the file starts it. `Tests/EngineTests/fakes/` stands in for wizwalker, Deimos's `src` and the runtime's own packages, so both files load on any machine; it is not a fake game. A test derived from `fakes.EngineTestCase` gets the real engine module and a stand-in client whose actions are recorded. Where the pinned sources are present, `test_engine_standins.py` checks every name the engine takes from wizwalker or Deimos against them, so the stand-ins cannot drift from the real thing.

GitHub runs the same checks by itself (`.github/workflows/`). The engine tests run on Linux for every pull request and every push to `main`, with the pinned Deimos sources fetched so the combat tests run too. `swift build` and `swift test` run on macOS for pull requests that change the app's Swift sources, its tests or `Package.swift`, and can be started by hand from the Actions tab.

### Settings

The app's toggles cover everyday use. These environment variables are for other setups and for development:

| Variable | Default | Meaning |
| --- | --- | --- |
| `WIZARD101_APP` | `/Applications/Wizard101.app`, else `~/Applications/Wizard101.app` | The official game app. |
| `DEIMOS_UPSTREAM` | `.build/deimos-upstream`, fetched when missing | The Deimos checkout `prepare.sh` reads. |
| `WIZARDMODE_ENGINE_ROOT` | the copy inside the app | Run the engine from a source checkout instead, so Python changes need no rebuild. A one-line file `~/Library/Application Support/WizardModeMac/engine-root` does the same. |
| `ENGINE_QUIET_REALM` | `1` | `0` keeps the realm the game picks after an automatic login, instead of moving to the least crowded one. |
| `ENGINE_LOG_LEVEL` | `INFO` | The engine's log level (`DEBUG` for more). |
| `ENGINE_CARD_TIMELINE` | off | `1` records what the engine reads of the hand during the first 90 s of each duel. For checking a new game version. |
| `WM_EVIDENCE_DIR` | `~/Documents/wm-live-shots` | Where `Tools/Evidence` and `Tools/Probes` put screenshots and trial results. |

The other `ENGINE_*` switches are described where they are read, in `Engine/engine.py` and `Engine/mac_adapter.py`.

### Your data

The app keeps its files in `~/Library/Application Support/WizardModeMac/`: the toggles, the engine's status and logs (`run/events.jsonl`, `run/actions.log`, `run/engine.log`), pictures the screen watchdog kept (`run/watchdog/`), and what spell training and the deck and gear features remember about your wizard. WizardModeMac does not upload them. These files name your wizard and where it has been, so look through them before you attach them to a bug report. `python3 Tools/Evidence/soak_report.py bundle ~/Desktop/diagnostics.zip` makes a copy of the last day's logs with the game's own text, home folders and addresses taken out, and `python3 Tools/Evidence/soak_report.py` turns the logs into a scorecard of drops, stalls and stops ([Docs/Soak-Scorecard.md](Docs/Soak-Scorecard.md)).

What the engine learns while it plays (zones behind the membership wall, side quests it dropped, people with nothing to say, places where the game refused a teleport) is kept in `run/learned/`: one folder per wizard, named by a hash of the game's id for the character, and one shared folder for facts about the map. Each entry has a time and a reason, and an old one is checked again rather than trusted for good. The files from before this store kept no times: an entry read in from one gets the time the engine's own logs show for it, and the report marks one they do not show as learned "on or before" the old file's last change. To see it all, run `python3 Engine/state_store.py report ~/Library/Application\ Support/WizardModeMac/run`. `events.jsonl` and `actions.log` start a new part at 16 MB and keep the four before it, so the logs stay under a set size.

The code and Deimos attribution are available under the [GPL-3.0 license](LICENSE).

## After a game update

The bot starts the game client directly and skips the official launcher, so it never installs game updates. After KingsIsle maintenance that ships a new version, the login is accepted and then dropped ("Connection Lost!"; in `WizardClient.log` the server's `V_r…` number is newer than the one in `Bin/revision.dat`).

When that happens, open the official Wizard101 launcher once, log in there, and let it finish patching. It does not patch until you have logged in. Then close it and press Start in WizardModeMac again.

A new game version can also move the code the engine hooks into. If the engine cannot attach after an update, the hook patterns in `Engine/mac_adapter.py` and the pinned wizwalker need checking against the new build before anything else will work.
