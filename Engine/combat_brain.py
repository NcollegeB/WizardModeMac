"""Combat planning for solo duels: what to cast this round, and on whom.

Pure logic with no game access, so it can be tested with plain python3. The
adapter in smart_combat.py reads the duel into the small records below, asks
plan_round() for one action, and steers the unmodified Deimos combat code to
cast it. Docs/Smart-Combat.md explains the reasoning.

The idea: every round, look a few rounds ahead and pick the action that deals
the most expected damage (accuracy times damage, capped at each enemy's
health), plus a bonus for each enemy killed, minus the damage each enemy still
standing is assumed to deal back, with earlier rounds counting more than later
ones. Cards are not used up in the lookahead, because decks hold copies and a
card is drawn every round. Blades and traps are simulated as Wizard101 applies them: they
multiply, identical copies do not stack, and the next matching hit uses them
up. So "buff or hit", "who to hit", "area or single" and "save pips for a big
spell" all fall out of one comparison instead of fixed rules. Healing and
shields are decided first, by health thresholds that depend on the mode.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Dict, FrozenSet, List, Optional, Sequence, Tuple

UNIVERSAL_SCHOOLS = {"", "all", "universal", "any", "none"}
TRAP_EFFECTS = {"modify_incoming_damage", "modify_incoming_damage_flat"}
BLADE_EFFECTS = {"modify_outgoing_damage", "modify_outgoing_damage_flat"}

# A kill only counts when the lowest roll clears the enemy's health by this factor.
# Enemy resistance, gear damage and criticals are not read, so leave a little room.
KILL_MARGIN = 1.05
ONE_SHOT_BONUS = 60.0   # extra worth of killing an enemy in one hit from full health
MAX_LOOKAHEAD = 5   # rounds (user, 2026-11-26: "expand the thinking to like 5 rounds"); enough to save from 0 pips for a 4-pip spell
# With two or more enemies standing, an area attack whose plan scores within this share of the
# best single-target hit is cast instead (user, 2026-11-29: "PRIO AOE IF MULTIPLE ENEMIES").
# A clearly better single hit, or a blade or trap that sets the area attack up, still goes first.
AREA_SLACK = 0.10


@dataclass(frozen=True)
class Mode:
    name: str
    depth: int             # rounds looked ahead
    boss_depth: int        # rounds looked ahead when a boss is in the fight
    gamma: float           # how much a round later is worth (1.0 = as much as now)
    kill_bonus: float      # extra value, in damage points, for each enemy killed
    act_margin: float      # a buff or a wait must beat hitting now by this factor
    heal_below: float      # heal at or under this share of max health...
    heal_critical: float   # ...and heal under this one even when a kill is on offer
    shield_below: float    # shield (if no heal in hand) under this share; 0 = never
    drain_value: float     # worth of 1 point healed by a draining attack, when hurt
    self_harm: float       # penalty per % of extra damage a spell puts on the caster (Feint)
    threat: float          # damage points each enemy left standing is assumed to cost per round


MODES: Dict[str, Mode] = {
    # Hit hard and early; short fights for farming and quest mobs.
    "fast": Mode("fast", depth=2, boss_depth=2, gamma=0.75, kill_bonus=80, act_margin=1.15,
                 heal_below=0.30, heal_critical=0.20, shield_below=0.0, drain_value=0.3, self_harm=0.0, threat=30),
    # The default: five rounds ahead (user, 2026-11-26: "expand the thinking to like 5 rounds").
    "auto": Mode("auto", depth=5, boss_depth=5, gamma=0.85, kill_bonus=80, act_margin=1.0,
                 heal_below=0.40, heal_critical=0.25, shield_below=0.0, drain_value=0.6, self_harm=0.0, threat=40),
    # Survive first: kill attackers quickly, heal and shield early, no self-harming traps.
    "safe": Mode("safe", depth=2, boss_depth=3, gamma=0.85, kill_bonus=150, act_margin=1.0,
                 heal_below=0.55, heal_critical=0.35, shield_below=0.50, drain_value=1.0, self_harm=2.0, threat=80),
    # Big single targets: look three rounds ahead and let set-up pay off; clear minions first.
    "boss": Mode("boss", depth=3, boss_depth=3, gamma=0.95, kill_bonus=120, act_margin=0.95,
                 heal_below=0.40, heal_critical=0.25, shield_below=0.0, drain_value=0.6, self_harm=0.0, threat=40),
}
DEFAULT_MODE = "auto"


def get_mode(name: Optional[str]) -> Mode:
    return MODES.get((name or DEFAULT_MODE).strip().lower(), MODES[DEFAULT_MODE])


@dataclass(frozen=True)
class Modifier:
    """A blade, trap, shield or weakness hanging on a duel member, or one a card would place."""
    template_id: Optional[int]
    effect: str            # effect type name, e.g. "modify_incoming_damage"
    param: int             # percent for the percentage kinds, points for the flat kinds
    school: str = ""       # "" or "All" for any school

    def signature(self) -> Tuple[str, int, str]:
        s = norm_school(self.school)
        return (self.effect, self.param, "" if s in UNIVERSAL_SCHOOLS else s)

    def same_as(self, other: "Modifier") -> bool:
        if self.template_id and other.template_id and self.template_id == other.template_id:
            return True
        return self.signature() == other.signature()


@dataclass
class Member:
    key: object
    name: str
    health: int
    max_health: int
    is_boss: bool = False
    modifiers: List[Modifier] = field(default_factory=list)
    pips: Optional[int] = None
    incoming: float = 0.0      # biggest drop in my health between two rounds this fight
    # Damage this enemy really takes per school, as a share of the estimate, learned from
    # earlier hits (resistance, weakness and my gear boost all show up here). 1.0 = as estimated.
    taken: Dict[str, float] = field(default_factory=dict)
    potions: float = 0.0       # full potions in the flask
    # The duel shows the potion button this round. On 2026-11-29 (01:50Z, round 6, 138 of 851
    # health) a potion was planned with the button hidden, nothing was drunk, and he lost.
    potion_ready: bool = True

    def taken_from(self, school: str) -> float:
        return self.taken.get(norm_school(school), 1.0)

    @property
    def alive(self) -> bool:
        return self.health > 0

    @property
    def health_share(self) -> float:
        return self.health / self.max_health if self.max_health > 0 else 1.0

    def traps(self) -> List[Modifier]:
        return [m for m in self.modifiers if m.effect in TRAP_EFFECTS and m.param > 0]

    def blades(self) -> List[Modifier]:
        return [m for m in self.modifiers if m.effect in BLADE_EFFECTS and m.param > 0]


@dataclass
class Card:
    key: object
    name: str
    kind: str                       # damage, trap, blade, ward, heal, buff, enchant, other
    damage: Optional[float] = None  # average immediate damage, None when unknown
    damage_low: Optional[float] = None
    school: str = ""
    aoe: bool = False
    pips: Optional[int] = None
    accuracy: float = 1.0
    drain: float = 0.0              # share of damage returned as health (Ghoul: 0.5)
    places: Optional[Modifier] = None      # what a trap/blade/ward hangs on its target
    self_mod: Optional[Modifier] = None    # what it also hangs on the caster (Feint's +30%)
    enchanted: bool = False
    ready: bool = True                     # castable this round (not greyed out)
    heal: Optional[float] = None           # health a heal gives its target, None when unknown
    self_damage: float = 0.0               # damage the card does to the caster himself


def margin_for_own_damage(me: "Member") -> float:
    """What else may hit him in the round he casts. Enemies can act before his spell
    resolves, so the worst drop in his health between two rounds this fight counts too."""
    return max(0.0, me.incoming)


def would_kill_me(card: Card, me: "Member") -> bool:
    """The user's rule (2026-11-26): before casting any card, check that it can't kill him.
    A card that hurts its caster is only cast while his health covers that damage plus the
    worst hit he has taken this fight. Every number comes from the card and his live health."""
    return card.self_damage > 0 and me.health <= card.self_damage + margin_for_own_damage(me)


def heal_gain(card: Card, me: "Member") -> Optional[float]:
    """Expected health a heal cast on himself gives back, after its own damage to him, and
    no more than he is missing. None when the heal's size is unknown."""
    if card.heal is None:
        return None
    after = min(float(me.max_health), me.health - card.self_damage + card.heal)
    return card.accuracy * (after - me.health)


