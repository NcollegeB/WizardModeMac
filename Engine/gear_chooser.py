"""Which of the wizard's own items to wear. Pure: no game, no files.

Damage comes first, always (the user, 2026-11-24: "damage should go over health for sure").
For each slot the eligible item that gives the wizard the most damage wins: damage percent
and flat damage for his own school or for all schools. Only between items that give the same
damage does everything else decide, as one number in "health points": what an item's stats
are worth to this wizard compared to plain extra health. The item being worn stays unless
another one gives more damage, or the same damage and clearly more of the rest.

The exchange rates (one percent of the wizard's health is called a "unit" below):
- health: 1 point each; mana: 0.3 each;
- damage for the wizard's school, or for all schools: 3 units per percent (this is also what
  weighs damage percent against flat damage when two items give different kinds);
- flat damage 15 each and flat resistance 6 each, at any level (a typical hit is about a
  fifth of the wizard's health, so one point of flat damage is as much damage as 500/health
  percent, which at 3 units per percent is always 15 points; likewise for hits taken);
- resistance to all schools: 1 unit per percent; to one school: a seventh of that;
- accuracy (own school or all): 1 unit per percent; armor piercing 0.6; power pip chance 0.6;
- incoming healing 0.3 and outgoing healing 0.2 units per percent (outgoing healing: 1 unit
  for a Life wizard, who heals);
- critical rating (own school or all) 0.1 unit per point, block 0.08 (one school: a seventh);
- a starting pip is worth 8 units and a starting power pip 12;
- an item card is worth 0.2 points per copy, next to nothing (the user, 2026-11-24: item
  cards are out "unless its the only thing I have"): an item that gives only a card goes
  into an otherwise empty slot and never replaces anything;
- stats for other schools, energy, fishing luck and the like count for nothing.
Tying the percent stats to the wizard's own health keeps the comparison sensible at any
level: 3% damage matters little next to +60 health at level 5 and a lot at level 60.

An item is only ever chosen when the game's own requirements for it (level, school) are
understood and met. A requirement of a kind this module does not know makes the item
ineligible; it is never guessed at.

Decks (the user, 2026-11-25: "with dmg first for deck weight") are compared in this order:
1. damage, as for any gear;
2. card room: how many cards the deck holds, then how many copies of a spell of the wizard's
   own school it allows, then how many copies of any other spell;
3. treasure card slots;
4. everything else, as the one number above, with the same margin.
A deck that limits how many pips a spell may cost is never chosen (few decks do, none in
Wizard City). A deck whose own school is another school's counts the wizard's spells as
"other" spells, the cautious reading of a limit the files do not explain.
"""
import dataclasses

from gear_data import DECK, SCHOOLS, SLOTS, Item

NEUTRAL_DECK_SCHOOLS = ("", "all", "any", "generic", "none")

MIN_UNIT_HEALTH = 400      # a new wizard's health; below this a unit would make percent stats worthless
SWAP_MARGIN_POINTS = 1.0   # a swap must gain at least this much...
SWAP_MARGIN_SHARE = 0.02   # ...and at least this share of what the worn item is worth
DAMAGE_EPSILON = 0.01      # damage scores closer than this are the same damage

# stat -> (points, in units?, counts for "all schools", counts for own school, share for one other school)
_PER_SCHOOL = {
    "Damage": (3.0, True, 1.0, 1.0, 0.0),
    "FlatDamage": (15.0, False, 1.0, 1.0, 0.0),
    "Accuracy": (1.0, True, 1.0, 1.0, 0.0),
    "ArmorPiercing": (0.6, True, 1.0, 1.0, 0.0),
    "CriticalHit": (0.1, True, 1.0, 1.0, 0.0),
    "PipConversion": (0.03, True, 1.0, 1.0, 0.0),
    "ReduceDamage": (1.0, True, 1.0, 1 / 7, 1 / 7),
    "FlatReduceDamage": (6.0, False, 1.0, 1 / 7, 1 / 7),
    "Block": (0.08, True, 1.0, 1 / 7, 1 / 7),
}
_PLAIN = {
    "MaxHealth": (1.0, False),
    "MaxMana": (0.3, False),
    "PowerPip": (0.6, True),
    "IncHealing": (0.3, True),
    "Healing": (0.2, True),
    "StunResistance": (0.05, True),
    "ShadowPipRating": (0.03, True),
}
# Where a school plays differently: a Life wizard heals, so outgoing healing is worth to him
# what accuracy is worth to anyone.
SCHOOL_PLAIN = {"Life": {"Healing": (1.0, True)}}
CARD_POINTS = 0.2   # per copy, not scaled: under the one-point margin a worn item needs to be beaten by
PIP_UNITS = 8.0
POWER_PIP_UNITS = 12.0


