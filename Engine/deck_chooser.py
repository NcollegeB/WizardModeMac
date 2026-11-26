"""Choose a deck from the spells a wizard knows.

Pure Python with no game access, so it runs and is tested on any machine. The engine
side (deck_update.py) reads the spells from the game and applies the result with the
pinned DeckBuilder; this file only decides which cards belong in the deck.

The engine fights with Deimos's default combat config, which every round plays the first
of these it can: a blade on the wizard, a trap on the enemy, an attack that hits every
enemy, an attack on one enemy, and a heal once health is under 25%. The deck is built to
feed that order:

    slot     share of the deck   most copies
    attack   60%                 as many as the deck allows
    blade    15%                 3
    trap     15%                 3
    heal     10%                 2

Whatever a slot cannot use (no blade known yet, say) goes to attacks, and a slot that
attacks cannot fill stays empty: a deck is never padded with blades, traps or heals.
Attacks weigh this much because a duel is only won with them. On 2026-11-24 a 15-card
deck ran out in a boss fight and left a hand of blades and traps; and since combat plays
every blade and trap it holds before it attacks, each extra one also costs a round.

How attacks are ranked. Strength is average damage x accuracy, and x 1.5 if the spell
hits every enemy. Own-school attacks come first, strongest first, each with as many
copies as the deck allows before the next one is used. One attack slot in three is held
for the strongest attack costing at most two pips, so the opening rounds have something
to cast. Attacks from other schools only fill slots the wizard's own school cannot.

Outclassed attacks go last. An attack whose strength is under 40% of the wizard's
strongest is one he has outgrown (Dark Sprite, 85, next to Banshee, 275). It comes after
every copy of the stronger attacks, so it is the first to fall out when the deck is
full, but it is not dropped to leave slots empty: for one day they were dropped, the
deck shrank to ten cards, and in the next boss fight the wizard passed five of fifteen
rounds holding cards he had no pips for, which a one-pip attack would have filled. The
measure is damage per cast, not per pip: per pip Dark Sprite (85) beats Ghoul (80), yet
Ghoul is the card worth a round.

Classification of a card (attack, blade, trap, heal) follows the same tests the combat
code applies to the card in a duel (sprinty_combat.is_req_satisfied), so a card is
counted as a blade here exactly when combat would play it as one.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

SCHOOLS = ("Fire", "Ice", "Storm", "Myth", "Life", "Death", "Balance")

# Names as in wizwalker's SpellEffects and EffectTarget enums.
DAMAGE_EFFECTS = frozenset({
    "damage", "damage_no_crit", "damage_over_time", "damage_per_total_pip_power", "deferred_damage",
    "instant_kill", "divide_damage", "steal_health", "max_health_damage",
})
HEAL_EFFECTS = frozenset({"heal", "heal_by_ward", "heal_over_time", "heal_percent", "max_health_heal"})
OUTGOING_DAMAGE = frozenset({"modify_outgoing_damage", "modify_outgoing_damage_flat"})
INCOMING_DAMAGE = frozenset({"modify_incoming_damage", "modify_incoming_damage_flat"})
ALLY_TARGETS = frozenset({
    "friendly_minion", "friendly_single", "friendly_single_not_me", "friendly_team",
    "friendly_team_all_at_once", "multi_target_friendly", "self",
})
ENEMY_TARGETS = frozenset({
    "at_least_one_enemy", "enemy_single", "enemy_team", "enemy_team_all_at_once", "multi_target_enemy",
    "preselected_enemy_single",
})
AREA_TARGETS = frozenset({"enemy_team", "enemy_team_all_at_once"})
CASTABLE_ON_SELF = frozenset({"self", "friendly_single", "friendly_team", "friendly_team_all_at_once"})
ANY_DAMAGE_TYPE = frozenset({"", "all", "any", "none", "invalid", "universal"})

SHARES = {"attack": 0.60, "blade": 0.15, "trap": 0.15, "heal": 0.10}
MOST_COPIES = {"blade": 3, "trap": 3, "heal": 2}
OUTCLASSED_BELOW = 0.40  # of the strongest own-school attack's strength
ROLE_ORDER = ("attack", "blade", "trap", "heal")
AREA_BONUS = 1.5
OPENER_MAX_PIPS = 2
OPENER_EVERY = 3  # every third attack slot is an opener


@dataclass(frozen=True)
class Effect:
    """One spell effect. `mode` is "one" for a plain effect, "all" for a list whose parts all
    happen, and "random" for a list of which one happens (a damage range is stored that way)."""
    kind: str = ""
    target: str = ""
    param: int = 0
    rounds: int = 0
    damage_type: str = ""
    mode: str = "one"
    parts: tuple = ()


@dataclass
class Card:
    name: str
    school: str = ""
    pips: int | None = None
    accuracy: int | None = None
    effects: tuple = ()
    max_copies: int = 0
    current_copies: int = 0
    usable_in_duels: bool = True
    treasure: bool = False
    shadow_pips: int = 0
    addable: bool = True  # False when the deck page shows the card greyed out
    kind: str = ""  # the game's own type name, only shown in logs
    notes: str = ""  # raw readings the chooser does not use, only shown in logs

    def to_json(self, school):
        """For the event log: what was read and how this chooser sees the card for a wizard of `school`."""
        return {"name": self.name, "school": self.school, "pips": self.pips, "accuracy": self.accuracy,
                "max": self.max_copies, "inDeck": self.current_copies, "kind": self.kind,
                "role": role_of(self, school) or "", "damage": round(damage_of(self.effects), 1),
                "strength": round(strength(self), 1), "area": hits_every_enemy(self.effects),
                "effects": [f"{e.kind}@{e.target} {e.param}" + (f" for {e.rounds} rounds" if e.rounds else "")
                            + (f" [{e.damage_type}]" if e.damage_type else "") for e in list(_leaves(self.effects))[:8]],
                "notes": self.notes}


def _leaves(effects):
    for effect in effects:
        if effect.mode == "one":
            yield effect
        else:
            yield from _leaves(effect.parts)


def _total(effects, value):
    """Add up `value(leaf)` over a tree of effects, averaging over the choices of a random list."""
    total = 0.0
    for effect in effects:
        if effect.mode == "one":
            total += value(effect)
        elif effect.mode == "random":
            choices = [_total((part,), value) for part in effect.parts]
            choices = [c for c in choices if c > 0]
            total += sum(choices) / len(choices) if choices else 0.0
        else:
            total += _total(effect.parts, value)
    return total


def _is_damage(effect):
    return effect.kind in DAMAGE_EFFECTS and effect.target in ENEMY_TARGETS and effect.param > 0


def _is_heal(effect):
    return effect.kind in HEAL_EFFECTS and effect.target in ALLY_TARGETS and effect.param > 0


def damage_of(effects) -> float:
    return _total(effects, lambda e: float(e.param) if _is_damage(e) else 0.0)


def heal_of(effects) -> float:
    """Health a cast on the wizard gives back. A heal that cannot target the caster is worth nothing here."""
    return _total(effects, lambda e: float(e.param) if _is_heal(e) and e.target in CASTABLE_ON_SELF else 0.0)


def self_damage_of(effects) -> float:
    """Damage a cast does to the caster himself (Sacrifice hurts him before it heals)."""
    return _total(effects, lambda e: float(e.param) if e.kind in DAMAGE_EFFECTS and e.target == "self" and e.param > 0 else 0.0)


def _accuracy(card) -> float:
    return (card.accuracy if card.accuracy is not None and 0 < card.accuracy <= 100 else 100) / 100.0


def heal_value(card) -> float:
    """Expected health a heal gives him, after the damage it does to him."""
    return (heal_of(card.effects) - self_damage_of(card.effects)) * _accuracy(card)


def hits_every_enemy(effects) -> bool:
    """Same test as combat's `any<damage & aoe>`: area damage and no single-target damage."""
    hits = [e for e in _leaves(effects) if _is_damage(e)]
    return bool(hits) and all(e.target in AREA_TARGETS for e in hits)