@dataclass
class Plan:
    action: str                     # attack, aoe, trap, blade, ward, heal, potion, pass, defer
    card: Optional[Card] = None
    target: Optional[Member] = None
    reason: str = ""
    score: float = 0.0
    options: List[Tuple[str, float]] = field(default_factory=list)


def norm_school(school: Optional[str]) -> str:
    return (school or "").strip().lower()


def applies(mod: Modifier, school: str) -> bool:
    ms = norm_school(mod.school)
    return ms in UNIVERSAL_SCHOOLS or ms == norm_school(school)


def has_same(mods: Sequence[Modifier], mod: Optional[Modifier]) -> bool:
    return mod is not None and any(mod.same_as(m) for m in mods)


def living(foes: Sequence[Member]) -> List[Member]:
    return [f for f in foes if f.alive]


# ---- hit arithmetic -------------------------------------------------------

def _scale(base: float, school: str, mine: Sequence[Modifier], theirs: Sequence[Modifier]):
    """Damage after my blades and their traps/shields, and which of each it uses up."""
    dmg, flat = float(base), 0.0
    used_mine, used_theirs = [], []
    for mod in mine:
        if mod.effect in BLADE_EFFECTS and applies(mod, school):
            used_mine.append(mod)
            if mod.effect.endswith("_flat"):
                flat += mod.param
            else:
                dmg *= max(0.0, 1 + mod.param / 100.0)
    for mod in theirs:
        if mod.effect in TRAP_EFFECTS and applies(mod, school):
            used_theirs.append(mod)
            if mod.effect.endswith("_flat"):
                flat += mod.param
            else:
                dmg *= max(0.0, 1 + mod.param / 100.0)
    return max(0.0, dmg + flat), used_mine, used_theirs