@dataclasses.dataclass
class Owned:
    """One item the wizard has: `gid` tells two copies of the same template apart."""
    gid: int
    item: Item
    equipped: bool = False


@dataclasses.dataclass
class Rated:
    owned: Owned
    score: float
    eligible: bool
    why: str = ""        # why not eligible, when it is not
    parts: dict = dataclasses.field(default_factory=dict)
    damage: float = 0.0  # the part of the score that is damage for this wizard; compared first
    room: tuple = ()     # decks only: deck_room(), compared right after the damage


@dataclasses.dataclass
class Swap:
    slot: str
    new: Rated
    old: Rated = None    # None when the slot is empty

    @property
    def gain(self) -> float:
        return self.new.score - (self.old.score if self.old else 0.0)

    @property
    def damage_gain(self) -> float:
        return self.new.damage - (self.old.damage if self.old else 0.0)


@dataclasses.dataclass
class Plan:
    swaps: list
    slots: dict          # slot -> [Rated, ...], best first
    level: int
    school: str
    health: int


def unit(health) -> float:
    return max(int(health or 0), MIN_UNIT_HEALTH) / 100.0


def meets(node, level, school):
    """True or False when the requirement is understood, None when it is not."""
    if node is None:
        return True
    kind = node.get("kind")
    if kind == "list":
        result = None
        for child in node.get("items") or []:
            value = meets(child, level, school)
            if value is None:
                return None
            if result is None:
                result = value
            elif child.get("join") == "OR":
                result = result or value
            else:
                result = result and value
        result = True if result is None else result
    elif kind == "level":
        wanted, compare = node.get("value"), node.get("compare")
        if not isinstance(wanted, (int, float)) or level is None:
            return None
        table = {">=": level >= wanted, ">": level > wanted, "<=": level <= wanted, "<": level < wanted,
                 "==": level == wanted, "!=": level != wanted}
        if compare not in table:
            return None
        result = table[compare]
    elif kind == "school":
        if not school or not node.get("school"):
            return None
        result = node["school"].casefold() == school.casefold()
    else:
        return None
    return (not result) if node.get("not") else result


def required_level(node) -> int:
    """The lowest level the item asks for, for showing; 0 when it asks for none."""
    if not node:
        return 0
    if node.get("kind") == "level" and node.get("compare") in (">=", ">") and not node.get("not"):
        return int(node.get("value") or 0) + (1 if node.get("compare") == ">" else 0)
    return max([required_level(child) for child in node.get("items") or []] or [0])


def eligible(item, level, school):
    """(True, "") when this wizard may wear the item, else (False, why)."""
    if item is None or item.slot not in SLOTS + (DECK,):
        return False, "not gear for a slot this fills"
    if school not in SCHOOLS:
        return False, "the wizard's school is not known"
    if item.slot == DECK:
        deck = item.deck or {}
        if not deck or deck.get("maxSpells", 0) <= 0:
            return False, "its card limits could not be read"
        if deck.get("schoolMaxRank", -1) >= 0 or deck.get("otherMaxRank", -1) >= 0:
            return False, "it limits how many pips a spell may cost"
    verdict = meets(item.requirements, level, school)
    if verdict is None:
        return False, "it has a requirement this cannot check"
    if not verdict:
        return False, describe_requirements(item.requirements) or "its requirements are not met"
    return True, ""


