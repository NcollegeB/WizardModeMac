# Automatic deck updating

The engine can rebuild the wizard's deck whenever his spellbook changes. It is **off by default**, and when switched on it starts in **dry run**: it logs the deck it would build and changes nothing.

**Status: the deck build works on the live game; the automatic trigger has not run there yet.**

On November 24, 2026 (12:04 local time, client build r814545) `Engine/probe_deck.py --apply` rebuilt a level 10 Death wizard's deck in the background in 36 seconds, with the same code the engine uses:

| | Pixie | Death Trap | Dream Shield | Dark Sprite | Ghoul | Banshee | Attacks |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Before | 3 | 3 | 3 | 2 | 3 | 0 | 5 of 14 |
| After | 2 | 2 | 0 | 3 | 3 | 3 | 9 of 13 |

Every count came out as planned. A separate read-only run afterwards showed the same deck on the deck page and in the deck the game keeps in memory. The game stayed up, the spellbook closed, and Wizard101 was never the front window.

What that run and the read-only runs before it established:

- Attaching and detaching is clean; level and school (from the school id) read correctly.
- The trained spell list and the deck's contents read from memory, so the watcher's memory layouts are right.
- With a message box on screen (a friend request) the game ignores P and nothing changes. The rebuild treats that as something in the way and tries again later. The engine's popup loop now declines such requests.
- P opens the spellbook on its deck page in under a second. The Deck tab is not clicked unless the spell list fails to appear, which is how the game's own deck tutorial (`Scripts/Tutorials/Deck/TutorialDeck.lua` in Root.wad) does it.
- The deck page of build r814545 differs from the pinned wizwalker: see "Newer client builds" below.
- Each spell's pips, accuracy, effects and copies read correctly: Dark Sprite 65 to 105, Ghoul steals 160, Banshee 245 to 305, Death Trap +40% Death on one enemy, Pixie heals 400.
- Taking every copy of a card out, adding cards one click at a time, and reading the result back all work.

Not yet run on the live game: the trigger inside the engine (the memory watcher noticing a new spell and `step` running between quest steps), filling a deck with free slots, a spell list of more than six spells (a second page), and a wizard with a blade. All of these are covered offline by `python3 -m unittest discover -s Tests/EngineTests` (66 tests) against a stand-in for the game.

## What it builds

The engine fights with the default combat config, which each round plays the first of these it can: a blade, a trap, an attack on every enemy, an attack on one enemy, and a heal under 25% health. The deck feeds that order.

| Slot | Share of the deck | Most copies | Which card |
| --- | --- | --- | --- |
| Attack | 60% | as many as the deck allows | see the ranking rule |
| Blade | 15% | 3 | blades that boost the wizard's school, each different one before a second copy |
| Trap | 15% | 3 | traps that boost the wizard's school, same rule |
| Heal | 10% | 2 | heals ranked by the health they give after any damage they do to the caster, each different one before a second copy |

Whatever a slot cannot use goes to attacks, and a slot that attacks cannot fill stays empty: a deck is never padded with blades, traps or heals, so with few spells known it is smaller than the deck allows. Shields, minions, auras and polymorphs are left out. Treasure cards and item cards are never touched.

Attacks weigh this much because a duel is only won with them. On November 24, 2026 a deck of 3 Pixie, 3 Death Trap, 3 Dream Shield, 2 Dark Sprite and 3 Ghoul ran out in a boss fight and left a hand of traps and shields. Combat also plays every blade and trap it holds before it attacks, so each extra one costs a round. (The numbers were set with the owner over that day: more attacks first, then more blades, then a third trap. A trap costs no pips, so it is something to cast in a round spent saving pips for a big attack, and each one is used up by the next hit.)

### Ranking rule for attacks

1. Strength of an attack is **average damage × accuracy**, and **× 1.5 if it hits every enemy**. The numbers are read from the card in the game, so a newer, higher-rank spell ranks above an older one because it hits harder, not because of its level.
2. Own-school attacks come first, strongest first. Each gets as many copies as the deck allows before the next one is used.
3. One attack slot in three is held for the strongest attack that costs **at most two pips**, so the opening rounds have something to cast.
4. **Outclassed attacks go last.** An attack whose strength is under 40% of the wizard's strongest is one he has outgrown. It comes after every copy of the stronger attacks, so it fills what they leave free and is the first to fall out when the deck is full. It is not dropped to leave slots empty.
5. Attacks from other schools come after all of those, and the same 40% line orders them.

