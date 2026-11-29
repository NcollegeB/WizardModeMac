# Automatic spell training

Not in Deimos. When the wizard's level allows a new spell of his own school from any trainer the game has placed, the engine takes him to the nearest such trainer, buys the spell, and asks the deck updater to rebuild the deck. Then questing goes on. It covers every world a free wizard can walk to, Wizard City through Dragonspyre, and every level the trainers teach.

**Status: works live for Death at Malorn Ashthorn; every Wizard City school building's doors are proven. The game-data version (trainers, spells and doors read from the game's files instead of lists) and the trips from other worlds are tested against a stand-in and the installed game's files, not yet live.** The engine has bought two spells for a Death wizard, each for nothing and each confirmed by the spellbook growing by one with the training points unchanged: Dream Shield on November 23, 2026 and Banshee on November 24. On November 24 a route check walked the same wizard into and out of all five school buildings and read each professor's prompt. What each run taught is under "Live runs" at the end.

## What it does

1. About every ten seconds, while Questing is on and the wizard is free in the world (not inside a building he would have no known way out of), it reads his school, his level and his spellbook (from memory, plus what earlier visits saw him learn).
2. It looks through every placed trainer for spells of his school that his level allows and that he does not know. A spell whose prerequisites he lacks waits. A spell that also needs a school quest the files cannot see done is no reason to go, but is tried when he is at that trainer anyway; the game greys it out until the quest is done, and the note names the quest.
3. Of the trainers with something due, it picks the nearest: one in the zone he is in, then one a few doors away, then one reached from the dorm. A spell several trainers teach is taken from the nearest.
4. The way there: through the doors from where he is, or home to the dorm (the game's dorm button, then the Home key if the button does nothing, then the button once more), out of the dorm's door, and through the doors from where that leads. Each door is walked through from a point in front of it, as a player does, and after each the zone is checked against where the door should lead. If he is in another world and the trainer is in his home world, he first marks the spot (the game's Mark), and afterwards uses Recall to come back to it.
5. At the trainer it presses X, gets through a greeting or the NPC's menu, and reads the trainer window: each row's name, level, cost and whether the game has greyed it out, plus the training point counter.
6. For each due spell, in level order, it selects the row, checks the preview pane, presses Train, answers Yes to "Are you sure you want to add this spell to your spellbook?", and checks the result.
7. It closes the window, records what it learned in `spell-training.json` in the run folder, and calls `deck_update.request_rebuild("spell learned: <name>")`. Then it steps back out of the trainer's building, or recalls to the marked spot.

In **dry run** (the default) step 6 stops after selecting the row: it reports what it would buy and closes the window without pressing Train. The same dry run is not repeated until the wizard gains a level or dry run is turned off.

## What it never does

- Spend a training point. Your own school's spells cost none (the game's tutorial: "you may train spells in your School of Focus for free"), and the cost column is read every time anyway.
- Learn another school's spell, even from a trainer who teaches several schools.
- Use the Spiral door, or, without a membership, walk into a zone the game's `AccessPass.xml` lists as needing a membership or a pass. A trainer standing in one is reported ("teaches in an area that needs a membership or a pass") and skipped. With the app's Membership switch on, those zones are on the way like any other, until the game shows a membership wall anyway (then the engine goes back to treating the account as free, as questing does).
- Go to another world for training. A trainer outside his home world is visited only while the wizard is already in that world.

## What keeps a training point from being spent by mistake

A row is bought only when all of this holds:

- the spell's own school, from its template in the game's files, is the wizard's;
- the game shows the row enabled;
- the level the row shows is exactly the level the files give, and the wizard has it;
- the cost the row shows is the word "Free" (a number above zero, or anything unreadable, is refused, and that spell is not asked for again);
- after the row is clicked, the preview pane names that spell (or, if the pane has no text, that row is the only one checked);
- the box that appears is the training question, and it has exactly one visible Yes button.

After Yes, the spellbook must hold exactly one more spell and the training point counter must be unchanged. If not, the visit is reported as failed, nothing is recorded as learned, and no deck rebuild is asked for.

Anything unexpected ends the visit without pressing Train. A failed visit is retried after ten minutes, at most three times per wizard level, and that count is kept in `spell-training.json`, so restarting the engine does not start it over. On every other turn the step hands straight back to questing and the deck update. The window part of a visit is limited to 150 seconds, under the engine's 180 second stall limit, with time added for each door and for the trip home; if the engine restarts its loops in the middle of one anyway, the window is closed at the next look.

## Where the trainers, spells and doors come from

Nothing is written down by hand. When spell training first looks, `Engine/trainer_data.py` reads the installed game's files (it only reads files; the result is kept in `trainers-cache.json` in the run folder and read again when any game archive changes):

- every NPC template with a training behaviour, and its list of spells, each with the level the game asks for and its requirement tree (spells to know first, schools, quests);
- each spell's own school and the name the trainer window shows;
- where each trainer is placed, from the zones' `gamedata.bin`. A trainer also placed in a quest's private copy of his building (`..._Instanced`) is kept only where he normally stands;
- which zones are free to play, from `AccessPass.xml`.

`Engine/door_map.py` works out the doors. The zone files say where each door is, but not where it leads (the server decides), so:

1. **Names.** Exits are named after the building and where they lead (`FireSchool Ravenwood Exit`), entrances after the place they lead to (`to FireSchool`) or by the trigger that fires them (`TriggerTeleportLifeSchool`). These match up for most buildings. All five Ravenwood school doors and their exits, as walked live, come out of this. A region named after a place (`NightsideZoneEntry`) is a door only when a trigger of its own name fires it (`NightsideZoneEntryTrigger`) and the place's exit pairs with it (`Nightside Hub Exit`): that is the Commons' waterfall into Nightside, which questing walked through on 2026-11-29. Other such regions only put a place's name on the screen.
2. **The navigator's gates** (wizsprinter's `gates_list.txt`). A walk-through gate (`standard`) is moved onto the door-like volume nearest to it. A gate that wants X pressed (`xNoWait`, and the rides `xSkipRideKrok1` and the like) keeps its own spot: he lands there, the interact prompt must show, and X is pressed while it does. A ride changes zone twice, once when it starts and once when it is skipped with X (Krokotopia's boat from the Bazaar to the Sphinx, the way to Alhazred in the Balance school). Every wait is bounded (8 s for a prompt, 60 s for a ride). Dungeon gates are left to questing.
3. **Doors seen.** `door_watch_loop` runs alongside the engine and notes each zone change: the door-like volume the wizard stood at just before is put down as leading to the new zone, and kept in `doors-seen.json` in the run folder. This is how doors the files do not name are learned (into Nightside, Krokotopia's school, the dorm's door), whatever moved the wizard through them, questing included.

A door seen beats a named one, and a named one beats the navigator's, except that the navigator's X door for a pair of zones beats any other door between them: walking at a boat does nothing.

To look at what the engine reads:

```sh
python3 Tools/GameData/trainers.py --school Death              # every trainer of Death spells, with levels, prerequisites and quests
python3 Tools/GameData/trainers.py --world Krokotopia          # every trainer in a world
python3 Tools/GameData/trainers.py --doors --world WizardCity  # the doors it knows, with the point it walks from
```

`Tests/EngineTests` checks the reader against the installed game when the game is there: each school's first spells and order, the Wizard City professors' lists up to level 33 as they were when they were written by hand, Dworgyn for Death after Malorn, Alhazred for Balance in Krokotopia, and the named doors against the doors walked live.

When a trainer's window opens with an empty list, the wizard already knows what he was sent for; that is taken as an answer and the next trainer in line gets his turn. When every placed trainer has taught him all they have for his school, the engine says so once and makes no more trips.

### Checking the ways without buying anything

Put a file named `trainer-route-check.txt` in the run folder with school names in it (`Fire Ice Storm Myth Life Death`). The next time spell training looks, it walks the wizard to each trainer of those schools, reads the interact prompt, steps back out, and writes one `spell_trainer_route_check` event per trainer. X is not pressed, so it works with a wizard of any school. The file is removed first, so it runs once.

## Turning it on

One toggle in the app window: **Learn school spells**, on by default (since 2026-11-28; settings saved before then have it turned on once, and an off chosen after that stays off). The line under it shows the last result. From a terminal:

```sh
WizardModeMac --engine-start                                           # spell training on, as in the window
WizardModeMac --engine-start spellTraining=off                         # without it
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
| `spell_training_marked` | Before a trip from another world: whether the spot was marked. |
| `spell_training_recalled` | After that trip: where Recall took him, and whether it was the marked spot. |
| `spell_training_unreachable` | Spells are due, but no trainer of them can be reached, with each reason. |
| `door_seen` | A door learned from a zone change: where it was, the volume, where it led. |
| `spell_trainer_route_check` | The route check's result for one trainer: arrived or not, and whose prompt showed. |
| `spell_trainer_nothing_listed` | The trainer's window opened with an empty list. |
| `spell_trainer_approach` | Where it aimed (`position`) and where he really stood (`at`, `away` from the trainer), whether he got there (`arrived`: a trip that ends more than 300 units off is not looked at), whether he stepped right up to the trainer because the prompt was nobody's or someone else's (`stepped`), and whether the interact prompt showed and whose it was. X is pressed only at the trainer's own prompt. |
| `spell_trainer_menu` | The NPC menu's entries, if one came up, and the one chosen. |
| `spell_trainer_rows` | Every row as read: name, level, cost, greyed, the raw level and cost text, and the training points. |
| `spell_trainer_selection` | What the preview pane showed after the row was clicked. |
| `spell_training_would_train` | Dry run: the spell it would have bought. |
| `spell_trainer_confirmation` | The box's text and buttons, and the button pressed. |
| `spell_learned` | Spell count and training points before and after. |
| `spell_training_done` | The outcome of the visit, with the reason if it did not finish. |

## Limits

- **Only Malorn Ashthorn has sold a spell live.** Every school building in Ravenwood has been walked into and out of and each professor's prompt read (see "Live runs"). Reading trainers and doors from the game's files, learning doors from zone changes, and the mark, home and recall trip are covered by the tests and checked against the installed game's files, not yet by a live run.
- **Doors the files do not name are only known once walked.** In Wizard City that is the dorm's door. (The waterfall into Nightside, the way to Mortis and to Dworgyn in the Death school, was one of them until 2026-11-29: the Commons calls it `NightsideZoneEntry`, which door_watch does not count as door-like, so walking through it taught nothing.) In Krokotopia the way into the Balance school (Alhazred) is the navigator's: the boat to the Sphinx and the X door from there, which needs a membership or the area's pass. Until then the planner says "no way there is known yet".
- **Some worlds have no trainer of a school.** Marleybone, MooShu and Dragonspyre place few or no professors of the wizard's own school; their spells are taught in Wizard City and Krokotopia, and a wizard in those worlds goes home to Wizard City for them (mark, home, recall). He never leaves Wizard City for a trainer in another world.
- **Paid areas are entered only with the Membership switch on.** Niles in the Krokotopia Sphinx area, and Alhazred beyond it, stand where a pass or membership is needed, so a free wizard never visits them.
- Spells that need a school quest are tried only when the wizard is at that trainer anyway, and the game decides.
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