def describe_requirements(node) -> str:
    if not node:
        return ""
    kind = node.get("kind")
    if kind == "list":
        parts = [describe_requirements(child) for child in node.get("items") or []]
        text = ", ".join(part for part in parts if part)
    elif kind == "level":
        text = f"level {node.get('compare')} {node.get('value'):g}"
    elif kind == "school":
        text = f"{node.get('school')} only"
    else:
        text = "an unknown requirement"
    return f"not ({text})" if node.get("not") and text else text


def score(item, school, health):
    """(points, {stat: points}) for this wizard. See the module text for the exchange rates."""
    one = unit(health)
    parts = {}
    for key, value in (item.stats or {}).items():
        stat_school, _, stat = key.rpartition(".")
        if stat in _PER_SCHOOL:
            points, in_units, for_all, for_own, for_other = _PER_SCHOOL[stat]
            share = for_all if stat_school == "All" else for_own if stat_school == school else for_other if stat_school in SCHOOLS else 0.0
            worth = value * points * share * (one if in_units else 1.0)
        elif stat in _PLAIN and not stat_school:
            points, in_units = SCHOOL_PLAIN.get(school, {}).get(stat, _PLAIN[stat])
            worth = value * points * (one if in_units else 1.0)
        else:
            worth = 0.0
        if worth:
            parts[key] = round(worth, 2)
    if item.pips:
        parts["pips"] = round(item.pips * PIP_UNITS * one, 2)
    if item.power_pips:
        parts["power pips"] = round(item.power_pips * POWER_PIP_UNITS * one, 2)
    copies = sum((item.cards or {}).values())
    if copies:
        parts["item cards"] = round(min(copies, 4) * CARD_POINTS, 2)   # never a whole point
    return round(sum(parts.values()), 2), parts


# The wizard's own totals as the game reports them (auto_equip.Game.wizard_stats), at the same
# exchange rates: key -> (points, in units?). "resist", "flatResist" and "block" are averages
# over the seven schools, which is what one percent "to all schools" adds to each.
TOTALS = {
    "health": (1.0, False), "mana": (0.3, False), "damage": (3.0, True), "flatDamage": (15.0, False),
    "resist": (1.0, True), "flatResist": (6.0, False), "accuracy": (1.0, True), "pierce": (0.6, True),
    "critical": (0.1, True), "block": (0.08, True), "powerPip": (0.6, True),
}
TOTAL_LABELS = {"health": ("Health", ""), "mana": ("Mana", ""), "damage": ("{school} damage", "%"), "flatDamage": ("{school} flat damage", ""),
                "resist": ("Resist", "%"), "flatResist": ("Flat resist", ""), "accuracy": ("{school} accuracy", "%"),
                "pierce": ("{school} pierce", "%"), "critical": ("{school} critical", ""), "block": ("Block", ""),
                "powerPip": ("Power pip chance", "%")}


def totals_worth(totals, health) -> float:
    """One number for the wizard's totals; `health` fixes the unit so two snapshots compare."""
    one = unit(health)
    return round(sum(totals[key] * points * (one if in_units else 1.0) for key, (points, in_units) in TOTALS.items() if key in totals), 2)


def totals_changes(before, after, school) -> list:
    """["Health 702 → 737", "Death damage 0% → 3%"] for every total that moved."""
    out = []
    for key, (label, sign) in TOTAL_LABELS.items():
        if key in before and key in after and abs(after[key] - before[key]) >= 0.05:
            out.append(f"{label.format(school=school or 'School')} {before[key]:g}{sign} \u2192 {after[key]:g}{sign}")
    return out


