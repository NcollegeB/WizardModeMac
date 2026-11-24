# Auto equip

Not in Deimos. When it is on, the engine keeps the wizard in the best gear he already owns: whenever the backpack's contents or his level change, it compares every hat, robe, pair of boots, wand, athame, amulet and ring he carries with what he wears, and puts on anything that is clearly better.

It is off by default and starts as a dry run that only reports what it would put on. In the app: **Wear the best gear in the backpack**, with **Dry run** under it. From a terminal: `--engine-start autoEquip=on` (dry run) or `autoEquip=on autoEquipDryRun=off`.

## What it will and will not do

- It only ever presses two things in the backpack: an item's row and the Equip button. It never buys, sells, trashes, feeds or sockets anything.
- It fills seven slots: hat, robe, boots, wand, athame, amulet, ring. Decks are left alone on purpose (each deck item holds its own cards, so swapping it would throw away the deck in use), and so are pets and mounts.
- An item is chosen only when the game's own requirements for it (level, school) are understood and met. A requirement of a kind the code does not know makes the item ineligible.
- The item being worn stays unless another one beats it by at least one point and two percent.
- Nothing is pressed during a duel, a dialogue or a loading screen, with a monster within 1500 units, or while you have the backpack open yourself.
- The row to select is found by the item's name; when no row carries it, nothing is pressed.
- After every press of Equip the worn items are read back from the client's memory. If the chosen item cannot be put on, the slot is put back to what was worn before, and the same plan is tried at most three times.

## Where the numbers come from

The running client only tells the engine *which* items the wizard has: a template id for each item worn (`WizardEquipmentBehavior`) and carried (`WizardInventoryBehavior`). What an item gives, which slot it goes in and who may wear it is read from the installed game's own data files (`Root.wad`: `TemplateManifest.xml` maps a template id to its file under `ObjectData/`), by `Engine/gear_data.py`. So a layout change in a new client build cannot turn into a wrong stat. What was read is kept in `run/gear-cache.json` and thrown away when `Root.wad` changes.

Checked against an item whose card is well known (Hades' Armor of Mortality: 479 health, 20% Death damage, 8% power pip chance, 83 critical, 4% pierce, 8% outgoing healing, 2% accuracy): percentages are stored as 100 + percent, everything else as shown.

To look at any item the way the engine sees it:

```sh
python3 Tools/GameData/gear.py --school Death --level 10 --health 700 "offset dagger" 4697
```

## How items are compared

`Engine/gear_chooser.py` gives every item one number in "health points": what its stats are worth to this wizard compared to plain extra health. One percent of the wizard's own maximum health is called a unit, so percent stats matter little to a new wizard and a lot later on.

| Stat | Worth |
| --- | --- |
| Health | 1 per point |
| Mana | 0.3 per point |
| Damage, own school or all schools | 1.5 units per percent (flat damage: 4 per point) |
| Resist, all schools | 1 unit per percent (one school: a seventh; flat resist: 2 per point) |
| Accuracy, own school or all | 1 unit per percent |
| Armor piercing, own school or all | 0.6 units per percent |
| Power pip chance | 0.6 units per percent |
| Incoming / outgoing healing | 0.3 / 0.2 units per percent |
| Critical rating, own school or all | 0.1 unit per point |
| Block rating, all schools | 0.08 unit per point (one school: a seventh) |
| Starting pip / power pip | 8 / 12 units each |
| Item cards | 0.3 units per copy, up to seven |
| Other schools' damage, accuracy, critical and pierce; energy; fishing luck | nothing |

Every comparison is written to the event log as a `gear_plan` event: each candidate per slot, its number, whether the wizard may wear it and why not.

## How it equips

With Questing on, the check runs between quest steps (`engine.guarded_auto_quest_solo`), so a backpack visit and a teleport never overlap; with Questing off it runs from a loop of its own. A visit presses B, clicks the slot's tab (`Tab_Hat` … `Tab_Ring`), finds the row that carries the item's name, selects it, presses `Equip_Item`, and closes the backpack with B. Window names are from the game's `GUI/InventorySpellbookPage.gui`; the rows are the windows the game's own equipment tutorial (`Scripts/Tutorials/Equipment/TutorialEquipment.lua`) calls `Item_1` … `Item_8`. When no row carries the item's name, nothing is pressed. Should the rows show no text at all, each row is tried in turn and memory decides which press was the right one; a row is then clicked midway between its `lockN` and `crownsN` markers.

## Files

| Path | What it is |
| --- | --- |
| `Engine/gear_data.py` | Reads items from the game's data files. No game needed. |
| `Engine/gear_chooser.py` | Requirements, the number for an item, the plan. Pure. |
| `Engine/auto_equip.py` | The engine step and `Game`, the only part that touches the client. |
| `Engine/probe_gear.py` | A look at the items in memory and at the backpack window; presses no Equip. |
| `Tools/GameData/gear.py` | Shows any item by id or name as the engine sees it. |
| `Tests/EngineTests/test_auto_equip.py` | Offline tests, including object files built in the game's format and, when the game is installed, its real files. |

Events: `gear_plan`, `auto_equip_would` (dry run), `auto_equip_start`, `gear_row`, `gear_equipped`, `gear_equip_failed`, `auto_equip_done`. The last plan and outcome are also kept in `run/auto-equip.json`.

## Not done

- Buying gear. The feature only uses what the wizard already owns.
- Deck items (a bigger deck at level 10 would be worth having; that belongs with the deck update feature).
- Set bonuses and socketed jewels are not counted.
