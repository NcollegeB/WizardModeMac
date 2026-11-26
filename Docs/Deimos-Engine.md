# Deimos engine on the official Mac client

`Engine/` runs the pinned Deimos v3.14.1 Python code (wizwalker, wizsprinter and `src/`) inside the runtime that ships in the official Wizard101 Mac app. Teleport, quest targeting, combat planning and dialogue handling are the original implementation. The Swift screen-reading prototype is no longer on the path for these features.

**Risk:** like Deimos on Windows, this reads and writes the game client's memory and installs hooks in it. That is against the game's terms of use and can get an account banned.

## How it fits together

| Piece | What it is |
| --- | --- |
| `Tools/DeimosRuntime/build.py` | Unpacks the Windows CPython 3.13 runtime and third-party packages from the upstream `Deimos.exe` release bundle into `.build/deimos-runtime`, and builds a 3 KB launcher. Nothing is downloaded. Deimos, wizwalker and wizsprinter bytecode from the bundle is deleted so only the pinned source text runs. |
| `Tools/DeimosRuntime/prepare.sh` | Runs `build.py` on the pinned release and `git archive`s the pinned commit `99194d7` (`libs/wizwalker`, `libs/wizsprinter`, `src`, `locale`) into `.build/deimos-src`. |
| `Tools/DeimosRuntime/run-engine.sh` | Runs a script with that interpreter in the game's own bottle (`wine --bottle wizard101`). No CrossOver install is used. |
| `Engine/bootstrap.py` | Puts the pinned sources first on the import path. |
| `Engine/mac_adapter.py` | Every behavioural difference from upstream, applied at import time. |
| `Engine/engine.py` | Headless single-wizard Deimos: the combat, dialogue and questing loop bodies from `Deimos.py`, plus a watchdog, live toggles and a status file. |
| `Sources/WizardModeCore/DeimosEngine.swift`, `Sources/WizardModeMac/EnginePanel.swift` | The app side: starts and stops the engine and shows the toggles and status. |
| `Engine/park.py` | Finishes any duel and teleports to the current quest marker. Use it before leaving the wizard idle. |
| `Engine/spell_training.py`, `Engine/spell_plan.py`, `Engine/trainer_data.py`, `Engine/door_map.py`, `Tools/GameData/trainers.py` | Automatic spell training at any trainer of the wizard's school, read from the game's files (not in Deimos, off by default, dry run first). See [Spell-Training.md](Spell-Training.md). |
| `Engine/auto_equip.py`, `Engine/gear_chooser.py`, `Engine/gear_data.py`, `Tools/GameData/gear.py` | Auto equip: wear the best gear the wizard already owns, damage first (not in Deimos, off by default, dry run first). See [Auto-Equip.md](Auto-Equip.md). |
| `Engine/probe_*.py`, `Engine/console.py` | Live checks and a developer console used during bring-up. |
| `Tools/Evidence/monitor.swift` | Records the frontmost app, pointer position and the game's duel log lines during a trial. |

## Differences from upstream (all in `mac_adapter.py` or `engine.py`)