def judge(before, after, expects_change) -> tuple:
    """(verdict, gain) from the game's totals before and after a swap.

    Damage first, as in the plan: more damage is "better" and less is "worse" whatever else
    moved. With the damage unchanged: "better" when the totals are worth more, "worse" when
    worth less, "same" when nothing moved and nothing was expected to (an item that only
    gives a pip), "no gain" when nothing moved though the item's stats said something should.
    "unread": the totals could not be read."""
    if not before or not after or "health" not in before or "health" not in after:
        return "unread", 0.0
    gain = round(totals_worth(after, before["health"]) - totals_worth(before, before["health"]), 2)
    damage = {key: value for key, value in TOTALS.items() if key in ("damage", "flatDamage")}
    one = unit(before["health"])
    damage_gain = round(sum((after.get(key, 0.0) - before.get(key, 0.0)) * points * (one if in_units else 1.0)
                            for key, (points, in_units) in damage.items() if key in before and key in after), 2)
    if damage_gain > DAMAGE_EPSILON:
        return "better", gain
    if damage_gain < -DAMAGE_EPSILON:
        return "worse", gain
    if gain > 0.01:
        return "better", gain
    if gain < -0.01:
        return "worse", gain
    return ("no gain" if expects_change else "same"), 0.0


def measurable(item, school) -> bool:
    """True when wearing the item should move one of TOTALS for this wizard (it has such a
    stat, not only cards, pips or another school's damage)."""
    for key, value in (item.stats or {}).items():
        stat_school, _, stat = key.rpartition(".")
        if not value:
            continue
        if not stat_school and stat in ("MaxHealth", "MaxMana", "PowerPip"):
            return True
        if stat in ("ReduceDamage", "FlatReduceDamage", "Block") and stat_school in SCHOOLS + ("All",):
            return True
        if stat in ("Damage", "FlatDamage", "Accuracy", "ArmorPiercing", "CriticalHit") and stat_school in (school, "All"):
            return True
    return False


def deck_copies(deck, school) -> tuple:
    """(copies of a spell of the wizard's own school, copies of any other spell) a deck allows."""
    own, other = int(deck.get("schoolCopies", 0)), int(deck.get("otherCopies", 0))
    primary = str(deck.get("school") or "").strip()
    if primary.casefold() not in NEUTRAL_DECK_SCHOOLS and primary.casefold() != str(school or "").casefold():
        own = min(own, other)
    return own, other


def deck_room(item, school) -> tuple:
    """(cards, own-school copies, other copies, treasure cards): the order decks are compared in."""
    deck = item.deck or {}
    own, other = deck_copies(deck, school)
    return int(deck.get("maxSpells", 0)), own, other, int(deck.get("treasureCards", 0))


def damage_part(parts) -> float:
    """The damage in an item's score: damage percent and flat damage, own school or all."""
    return round(sum(worth for key, worth in parts.items() if key.rpartition(".")[2] in ("Damage", "FlatDamage")), 2)


def rate(owned, level, school, health) -> Rated:
    ok, why = eligible(owned.item, level, school)
    points, parts = score(owned.item, school, health)
    room = deck_room(owned.item, school) if owned.item.slot == DECK else ()
    return Rated(owned=owned, score=points, eligible=ok, why=why, parts=parts, damage=damage_part(parts), room=room)


def better(best, worn) -> bool:
    """Does `best` clearly beat the worn item `worn`? Damage first; for decks the card room
    next; then the rest of the number, by the margin."""
    if best.damage - worn.damage > DAMAGE_EPSILON:
        return True
    if worn.damage - best.damage > DAMAGE_EPSILON:
        return False
    if best.room != worn.room:
        return best.room > worn.room
    margin = max(SWAP_MARGIN_POINTS, abs(worn.score) * SWAP_MARGIN_SHARE)
    return best.score - worn.score >= margin