def _boosts_school(effect, card, school) -> bool:
    kind = effect.damage_type.strip().lower()
    if kind == school.lower():
        return True
    # A boost for every damage type, or one whose type could not be read: trust it only
    # on a card of the wizard's own school or of Balance, whose blades are for everyone.
    return kind in ANY_DAMAGE_TYPE and card.school in (school, "Balance")


def blade_of(card, school) -> float:
    """Damage boost of a blade (a charm on the caster's side that lasts until used), else 0."""
    return max((float(e.param) for e in _leaves(card.effects)
                if e.kind in OUTGOING_DAMAGE and e.target in ALLY_TARGETS and e.param > 0 and e.rounds == 0
                and _boosts_school(e, card, school)), default=0.0)


def trap_of(card, school) -> float:
    """Damage boost of a trap (a ward on the enemy that lasts until used), else 0."""
    return max((float(e.param) for e in _leaves(card.effects)
                if e.kind in INCOMING_DAMAGE and e.target in ENEMY_TARGETS and e.param > 0 and e.rounds == 0
                and _boosts_school(e, card, school)), default=0.0)


def strength(card) -> float:
    """Expected damage of an attack, less any damage it does to the caster."""
    hit = damage_of(card.effects) * (AREA_BONUS if hits_every_enemy(card.effects) else 1.0)
    return (hit - self_damage_of(card.effects)) * _accuracy(card)


