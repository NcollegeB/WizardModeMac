# Automatic deck updating

The engine can rebuild the wizard's deck whenever his spellbook changes. It is **off by default**, and when switched on it starts in **dry run**: it logs the deck it would build and changes nothing.

**Status: partly checked against the game.** The card chooser and the engine logic are covered by offline tests with a stand-in for the game (`python3 -m unittest discover -s Tests/EngineTests`, 60 tests). Three read-only probe runs on the live client on November 23, 2026 showed:

- Attaching and detaching is clean, and the wizard's level and school (Death, from the school id) read correctly.
- The trained spell list reads from memory (four spells) and so do the deck's contents (11 cards in four entries), so the watcher's memory layouts are right on this client build.
- With a friend-request message box on screen (00:51 and 00:54 local time) P did nothing and the interface did not change. The game ignores hotkeys while a box is up.
- With no box up and the game in the background (01:33), P opened the spellbook at once and it closed again cleanly. The runtime had Option stuck down at the time; it was released first, as the engine's watchdog does.
- The pinned DeckBuilder then clicked the Deck tab, and two seconds later the page had no window named `SpellList`. The game's own deck tutorial (`Scripts/Tutorials/Deck/TutorialDeck.lua` in Root.wad) still uses the names `SpellList`, `CardsInDeck` and `Cards_All`, opens straight to the deck page, waits for the page to arrive, and blocks clicks on that tab while it is up. So the feature no longer clicks the tab unless the spell list fails to appear by itself.

Still untried on the live client: reading the spell list from the deck page (pips, damage, copies) and every click that changes the deck. Run the read-only probe below before the first real use.

## What it builds

The engine fights with the default combat config, which each round plays the first of these it can: a blade, a trap, an attack on every enemy, an attack on one enemy, and a heal under 25% health. The deck feeds that order.

| Slot | Share of the deck | Most copies | Which card |
| --- | --- | --- | --- |
| Attack | 70% | as many as the deck allows | see the ranking rule |
| Blade | 10% | 2 | blades that boost the wizard's school, each different one before a second copy |
| Trap | 10% | 2 | traps that boost the wizard's school, same rule |
| Heal | 10% | 2 | the biggest heal the wizard can cast on himself |

A 15-card deck comes out as 11 attacks, 2 blades, 1 trap and 1 heal; a 20-card deck as 14, 2, 2 and 2. Whatever a slot cannot use goes to attacks, and a slot that attacks cannot fill stays empty: a deck is never padded with blades, traps or heals. Shields, minions, auras, polymorphs and anything marked as not usable in duels are left out. Treasure cards and item cards are never touched.

Attacks weigh this much because a duel is only won with them. On November 24, 2026 a 15-card deck ran out in a boss fight and left a hand of blades and traps. Combat also plays every blade and trap it holds before it attacks, so each extra one costs a round. (The first version of this table had 60% attacks and up to 3 blades and 3 heals.)

### Ranking rule for attacks

1. Strength of an attack is **average damage × accuracy**, and **× 1.5 if it hits every enemy**. The numbers are read from the card in the game, so a newer, higher-rank spell ranks above an older one because it hits harder, not because of its level.
2. Own-school attacks come first, strongest first. Each gets as many copies as the deck allows before the next one is used.
3. One attack slot in three is held for the strongest attack that costs **at most two pips**, so the opening rounds have something to cast.
4. Attacks from other schools only fill slots the wizard's own school cannot.

Example for a Death wizard who knows Dark Sprite (1 pip), Ghoul (2 pips) and Banshee (3 pips), four copies each allowed, in a deck with twelve attack slots: Banshee × 4, Ghoul × 4, Dark Sprite × 4. With six attack slots: Banshee × 4, Ghoul × 2.

A card counts as an attack, blade, trap or heal by the same tests the combat code applies to it in a duel, so the deck never carries a "blade" that combat would not play as one.

## When it runs