def estimate_damage(card: Card, me: Member, foe: Member) -> Optional[float]:
    """Average damage of this card on this enemy with what is hanging now (before accuracy)."""
    if not card.damage:
        return None
    return _scale(card.damage, card.school, me.modifiers, foe.modifiers)[0] * foe.taken_from(card.school)


def kills(card: Card, me: Member, foe: Member) -> bool:
    if not card.damage:
        return False
    low = card.damage_low if card.damage_low else card.damage
    return _scale(low, card.school, me.modifiers, foe.modifiers)[0] * foe.taken_from(card.school) \
        >= foe.health * KILL_MARGIN


def _cost(card: Card) -> int:
    if card.pips is not None:
        return card.pips
    return 1 if card.kind == "damage" else 0


def _affordable(card: Card, pips: Optional[int]) -> bool:
    return pips is None or _cost(card) <= pips


def can_kill_now(cards: Sequence[Card], me: Member, foes: Sequence[Member], pips: Optional[int] = None) -> bool:
    return any(c.kind == "damage" and _affordable(c, pips) and kills(c, me, f)
               for c in cards for f in living(foes))


def learn_taken(old: Optional[float], expected: float, observed: float) -> Optional[float]:
    """Update an enemy's damage-taken factor after a hit landed.

    `expected` is the planner's average estimate for that hit (blades, traps and
    the old factor removed), `observed` the health it actually lost. A miss (no
    loss) teaches nothing. One hit can be a low or high roll, so it is blended
    with what was known, and kept within 0.2 to 2.5."""
    if expected <= 0 or observed <= 0:
        return old
    seen = max(0.2, min(2.5, observed / expected))
    return seen if old is None else round(0.5 * old + 0.5 * seen, 3)


# ---- the lookahead --------------------------------------------------------

@dataclass(frozen=True)
class _Foe:
    idx: int
    hp: float
    mods: Tuple[Modifier, ...]
    boss: bool = False
    taken: Tuple[Tuple[str, float], ...] = ()
    full: float = 0.0              # its health when the plan starts: a kill from there is a one-shot


@dataclass(frozen=True)
class _State:
    foes: Tuple[_Foe, ...]
    mine: Tuple[Modifier, ...]
    hand: Tuple[int, ...]          # indexes into the card list
    pips: int
    my_share: float
    threat: float = 0.0


def _actions(state: _State, cards: Sequence[Card], allowed: FrozenSet[str], root: bool = False):
    seen = set()
    alive = [f for f in state.foes if f.hp > 0]
    for pos, ci in enumerate(state.hand):
        card = cards[ci]
        if _cost(card) > state.pips or (root and not card.ready):
            continue
        sig = (card.name, card.enchanted)
        if sig in seen:
            continue            # copies in hand plan the same
        seen.add(sig)
        if card.kind == "damage" and card.damage:
            if card.aoe and "aoe" in allowed:
                yield ("aoe", pos, None)
            elif not card.aoe and "attack" in allowed:
                for f in alive:
                    yield ("attack", pos, f.idx)
        elif card.kind == "trap" and card.places and "trap" in allowed:
            open_foes = [f for f in alive if not has_same(f.mods, card.places)]
            if card.aoe:
                # An area trap lands on every enemy at once; it is aimed (and cast by the
                # config's `any<trap> @ enemy` line) at the first one it adds to.
                if open_foes:
                    yield ("trap", pos, open_foes[0].idx)
            else:
                for f in open_foes:
                    yield ("trap", pos, f.idx)
        elif card.kind == "blade" and card.places and "blade" in allowed and not has_same(state.mine, card.places):
            yield ("blade", pos, None)
    yield ("pass", None, None)