def plan(owned, level, school, health) -> Plan:
    """What to put on. `owned` is every item carried or worn; the gear SLOTS and the deck are
    looked at. A deck swap, when there is one, comes last."""
    slots, swaps = {}, []
    for slot in SLOTS + (DECK,):
        rated = [rate(entry, level, school, health) for entry in owned if entry.item is not None and entry.item.slot == slot]
        if not rated:
            continue
        # Most damage first, then (decks) the most card room, then the highest number. Among
        # equals the worn one, then the higher-level one, then a fixed order.
        rated.sort(key=lambda r: (-r.damage, tuple(-x for x in r.room), -r.score, not r.owned.equipped,
                                  -required_level(r.owned.item.requirements), r.owned.gid))
        slots[slot] = rated
        worn = next((r for r in rated if r.owned.equipped), None)
        best = next((r for r in rated if r.eligible and not r.owned.equipped), None)
        if best is None:
            continue
        if worn is None:
            # Any deck is better than none; other gear has to give something.
            if best.score > 0 or slot == DECK:
                swaps.append(Swap(slot=slot, new=best))
            continue
        if better(best, worn):
            swaps.append(Swap(slot=slot, new=best, old=worn))
    return Plan(swaps=swaps, slots=slots, level=level, school=school, health=health)


def describe_room(item, school=None) -> str:
    """"holds 20 cards, 3 copies, 3 of other schools, 8 treasure cards" for a deck."""
    if not item.deck:
        return ""
    cards, own, other, treasure = deck_room(item, school)
    return f"holds {cards} cards, {own} copies, {other} of other schools, {treasure} treasure cards"


def describe_stats(item) -> str:
    """"+45 health, +3% Death damage, 1 pip" for logs and notes."""
    from gear_data import PERCENT_STATS
    words = {"MaxHealth": "health", "MaxMana": "mana", "PowerPip": "power pip chance", "ReduceDamage": "resist",
             "FlatReduceDamage": "flat resist", "FlatDamage": "flat damage", "CriticalHit": "critical", "ArmorPiercing": "pierce",
             "IncHealing": "incoming healing", "Healing": "outgoing healing", "StunResistance": "stun resist"}
    out = []
    for key, value in (item.stats or {}).items():
        stat_school, _, stat = key.rpartition(".")
        label = words.get(stat, stat.lower())
        if stat_school and stat_school != "All":
            label = f"{stat_school} {label}"
        out.append(f"{value:+d}{'%' if stat in PERCENT_STATS else ''} {label}")
    if item.pips:
        out.append(f"{item.pips} pip" + ("s" if item.pips != 1 else ""))
    if item.power_pips:
        out.append(f"{item.power_pips} power pip" + ("s" if item.power_pips != 1 else ""))
    copies = sum((item.cards or {}).values())
    if copies:
        out.append(f"{copies} item card" + ("s" if copies != 1 else ""))
    if item.deck:
        out.insert(0, describe_room(item))
    return ", ".join(out) or "no stats"


def swap_json(swap) -> dict:
    return {"slot": swap.slot, "equip": swap.new.owned.item.name, "equipStats": describe_stats(swap.new.owned.item),
            "equipScore": swap.new.score, "replace": swap.old.owned.item.name if swap.old else None,
            "replaceStats": describe_stats(swap.old.owned.item) if swap.old else None,
            "replaceScore": swap.old.score if swap.old else None, "gain": round(swap.gain, 2),
            "damageGain": round(swap.damage_gain, 2),
            **({"room": list(swap.new.room), "replaceRoom": list(swap.old.room) if swap.old else None} if swap.slot == DECK else {})}


def plan_json(found) -> dict:
    """The whole comparison, for the event log: every candidate, its number, and why not."""
    table = {}
    for slot, rated in found.slots.items():
        table[slot] = [{"name": r.owned.item.name, "damage": r.damage, "score": r.score, "worn": r.owned.equipped, "eligible": r.eligible,
                        **({"why": r.why} if r.why else {}), **({"room": list(r.room)} if r.room else {}),
                        "stats": describe_stats(r.owned.item)} for r in rated]
    return {"level": found.level, "school": found.school, "health": found.health,
            "swaps": [swap_json(swap) for swap in found.swaps], "slots": table}


def describe(found) -> str:
    if not found.swaps:
        return "Best gear is already on"
    return "; ".join(f"{s.slot}: {s.new.owned.item.name} ({describe_stats(s.new.owned.item)})"
                     + (f" over {s.old.owned.item.name} ({describe_stats(s.old.owned.item)})" if s.old else "")
                     for s in found.swaps)
