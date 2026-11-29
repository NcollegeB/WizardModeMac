# Smarter combat: a round planner with modes

Not in upstream Deimos. On by default. In the app, under Combat:
"Pick targets by enemy health" (off = stock Deimos combat exactly) and
"Combat style" (Balanced, Fast, Safe, Boss). From the terminal:
`--engine-set smartCombat=off` or `combatMode=fast|safe|boss|auto`; the engine
takes `--no-smart-combat` and `--combat-mode`. A mode change applies from the
next fight.

The reasoning, with the spell numbers read from the installed game, is in the
solo combat strategy doc linked from PR #4.

## What stock Deimos v3.14.1 does with the default config

* `@ enemy` is always the first enemy in the duel's member list.
* `any<damage>` casts the first matching card in hand, not the strongest and
  not one that would finish an enemy.
* Blades and traps fire whenever one is in hand, with no check of what is
  already hanging. Identical blades and traps do not stack, so repeat casts are
  wasted turns (the user saw the same trap go on one enemy three times, and a
  135-health minion trapped three times).
* Heals only under 25% and only when nothing above it is castable.

## How the planner decides (Engine/combat_brain.py)

Each round, after reading health, pips, everything hanging on every member and
the castable cards:

1. **Survival.** Heal when health is at or under the mode's heal line, unless an
   attack in hand can kill an enemy and health is above the critical line. Safe
   mode also shields when there is no heal.
2. **Lookahead.** Try every useful action (each attack on each enemy, area
   attacks, each trap on each enemy that does not already have it, an area trap
   that adds to at least one enemy, a blade that is not already up, or
   waiting), simulate the mode's rounds ahead (5 in Balanced), and score the
   sequence: expected damage (accuracy times damage,
   capped at the enemy's health), plus a bonus per kill, minus the damage each
   enemy still standing is assumed to deal (bosses double), with later rounds
   discounted. Blades and traps multiply, identical ones do not stack, and the
   next matching hit uses them up. A pip is gained every round, so a free trap
   can bank a pip for a bigger spell. A card cast leaves the hand for the rest
   of the lookahead; the card drawn in its place is unknown, so none is added.
3. **Ties** go to hitting, then to setting up, then to waiting. Hits prefer the
   weaker enemy and minions; traps prefer the enemy that will live longer.

### Groups of enemies

User, 2026-11-29: "BETTER COMBAT FOR GROUPS OF ENEMIES (AKA PRIO AOE IF
MULTIPLE ENEMIES)". An area attack is scored by what it does to every enemy
standing: each enemy's damage through its own traps and the caster's blades
(used up once for the whole cast), a kill bonus per enemy it kills, and the
threat of each one it removes. On top of that, with two or more enemies up:

* An area attack wins ties with a single hit, and near-ties too: within
  `AREA_SLACK` (10%) of the best single-target plan. A clearly better single
  hit (Ghoul killing a 150-health enemy outright) still goes first, and so does
  a blade or trap that sets the area attack up, since the lookahead already
  sees it multiplying every hit.
* Saving pips counts area attacks: the lookahead reaches the cheapest attack
  that kills an enemy outright, area ones included, so the short modes also
  wait for an area spell that wipes the group. A pip kept at the end of the
  lookahead is worth an area attack's damage on every enemy.
* The trap-holding rule counts an area attack as the bigger spell, and casts it
  through the traps at once when it is castable this round.
* Area traps (one cast, a trap on every enemy) are planned and cast through the
  stock `any<trap> @ enemy` line, aimed at an enemy they add to. Team blades
  are planned like any blade.
* A card that hits one chosen enemy and also splashes the team is planned as a
  single-target attack. The `any<damage & aoe> @ aoe` line turns such a card
  down (it needs a target), so planning it as an area attack cast nothing.
* An area card is planned only when the config has an `@ aoe` damage line.

What the research found, 2026-11-29: all 85 fights with two or more enemies
that day were single-target, because the wizard's deck held no area spell. The
game files list Death's first trainer area spell, Scarecrow, at level 50 (after
Wraith and the quest "Don't Fear the Reaper"). Stock Deimos's default config
puts `any<damage & aoe> @ aoe` ahead of every single-target damage line, so it
always casts an area attack when one is in hand, one enemy or several.

Kill checks use the lowest roll of ranged spells (Dark Sprite 65 of 65 to 105)
with a 5% margin, because gear damage, enemy resistance and criticals are not
read. Ranged spells are stored as one wrapper with five possible values, read
as one roll, not summed.

| Mode | Lookahead | Later round worth | Kill bonus | Threat per enemy | Heal under | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| Balanced (auto) | 5 | 85% | 80 | 40 | 40% | default |
| Fast | 2 | 75% | 80 | 30 | 30% | buffing must beat hitting by 15% |
| Safe | 2, 3 with boss | 85% | 150 | 80 | 55% | shields under 50%, avoids Feint |
| Boss | 3 | 95% | 120 | 40 | 40% | lets set-up pay off |