def _apply(state: _State, action, cards: Sequence[Card], mode: Mode):
    kind, pos, target = action
    card = cards[state.hand[pos]] if pos is not None else None
    # A card cast leaves the hand. The planner used to keep it, as if every copy were still
    # there: one Dark Sprite counted as a Dark Sprite every round, and three Sprites beat
    # saving for Banshee (user, 2026-11-26). The card drawn in its place is unknown, so
    # nothing is added.
    hand = state.hand if pos is None else state.hand[:pos] + state.hand[pos + 1:]
    pips = state.pips - (_cost(card) if card else 0) + 1      # a new pip each round
    foes, mine, value = list(state.foes), state.mine, 0.0

    if kind in ("attack", "aoe"):
        hit_ids = [f.idx for f in foes if f.hp > 0] if kind == "aoe" else [target]
        used_mine: List[Modifier] = []
        healed = 0.0
        for i, f in enumerate(foes):
            if f.idx not in hit_ids:
                continue
            factor = dict(f.taken).get(norm_school(card.school), 1.0)
            avg, um, ut = _scale(card.damage, card.school, mine, f.mods)
            avg *= factor
            low = _scale(card.damage_low or card.damage, card.school, mine, f.mods)[0] * factor
            if low >= f.hp * KILL_MARGIN:
                gain = f.hp * card.accuracy
                value += gain + mode.kill_bonus * card.accuracy
                if f.full > 0 and f.hp >= f.full - 0.5:
                    # A one-shot: the enemy goes down in one hit from its full health. Preferred
                    # over chipping it down in the same number of rounds (user, 2026-11-26: "I
                    # would rather it goes for one shots"; a trap then Ghoul over two Sprites).
                    value += ONE_SHOT_BONUS * card.accuracy
                new_hp = 0.0 if card.accuracy >= 0.5 else f.hp * (1 - card.accuracy)
            else:
                gain = min(f.hp, card.accuracy * avg)
                new_hp = f.hp - gain
                value += gain
            healed += gain * card.drain
            used_mine.extend(um)
            foes[i] = _Foe(f.idx, new_hp, tuple(m for m in f.mods if m not in ut), f.boss, f.taken, f.full)
        mine = tuple(m for m in mine if m not in used_mine)
        value += healed * mode.drain_value * (1 - state.my_share)
        # health an attack costs him counts against it the way health it drains counts for it
        value -= card.self_damage * card.accuracy * mode.drain_value * (1 - state.my_share)
    elif kind == "trap":
        for i, f in enumerate(foes):
            if f.idx == target or (card.aoe and f.hp > 0 and not has_same(f.mods, card.places)):
                foes[i] = _Foe(f.idx, f.hp, f.mods + (card.places,), f.boss, f.taken, f.full)
        if card.self_mod is not None:
            mine = mine + (card.self_mod,)
            if card.self_mod.effect in TRAP_EFFECTS and card.self_mod.param > 0:
                value -= mode.self_harm * card.self_mod.param
    elif kind == "blade":
        mine = mine + (card.places,)
    # every enemy still standing hits back this round; boss threat counts double
    value -= sum(state.threat * (2 if f.boss else 1) for f in foes if f.hp > 0)
    return _State(tuple(foes), mine, hand, pips, state.my_share, state.threat), value


def _best(state: _State, cards, mode: Mode, allowed, depth: int, memo) -> float:
    if all(f.hp <= 0 for f in state.foes):
        return 0.0
    if depth == 0:
        # Pips left at the end of the lookahead still buy damage later. Without this the
        # planner saw no point saving for Banshee (3 pips) over Ghoul (2) once the horizon
        # ended. Each pip is worth half the best damage per pip in hand, so it never beats
        # damage dealt now.
        return state.pips * memo.get("pip_worth", 0.0)
    key = (state, depth)
    if key in memo:
        return memo[key]
    best = -1e18
    for action in _actions(state, cards, allowed):
        nxt, value = _apply(state, action, cards, mode)
        best = max(best, value + mode.gamma * _best(nxt, cards, mode, allowed, depth - 1, memo))
    memo[key] = best
    return best


ALL_ACTIONS = frozenset({"attack", "aoe", "trap", "blade", "heal", "ward"})


def out_of_attacks(cards: Sequence[Card], deck_left: Optional[int]) -> bool:
    """No attack in hand and none left to draw: the fight can't be won, so leave it.
    Live fight, 2026-11-24: the deck was at 0 of 15 with only traps and blades in hand."""
    # An empty hand read is not evidence of an empty hand: the card count also reads 0 when the
    # window can't be found, so never flee on a hand that came back empty.
    return bool(cards) and deck_left == 0 and not any(c.kind == "damage" for c in cards)