"Outclassed" is judged per cast, not per pip. Per pip Dark Sprite (85) beats Ghoul (80 per pip), yet Ghoul (160) is the card worth a round next to Banshee (275).

Why they are not dropped: for an hour on November 24, 2026 they were. The deck went from 13 cards to 10 (Banshee × 3, Ghoul × 3, Death Trap × 2, Pixie × 2), and in the next boss fight, 15 rounds long, the wizard passed 5 rounds holding cards he had no pips for and cast one Banshee. A one-pip attack is exactly what fills such a round.

Example for a Death wizard who knows Dark Sprite, Ghoul, Banshee, Death Trap and Pixie, three copies each allowed: Banshee × 3, Ghoul × 3, Dark Sprite × 3, Death Trap × 3, Pixie × 2. Fourteen cards. Once he learns Deathblade, three of those join.

**Cards that hurt the caster.** Some spells damage the wizard as part of the cast, such as a heal that takes 250 from him before it heals 700. Their own damage is read from the card and counted against them: an attack's strength is its damage less what it costs him, and a heal's value is the health it gives less what it costs him. They are kept when they still come out ahead. In a duel, combat never casts a card whose own damage, plus the worst hit he has taken in that fight, could defeat him; otherwise it competes with the other cards on what it gives. With two different heals the deck takes one of each, so one can be cast at any health.

A card counts as an attack, blade, trap or heal by the same tests the combat code applies to it in a duel, so the deck never carries a "blade" that combat would not play as one.

## When it runs

- The trained spell list is read from memory every ten seconds. Nothing is opened for that. A change queues a rebuild.
- Other engine code can queue one with `deck_update.request_rebuild("reason")`. Spell training calls this after a spell is learned.
- Auto equip calls it after it puts on a different deck, so a roomier deck gets filled. It never starts while another side task (auto equip, spell training) has `state["side_task"]` set.
- "Update deck now" in the app, or `--deck-now`, queues one even when automatic updating is off.
- Changing a deck setting queues one.
- If the spell list cannot be read from memory on some client build, a change of level queues the check instead.

A queued rebuild runs between two quest steps, when the wizard is free (no duel, dialogue or loading screen), no monster is within 1,500 units, and the spellbook is not already open. With questing switched off it runs from its own loop.

## What a rebuild does

1. Releases any modifier key stuck down in the runtime, presses P, and if the spellbook has not appeared after 2.5 seconds clicks the spellbook button instead. If it still is not open (a message box on screen blocks it), the rebuild is postponed. P opens the spellbook on its deck page; the rebuild waits up to five seconds for the spell list to arrive, clicks the Deck tab only if it does not, selects "all schools", and hands the open page to the pinned DeckBuilder.
2. Reads every known spell with its copies allowed and copies in the deck, and logs the plan as a `deck_plan` event.
3. Dry run stops here.
4. Otherwise it changes only cards whose count is wrong. DeckBuilder can only take out every copy of a card, so a card with too many copies comes out completely and the wanted number goes back in. Cards go in one click at a time and each click is checked. Before every click it checks that the page is still open and no duel or dialogue has started.
5. How many cards a deck holds cannot be read, so the plan is made for the number of cards in the deck now, and then the next most wanted cards are added until one does not arrive. Set a deck size to skip that.
6. It reopens the page, reads the deck back, compares it with the plan and logs `deck_applied`.
7. It closes the spellbook. If the spellbook will not close, deck updates pause until "Update deck now" is pressed.

A duel that starts in the middle closes the page and the rebuild is finished afterwards. Being postponed is not a failure. Three real failures in a row pause deck updates.

## Copying a deck for auto equip