def role_of(card, school):
    """"attack", "blade", "trap", "heal", or None for a card this chooser leaves out."""
    if card.treasure or not card.usable_in_duels or card.shadow_pips > 0 or card.max_copies <= 0:
        return None
    if damage_of(card.effects) > 0:
        return "attack"
    if blade_of(card, school) > 0:
        return "blade"
    if trap_of(card, school) > 0:
        return "trap"
    if heal_of(card.effects) > self_damage_of(card.effects):
        # A heal that hurts him first still belongs here when it gives back more than it costs:
        # combat casts it only while his health can take its own damage (combat_brain.would_kill_me).
        return "heal"
    return None


def guess_school(cards) -> str:
    """The school with the most copies allowed among the wizard's attacks. Used only when the game
    does not say which school the wizard is."""
    weight = Counter()
    for card in cards:
        if card.school in SCHOOLS and not card.treasure and damage_of(card.effects) > 0:
            weight[card.school] += max(card.max_copies, 1)
    return max(sorted(weight), key=lambda s: weight[s]) if weight else ""


def _copies(cards):
    return {card.name: card.max_copies for card in cards}


def _attack_order(cards, school):
    by_strength = sorted(cards, key=lambda c: (-strength(c), -(c.pips or 0), c.name))
    own = [c for c in by_strength if c.school == school]
    others = [c for c in by_strength if c.school != school]
    openers = [c for c in own if c.pips is not None and c.pips <= OPENER_MAX_PIPS]
    left = _copies(cards)

    def take(group):
        for card in group:
            if left[card.name] > 0:
                left[card.name] -= 1
                return card.name
        return None

    picks = []
    while True:
        name = take(openers) if len(picks) % OPENER_EVERY == OPENER_EVERY - 1 else None
        name = name or take(own)
        if name is None:
            break
        picks.append(name)
    while (name := take(others)) is not None:
        picks.append(name)
    return picks


def outclassed(cards, school):
    """Names of the attacks the wizard has outgrown: under 40% of his strongest own-school attack."""
    best = max((strength(card) for card in cards if card.school == school), default=0.0)
    return {card.name for card in cards if strength(card) < OUTCLASSED_BELOW * best}


def _attacks_strong_then_filler(cards, school):
    """The attack order with outclassed attacks moved to the end, strongest first. They fill
    what the stronger attacks leave free and are the first to go when the deck is full."""
    weak = outclassed(cards, school)
    return (_attack_order([card for card in cards if card.name not in weak], school)
            + _attack_order([card for card in cards if card.name in weak], school))