## How it steers Deimos (Engine/smart_combat.py)

The planner returns one action. The config's priority lines are walked as
usual: the line that can cast the planned card is pointed at the planned card
and target, lines that would cast something else are skipped. The default
config gains `any<heal> @ self` and `any<ward> @ self` (the mode decides when).
A player's own config is never changed, and the planner only plans actions that
config has an unconditional line for. Enchant, willcast, `enemy(2)`, named,
multi-target, aura and gambit/clear/echo/swap/req_met lines behave as upstream.
If the plan is "defer" (an attack's damage is unreadable) or any read fails, the
round is stock.

## Events

`combat_plan` once per hand state: mode, action, card, target, reason, the top
five options with scores, health, pips, and each enemy's health and trap count.
`combat_mode` when the mode changes. `smart_combat_unavailable` if the module
failed to load and stock combat ran.

## Tests

* `python3 -m unittest discover -s Tests/EngineTests`: planner tests, including
  both of the user's reported fights.
* With `loguru` and `lark` installed (a venv is enough) the same command also
  runs stand-in duels through the real pinned `SprintyCombat` and config parser
  (Windows-only modules stubbed), comparing stock and smart choices.

## Live check, 2026-11-23 (Firecat Alley, a level 7 Death wizard, Balanced mode)

Three fights ran from this branch with no errors, and the engine detached cleanly afterwards.
Confirmed reading correctly: enemy health, the wizard's pips, traps hanging on enemies
(the count went from 0 to 1 after Death Trap), and card damage through the ranged
wrapper (one Dark Sprite took a Fodder from 150 to 43).

| Fight | What it did |
| --- | --- |
| Rotting Fodder 150 | 1 pip: Death Trap (free, banks a pip); 2 pips: trapped Ghoul killed it |
| Rotting Fodder 150 | Dark Sprite, then Dark Sprite finished it at 43 |
| Bastilla Gravewynd 440 (boss) + Fire Elf Hunter 150 | killed the Hunter first in two Dark Sprites, then trap, Ghoul, trap on Bastilla; healed at 10%; **lost** |

The loss showed two gaps:

- A trapped Ghoul did only 113 to Bastilla (about 224 expected), so she likely resists Death. Enemy resistances are not read yet.
- She hit for about 190 a round while the threat guess was 40. Fixed after the test: the planner now
  records the biggest health drop between rounds in the fight, uses it as the threat when that is worse
  than the mode's guess, and heals as soon as health is under two such hits. The wizard also had no heal
  in hand at 20%; the deck needs heals (see the deck update work).

## Learning what enemies really take

Enemy school resistances are not read from memory (the per-school stat lists'
order and their offsets for monsters are unverified). Instead the planner learns
them: after each planned hit it compares the health the enemy actually lost with
the estimate (blades and traps included), and keeps a per-enemy-name, per-school
factor, blended 50/50 with what was known and clamped to 0.2 to 2.5. Misses and
kills teach nothing. The factor also absorbs the wizard's own gear boost. It lasts
for the life of the engine, so the second fight against the same kind of enemy
starts informed. Each update is logged as `combat_learned`.

## Potions in a duel (last resort)

The user's rule: drink only if the wizard would otherwise be one-shot. The planner
chooses "potion" when health is at or under the worst round of damage seen so far
in this fight, no heal card can be cast, the flask holds at least one full potion,
and the fight can't be won right now by killing the last enemy. The adapter clicks
the HUD potion button (`WorldView/windowHUD/btnPotions`, the same path Deimos uses
outside duels) at the start of the round. Drinking uses the turn. If the button
isn't visible or the flask doesn't go down within 2 seconds, the round falls back
to stock. Logged as `combat_potion`. Live on 2026-11-29 (01:50Z, round 6, 138 of 851
health) the button was not showing in the duel: the potion was planned, nothing was drunk,
and he lost. So a potion is planned only while the button shows and the flask holds one;
otherwise the planner goes on to its other ways of staying up (a heal card, a ward) or
fights on. `combat_plan` now logs `potions`, `potion_ready` and `heal_line` (whether the
combat config has a heal line the planner can cast a heal on). Still to confirm live: whether
the game offers potions in duels at all, and under which window.

## Not yet verified

Not confirmed yet: the school and size of hanging effects, accuracy, pip cost
(`pip_cost().spell_rank()`), and the heal-on-big-hits fix in a live fight. Not modelled
yet: enemy school resist and boost, enemy shields' schools when choosing which
school to hit with, critical hits, and discarding dead cards to draw better ones.