1. **PlayerStatHook** captures `RCX` before the client calls a CRT rounding helper. Windows happens to preserve `RCX` across that call; this runtime does not.
2. **Background mouse hook** rewrites `user32!GetCursorPos` in place (19 bytes) instead of using 1200 bytes of `GetClassInfoExA` as a code cave, which is different code in this runtime. `SetCursorPos` is stubbed as upstream does, so the game cannot move the Mac pointer.
3. **Mouse-leave flag** pattern widened: the current client build uses different registers at that site.
4. **Writes are split at page borders.** A cross-process write spanning two pages was refused although each page was writable.
5. **CombatParticipant layout** (current client build, not Mac-specific): fields from `player_health` on moved eight bytes. Detected at runtime from `max_hand_size`.
6. **Stuck modifier keys.** If the Mac user leaves the game while holding Option, Command, Control or Shift, the runtime never sees the key come up and the game ignores every key the engine sends (mouse still works). The engine releases a modifier that has looked held for two seconds with the game in the background.
7. **Engine policy for this user:** one client, no speedhack. Questing keeps going in any world the wizard is in (the user, 2026-11-26: "just keep going until he hits a membership wall", with nothing hard-coded per world) and stops at a membership wall: the game's own pay-to-play window for an area (names from its GUI files: `PayToPlay`, `AccessPassOffer`, `buyAccessPassWindow`, and `subscribeBG` inside AccessPass2Slots/3Slots), a message box with the game's wall text, or the screen watchdog reading those words. Only No Thanks or Cancel is pressed there (never Pay by Zone, Upgrade, Buy Crowns or Subscribe), the user is notified, he is moved to the world's hub first if mobs are near, and the engine stops (`membership_wall` event). The game's own access list (Root.wad `AccessPass.xml`) leaves Krokotopia's Oasis, World Teleporter, shops and Balance school free; the Pyramid of the Sun on needs the area pass or a membership. The engine never uses a Spiral door itself: questing stops there, and wizsprinter's navigator is only asked for zones of the world he is in (its `goToNewWorld` is replaced by a refusal). Outside Wizard City the dorm button would leave the world for good, so the health guard, the off-map rescue and the other dorm trips use the game's own Go To Hub key (End) instead and rest where it puts him; the mana run there is Deimos's potion trip (home, buy, Recall back to the mark), and a potion trip that gives up after leaving another world is recalled back to the mark. Auto equip runs in any world; spell training stays in Wizard City.
8. **Health and mana guard (not in Deimos).** Below 70% health, or below 30% mana, the wizard stops questing until he is back at 95% health and 80% mana (2026-11-25: he walked into Triton Avenue with 6 of 100 mana, could cast nothing and lost). A potion goes first if he has one (it fills both), then safe health and mana wisps, then rest. Where mobs roam he does not stand still (that got him pulled into a second duel at two-thirds health): he takes the safe health wisps at once and otherwise uses the game's own dorm teleport button, walks out of the dorm and on through Ravenwood, and rests in the Commons, where health returns fastest (measured about 2 per second, against 0.8 in the dorm). The engine also walks him out of the dorm before any Deimos code runs there, because Deimos's potion refill (active from level 6) starts by teleporting home and then waits forever for a loading screen if he is already home. Deimos alone sends a low-level wizard with no potions straight back into the fight. Toggle: "Recover health before fights".
9. **Collision teleport** falls back to upstream's navmap teleport: the release bundle has no numpy, shapely or `xml.etree`.
10. **Far teleports go in hops** of at most 10,000 units over the zone's own navigation points. From the Unicorn Way gate, upstream's navmap fallback kept retrying a target 25,650 units away that the client never accepted.
11. **The engine waits for the game and for a wizard to enter the world**, so it can be started first.
12. **A real ground height when the ground query fails.** The teleport hook disables two checks in the client's movement step, "nothing in the way" and "ground found", so a teleport is always applied. Upstream nops both jumps. With the ground check gone the step copies a ground height from a stack slot the failed query never wrote. On Windows that slot evidently still holds the last good height; under this runtime it holds junk, and the client died four times on 2026-11-22, each time with the wizard off the map and moving. The 14 bytes at the second jump now go through a short routine in the hook cave that remembers the height of every successful query and uses the remembered one when a query fails. Before each teleport the remembered height is set from the zone's navigation point nearest the destination. The background mouse hook goes on once at attach and stays on, so the game ignores the real mouse while the engine is attached.
12b. **Teleport changes no code while running.** Upstream patches two jumps in the movement function before every teleport and its hook writes them back from inside the game. After the ground-height fix the client still died during a run of back-to-back teleports on ordinary ground (20:47, as at 19:48). Now the hook only places the position, and the movement step that applies it is run by a 50 ms tap of the walk key; a second tap at the new place settles the height and reports the position. Once the hooks are in, nothing in the client's code is written until they are removed.
13. **Zone-wide search only for collect quests, and on the surface.** Deimos starts it whenever the quest arrow has no position; here it is skipped for talk, go-to, leave, enter and plain defeat objectives, and its points are no longer 550 units under the ground.
14. **Menus of several quests.** Some NPCs (Sergeant Muldoon in Olde Town) open a menu of quests instead of talking. Deimos solo waits there forever; its multi-client path only cancels the menu. The engine picks the first option, and if an option opens a shop it closes it with Deimos's exit paths and does not pick it again.
15. **A wizard under the map is lifted** onto the nearest navigation point if he is more than 300 units below every one around him.
16. **Messages to a dead client time out.** wizwalker's `SendMessageW` calls wait forever on a client whose window is gone; they now give up after two seconds so the engine can notice and recover.
17. **Automatic login (optional).** The app saves the login in the macOS Keychain and passes it to the engine as one line on a pipe. The engine starts the client with wizwalker's `start_instance`, clicks and fills the login boxes (wizwalker's `instance_login` relies on a Tab this client ignores), presses Play, and repeats that after a crash, at most three times an hour. Starting the client directly skips the launcher's update step.
18. **Social prompts are cleared whenever they appear.** Friend requests, invitations and the "endorse a wizard" prompt (shown after playing with a Team Up group) are answered with their declining or closing button: message boxes by their text, and other panels whose window name mentions endorse or friend request. Any panel without a recognisable close button is logged as `social_panel_left_open` with its buttons.
19. **Team Up after a loss (opt-in, off by default; not in Deimos).** Deimos's questing always presses X at a sigil; its `use_team_up` setting is read only by Auto Sigil farming. With "Team Up for a rematch after losing to a boss" on, a lost duel (almost no health afterwards, or thrown out of the instance) arms Team Up for that quest objective for 45 minutes. The next time questing presses X at a sigil showing the Team Up button, the engine clicks Team Up (Deimos's paths), waits up to five minutes for the team to load in, and otherwise tries to leave the queue and enters alone. The button press returns at once, like the X it replaces, so Deimos's own wait for the loading screen still sees it; the queue is watched in the background. Inside the instance, questing is held and he walks (not teleports, in front of real players) to the nearest mob or the quest marker and steps in until he joins the team's fight; after two walks that don't get him in, he teleports (live test 2026-11-23: questing hung after the team loaded and the user had to walk him to Bastilla). The health guard stands aside inside a Team Up instance. While queued, the app shows how full the team is ("Team Up: 2/4 wizards") and the time left before he goes in alone, read from the game's Team Up window text; until that window's layout is confirmed, the engine logs what the Team Up windows say (`team_up_texts`). Questing reaches some boss sigils by teleporting straight onto them (Foulgaze in an Olde Town interior, 2026-11-24), and a walk-in sigil starts the duel on contact; while Team Up is armed, a teleport ending within 450 units of a sigil lands 380 units short instead and he walks up in 60-unit steps, pressing Team Up as soon as its button shows, or going in alone if it never does. The same applies to a teleport onto the quest marker when no sigil object is near (Foulgaze, whose entrance the user saw offer Team Up), and a watcher presses Team Up whenever its button shows while one is due. A quest marker can also be a zone gate or an NPC on the way (from the Shopping District it is the Olde Town gate, live run 6): changing zone on the walk up keeps Team Up armed, and a marker that shows no button is remembered and skipped rather than giving up on Team Up. If the game undoes the landing (a 36,000-unit jump across Triton Avenue in live run 7, after which a quickly retried jump froze the client), he does not walk from where he was put back, the entrance is not marked as tried, and no extra jump is made for 30 seconds; after two undone landings the way there is left to questing's own teleport. Nearby object names are logged (`team_up_nearby`). Teleports are held while he waits in the queue. One try per loss. The watchdog does not count the wait as a stall, and Team Up prompts are not declined as player invitations. Unverified in game: whether Wizard City sigils offer Team Up, and the window that leaves the queue (the engine logs the Team Up window names it sees to find it).
20. **Screen watchdog (not in Deimos).** Memory reads only see windows whose names the code knows, so a pop-up such as the post-Team Up "endorse a wizard" panel could sit on screen while every loop waited behind it. While the engine runs, the app captures the game window every three seconds with ScreenCaptureKit (in the background, no pointer, no input) and writes `watchdog.json`: how long the picture has not changed, any pop-up it read, and any Wine "Program Error" crash box. The engine (`Engine/screen_watch.py`) then finds the game window that shows the pop-up's text and presses its closing button through the usual background mouse hook (Close, Not Now, No, Decline, Cancel, or a lone OK; never Accept, Yes, Join or Endorse), three tries at most before it tells the user. Endorsement, friend request, invitation and membership pop-ups are closed, and the game's "Unable to find your zone on server (connect too long?)" box gets its Reconnect pressed (left alone, the client hung on the loading screen and was lost, 2026-11-24); any other box is closed too (user rule, 2026-11-24: every pop-up is closed), but a disconnect message, the "You have been reported!" warning and unknown boxes are pressed only after they stay up 15 s, in case the engine opened them itself (a spell trainer or shop confirm), and a disconnect or report is also notified. Quest boxes and Team Up windows are never touched (they belong to the questing and Team Up code), and no pop-up is pressed while he waits in a Team Up queue. A still screen counts as frozen only when the engine also saw no progress for most of that time, because macOS can stop redrawing a covered window: after 60 s the user is notified, and with "Restart the game if it freezes" on (needs automatic login, off by default) the client is closed after 3 minutes so automatic login starts it again. The engine closes Wine's crash box for the game whenever it shows, so a crashed client exits instead of keeping a dead window. A client can also die on the Windows side while its Mac window stays up with its last picture (what looked like freezes on 2026-11-23). The app calls a window dead when it has not changed for 60 s and either another game window is drawing or the engine sees no client at all; it keeps looking for 3 minutes after the engine stops because the game closed. It then notifies the user, and with the restart setting on it ends that window's Mac process (after checking it is still the game's own) so automatic login can start a fresh one. Pictures of each new problem are kept in `run/watchdog/` (newest twelve). Toggle: "Watch the screen for pop-ups and freezes".
21. **Travel mode (not in Deimos).** "Getting around" under Questing: **Short hops** (the default, as the user prefers teleporting) teleports at most 1,500 units at a time along the zone's navigation points, each hop closer to the goal and never past it, 3 seconds apart (counted from the last jump); **Teleport** makes one jump straight to the goal (up to 10,000 units, the server undoes longer ones); **Walk** goes on foot along the zone's navigation graph (`zone.nav`), and where the graph has no way there or walls stop him twice, the rest is one jump. Walking is the safest: in the live runs the same day spaced hops lost the client once more (a potion trip 22 s after entering the Commons, about 1 in 170 spaced hops in all), while walking lost none. Moves under 300 units (a lift out of the ground, a step onto an NPC) are always teleports, and any two teleports are at least 3 seconds apart. Passing through zones follows the choice: Walk crosses the whole zone on foot, the teleport modes land short of each door and walk in. It can be changed while the engine runs (`travelMode` in `control.json`, `--travel-mode`, or `travelMode=jump|hops|walk` on the command line). Measured on 2026-11-25 in the Commons with `Engine/probe_travel.py` (same routes for every mode, 2,500 to 6,000 units, game relaunched after each loss): walking 55 routes, 0 clients lost, about 9 s per route; hops 3 s apart 45 routes and 131 teleports, 0 lost, about 7 s; single jumps 69 routes, 1 lost, under 1 s; hops 1 s apart (the old pace) 10 routes and 31 teleports, 3 lost. Every loss came several seconds after a long move, with the game log ending in zone streaming messages (`RemoveStaticGeometry failed to find body`).

Potions follow the Deimos defaults (use, and buy refills in the Commons from level 6).

## Controlling it

The app window has live toggles for **Questing**, **Combat** and **Dialogue**, plus "Accept side quests", "Use and buy potions" and "Recover health before fights". Start attaches the engine; Stop lets it finish the current duel or dialogue, restores every hook and detaches. The same controller works from a terminal:

```sh
WizardModeMac --engine-start [questing=off combat=off dialogue=off sideQuests=off potions=off healthGuard=off]
WizardModeMac --engine-set questing=off
WizardModeMac --engine-status
WizardModeMac --engine-stop
```

The app and the engine talk through four files in `~/Library/Application Support/WizardModeMac/run`: `control.json` (toggles, read by the engine twice a second), `status.json` (written by the engine), `watchdog.json` (written by the app's screen watchdog) and `stop`. `events.jsonl` and `engine.log` in the same folder record each run. A second engine refuses to attach while one is running.

Automatic deck updating has its own settings, files and terminal commands; see [Deck-Update.md](Deck-Update.md).

## Build and run

```sh
Tools/DeimosRuntime/prepare.sh      # once: unpack the runtime and the pinned sources into .build
./scripts/build-app.sh              # app with the engine inside: .build/WizardModeMac.app
open .build/WizardModeMac.app
```

Never run `prepare.sh` or `build.py` while an engine is attached: they replace the interpreter it is running on. Output of the Windows interpreter must go through a pipe (the launcher script does this); it refuses a regular file as stdout.

## Live evidence, November 22, 2026 (local time)

Wizard101 was never the frontmost app in any sample below; the monitor saw Claude frontmost throughout.

### Milestone 1: background cast on a Lost Soul

Fully automatic (engine run, Deimos default config chose the card):

```
18:44:03 ClientDuel  Duel 59: Local Player Entering Combat at (-7762.16, 7940.36, 0.07)
18:44:25 ClientDuel  Local Player Sending Move: Cast Spell
18:44:25 ClientDuel  Duel 59: MSG_CombatMoveSelection(Local Player, Cast Spell)
18:44:26 CombatDetails ResolveCombatRound ... Round:1 Caster:4 Spell:Dark Sprite
18:44:26 CORE_SEER   ModifyHealth called OwnerID:4428794, m_playerHealth:55, a_deltaHealth:-105
18:44:38 ClientDuel  Duel 59: MSG_CombatRemove(Ghost-Blue-L01)
18:44:38 ClientDuel  Duel 59: ... HandleCombatPhase(kPhase_Victory, Local Player's Duel)
```

An earlier solo duel with the card chosen by the test console shows the same chain in round 2 (18:39:15, Dark Sprite, 55 health, delta -85, victory at 18:39:28).

### Milestone 2: quest objective completed unattended

One engine run, 18:44:22 to 18:46:34, started with `--questing --combat --dialogue --until-objective-changes`:

| Time | Event |
| --- | --- |
| 18:44:22 | Start. Objective "Defeat Skeletal Pirate in Unicorn Way (0 of 2)", health 476. |
| 18:44:39 | Lost Soul duel above ends. Quester teleports to the quest marker. |
| 18:45:24 | Duel 41 with a Skeletal Pirate at (-15999, 11706). |
| 18:45:28 | Round 1: Frost Beetle (wand), pirate 80 health, delta -65. |
| 18:45:50 | Round 2: Bloodbat (wand), pirate 15 health, delta -90. |
| 18:46:03 | `MSG_CombatRemove(Skeleton-Pirate-L01)`, victory. Objective reads "(1 of 2)". |
| 18:46:19 | Second duel, round 1: Dark Sprite, pirate 80 health, delta -95. |
| 18:46:31 | `MSG_CombatRemove(Skeleton-Pirate-L01)`, victory. |
| 18:46:33 | Objective reads "Talk To Ceren Nightchant in Unicorn Way". Engine stops itself. |

Monitor for 18:44:30 to 18:47:21: 679 samples, frontmost app Claude in all of them.

### Auto Dialogue: NPC talk objective completed unattended

Engine run 18:50:34 to 18:50:39, started from the parked position with the same flags:

| Time | Event |
| --- | --- |
| 18:50:34 | Start. Objective "Talk To Ceren Nightchant in Unicorn Way". |
| 18:50:37 | Quester pressed X at the NPC; game log plays `CerenNightchant_001_08.mp3`. Quester logs "Detected dialogue". |
| 18:50:38 | `InteractionManager::NewNPCInteraction`. Objective reads "Talk To Olivia Dawnwillow in Unicorn Way". |
| 18:50:39 | `CerenNightchant_001_12.mp3`, dialogue loop keeps advancing with Space. |

That run stopped itself on the objective change while a dialogue box was still open. A 6-second dialogue-only run at 18:50:54 finished it, and the tracked objective became "Talk to Lady Oriel in Unicorn Way". The engine now waits for dialogue to settle before it detaches. Monitor: Claude frontmost in all 165 samples.

### Longer run, 18:53 to 18:59

One engine run went through "Talk to Lady Oriel" (into the hedge maze and back), "Open Bone Cage", "Defeat Dark Fairy and Collect Fairy Dust (0 of 2)" to done, "Go To Lady Oriel", "Talk To Ceren Nightchant", "Search For Rattlebones" (into the tower) and "Defeat Rattlebones". Wizard entered the boss fight at 330 of 503 health, defeated Rattlebones at 18:59:02 and was then defeated by the remaining minion at 18:59:41. That loss is what the health guard is for.

### After the relaunch, 19:39 onward

The engine had been started first and was waiting. Once the wizard was in the world it attached by itself, went from the Unicorn Way gate into the tower (the far teleport now goes in hops) and fought Rattlebones from 530 health: round 3 Dark Sprite for 75, round 4 Dark Sprite for 105, `MSG_CombatRemove(Skeleton-Silver-WCBoss-L01)`, `MSG_CombatRemove(WC-UW-Sprite-Dark-L01)`, `MSG_CombatMatchResult(0)`, victory with 321 health left. The objective became "Leave The Archives". The health guard then used the dorm teleport, walked through Ravenwood and rested in the Commons.

### After the ground-height fix, 20:35 onward

Started from the terminal with the saved login: client started 20:35:41, login submitted 20:36:00, Play pressed 20:36:25, attached 20:36:29 with the wizard still saved behind a wall in Unicorn Way. By 20:36:49 he had been teleported out and through the Commons and the Shopping District into Olde Town. He then stood at Sergeant Muldoon because of the quest menu (difference 14); with that handled he took "Trouble on Triton Avenue", went to Triton Avenue and Cyclops Lane, talked to Nolan Stormgate and started "Defeat Lumbering Troll (0 of 3)".

### After the walk-key teleport, 20:50 onward

The engine started the client itself after the 20:47 death, logged in and attached at 20:51 with the wizard at 1 health in the Commons. He rested to 532, went back to Cyclops Lane, finished "Defeat Lumbering Troll (3 of 3)", won a second duel he was pulled into with 46 health left, reached level 6, defeated a Cyclops Legionnaire, was sent to the dorm at 39 health, and went on to the Dark Cave. The client was still up at 21:09 after nineteen minutes and several dozen teleports, none of which wrote to its code. Two stalls on the way, both fixed: recovering in the street (difference 8) and Deimos's potion refill starting inside the dorm (difference 8).

### What went wrong on the way

- The first automatic duel (18:27) was lost: combat-participant reads failed on the current client build, no card was chosen for five rounds, and the wizard was defeated and returned to the Commons. Difference 5 above fixes this.
- A wizard left standing among mobs with no engine attached gets pulled into duels. Run `Engine/park.py` before stopping work.
- Other players often share a Unicorn Way duel circle and can land the kill first.
- After the Rattlebones loss the wizard would not move and long teleports did not stick. The cause was an Option key stuck down inside the runtime (difference 6), found by reading the runtime's key state.
- Shell scripts that an engine is running from must not be edited in place; the launchers now read themselves fully before running anything.
- **The client died four times between 19:24 and 20:23.** 19:24 with an access violation in its movement function while I probed teleports at the tower door; 19:48 during the zone-wide search under the map; 20:15 two seconds after Play was pressed with the wizard saved behind a wall; 20:23 half a minute after questing started from that same spot. The last three left no exception in the log: the window vanished and a process with idle threads stayed behind. I first blamed writes into running code and tried suspending the client around them, then removing the per-teleport patches; neither helped. What the four have in common is difference 12. After that fix the same session that had died within a minute three times teleported the wizard out from behind the wall, crossed five zones and kept running; see the 20:35 run below. That fix was real but not the whole story: the client died once more at 20:47, on ordinary ground, three minutes into steady questing with a teleport every few seconds. Difference 12b is the answer to that one; as of this note it has just been started.
- **The client crashed once (19:24)** with an access violation at the first instruction of its movement function, while I was probing teleports near the Rattlebones tower door from the developer console. The likely cause is that a write into running code briefly makes its page non-executable.
- Teleports onto the tower door itself were refused from several distances in that same probe, although the earlier run had entered the tower through it. Not understood yet.

Raw evidence (`.build/evidence/*.jsonl`) stays on the Mac.

## Changes on 2026-11-23

- **Stuck detection.** The watchdog marks zone, objective, duel state and round, health and position. If nothing changes for 180 s, or the objective stays the same with no fight for 15 minutes, or the objective stays the same for 25 minutes even with fights (a fight lost at a zone entrance, healed in the dorm and fought again, which kept him on one Triton Avenue objective for hours on 2026-11-24), every loop is cancelled and started again: questing, combat, dialogue, quest menus. Open shop windows, the spell book, the friends list and pet level-up boxes (`MENU_EXITS`) are closed first. The second restart on the same objective sends the wizard through the dorm. After the third, with automatic login and "Restart the game if it freezes, dies or stays stuck" on, the game is closed so automatic login starts it fresh (at most twice per objective, event `stuck_game_restarted`); otherwise, or after that, the status reads "Still stuck" and the user is notified. The limits and the escalation are in `Engine/stuck_policy.py`. The status file carries `stuck` (text for the window) and `notice` (text for a macOS notification, posted by the app). A loop that raises is restarted the same way, up to five times in ten minutes.
- **Out of the world.** Every 3 s the watchdog also checks where the wizard is (`check_where_he_is`, rules in `Engine/idle_policy.py`), because on 2026-11-25 he sat in a menu with no quest running and the stall check, which only ran while the game's reads worked and only restarted loops, never brought him back. At the character screen (where Reconnect after "Unable to find your zone on server" leaves him, 2026-11-25 23:29Z), Play is pressed after 8 s, up to three times 30 s apart, then the game is restarted (with the restart setting) or the user is told. At the login screen, a saved login is typed in again (or the client is closed so the relaunch logs in); without one the user is told. A window from `MENU_EXITS` left open for 45 s, with no side task, recovery or Team Up, is closed (three tries, then the stall check takes over). Any other window over the world is found without knowing its name (`Engine/window_sweep.py`, added 2026-11-26 after the bank sat open and nothing knew its window): once the wizard has made no progress for 30 s, every visible top window under the root and WorldView that holds a close-like button (Exit, Close, Cancel, No Thanks, X, or OK when it is the only button) counts, and its close button is pressed. Never touched: quest boxes, the dialogue box and NPC menu, Team Up, the HUD, duels, loading screens and pay-to-play windows; never pressed: anything that buys, sells, accepts, confirms, trains or spends. A window still open after three presses is left alone for an hour (`window_left_alone`). Each press is logged as `window_closed`. With questing on, the player having the game in front does not stop this. Reads failing for 3 minutes restart the game with the restart setting. Coming back to the world after the character or login screen restarts the loops. Events: `place_changed`, `out_of_world_action`, `out_of_world_game_restarted`. Without a saved login, `wait_for_world` now presses Play itself after a minute at the character screen.
- **Screen Recording.** macOS keeps the grant for the build it was given to. Ad-hoc builds used to be identified by their code hash, so after every rebuild the switch in System Settings still read on while the new build was refused (2026-11-26: `watchdog.json` said `"permission": false`). `scripts/build-app.sh` now signs with a fixed designated requirement (`identifier "io.github.NcollegeB.WizardModeMac"`), so one grant lasts across builds (`WIZARDMODE_SIGN_IDENTITY` can name a real certificate instead). The app checks the permission every 3 s; when it is missing it shows a red banner and a notification with Open settings, Reset permission (`tccutil reset ScreenCapture` for this app, then asks again) and Quit and reopen (a grant applies only to an app started after it).
- **Engine restarts.** When the engine stops on its own (an engine error, loops that keep failing, a client that did not start, too many relaunches, or no reason at all) and "Restart the game if it freezes, dies or stays stuck" is on with automatic login, the app starts it again after a minute, at most three times an hour (`EngineRestartPolicy`). Stops that need the user are left alone.
- **Potion trip.** `refill_potions` is run under a 120 s limit and left alone for 20 minutes after a failure; `potion_trip_gave_up` records potions, gold and the shop's windows. From the Commons no recall is attempted.
- **KeyboardInterrupt.** Upstream `buy_potions` turns any failure, a cancellation included, into `KeyboardInterrupt`, which left `asyncio.run` and killed the engine with its hooks still in the client. Loops now run inside `contained()`, and the detach in `session` runs under `BaseException` handling.
- **Player's mouse.** `GetCursorPos` now jumps to a small routine that substitutes the engine's pointer only while it is not parked at (-100, -100), where wizwalker leaves it after each click. Otherwise the real routine runs, so the player can click in the game while the engine is attached. Checked with `Engine/probe_mouse.py` on a client at the login screen.
- **Teleport settle.** No teleport while a zone loads, in its first 3 s, or within 0.5 s of the previous one. Six client deaths overnight came seconds after entering a zone or attaching; one happened with all three toggles off, so teleports are not the whole cause and it is still open.
- **Checkout pointer.** `~/Library/Application Support/WizardModeMac/engine-root` may name a source checkout; the app then runs the engine from there, so Python changes need no rebuild (a rebuild changes the app's code identity and macOS stops handing over the saved login).
