# Auto equip

Not in Deimos. When it is on, the engine keeps the wizard in the best gear he already owns: whenever the backpack's contents or his level change, it compares every hat, robe, pair of boots, wand, athame, amulet and ring he carries with what he wears, and puts on anything that is clearly better.

It is off by default and starts as a dry run that only reports what it would put on. In the app: **Wear the best gear in the backpack**, with **Dry run** under it. From a terminal: `--engine-start autoEquip=on` (dry run) or `autoEquip=on autoEquipDryRun=off`.

## What it will and will not do

- It only ever presses two things in the backpack: an item's row and the Equip button. It never buys, sells, trashes, feeds or sockets anything.
- It fills seven gear slots (hat, robe, boots, wand, athame, amulet, ring) and the deck. Decks are compared and swapped their own way, so that his cards are never lost; see [Decks](#decks). Pets and mounts are left alone.
- An item is chosen only when the game's own requirements for it (level, school) are understood and met. A requirement of a kind the code does not know makes the item ineligible.
- The item being worn stays unless another one gives more damage, or the same damage and at least one point and two percent more of everything else.
- Nothing is pressed during a duel, a dialogue or a loading screen, with a monster within 1500 units, or while you have the backpack open yourself.
- The row to select is found by the item's name; when no row carries it, nothing is pressed.
- After every press of Equip the worn items are read back from the client's memory. If the chosen item cannot be put on, the slot is put back to what was worn before, and the same plan is tried at most three times.
- A row marked as worn (the fist icon) is never pressed, because Equip on it would take that item off.

## Knowing for sure that something went up

Before and after every swap the wizard's own totals are read from the game (what the character sheet shows): health, mana, and for his school damage, flat damage, accuracy, pierce and critical, plus resist, flat resist and block averaged over the seven schools, and power pip chance. Both sets are saved with the swap (`gear_stats` event: `before`, `after`, `damageBefore`, `damageAfter`, and the changes in words, such as "Health 702 → 737"), and the totals around the whole visit go into `auto_equip_done`, the note under the toggle and `run/auto-equip.json`.

The totals are then rated with the same exchange rates as the items:

- more damage afterwards: the swap stays, whatever else moved; less damage: it is undone;
- with the damage unchanged, worth more afterwards: the swap stays;
- worth less: the old item goes back on (or the new one comes off an empty slot), and that item is not offered again in this run;
- nothing moved although the item's stats said something should (the game is given six seconds): treated the same way, as "no gain";
- nothing moved and nothing was expected to (an item that only gives a starting pip): the swap stays;
- the totals cannot be read: the swap stays, on the strength of the memory check alone, and the event says "unread".

## Where the numbers come from

The running client only tells the engine *which* items the wizard has: a template id for each item worn (`WizardEquipmentBehavior`) and carried (`WizardInventoryBehavior`). What an item gives, which slot it goes in and who may wear it is read from the installed game's own data files (`Root.wad`: `TemplateManifest.xml` maps a template id to its file under `ObjectData/`), by `Engine/gear_data.py`. So a layout change in a new client build cannot turn into a wrong stat. What was read is kept in `run/gear-cache.json` and thrown away when `Root.wad` changes.

Checked on 2026-11-24 (r814545) against what the game itself shows when the pointer rests on an item in the backpack, for 22 of Wizard's items: the game shows one more than the file stores (a stored 34 is "+35 Max Health", a stored 1 is "+2" flat damage), and percentages are stored 100 higher still (a stored 104 is "+5%" accuracy). The game's Equip button was greyed out for exactly the four items the chooser calls ineligible (other schools' gear) and for none of the others.

To look at any item the way the engine sees it:

```sh
python3 Tools/GameData/gear.py --school Death --level 10 --health 700 "offset dagger" 4697
```

## How items are compared

**Damage comes first, always** (the user, 2026-11-24: "damage should go over health for sure"). For each slot the item that gives the wizard the most damage wins: damage percent and flat damage for his own school or for all schools. Only between items that give the same damage does everything else decide.

For that, `Engine/gear_chooser.py` gives every item one number in "health points": what its stats are worth to this wizard compared to plain extra health. One percent of the wizard's own maximum health is called a unit, so percent stats matter little to a new wizard and a lot later on. The same rates weigh damage percent against flat damage when two items give different kinds of damage.

| Stat | Worth |
| --- | --- |
| Health | 1 per point |
| Mana | 0.3 per point |
| Damage, own school or all schools | 3 units per percent |
| Flat damage, own school or all schools | 15 per point, at any level |
| Resist, all schools | 1 unit per percent (one school: a seventh) |
| Flat resist, all schools | 6 per point (one school: a seventh) |
| Accuracy, own school or all | 1 unit per percent |
| Armor piercing, own school or all | 0.6 units per percent |
| Power pip chance | 0.6 units per percent |
| Incoming / outgoing healing | 0.3 / 0.2 units per percent (outgoing: 1 unit for a Life wizard) |
| Critical rating, own school or all | 0.1 unit per point |
| Block rating, all schools | 0.08 unit per point (one school: a seventh) |
| Starting pip / power pip | 8 / 12 units each |
| Item cards | 0.2 per copy, at most 0.8: next to nothing. An item that only gives a card goes into an otherwise empty slot and never replaces anything |
| Other schools' damage, accuracy, critical and pierce; energy; fishing luck | nothing |

The user's own test case: of Wizard's hats, Helm of Nightmares (+3 Death damage, +3% Death resist) wins over Sapphyra's Studded Helm (+35 health), and of his robes Martyr's Raiment (+2 Death damage) wins over Onyx Studded Cloak (+44 health).

Every comparison is written to the event log as a `gear_plan` event: each candidate per slot, its number, whether the wizard may wear it and why not.

## Decks

Asked for on 2026-11-25 ("with dmg first for deck weight"). A deck is compared with the one he wears in this order, and the first difference decides:

1. damage, as for all gear (few decks give any);
2. card room: how many cards the deck holds, then how many copies of a spell of his own school, then how many copies of any other spell;
3. treasure card slots;
4. everything else, as one number, with the same margin as other gear.

A deck he may not use (level, school) is never chosen, nor one that limits how many pips a spell may cost (13 decks in the game do, none in Wizard City). A deck whose own school is another school's is read as allowing his spells only the copies it allows other spells. With no deck worn, any deck he may use goes on.

The card limits come from the game's files: a deck item carries a `BasicDeckBehavior` whose properties are `m_maxSpells`, `m_schoolMaxInstances`, `m_genericMaxInstances`, `m_maxTreasureCards`, `m_schoolMaxRank`, `m_genericMaxRank`, `m_primarySchoolName`, `m_defaultDeck` and `m_maxArchmasteryPoints`. The files store only hashes of the names; the names were found by matching those hashes (`string_id(type) + djb2(name)`, the same function that gives `m_objectName` its known hash) against the property names in the game client. Wizard's Starter Deck holds 14 cards, 3 copies of any spell, 5 treasure cards; the Novice Death Deck (level 10, Death only, sold in the Shopping District) holds 20, 3 and 8.

### Keeping his cards

Every deck item keeps its own cards, so the old deck never loses anything. What matters is that the new deck is not empty when he goes into his next duel:

1. Before the swap, the cards in the deck he wears are read from memory (the deck's `SpellData` list: template id and copies).
2. When the new deck is empty, the game itself asks "Would you like to copy the spells from your old deck to your empty deck?" (title "Equipping Empty Deck", `GUI2.lang` 416 and 417). That is answered Yes. Any other box after Equip is answered No and logged.
3. Afterwards the new deck's cards are read from memory. Every card of the old deck must be in it, as many copies as the new deck allows (a Life spell in a Death wizard's deck counts as another school's spell; a deck that cannot hold them all must be full of them).
4. If they are not there (the new deck was not empty, or the question did not come), the backpack is closed and the deck update copies them through the deck page (`deck_update.copy_into_worn_deck`: the same add, remove and read-back steps it uses for its own rebuilds, without topping the deck up). The template ids are turned into the names the deck page uses through the game's files (82556199 is Ghoul).
5. If that fails three times, or is not possible, the old deck goes back on, its cards are checked, and the new deck is not offered again. A copy cut short by a duel goes on at the next look, also after an engine restart (`run/auto-equip-deck.json`).
6. Finally the deck update is asked to look again; when it is switched on, it fills the extra room with the best cards for the bigger deck.

Events: `gear_box` (the question and the answer), `gear_deck_copied` (by "the game" or "the deck page", with the cards), `gear_deck_restored`; the deck update adds `deck_copied`.

## How it equips

With Questing on, the check runs between quest steps (`engine.guarded_auto_quest_solo`), so a backpack visit and a teleport never overlap; with Questing off it runs from a loop of its own. A visit presses B, clicks the slot's tab (`Tab_Hat` … `Tab_Ring`), finds the row that carries the item's name, selects it, presses `Equip_Item` (never when the game shows it greyed out), and closes the backpack with B. Window names are from the game's `GUI/InventorySpellbookPage.gui`; the rows are the eight windows the game's own equipment tutorial (`Scripts/Tutorials/Equipment/TutorialEquipment.lua`) calls `Item_1` … `Item_8`.

Seen live on 2026-11-24 (`Engine/probe_gear.py`): a row's text is the item's name, an unused row has no text, the `fist` window inside a row is visible when that item is worn, and the worn item is listed first on its slot's tab. A tab with one page of items hides the page number and leaves the old text in it. Two copies of an item show the same name; the worn copy carries the mark and memory tells the others apart. Should the rows ever show no text at all, each row is tried in turn and memory decides which press was the right one; a row is then clicked midway between its `lockN` and `crownsN` markers.

In memory, an item's template id is the low half of the 64-bit number at offset 96 (the high half read 2304 for every item).

## Files

| Path | What it is |
| --- | --- |
| `Engine/gear_data.py` | Reads items from the game's data files. No game needed. |
| `Engine/gear_chooser.py` | Requirements, the number for an item, the plan. Pure. |
| `Engine/auto_equip.py` | The engine step and `Game`, the only part that touches the client. |
| `Engine/probe_gear.py` | A look at the items in memory and at the backpack window; presses no Equip. |
| `Tools/GameData/gear.py` | Shows any item by id or name as the engine sees it. |
| `Tests/EngineTests/test_auto_equip.py` | Offline tests, including object files built in the game's format and, when the game is installed, its real files. |

Events: `gear_plan`, `auto_equip_would` (dry run), `auto_equip_start`, `gear_row`, `gear_stats`, `gear_equipped`, `gear_undone`, `gear_equip_failed`, `auto_equip_done`. The last plan and outcome are also kept in `run/auto-equip.json`.

## Live runs

**2026-11-24 20:06Z, a look (`Engine/probe_gear.py`).** Wizard (Death, level 10, 702 health) in the Shopping District. 64 items read from memory; the backpack opened with B and closed again; rows, tabs, the worn mark and the item cards were recorded; nothing worn changed. He wore a hat, boots, a ring, a wand and a deck, and no robe, athame or amulet.

**2026-11-24 20:36Z, the first real run** (engine from this branch, Questing off, a dry run first and then live through the control file). The dry run inside the game's runtime gave exactly the plan worked out on the Mac from the look. Live, the visit took 14 seconds: B, then for each slot its tab, the named row and Equip, one press each, then B.

| Slot | Put on | In place of | What the game's totals did |
| --- | --- | --- | --- |
| Hat | Helm of Nightmares | Martyr's Hat | Death flat damage 2 → 5, resist 0.3% → 0.4% |
| Robe | Martyr's Raiment | nothing | Death flat damage 5 → 7 |
| Athame | Sturdy Blade | nothing | Health 702 → 722 |
| Ring | Simple Opal Ring | Flawed Opal Band | Health 722 → 732 |

Every swap was confirmed in memory and judged "better" from the totals, with the measured gain equal to the expected one (46, 30, 20, 10 points). The engine then reported "Best gear is already on", stopped on its stop file and detached cleanly; the game's log had no fault. The totals read before the run (accuracy 5%, Death flat damage 2, resist 0.3%) match what he wore, which also confirms that the game shows one more than the files store and that resist on these items is a percentage.

**2026-11-24 20:46Z, a second pass** with this branch brought up to date with the base (spell training, deck update and the new window merged in) and item cards at their tiny weight: the Choker of Ferocity (a Troll card, no stats) went into the empty amulet slot with one press, the totals check read "same" as expected for an item with no stats, the next look reported "Best gear is already on", and the engine detached cleanly.

## Not done

- Buying gear. The feature only uses what the wizard already owns.
- Treasure cards in the old deck's side deck stay with the old deck; only the main deck's spells are copied.
- Deck swaps are tested offline only so far: Wizard owns one deck. A live test needs a second one in the backpack, for example the Novice Death Deck from the Shopping District.
- Set bonuses and socketed jewels are not counted.