- The trained spell list is read from memory every ten seconds. Nothing is opened for that. A change queues a rebuild.
- Other engine code can queue one with `deck_update.request_rebuild("reason")`. Spell training calls this after a spell is learned.
- "Update deck now" in the app, or `--deck-now`, queues one even when automatic updating is off.
- Changing a deck setting queues one.
- If the spell list cannot be read from memory on some client build, a change of level queues the check instead.

A queued rebuild runs between two quest steps, when the wizard is free (no duel, dialogue or loading screen), no monster is within 1,500 units, and the spellbook is not already open. With questing switched off it runs from its own loop.

## What a rebuild does

1. Releases any modifier key stuck down in the runtime, presses P, and if the spellbook has not appeared after 2.5 seconds clicks the spellbook button instead. If it still is not open (a message box on screen blocks it), the rebuild is postponed. P opens the spellbook on its deck page; the rebuild waits up to five seconds for the spell list to arrive, clicks the Deck tab only if it does not, selects "all schools", and hands the open page to the pinned DeckBuilder.
2. Reads every known spell with its copies allowed and copies in the deck, and logs the plan as a `deck_plan` event.
3. Dry run stops here.
4. Otherwise it changes only cards whose count is wrong. DeckBuilder can only take out every copy of a card, so a card with too many copies comes out completely and the wanted number goes back in. Before every click it checks that the page is still open and no duel or dialogue has started.
5. How many cards a deck holds cannot be read, so the plan is made for the number of cards in the deck now, and then the next most wanted cards are added until one does not arrive. Set a deck size to skip that.
6. It reopens the page, reads the deck back, compares it with the plan and logs `deck_applied`.
7. It closes the spellbook. If the spellbook will not close, deck updates pause until "Update deck now" is pressed.

A duel that starts in the middle closes the page and the rebuild is finished afterwards. Being postponed is not a failure. Three real failures in a row pause deck updates.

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

## First live check

With no engine attached and the wizard standing somewhere safe:

```sh
Tools/DeimosRuntime/run-engine.sh Engine/probe_deck.py
Tools/DeimosRuntime/run-engine.sh Engine/probe_deck.py --apply
```

The second form then builds the planned deck once with the feature's own code and prints what changed. It only does so if the school is known, the cards counted on the deck page equal the deck in memory, and at least one attack was recognised.

It opens the deck page with the same code a rebuild uses, prints the spellbook's window tree, every spell as the chooser sees it (school, pips, damage, role, copies) and the deck it would build, and closes the page. It changes nothing. It refuses to attach if the game's own log ends in a crash report. Things to check in its output: that each spell has sensible pips and damage, and that the interface at the end is the same as at the start.

Then switch on "Update deck automatically" with dry run on and read the plan in the app. Only then switch dry run off.

## Pieces

| File | What it is |
| --- | --- |
| `Engine/deck_chooser.py` | Pure Python: known spells and a deck size in, a deck out. No game access. |
| `Engine/deck_update.py` | Triggers, settings, the rebuild, and a small `Game` class that holds every call into the client. |
| `Engine/probe_deck.py` | The read-only probe. |
| `Sources/WizardModeCore/DeckUpdate.swift`, `Sources/WizardModeMac/DeckPanel.swift` | Settings and status files, the Deck section, the terminal commands. |
| `Tests/EngineTests/`, `Tests/WizardModeCoreTests/DeckUpdateTests.swift` | Offline tests. |

`engine.py` has four added lines: the import, `deck_update.configure(...)` in `main`, `deck_update.step` in `guarded_auto_quest_solo`, and the idle loop task.

## Known gaps

- Equipping a different deck or new gear is not noticed by itself. Press "Update deck now".
- The default combat config plays every blade and trap in hand before the first attack, and heals only under 25% health when nothing else can be cast. The copy counts above were lowered for that reason on November 24, 2026; they have not been judged against real fights with a deck this feature built.
- A boost for every damage type is only trusted on a card of the wizard's own school or of Balance, because the damage-type text has not been checked on the live client.
- The memory layouts for the trained spell list come from an older client build. If they are wrong, the watcher notices that the list keeps changing while the deck page does not, and falls back to level changes.
