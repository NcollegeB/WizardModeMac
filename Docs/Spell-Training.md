# Automatic spell training

Not in Deimos. When the wizard's level allows a new spell from his own school's trainer, the engine takes him to the trainer in Ravenwood, buys that spell, and asks the deck updater to rebuild the deck. Then questing goes on.

**Status: works live.** The engine has bought two spells for a Death wizard, each for nothing and each confirmed by the spellbook growing by one with the training points unchanged: Dream Shield on November 23, 2026 (after a dry run and three live tries, each of which found something about this client), and Banshee on November 24 in one pass on client build r814545. What each run taught is under "Live runs" at the end. The spell lists and the window layout come from the installed game's own files, and the decision logic runs against a stand-in for the trainer window (`Tests/Engine`, 32 tests).

## What it does

1. About every ten seconds, while Questing is on and the wizard is free and outdoors in Wizard City, it compares his level with the list for his school in `Engine/spell_plan.py`.
2. If a listed spell is due, it goes home to the dorm (the game's dorm button, then the Home key if the button does nothing, then the button once more), walks out of the dorm into Ravenwood, and teleports to the trainer.
3. It presses X, gets through a greeting or the NPC's menu, and reads the trainer window: each row's name, level, cost and whether the game has greyed it out, plus the training point counter.
4. For each listed spell his level allows, in the game's order, it selects the row, checks the preview pane, presses Train, answers Yes to "Are you sure you want to add this spell to your spellbook?", and checks the result.
5. It closes the window, records what it learned in `spell-training.json` in the run folder, and calls `deck_update.request_rebuild("spell learned: <name>")`.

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

Anything unexpected ends the visit without pressing Train. A failed visit is retried after ten minutes, at most three times per wizard level. A visit is limited to 150 seconds, under the engine's 180 second stall limit; if the engine restarts its loops in the middle of one anyway, the window is closed at the next look.

## The lists

`Tools/GameData/trainers.py` reads them from the installed client (it only reads files, the game can be running or not):

| School | Trainer | Where | Level 5 | Level 8 | Level 10 | Level 16 |
| --- | --- | --- | --- | --- | --- | --- |
| Death | Malorn Ashthorn | Ravenwood, outdoors | Ghoul | Dream Shield | Banshee | Vampire |
| Balance | Arthur Wethersfield | Ravenwood, outdoors | Scorpion | Weakness | Locust Swarm | Sandstorm |
| Fire | Dalia Falmea | Fire school | Fire Elf | Glacial Shield | Sunbird | Fire Trap |
| Ice | Lydia Greyrose | Ice school | Snow Serpent | Volcanic Shield | Evil Snowman | Tower Shield |
| Storm | Halston Balestrom | Storm school | Lightning Bats | Thermic Shield | Storm Shark | Storm Trap |
| Myth | Cyrus Drake | Myth school | Troll | Myth Trap | Cyclops | Ether Shield |
| Life | Moolinda Wu | Life school | Leprechaun | Legend Shield | Sprite | Spirit Armor |

Each spell needs the one before it, starting from the school's starter spell. The lists stop at level 16 because the engine stays in Wizard City, and leave out every spell the game puts behind a quest.

The Death school building is gone from Ravenwood. Its professor, Dworgyn, teaches in Nightside; the student Malorn Ashthorn teaches the same first five Death spells where the school stood, so a Death wizard needs nothing beyond Ravenwood until level 18.

Run the tool again after a game update and compare with `spell_plan.py`:

```sh
python3 Tools/GameData/trainers.py          # levels 1 to 16, no quest spells
python3 Tools/GameData/trainers.py --all    # everything each trainer lists, and Dworgyn
```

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
| `spell_trainer_approach` | Where it stood, whether the interact prompt showed and whose it was. |
| `spell_trainer_menu` | The NPC menu's entries, if one came up, and the one chosen. |
| `spell_trainer_rows` | Every row as read: name, level, cost, greyed, the raw level and cost text, and the training points. |
| `spell_trainer_selection` | What the preview pane showed after the row was clicked. |
| `spell_training_would_train` | Dry run: the spell it would have bought. |
| `spell_trainer_confirmation` | The box's text and buttons, and the button pressed. |
| `spell_learned` | Spell count and training points before and after. |
| `spell_training_done` | The outcome of the visit, with the reason if it did not finish. |

## Limits

- Fire, Ice, Storm, Myth and Life professors teach inside their school buildings. Going through a school door is not built, so for those schools the engine only says so. Death and Balance work from Ravenwood.
- Spells that come from quests are not covered.
- Each list ends at level 16. When every spell on it is known the engine makes no more trips and says so once. For Death that is after Vampire: Malorn Ashthorn has nothing more, and the next Death spells come from Dworgyn in Nightside from level 18, which is not built.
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

Not exercised live: the other six schools, more than one page of rows, and a spell that costs training points being refused (that is covered by the tests only).

## Live runs

**November 23, 2026, 00:50 local, dry run.** Started from Cyclops Lane about a minute after a fresh login, game window in front. The engine read the school (Death) and level (6) and started a visit for Ghoul, which answers point 5 above. The dorm button was clicked once and the zone did not change in 40 seconds, so the visit ended with "could not get to Ravenwood" and nothing else was touched; the engine detached cleanly after 48 seconds. The same button had taken the wizard home in ten of ten earlier uses that night. Whether the button was found, or something was open over the HUD after the login, was not recorded. Since then the trip home tries the Home key as well and records what it saw.

**November 23, 2026, 00:57 local, dry run.** Started from Cyclops Lane with the game in the background. Dorm button clicked, in the dorm 6 seconds later, out of the door into Ravenwood, teleport to the trainer's position from the zone file (the entity lookup by template name found nothing), prompt "Malorn Ashthorn", X, window open. Rows as read: Dream Shield, level 8, Free, greyed; Banshee, level 10, Free, greyed; Vampire, level 16, Free, greyed; training points 2. Ghoul was not listed, so the result was "not offered" and nothing was selected. Window closed, questing resumed, engine detached cleanly. 21 seconds from start to done. A friend request box that the player answered between the two runs is the likely reason the dorm button did nothing the first time.

**November 23, 2026, 14:01 local, dry run at level 8.** From Triton Avenue to Malorn Ashthorn in 20 seconds, prompt "Malorn Ashthorn", X. This time a menu came up, read as `["The Buried Truth", ""]`: a quest and an entry with no readable label. The choice then only accepted a label saying train or spell, so the menu was closed and the visit ended with "the trainer's menu has no training entry". Nothing was selected. The choice now also takes the single unlabelled entry next to labelled ones. The game client died 50 seconds later during ordinary questing on Triton Avenue (its log ends with an Electric Eel going aggressive), so the rerun is still to come.

**November 23, 2026, 18:36 local, dry run at level 9.** From Ravenwood. Prompt, X, menu `["The Buried Truth", ""]`, second entry chosen, window open. Rows: Dream Shield, level 8, Free, not greyed; Banshee and Vampire greyed; training points 3. Row clicked, preview "Dream Shield", Train button ready. Reported "would learn Dream Shield" and closed the window. Ten seconds. Afterwards the wizard could not move: the trainer's menu had come back after the window closed and was holding him.

**18:37, live, first try.** Four teleports toward the trainer were refused because that menu was still up, there was no prompt, and the visit ended with "no interact prompt at the trainer". Fixed: wait for the menu after closing the trainer window and close it; use a menu that is already open; never teleport while the menu or the window is open, or when the trainer's prompt is already showing.

**18:40, live, second try.** No teleport, X, menu, window, row, preview, Train. The box came up. Its buttons read as `centerButton` "" and `rightButton` with two stray symbols, so no Yes was found, and writing those symbols to the event log raised in the runtime's console, which ended the visit with the box still open. Nothing was bought. Fixed: read short labels where the client keeps them, never let a logging error stop a visit, check the box's heading, answer an unreadable box with Esc.

**18:43, live, third try.** The engine found the trainer window and the box still open, read heading "Dream Shield", the caption, `centerButton` "Yes" and `rightButton` "No", and pressed Yes. Spells 4 to 5, training points 3 to 3: Dream Shield learned. The window took one more Exit to close while the game showed the new spell, then the menu's Exit was pressed, and the engine detached cleanly.

**November 24, 2026, 11:50 local, live at level 10, client build r814545.** Started in the Commons at 408 of 702 health; the health guard rested the wizard to full first (two minutes). Then dorm button, out of the dorm, teleport to the trainer, prompt, X, menu `["The Buried Truth", "Train"]`, window. Rows: Banshee, level 10, Free, available; Vampire greyed; training points 3. Preview "Banshee", Train, box headed "Banshee", Yes. Spells 5 to 6, training points 3 to 3. From the start of the visit to the confirmation: 81 seconds, 50 of them walking out of the dorm. One flaw: the trainer window read as closed for a moment while the game showed the new spell, the visit ended, and before the window's last Exit and the menu's Exit were pressed the engine's own menu loop picked the trainer's quest, so the wizard accepted "The Buried Truth". Since then the window must read as gone twice, and the side-task mark stays on until the menu is closed.