def _free_cycle(cards: Sequence[Card], foes: Sequence[Member], alive: Sequence[Member]):
    """A 0-pip trap or blade to cast just to cycle the hand, with its target. Prefers a copy
    that is already in play (a duplicate), so nothing useful is spent."""
    free = [c for c in cards if _cost(c) == 0 and not c.aoe and c.kind in ("trap", "blade")]
    if not free or not alive:
        return None
    boss = next((f for f in alive if f.is_boss), None)
    target = boss or max(alive, key=lambda f: f.health)
    free.sort(key=lambda c: not (c.kind == "trap" and has_same(target.modifiers, c.places)))
    c = free[0]
    return (c, target) if c.kind == "trap" else (c, None)


MAX_ROUNDS_TO_SAVE = 6   # never wait longer than this for a bigger spell's pips


def _hold_traps_for(action, cards: Sequence[Card], me: Member, foes: Sequence[Member], pips: int, in_danger: bool,
                    threat: float = 0.0, low: bool = False):
    """The user's rule (2026-11-25): look at the health of the enemy about to be hit. If a
    cheap attack would use up the traps on it without killing it, while a bigger attack in
    hand kills it through those same traps (or gains more from them than the cheap hit is
    worth), hold the traps for the bigger one, for any
    school and any pip cost (a 6-pip spell too). How long it may wait is set by how long
    the wizard can last: the rounds until the bigger spell is affordable (a pip a round) must
    be fewer than the rounds of incoming damage his health can take, and at most
    MAX_ROUNDS_TO_SAVE. Returns (bigger card, target) when the planned hit should wait.
    The bigger card may be an area attack: it hits the trapped enemy too, through the same traps."""
    kind, pos, tgt = action
    if kind != "attack" or in_danger or tgt is None:
        return None
    card, target = cards[pos], foes[tgt]
    if kills(card, me, target):
        return None
    if low and card.drain > 0:
        return None   # user: with low health, an attack that heals (Ghoul) goes now
    traps = [m for m in target.traps() if applies(m, card.school)]
    if not traps:
        return None
    hit_per_round = max(me.incoming, threat, 1.0)
    can_last = int(me.health // hit_per_round) - 1          # rounds he can wait and still act
    for big in cards:
        if not (big.kind == "damage" and big.damage and big.damage > (card.damage or 0)):
            continue
        # Worth holding if the big hit kills through the traps, or if the traps add more on
        # the big hit than the cheap hit is worth: casting cheap now gives cheap*M + big later,
        # holding gives big*M later, so hold when big*(M-1) > cheap*M.
        mult = _scale(1.0, big.school, [], target.modifiers)[0]
        worth = big.damage * (mult - 1) > (card.damage or 0) * _scale(1.0, card.school, [], target.modifiers)[0]
        if not (kills(big, me, target) or worth):
            continue
        wait = max(0, _cost(big) - pips)
        if wait <= min(can_last, MAX_ROUNDS_TO_SAVE):
            return big, target
    return None


def _rounds_to_one_shot(cards: Sequence[Card], me: Member, foes: Sequence[Member], pips: int) -> Optional[int]:
    """Rounds of look-ahead needed to cast the cheapest attack whose lowest roll kills an
    enemy outright, counting the traps in hand (one of each kind) on it and the caster's
    blades; None when no attack can, or when one already can this round. An area attack
    counts too: it hits every enemy, so one it kills outright is a one-shot like any other."""
    traps = []
    for c in cards:
        if c.kind == "trap" and c.places is not None and all(not has_same([t], c.places) for t in traps):
            traps.append(c.places)
    best = None
    for c in cards:
        if not (c.kind == "damage" and (c.damage_low or c.damage)):
            continue
        for f in foes:
            mods = list(f.modifiers) + [t for t in traps if not has_same(f.modifiers, t)]
            low = _scale(c.damage_low or c.damage, c.school, me.modifiers, mods)[0] * f.taken_from(c.school)
            if low >= f.health * KILL_MARGIN:
                cost = _cost(c)
                if best is None or cost < best:
                    best = cost
    if best is None:
        return None
    return max(best - pips, 0) + 1   # traps (usually free) go on while the pips come in


def _quick_kill(cards: Sequence[Card], me: Member, foes: Sequence[Member], pips: int):
    """The action ("attack", card index, enemy index) or ("aoe", card index, None) of a ready
    attack whose two casts in a row (this round and next, at average damage and accuracy) kill
    an enemy, preferring the cheapest card, then one that hits every enemy when two or more
    stand, then the enemy with the least health; None if there is none."""
    best = None
    several = len(living(foes)) >= 2
    for ci, c in enumerate(cards):
        if not (c.ready and c.kind == "damage" and c.damage and _cost(c) <= pips):
            continue
        twice_affordable = 2 * _cost(c) <= pips + 1
        for fi, f in enumerate(foes):
            if not f.alive:
                continue
            first = estimate_damage(c, me, f) or 0.0
            plain = c.damage * f.taken_from(c.school)           # buffs are used up by the first
            if twice_affordable and c.accuracy * (first + plain) >= f.health * KILL_MARGIN:
                key = (_cost(c), not (c.aoe and several), f.health)
                if best is None or key < best[0]:
                    best = (key, ("aoe", ci, None) if c.aoe else ("attack", ci, fi))
    return best[1] if best else None


def _scored_cast(scored, cards: Sequence[Card], action):
    """The scored (total, action) that casts the same card (or a copy: copies in hand are
    scored once) the same way as `action`, or None when that cast was not open this round."""
    kind, pos, tgt = action
    for total, (k, p, t) in scored:
        if k == kind and t == tgt and p is not None and cards[p].name == cards[pos].name \
                and cards[p].enchanted == cards[pos].enchanted:
            return total, (k, p, t)
    return None


def plan_round(me: Member, foes: Sequence[Member], cards: Sequence[Card], mode: Mode = MODES[DEFAULT_MODE],
               allowed: FrozenSet[str] = ALL_ACTIONS) -> Plan:
    """The one action to take this round.

    `cards` is the whole hand. Cards with ready=False are greyed out this round (not enough
    pips yet); they are never cast now, but later rounds of the lookahead may use them, so
    the planner can hold a cheap hit and the traps already up for a bigger spell that becomes
    affordable in a round or two. Live team fight vs Lord Nightshade, 2026-11-25: with two
    Death Traps on a Field Guard and 1 pip, a Dark Sprite used both traps up for about 115
    because Banshee (3 pips) was not even considered."""
    alive = living(foes)
    if not alive:
        return Plan("defer", reason="no enemy standing")
    pips = me.pips
    if pips is None:   # unknown: anything castable now is affordable
        pips = max([_cost(c) for c in cards if c.ready] + [0])
    # a greyed card whose pip cost could not be read costs at least one more than we have
    cards = [c if c.ready or c.pips is not None else replace(c, pips=pips + 1) for c in cards]
    # A card that could kill him with its own damage is never cast, and is not planned with.
    hand = [c for c in cards if not would_kill_me(c, me)]
    cards = [c for c in hand if c.ready]   # what can be cast this round

    # 1. Survival first
    share = me.health_share
    heals = [c for c in cards if c.kind == "heal" and _affordable(c, pips)]
    # The heal that gives back the most health (after any damage it does to him) goes first.
    heals.sort(key=lambda c: (-(heal_gain(c, me) if heal_gain(c, me) is not None else float("-inf")), _cost(c)))
    # One more round like the worst so far would leave too little: heal now, whatever the share.
    in_danger = me.incoming > 0 and me.health <= 2 * me.incoming
    if heals and "heal" in allowed and (share <= mode.heal_below or in_danger):
        if share < mode.heal_critical or in_danger or not can_kill_now(cards, me, foes, pips):
            why = (f"health {me.health} is under two of the hits taken ({me.incoming:.0f})" if in_danger
                   else f"health {share:.0%}, heal line {mode.heal_below:.0%}")
            return Plan("heal", heals[0], me, reason=why)
    # A heal that hurts him first can only be cast while he can take that damage. If that is
    # all he holds, and after one more round like the worst so far he would need a heal but
    # could no longer cast this one, cast it now.
    if heals and "heal" in allowed and me.incoming > 0 and all(c.self_damage > 0 for c in heals):
        later = replace(me, health=int(me.health - me.incoming))
        needs_heal_then = later.health_share <= mode.heal_below or later.health <= 2 * me.incoming
        best = heals[0]
        gain = heal_gain(best, me)
        if needs_heal_then and would_kill_me(best, later) and (gain is None or gain > 0):
            return Plan("heal", best, me, reason=f"last round {best.name} can be cast safely "
                                                 f"(health {me.health}, its own damage {best.self_damage:.0f}, "
                                                 f"worst hit {me.incoming:.0f})")
    # A potion is the last resort (the user's rule): only when the worst round so far would
    # kill the wizard outright, no heal card can be cast, and the fight can't simply be won now.
    # Never with the potion button hidden: then the other ways of staying up are planned.
    one_shot = me.incoming > 0 and me.health <= me.incoming
    if one_shot and me.potions >= 1 and me.potion_ready and not (heals and "heal" in allowed):
        last_one_dies = len(alive) == 1 and can_kill_now(cards, me, alive, pips)
        if not last_one_dies:
            return Plan("potion", None, me,
                        reason=f"health {me.health} would not survive another {me.incoming:.0f}-point round")
    if (not heals and "ward" in allowed and mode.shield_below > 0 and share <= mode.shield_below
            and not can_kill_now(cards, me, foes, pips)):
        for c in cards:
            if c.kind == "ward" and _affordable(c, pips) and not has_same(me.modifiers, c.places):
                return Plan("ward", c, me, reason=f"health {share:.0%} and no heal in hand")

    # 2. Damage plan
    # An area attack is only planned as one when the config has an `@ aoe` damage line; without
    # one it is left out entirely, so no pips are saved and no traps held for it.
    plannable = [c for c in hand if c.kind in ("damage", "trap", "blade")
                 and not (c.kind == "damage" and c.aoe and "aoe" not in allowed)]
    if any(c.kind == "damage" and not c.damage for c in plannable):
        return Plan("defer", reason="an attack's damage is unreadable; stock choice")
    if not plannable:
        return Plan("defer", reason="nothing to plan with")
    state = _State(
        foes=tuple(_Foe(i, float(f.health) if f.alive else 0.0, tuple(f.modifiers), f.is_boss,
                   tuple(sorted(f.taken.items())), float(f.health) if f.alive else 0.0) for i, f in enumerate(foes)),
        mine=tuple(me.modifiers), hand=tuple(range(len(plannable))), pips=pips, my_share=share,
        # each enemy's hit back: the mode's guess, or what this fight has shown if that is worse
        threat=max(mode.threat, me.incoming / max(1, len(alive))))
    depth = mode.boss_depth if any(f.is_boss for f in alive) else mode.depth
    # Look far enough ahead to reach the cheapest attack that one-shots an enemy (with the
    # traps in hand set on it while the pips come in, a pip a round), so saving for it is
    # weighed against spending the pips now. User, 2026-11-26: with 1 pip vs a 200-health
    # Buried Fear, a Dark Sprite now was picked over Death Trap then Banshee, which kills
    # it; "save until a spell is one-shottable", not for the biggest one. With no such
    # spell, the usual look-ahead picks what kills soonest.
    reach = _rounds_to_one_shot(plannable, me, alive, pips)
    if reach is not None:
        depth = max(depth, min(reach, MAX_LOOKAHEAD))
    memo: dict = {}
    several = len(alive) >= 2
    # An area attack's worth per pip counts every enemy it hits, so a pip kept for it is worth more.
    per_pip = [c.accuracy * c.damage * dict(state.foes[0].taken).get(norm_school(c.school), 1.0) / _cost(c)
               * (len(alive) if c.aoe else 1)
               for c in plannable if c.kind == "damage" and c.damage and _cost(c) > 0]
    memo["pip_worth"] = 0.5 * max(per_pip) if per_pip else 0.0
    scored = []
    for action in _actions(state, plannable, allowed, root=True):
        nxt, value = _apply(state, action, plannable, mode)
        total = value + mode.gamma * _best(nxt, plannable, mode, allowed, depth - 1, memo)
        scored.append((total, action))
    def finisher(f: _Foe) -> float:
        """The lowest roll of the hardest-hitting attack in hand castable by next round, on this
        enemy (an area attack hits it too)."""
        return max([(c.damage_low or c.damage or 0) * dict(f.taken).get(norm_school(c.school), 1.0)
                    for c in plannable if c.kind == "damage" and _cost(c) <= pips + 1] + [0.0])

    def order(item):
        total, (kind, _pos, tgt) = item
        hp = state.foes[tgt].hp if tgt is not None else 0.0
        boss = foes[tgt].is_boss if tgt is not None else False
        # Equal totals: hit before setting up, set up before waiting. Hits go to the
        # weaker enemy and minions first; traps go to the enemy that will live longer,
        # since a trap on an enemy about to die anyway is wasted past the lookahead.
        # With two or more enemies standing an area attack goes before a single hit.
        rank = {"attack": 3, "aoe": 4 if several else 3, "trap": 2, "blade": 2}.get(kind, 0)
        doomed = [state.foes[tgt]] if tgt is not None else []
        if kind == "trap" and plannable[_pos].aoe:
            doomed = [f for f in state.foes if f.hp > 0 and not has_same(f.mods, plannable[_pos].places)]
        if kind == "trap" and doomed and all(f.hp <= finisher(f) for f in doomed):
            rank = -1   # a trap on an enemy the next hit kills anyway is a wasted turn; wait instead
        lean = (-hp, not boss) if rank >= 3 else (hp, boss)
        return (round(total, 1), rank) + lean
    scored.sort(key=order, reverse=True)
    best_total, best = scored[0]
    hits = [(t, a) for t, a in scored if a[0] in ("attack", "aoe")]
    if best[0] not in ("attack", "aoe") and hits and hits[0][0] * mode.act_margin >= best_total:
        best_total, best = hits[0]          # ties and near-ties go to hitting now
    areas = [(t, a) for t, a in scored if a[0] == "aoe"]
    if several and best[0] == "attack" and areas and areas[0][0] >= best_total - AREA_SLACK * abs(best_total):
        # User (2026-11-29): "PRIO AOE IF MULTIPLE ENEMIES". The look-ahead already scores an
        # area attack by what it does to every enemy; near-ties with a single hit go to it.
        best_total, best = areas[0]

    def label(a):
        kind, pos, tgt = a
        name = plannable[pos].name if pos is not None else ""
        who = foes[tgt].name if tgt is not None else ""
        return " ".join(x for x in (kind, name, "->" if who else "", who) if x)

    kind, pos, tgt = best
    if share <= mode.heal_below and best[0] not in ("attack", "aoe"):
        # user (2026-11-25): with low health and no heal to cast, an attack that heals
        # (Ghoul and other drains, any school) beats waiting
        drains = [(t, a) for t, a in scored if a[0] == "attack" and plannable[a[1]].drain > 0]
        if drains:
            best_total, best = drains[0]
            kind, pos, tgt = best
    if kind == "pass":
        # Waiting is only worth it when it kills sooner. (A trap or blade that sets up a
        # one-shot is not waiting: the look-ahead already weighed it.) If a hit cast now and the same hit
        # next round kill the target anyway, hit now: the wait costs a round of damage taken
        # (live, 2026-11-25: Rotting Fodder 150 took three rounds after a pass where two
        # Dark Sprites win in two).
        quick = _quick_kill(plannable, me, foes, pips)
        found = _scored_cast(scored, plannable, quick) if quick is not None else None
        if found is not None:
            best_total, best = found
            kind, pos, tgt = best
    held = _hold_traps_for(best, plannable, me, foes, pips, in_danger,
                           threat=state.threat * len(alive), low=share <= mode.heal_below)
    if held is not None:
        bigger, target = held
        big_pos = plannable.index(bigger)
        now = _scored_cast(scored, plannable, ("aoe", big_pos, None) if bigger.aoe else ("attack", big_pos, tgt)) \
            if bigger.ready and _cost(bigger) <= pips else None
        keep = [(t, a) for t, a in scored
                if not (a[0] == "attack" and a[2] == tgt) and a[0] != "aoe"]
        if now is not None:
            # the bigger spell can be cast this round: cast it through the traps now
            best_total, best = now
            kind, pos, tgt = best
        elif keep:
            best_total, best = keep[0]
            kind, pos, tgt = best
            if kind == "pass":
                return Plan("pass", None, None,
                            reason=f"keeping the traps on {target.name} for {bigger.name}, which kills it",
                            score=round(best_total, 1), options=[(label(a), round(t, 1)) for t, a in scored[:5]])
    if kind == "pass" and not any(c.kind == "damage" for c in plannable):
        # Passing keeps a clogged hand clogged: no card leaves it, so none is drawn. Live
        # fight vs Lord Nightshade, 2026-11-24: a hand of Death Traps already in play passed
        # ten rounds while three Banshees sat in the deck, and the wizard lost. A free (0-pip)
        # trap or blade cast again does no harm, keeps every pip, and makes room for a draw.
        cycle = _free_cycle(plannable, foes, alive)
        if cycle is not None:
            c, who = cycle
            return Plan(c.kind, c, who, reason="nothing useful to cast; recasting a free card to draw a new one",
                        score=round(best_total, 1), options=[(label(a), round(t, 1)) for t, a in scored[:5]])
    card = plannable[pos] if pos is not None else None
    target = foes[tgt] if tgt is not None else (me if kind == "blade" else None)
    reason = f"best plan, looking {depth} rounds ahead"
    if kind == "attack" and card is not None and kills(card, me, target):
        reason = "finishes this enemy"
    return Plan(kind, card, target, reason=reason, score=round(best_total, 1),
                options=[(label(a), round(t, 1)) for t, a in scored[:5]])
