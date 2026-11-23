# WizardModeMac

WizardModeMac is a Swift macOS companion for one wizard in Wizard City. Open the official Mac edition of Wizard101, pick your character, enter the world and then switch to the companion. Leave the game window open and unminimized. Screen Recording lets the companion read it while another app is in front.

## Current capabilities

| Feature | Status |
| --- | --- |
| Background observation | Verified on the official game. Reads the local zone, duel phase and move selection. Recognizes visible cards, enemy health plates, quest objectives and legible quest-arrow distances. |
| Background keyboard | Verified on Unicorn Way. The packaged companion opened and closed the backpack while the game was behind another app. A separate test turned the wizard. The helper uses the runtime supplied in the official Mac game. |
| Auto Combat | Experimental. Uses the [Deimos rules](NOTICE.md) to plan from the visible cards. Keyboard navigation enlarged cards in a live duel. Focus disappeared in a subsequent observation and the test ended without an accepted spell. The app stops if it cannot verify the move. |
| Quest approach and NPC dialogue | Experimental. Can propose short steps toward Private Connelly or Ceren Nightchant on Unicorn Way when the matching character, objective, ground and distance are visible. It verifies alignment or distance after each pulse. The Talk key requires a matching nearby NPC and interaction prompt. The Space key can advance a single dialogue choice. An entire quest has yet to be verified in the game. |

Character selection is manual. Automated world traversal, dungeon queues and unattended completion of Wizard City are outside the current implementation. The companion can remain open as a monitor. **Start Actions** enables the selected behaviors. **Stop** releases any key the companion is holding.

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
