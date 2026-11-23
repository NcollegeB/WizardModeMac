# Automatic spell training

Not in Deimos. When the wizard's level allows a new spell from his own school's trainer, the engine takes him to the trainer in Ravenwood, buys that spell, and asks the deck updater to rebuild the deck. Then questing goes on.

**Status: the trip and the reading of the trainer window work live; no spell has been bought yet.** The spell lists and the window layout come from the installed game's own files, and the decision logic runs against a stand-in for the trainer window (`Tests/Engine`). A live dry run on November 23, 2026 went from Cyclops Lane to Malorn Ashthorn and read his window correctly in 21 seconds (see the end). The wizard already knew every spell his level allows, so selecting a row, the Train button and the Yes box have not been exercised live. The first real purchase should be watched.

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
- English client only: "Free", "Yes" and the confirmation text are matched as shown.

## What has been confirmed live, and what has not

Confirmed by the dry run of November 23, 2026:

1. Pressing X at Malorn Ashthorn opens the trainer window directly when he has nothing else for the wizard. When he also has a quest (seen at level 8, "The Buried Truth"), X opens a menu of two entries first, and the training entry's label reads empty.
2. The cost column reads "Free" for the wizard's own school.
3. Rows above the wizard's level read as greyed out.
4. `stats.school_id()` reads the wizard's school on this client build.
5. A learned spell disappears from the list (Ghoul and Dark Sprite were not listed).
6. The training point counter reads (2).

Not yet seen live, because no row was for sale:

- that a row the game will sell reads as not greyed;
- that the preview pane's label carries the selected spell's name;
- the Train button, the Yes box, and what the game shows after Yes, including whether anything is left open that `close_trainer` does not close.

A dry run at level 8 will show the first two. Only a real purchase can show the last.

## Live runs

**November 23, 2026, 00:50 local, dry run.** Started from Cyclops Lane about a minute after a fresh login, game window in front. The engine read the school (Death) and level (6) and started a visit for Ghoul, which answers point 5 above. The dorm button was clicked once and the zone did not change in 40 seconds, so the visit ended with "could not get to Ravenwood" and nothing else was touched; the engine detached cleanly after 48 seconds. The same button had taken the wizard home in ten of ten earlier uses that night. Whether the button was found, or something was open over the HUD after the login, was not recorded. Since then the trip home tries the Home key as well and records what it saw.

**November 23, 2026, 00:57 local, dry run.** Started from Cyclops Lane with the game in the background. Dorm button clicked, in the dorm 6 seconds later, out of the door into Ravenwood, teleport to the trainer's position from the zone file (the entity lookup by template name found nothing), prompt "Malorn Ashthorn", X, window open. Rows as read: Dream Shield, level 8, Free, greyed; Banshee, level 10, Free, greyed; Vampire, level 16, Free, greyed; training points 2. Ghoul was not listed, so the result was "not offered" and nothing was selected. Window closed, questing resumed, engine detached cleanly. 21 seconds from start to done. A friend request box that the player answered between the two runs is the likely reason the dorm button did nothing the first time.

**November 23, 2026, 14:01 local, dry run at level 8.** From Triton Avenue to Malorn Ashthorn in 20 seconds, prompt "Malorn Ashthorn", X. This time a menu came up, read as `["The Buried Truth", ""]`: a quest and an entry with no readable label. The choice then only accepted a label saying train or spell, so the menu was closed and the visit ended with "the trainer's menu has no training entry". Nothing was selected. The choice now also takes the single unlabelled entry next to labelled ones. The game client died 50 seconds later during ordinary questing on Triton Avenue (its log ends with an Electric Eel going aggressive), so the rerun is still to come.
