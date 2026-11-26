# Automatic spell training

Not in Deimos. When the wizard's level allows a new spell from a trainer of his own school, the engine takes him to that trainer, buys the spell, and asks the deck updater to rebuild the deck. Then questing goes on. Each school has its own trainers, taken in order: a Fire wizard goes into the Fire school, a Death wizard to Malorn Ashthorn and later on to Dworgyn in Nightside.

**Status: works live for Death at Malorn Ashthorn; every school building's doors are proven; Nightside is not.** The engine has bought two spells for a Death wizard, each for nothing and each confirmed by the spellbook growing by one with the training points unchanged: Dream Shield on November 23, 2026 and Banshee on November 24. On November 24 a route check walked the same wizard into and out of all five school buildings and read each professor's prompt. What each run taught is under "Live runs" at the end. The lists, the doors and the window layout come from the installed game's own files, and the decision logic runs against a stand-in for the game (`Tests/EngineTests/test_spell_training.py`).

## What it does

1. About every ten seconds, while Questing is on and the wizard is free and outdoors in Wizard City, it compares his level with the list for his school in `Engine/spell_plan.py`.
2. If a listed spell is due, it goes home to the dorm (the game's dorm button, then the Home key if the button does nothing, then the button once more) and walks out of the dorm into Ravenwood. For a trainer who stands outdoors there, that is the trip. For the others it goes through the doors on his route, one zone change each: it lands on a point in front of the door and walks on past the door's spot, as a player does, and checks after each that it arrived where the route says. Then it teleports to the trainer.
3. It presses X, gets through a greeting or the NPC's menu, and reads the trainer window: each row's name, level, cost and whether the game has greyed it out, plus the training point counter.
4. For each listed spell his level allows, in the game's order, it selects the row, checks the preview pane, presses Train, answers Yes to "Are you sure you want to add this spell to your spellbook?", and checks the result.
5. It closes the window, records what it learned in `spell-training.json` in the run folder, and calls `deck_update.request_rebuild("spell learned: <name>")`. If the trainer is inside a building, it steps back out through the exit.

In **dry run** (the default) step 4 stops after selecting the row: it reports what it would buy and closes the window without pressing Train. The same dry run is not repeated until the wizard gains a level or dry run is turned off.

## What keeps a training point from being spent by mistake

Your own school's spells cost no training points. The game's tutorial says so ("you may train spells in your School of Focus for free"), and the engine still reads the cost column every time. A row is bought only when all of this holds:

- the spell is on the fixed list for the wizard's own school, at the trainer listed for that school;
- the game shows the row enabled;
- the level the row shows is exactly the level on the list, and the wizard has it;
- the cost the row shows is the word "Free" (a number above zero, or anything unreadable, is refused);
- after the row is clicked, the preview pane names that spell (or, if the pane has no text, that row is the only one checked);
- the box that appears is the training question, and it has exactly one visible Yes button.

After Yes, the spellbook must hold exactly one more spell and the training point counter must be unchanged. If not, the visit is reported as failed, nothing is recorded as learned, and no deck rebuild is asked for.

Anything unexpected ends the visit without pressing Train. A failed visit is retried after ten minutes, at most three times per wizard level, and that count is kept in `spell-training.json`, so restarting the engine does not start it over. On every other turn the step hands straight back to questing and the deck update. A visit is limited to 150 seconds, under the engine's 180 second stall limit; if the engine restarts its loops in the middle of one anyway, the window is closed at the next look.

## The trainers and their lists

`Tools/GameData/trainers.py` reads all of this from the installed client (it only reads files, the game can be running or not): what each trainer teaches, where he stands, and the doors on the way.

| School | Trainer | Where | Spells (level) |
| --- | --- | --- | --- |
| Death | Malorn Ashthorn | Ravenwood, outdoors | Ghoul (5), Dream Shield (8), Banshee (10), Vampire (16) |
| Death | Dworgyn | Death School in Nightside: Ravenwood, the Commons, behind the waterfall, the school door | Dream Golem (20), Feint (22), Skeletal Pirate (26), Doom and Gloom (33), Deadzone (33) |
| Balance | Arthur Wethersfield | Ravenwood, outdoors | Scorpion (5), Weakness (8), Locust Swarm (10), Sandstorm (16), Elemental Golem (20), Gearhead Destroyer (20), Balance of Power (22) |
| Fire | Dalia Falmea | Fire school in Ravenwood, through its door | Fire Elf (5), Glacial Shield (8), Sunbird (10), Fire Trap (16), Glacial Golem (20), Meteor Strike (22), Wyldfire (26), Phoenix (33) |
| Ice | Lydia Greyrose | Ice school in Ravenwood, through its door | Snow Serpent (5), Volcanic Shield (8), Evil Snowman (10), Tower Shield (16), Volcanic Golem (20), Ice Wyvern (22), Blizzard (26), Balefrost (30), Blight Hound (33) |
| Storm | Halston Balestrom | Storm school in Ravenwood, through its door | Lightning Bats (5), Thermic Shield (8), Storm Shark (10), Storm Trap (16), Thermic Golem (20), Kraken (22), Windstorm (26), Darkwind (30), Stormzilla (33) |
| Myth | Cyrus Drake | Myth school in Ravenwood, through its door | Troll (5), Myth Trap (8), Cyclops (10), Ether Shield (16), Ether Golem (20), Humongofrog (22), Time of Legend (26), Minotaur (33) |
| Life | Moolinda Wu | Life school in Ravenwood, through its door | Leprechaun (5), Legend Shield (8), Sprite (10), Spirit Armor (16), Legend Golem (20), Seraph (22), Satyr (26), Hunting Wyrm (28), Earth Walker (33) |

A wizard only ever goes to the trainers of his own school, in the order shown. Each spell needs an earlier one on the same school's list, starting from the school's starter spell. Left out: the starter spell, every spell the game puts behind a quest, spells above level 33 (from 40 on the game makes the wizard choose between two), and any spell whose prerequisite is not itself on the list.

The Death school building is gone from Ravenwood. The student Malorn Ashthorn teaches the first Death spells where it stood. The professor, Dworgyn, teaches the rest in the Death School in Nightside; his first spell without a quest is Dream Golem at level 20. Balance has no building in Wizard City and its professor is in Krokotopia, so its list ends with Arthur Wethersfield.

When a trainer's window opens with an empty list, the wizard already knows those spells; that is taken as an answer and the next trainer in line gets his turn. When the last trainer has nothing left, the engine says so once and makes no more trips.

Run the tool again after a game update. `Tests/EngineTests/test_spell_training.py` compares the table with the installed game when the game is there:

```sh
python3 Tools/GameData/trainers.py          # the table in spell_plan.py
python3 Tools/GameData/trainers.py --all    # everything each trainer lists, with internal names and quests
```

### Checking the ways without buying anything

Put a file named `trainer-route-check.txt` in the run folder with school names in it (`Fire Ice Storm Myth Life Death`). The next time spell training looks, it walks the wizard to each trainer of those schools, reads the interact prompt, steps back out, and writes one `spell_trainer_route_check` event per trainer. X is not pressed, so it works with a wizard of any school. The file is removed first, so it runs once.

## Turning it on

Two toggles in the app window: **Learn school spells from the trainer** (off by default) and under it **Dry run: only report what it would learn** (on by default). The line under them shows the last result. From a terminal:

```sh
WizardModeMac --engine-start spellTraining=on                          # dry run
WizardModeMac --engine-set spellTrainingDryRun=off                     # buy for real
```

It only acts while Questing is on, because it runs as a step of the questing loop. That is also what keeps it from overlapping with a deck rebuild.

## What to read after a run

`events.jsonl` in the run folder:

| Event | Meaning |
| --- | --- |
| `spell_training_visit` | A visit starts: school, trainer, level, the spells it is after. |
| `spell_training_travel` | Each try at going home: which way, whether the button was found, and the zone afterwards. |
| `spell_training_travel_blocked` | It could not leave: the zone, and the names of the visible top-level windows, to see what was in the way. |
| `spell_training_door` | A door on the route: the zone, the spot stepped on, where the wizard arrived and where the route said he should. |
| `spell_training_left` | The zone after stepping back out of the trainer's building. |
| `spell_trainer_route_check` | The route check's result for one trainer: arrived or not, and whose prompt showed. |
| `spell_trainer_nothing_listed` | The trainer's window opened with an empty list. |
| `spell_trainer_approach` | Where it stood, whether the interact prompt showed and whose it was. |
| `spell_trainer_menu` | The NPC menu's entries, if one came up, and the one chosen. |
| `spell_trainer_rows` | Every row as read: name, level, cost, greyed, the raw level and cost text, and the training points. |
| `spell_trainer_selection` | What the preview pane showed after the row was clicked. |
| `spell_training_would_train` | Dry run: the spell it would have bought. |
| `spell_trainer_confirmation` | The box's text and buttons, and the button pressed. |
| `spell_learned` | Spell count and training points before and after. |
| `spell_training_done` | The outcome of the visit, with the reason if it did not finish. |

## Limits

- **Nightside and Dworgyn are not proven.** Every school building in Ravenwood has been walked into and out of live, and each professor's prompt read (see "Live runs"). At the waterfall into Nightside the wizard was stopped short of the door twice, at the same point, which is what the game's own barrier would do: Nightside opens later in Wizard City's main story. So the last two doors on the way to Dworgyn, and his window, have not been seen. Only Malorn Ashthorn has sold a spell; the professors' windows are read by the same code but no wizard of their schools has been run.
- While Nightside is closed to the wizard, a Death wizard of level 20 or more is turned back at the waterfall; the visit ends with "could not get from the Commons into Nightside" and is tried three times per level.
- Spells that come from quests are not covered, and the lists stop at level 33.
- English client only: "Free", "Yes" and the confirmation text are matched as shown.

## What has been confirmed live

On November 23, 2026, on a Death wizard at levels 6 and 9:

1. Pressing X at Malorn Ashthorn opens the trainer window directly when he has nothing else for the wizard. When he also has a quest ("The Buried Truth" from level 8), X opens a menu of two entries first; the second, "Train", opens the trainer window.
2. The cost column reads "Free" for the wizard's own school, and the training point counter reads.
3. A row the game will sell reads as not greyed; rows above the wizard's level read as greyed. The offset the pinned wizwalker uses for this (808) is right on this client build; the one Deimos's own helper reads (688) is always set.
4. After a row is clicked, the preview pane's label carries the spell's name. The row's "checked" flag does not read, so the preview is what counts.
5. Train brings up a box headed with the spell's name, with the caption "Are you sure you want to add this spell to your spellbook?" and the buttons `centerButton` "Yes" and `rightButton` "No".
6. After Yes the spellbook holds one more spell within about two seconds and the training points are unchanged. A learned spell is no longer listed.
7. `stats.school_id()` reads the wizard's school.

Two things about this client that the pinned wizwalker gets wrong, both handled in `spell_training.py`:

- **Short labels.** The client keeps a text of up to seven characters inside the string object and only longer ones behind a pointer. `maybe_text` always follows the pointer, so "Yes", "No" and "Train" read as nothing or as stray symbols. `_wide_string` reads both forms. The engine's own `quest_menu_loop` and `popup_loop` read labels with `maybe_text` and are affected the same way.
- **The NPC's menu comes back.** A trainer reached through his menu hands the wizard back to that menu a moment after the trainer window closes, and the menu holds the wizard still until its Exit is pressed. `close_trainer` waits for it and closes it. While the menu or the trainer window is open nothing teleports: the game refuses, and refused teleports in a row are what the client died of that day.

Not exercised live: any trainer but Malorn Ashthorn, the doors into the school buildings and into Nightside, more than one page of rows, and a spell that costs training points being refused (those are covered by the tests only).

## Live runs

**November 23, 2026, 00:50 local, dry run.** Started from Cyclops Lane about a minute after a fresh login, game window in front. The engine read the school (Death) and level (6) and started a visit for Ghoul, which answers point 5 above. The dorm button was clicked once and the zone did not change in 40 seconds, so the visit ended with "could not get to Ravenwood" and nothing else was touched; the engine detached cleanly after 48 seconds. The same button had taken the wizard home in ten of ten earlier uses that night. Whether the button was found, or something was open over the HUD after the login, was not recorded. Since then the trip home tries the Home key as well and records what it saw.

**November 23, 2026, 00:57 local, dry run.** Started from Cyclops Lane with the game in the background. Dorm button clicked, in the dorm 6 seconds later, out of the door into Ravenwood, teleport to the trainer's position from the zone file (the entity lookup by template name found nothing), prompt "Malorn Ashthorn", X, window open. Rows as read: Dream Shield, level 8, Free, greyed; Banshee, level 10, Free, greyed; Vampire, level 16, Free, greyed; training points 2. Ghoul was not listed, so the result was "not offered" and nothing was selected. Window closed, questing resumed, engine detached cleanly. 21 seconds from start to done. A friend request box that the player answered between the two runs is the likely reason the dorm button did nothing the first time.

**November 23, 2026, 14:01 local, dry run at level 8.** From Triton Avenue to Malorn Ashthorn in 20 seconds, prompt "Malorn Ashthorn", X. This time a menu came up, read as `["The Buried Truth", ""]`: a quest and an entry with no readable label. The choice then only accepted a label saying train or spell, so the menu was closed and the visit ended with "the trainer's menu has no training entry". Nothing was selected. The choice now also takes the single unlabelled entry next to labelled ones. The game client died 50 seconds later during ordinary questing on Triton Avenue (its log ends with an Electric Eel going aggressive), so the rerun is still to come.

**November 23, 2026, 18:36 local, dry run at level 9.** From Ravenwood. Prompt, X, menu `["The Buried Truth", ""]`, second entry chosen, window open. Rows: Dream Shield, level 8, Free, not greyed; Banshee and Vampire greyed; training points 3. Row clicked, preview "Dream Shield", Train button ready. Reported "would learn Dream Shield" and closed the window. Ten seconds. Afterwards the wizard could not move: the trainer's menu had come back after the window closed and was holding him.

**18:37, live, first try.** Four teleports toward the trainer were refused because that menu was still up, there was no prompt, and the visit ended with "no interact prompt at the trainer". Fixed: wait for the menu after closing the trainer window and close it; use a menu that is already open; never teleport while the menu or the window is open, or when the trainer's prompt is already showing.

**18:40, live, second try.** No teleport, X, menu, window, row, preview, Train. The box came up. Its buttons read as `centerButton` "" and `rightButton` with two stray symbols, so no Yes was found, and writing those symbols to the event log raised in the runtime's console, which ended the visit with the box still open. Nothing was bought. Fixed: read short labels where the client keeps them, never let a logging error stop a visit, check the box's heading, answer an unreadable box with Esc.

**18:43, live, third try.** The engine found the trainer window and the box still open, read heading "Dream Shield", the caption, `centerButton` "Yes" and `rightButton` "No", and pressed Yes. Spells 4 to 5, training points 3 to 3: Dream Shield learned. The window took one more Exit to close while the game showed the new spell, then the menu's Exit was pressed, and the engine detached cleanly.

**November 24, 2026, 11:50 local, live at level 10, client build r814545.** Started in the Commons at 408 of 702 health; the health guard rested the wizard to full first (two minutes). Then dorm button, out of the dorm, teleport to the trainer, prompt, X, menu `["The Buried Truth", "Train"]`, window. Rows: Banshee, level 10, Free, available; Vampire greyed; training points 3. Preview "Banshee", Train, box headed "Banshee", Yes. Spells 5 to 6, training points 3 to 3. From the start of the visit to the confirmation: 81 seconds, 50 of them walking out of the dorm. One flaw: the trainer window read as closed for a moment while the game showed the new spell, the visit ended, and before the window's last Exit and the menu's Exit were pressed the engine's own menu loop picked the trainer's quest, so the wizard accepted "The Buried Truth". Since then the window must read as gone twice, and the side-task mark stays on until the menu is closed.

**November 24, 2026, 12:25 local, route check for every school, landing on the door spots.** Nothing bought, X never pressed. Into the Fire, Ice and Storm schools: yes, each on the first try. Into the Myth and Life schools: no; the wizard stood within 30 units of the spot twice and nothing happened. Back out of a building: no, three times of three; the next trainer was reached by going home through the dorm. Ravenwood to the Commons, on the volume's own centre: yes, in 6 seconds. The Commons into Nightside: no (not known whether Nightside is still closed to this wizard or the same trouble). Prompts read: Lydia Greyrose yes, Malorn Ashthorn yes, Halston Balestrom no (he stands 100 units above the floor and only one standing place was tried), Dalia Falmea no (spoiled: the engine's under-the-map rescue lifted the wizard out of the room first). Conclusion: a door opens when the wizard walks through it, and the three that opened did so because the teleport's short walk happened to carry him across. Doors are walked through since then, and the rescue is kept out of a visit.

**November 24, 2026, 12:38 local, route check for every school, walking through the doors.** Nothing bought, X never pressed, 6.5 minutes. Fire, Ice, Storm, Myth and Life: in through the door on the first try each (20 to 55 seconds after the previous zone change, most of it the engine's own pause between zone changes), the professor's prompt read (Dalia Falmea, Lydia Greyrose, Halston Balestrom from the third standing place, Cyrus Drake, Moolinda Wu), and back out into Ravenwood in about 8 seconds each. Malorn Ashthorn's prompt read. Ravenwood to the Commons: yes. The Commons into Nightside: no; the wizard walked at the waterfall door twice and stopped at (2646, 5003) both times, about 100 units short of the door's spot at (2578, 5079). The engine detached cleanly.