def _round_robin(cards, value, most):
    """Different blades stack and two of the same do not, so each distinct one goes in before
    any second copy."""
    ranked = sorted(cards, key=lambda c: (-value(c), c.name))
    left = _copies(cards)
    picks = []
    while len(picks) < most:
        took = False
        for card in ranked:
            if left[card.name] > 0 and len(picks) < most:
                left[card.name] -= 1
                picks.append(card.name)
                took = True
        if not took:
            break
    return picks


def pick_order(cards, school, keep=()):
    """Every card worth having, one entry per copy, most wanted first.

    The first N entries are the deck for a deck of N cards, whatever N is: each prefix
    keeps close to the slot shares at the top of this file.
    """
    keep = set(keep)
    by_role = {role: [] for role in ROLE_ORDER}
    for card in cards:
        role = None if card.name in keep else role_of(card, school)
        if role:
            by_role[role].append(card)
    queues = {
        "attack": _attacks_strong_then_filler(by_role["attack"], school),
        "blade": _round_robin(by_role["blade"], lambda c: blade_of(c, school), MOST_COPIES["blade"]),
        "trap": _round_robin(by_role["trap"], lambda c: trap_of(c, school), MOST_COPIES["trap"]),
        # Different heals before second copies: one he can cast at any health, and one that
        # gives more but hurts him first, beat two of either.
        "heal": _round_robin(by_role["heal"], heal_value, MOST_COPIES["heal"]),
    }
    taken = Counter()
    order = []
    while True:
        open_roles = [role for role in ROLE_ORDER if taken[role] < len(queues[role])]
        if not open_roles:
            return order
        slot = len(order) + 1
        # The slot most behind its share is filled next; ties go to the earlier role.
        role = max(open_roles, key=lambda r: (round(SHARES[r] * slot - taken[r], 9), -ROLE_ORDER.index(r)))
        order.append(queues[role][taken[role]])
        taken[role] += 1


@dataclass
class Plan:
    school: str
    capacity: int
    target: dict            # card name -> copies wanted, kept cards included
    changes: list           # [{"card", "have", "want"}] for cards whose count must change
    next_picks: list        # what would be added next if the deck turned out to hold more
    kept: dict = field(default_factory=dict)

    @property
    def changed(self) -> bool:
        return bool(self.changes)

    def to_json(self):
        return {"school": self.school, "deckSize": self.capacity, "deck": self.target, "changes": self.changes,
                "nextIfRoom": self.next_picks, "kept": self.kept}


def plan_deck(cards, school, capacity, keep=()) -> Plan:
    """The deck for `capacity` cards, and what has to change to get there.

    Cards named in `keep` are frozen: they stay at the number of copies they have now and
    take up room. Only cards in `cards` are ever counted or changed, so treasure cards and
    item cards, which the spell list does not show, are left alone.
    """
    keep = {name for name in keep}
    kept = {c.name: c.current_copies for c in cards if c.name in keep and c.current_copies > 0}
    room = max(0, capacity - sum(kept.values()))
    order = pick_order(cards, school, keep)
    target = dict(Counter(order[:room]))
    changes = []
    for card in sorted(cards, key=lambda c: c.name):
        if card.name in keep:
            continue
        want = target.get(card.name, 0)
        if want != card.current_copies:
            changes.append({"card": card.name, "have": card.current_copies, "want": want})
    target.update(kept)
    return Plan(school=school, capacity=capacity, target=target, changes=changes, next_picks=order[room:room + 8], kept=kept)


def describe(plan: Plan) -> str:
    """One line a person can read, used in the event log and the app."""
    deck = ", ".join(f"{count} x {name}" for name, count in sorted(plan.target.items(), key=lambda item: (-item[1], item[0])))
    if not plan.changes:
        return f"Deck already matches ({plan.capacity} cards): {deck or 'empty'}"
    moves = ", ".join(f"{c['card']} {c['have']} to {c['want']}" for c in plan.changes)
    return f"Deck for {plan.capacity} cards: {deck or 'empty'}. Changes: {moves}"