`deck_update.copy_into_worn_deck(client, {"Ghoul": 3, ...})` makes the deck now worn hold exactly the given cards, as far as each card's limit on the deck page allows. Auto equip uses it when the old deck's cards did not arrive in a deck it just put on (normally the game copies them itself; see [Auto-Equip.md](Auto-Equip.md#decks)). It opens the deck page, removes and adds with the same checked clicks a rebuild uses (`_apply`, without topping the deck up), reads the deck back, closes the page and logs `deck_copied`. It works whether deck updates are on or off, refuses while a rebuild runs, and raises `Interrupted` when a duel or dialogue starts.

## Settings

In the app, under **Deck**: "Update deck automatically", "Dry run: only log the deck it would build", "Keep these cards", and "Update deck now". From a terminal:

```sh
WizardModeMac --deck-set auto=on dryRun=on
WizardModeMac --deck-set keep="Death Shield,Ghoul" school=Death deckSize=20
WizardModeMac --deck-now
WizardModeMac --deck-status
```

`keep` names cards that are never removed or added; use the names shown in the logged plan. `school` is only needed if the plan shows the wrong school. `deckSize=0` means "find out by filling".

Files in `~/Library/Application Support/WizardModeMac/run`: `deck.json` (settings, written by the app), `deck-status.json` (state and last result, written by the engine), `deck-state.json` (what the deck was last built for). Events in `events.jsonl`: `deck_settings`, `deck_update_start`, `deck_plan`, `deck_applied`, `deck_update_postponed`, `deck_update_failed`, `deck_page_stuck`, `deck_watch_unreliable`.

## Checking it by hand

With no engine attached and the wizard standing somewhere safe:

```sh
Tools/DeimosRuntime/run-engine.sh Engine/probe_deck.py
Tools/DeimosRuntime/run-engine.sh Engine/probe_deck.py --apply
Tools/DeimosRuntime/run-engine.sh Engine/probe_deck.py --explore
```

The first form opens the deck page with the same code a rebuild uses, prints every spell as the chooser sees it (school, pips, damage, effects, role, copies) and the deck it would build, and closes the page. It changes nothing. It refuses to attach while an engine is attached or if the game's own log ends in a crash report.

`--apply` then builds the planned deck once and prints what changed. It only does so if the school is known, the cards counted on the deck page equal the deck in memory, and at least one attack was recognised.

`--explore` also prints the spellbook's window tree and the raw memory of the deck page's lists.

## Newer client builds

The pinned DeckBuilder is used unchanged. `Engine/deck_adapter.py` patches what moved in the client, and only when the running client really has the newer layout. On build r814545:

- The list of known spells is `AllPageSpellList` or `SchoolPageSpellList` (whichever is visible), no longer `SpellList`.
- A list control keeps its entries at +0x300 instead of +0x280, and the fields after them moved by the same 0x80.
- A spell-list entry is 0x78 bytes instead of 0xA8. Spell, copies allowed and copies in the deck are where they were; "can be added" moved from +0xA0 to +0x70.
- The used end of a list is stored next to its start, so the deck's cards are counted from that. The pinned code reads to the end of the reserved memory and then hovers over the deck's slots to count; nothing is hovered now.
- The spell template's "for duels against monsters" flag reads false for ordinary spells, so it is logged and not used.

The layout is detected from the data: it is the one whose first spell entry points at a real spell. If a later build moves things again, the rebuild fails with "not laid out in a way this adapter knows" before anything is clicked; run the probe with `--explore` and add a line to `LAYOUTS`.

## Pieces

| File | What it is |
| --- | --- |
| `Engine/deck_chooser.py` | Pure Python: known spells and a deck size in, a deck out. No game access. |
| `Engine/deck_update.py` | Triggers, settings, the rebuild, and a small `Game` class that holds every call into the client. |
| `Engine/deck_adapter.py` | The deck page layout of newer client builds, patched onto the pinned classes. |
| `Engine/probe_deck.py` | The read-only probe, with `--apply` to build the deck once and `--explore` to print layouts. |
| `Sources/WizardModeCore/DeckUpdate.swift`, `Sources/WizardModeMac/DeckPanel.swift` | Settings and status files, the Deck section, the terminal commands. |
| `Tests/EngineTests/`, `Tests/WizardModeCoreTests/DeckUpdateTests.swift` | Offline tests. |

`engine.py` has four small additions: the import, `deck_update.configure(...)` in `main`, `deck_update.step` in `guarded_auto_quest_solo`, and `deck_idle_loop` added to `LOOPS`.

## Known gaps

- The automatic trigger inside the engine has not run on the live game yet (see the status at the top).
- Equipping a different deck or new gear is not noticed by itself. Press "Update deck now".
- A deck is not filled to the brim: with few spells known it can be smaller than the deck allows (13 cards in the run above), because it is never padded with blades, traps or heals.
- The default combat config plays every blade and trap in hand before the first attack, and heals only under 25% health when nothing else can be cast. The copy counts above were lowered for that reason on November 24, 2026; they have not been judged against real fights with a deck this feature built.
- A boost whose damage type reads as "every type" is only trusted on a card of the wizard's own school or of Balance. School-specific types read correctly on the live client ("Death", "Life", "Myth"); a universal one has not been seen there yet.
- A spell list longer than six spells needs the list's page start written into the client (the pinned DeckBuilder does this). The place it is written was found from the live layout and reads 0 on the first page, but a second page has not been tried.
- Spells meant only for player duels are not filtered out: the flag the pinned code reads for that is wrong on this build.
