# WizardModeMac

WizardModeMac is a Swift macOS companion for one wizard in Wizard City. Open the official Mac edition of Wizard101, pick your character, enter the world and then switch to the companion. Leave the game window open and unminimized. Screen Recording lets the companion read it while another app is in front.

## What works

- Displays the zone and local combat state reported by the game. Reads the visible quest objective, quest-arrow distance when legible, spell cards and enemy health plates.
- Adapts [Deimos’s combat priorities](NOTICE.md) to the visible hand. The default spell catalog covers seven starter attacks. A proposed move appears in the companion. The game’s own move-selection event confirms a submitted spell.
- Sends bounded keyboard actions to the game in the background through the runtime KingsIsle includes with the official Mac app. Live tests on Unicorn Way verified that a background key opened and closed the backpack and that another key turned the wizard. macOS Accessibility exposed zero labeled gameplay buttons in the tested client.
- With **Interact with nearby quest NPCs** enabled and actions started, the companion can send the Talk key after three consistent observations of a matching quest, NPC and interaction prompt. The initial NPC list covers Private Connelly and Ceren Nightchant on Unicorn Way. This interaction still needs an end-to-end NPC dialogue test.

Auto-casting, automatic walking between objectives, Team Up and full Wizard City quest completion are under development. Character selection is manual. Background observation starts on launch. **Stop** ends automatic actions.

## Build and run

The app targets macOS 14 or later and builds with Swift 5.10 or later. The official Wizard101 app supplies the game runtime. A separate CrossOver installation is unnecessary.

```sh
swift test
./scripts/build-app.sh
open .build/WizardModeMac.app
```

In the app’s **Mac permissions** section, grant Screen Recording and reopen the companion if macOS prompts. Accessibility applies to native buttons where the game exposes them.

```sh
swift run WizardModeMac --status
swift run WizardModeMac --observe
swift run WizardModeMac --test-background-keyboard
```

The last command opens and closes the backpack once while another app is in front. It checks the panel visually after each key. Run it outside a duel with the gameplay HUD visible.

The code and Deimos attribution are available under the [GPL-3.0 license](LICENSE). Screen captures and game logs stay on the Mac.
