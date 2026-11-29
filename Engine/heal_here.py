"""Healing near where he fights: the quickest way back to health, and the game's Mark and Recall.

The user, 2026-11-29: "is there a better way to heal rather than going all the way back to the
dorm ... maybe make a waypoint every time before he goes to the dorm", and once the Chamber of
Fire showed it (five climbs to "Defeat Nirini Quartermaster" in 50 minutes, each fight followed
by a trip to the hub and the walk back up): "can't he just grab some wisps in the same area if
they are present if not go back to the hub or at least mark his spot as well whichever is
fastest".

So, low on health where mobs are, after a potion if he carries one and the wisps in his zone
that stand away from mobs:
- rest where he stands, if no mob is near him and that is quicker;
- else mark the spot with the game's Mark Location (Page Down), go to the hub (home in home's
  world), rest there, and let the game's Recall (Page Up) bring him back to the mark.
Each is timed from how fast health has come back for him where he rests and out in the zones
(learned as he rests; until then the street is taken as three times slower than the hub, as
seen in the pass-through zone beside home). A mark is checked when it is made (his mana went
down, or the Recall button came on) and a Recall when it lands (the mark's zone, near the
marked spot).

Nothing in this module touches the game; engine.py does, with these rules.
"""
import math
import re

import places

RECALL_BUTTON = ["WorldView", "windowHUD", "compassAndTeleporterButtons", "RecallButton"]
RECALL_TIMER = RECALL_BUTTON + ["txtRecallTimer"]
MARK_SETTLE = 2.0          # seconds for the HUD to show a new mark (Deimos's refill_potions waits as long)
RECALL_WAIT_MOST = 45      # seconds waited for the Recall button's cool-down before a mark or a Recall
BACK_NEAR = 400.0          # units from the marked spot that count as back at it
WAYPOINT_KEEP = 20 * 60    # seconds: an older mark is not recalled to (questing has moved on)

# Resting where he stands: only with no mob this near him, looked at again while he rests.
MOBS_CLEAR = 2000.0
# How fast health comes back, in health per second, until he has been seen resting. The hub's
# was about 2.8 on 2026-11-29 (565 to 817 in 89 s; 579 to 845 in 93 s); out in a zone it is taken
# as a third of that until measured (the pass-through zone beside home, places.py).
REST_RATE_GUESS = 2.8
FIELD_SHARE_GUESS = 1 / 3
TRIP_SECONDS = 20.0        # Mark, the hub key and its loading screen, and Recall back
WALK_BACK_GUESS = 180.0    # back from the hub on foot, with no mark to recall to (questing's way back)
RATE_KEEP = 0.3            # weight of a new measurement in the running rate


def cool_down_seconds(text) -> int:
    """The Recall button's cool-down label: "<center>12</center>" -> 12, nothing shown -> 0."""
    found = re.search(r"\d+", re.sub(r"<[^>]*>", "", str(text or "")))
    return int(found.group()) if found else 0


def flat(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def marked(mana_before, mana_after, had_mark, has_mark) -> bool:
    """Whether pressing Mark Location made a mark: marking costs mana, and a first mark turns
    the Recall button on. With a mark there already and no mana spent, it did not."""
    if mana_before is not None and mana_after is not None and mana_after < mana_before:
        return True
    return bool(has_mark and not had_mark)


def waypoint(zone, xyz, why, now) -> dict:
    return {"zone": zone, "xyz": [round(v, 1) for v in xyz], "why": why, "at": now}


def back_at(mark, zone, xyz) -> bool:
    """He stands at the mark: in its zone and within BACK_NEAR of the marked spot."""
    return bool(mark) and zone == mark["zone"] and xyz is not None and flat(xyz, mark["xyz"]) <= BACK_NEAR


def worth_recalling(mark, zone, xyz, now) -> str | None:
    """Why the mark is not recalled to now, or None when it is."""
    if not mark:
        return "no mark"
    if now - mark["at"] > WAYPOINT_KEEP:
        return "the mark is too old"
    if back_at(mark, zone, xyz):
        return "already there"
    if places.world_of(zone) != places.world_of(mark["zone"]):
        return "another world"   # something else took him out of the mark's world: questing decides
    return None


def worth_marking(zone, resting_places) -> bool:
    """A mark is worth making where he will want to come back to: not in a place to rest (home,
    a hub), since a trip from one ends in one."""
    return bool(zone) and zone not in resting_places


def mobs_clear(xyz, mobs, clear=MOBS_CLEAR) -> bool:
    """No mob within `clear` of him (flat distance; positions as (x, y, z))."""
    return xyz is not None and all(flat(xyz, mob) > clear for mob in mobs)


def rates(learned) -> tuple:
    """(health per second where he rests, out in a zone) from what was measured, else guessed."""
    rest = (learned or {}).get("rest") or REST_RATE_GUESS
    field = (learned or {}).get("field") or rest * FIELD_SHARE_GUESS
    return rest, field


def learn_rate(learned, where, gained, seconds) -> dict:
    """The running rate for "rest" or "field" with one more measurement (health gained over
    seconds, with no wisp or potion in between)."""
    learned = dict(learned or {})
    if seconds >= 5 and gained > 0:
        now = gained / seconds
        old = learned.get(where)
        learned[where] = round(now if not old else old + RATE_KEEP * (now - old), 3)
    return learned


SAMPLE_SECONDS = 15        # health is compared over at least this long...
SAMPLE_MOST = 60           # ...and at most this long
SPIKE = 3.0                # a gain this many times the resting rate is a wisp, a potion or a spell


def regen_step(sample, zone, where, health, maximum, now, learned):
    """One look at his health for the rates (quickest_heal), wherever he is and whatever he is
    doing: health that rose steadily over 15-60 s in one zone is regeneration ("rest" in a hub
    or home, "field" anywhere else); a fall, a jump or a change of zone starts over.
    Returns (the sample to keep, the rates, whether they changed)."""
    fresh = {"zone": zone, "where": where, "hp": health, "at": now} if 0 < health < maximum else None
    if not sample or sample["zone"] != zone or health < sample["hp"] or now - sample["at"] > SAMPLE_MOST or fresh is None:
        return fresh, learned, False
    seconds = now - sample["at"]
    if seconds < SAMPLE_SECONDS:
        return sample, learned, False
    gained = health - sample["hp"]
    if gained <= 0 or gained / seconds > SPIKE * rates(learned)[0]:
        return fresh, learned, False
    return fresh, learn_rate(learned, where, gained, seconds), True


def quickest_heal(deficit, safe_here, can_mark, learned=None) -> dict:
    """The quickest way to get `deficit` health back, out where mobs are:
    {"way": "rest here" | "mark and hub" | "hub", "seconds": ..., "other": {way: seconds}}.

    Resting here only when no mob is near (`safe_here`). The hub trip with a mark comes back by
    Recall; without one (no mana for the mark, or the Recall cool-down running) it is the hub
    alone, and questing walks back."""
    rest, field = rates(learned)
    deficit = max(0.0, float(deficit))
    options = {}
    if safe_here:
        options["rest here"] = deficit / field
    if can_mark:
        options["mark and hub"] = TRIP_SECONDS + deficit / rest
    else:
        options["hub"] = TRIP_SECONDS + WALK_BACK_GUESS + deficit / rest
    way = min(options, key=options.get)
    return {"way": way, "seconds": round(options[way]), "other": {k: round(v) for k, v in options.items() if k != way}}


# How much health to get back (the user, 2026-11-29: "is there any other way to maybe make it so
# he doesnt heal to full every time" "maybe just like if he is above 60% he keeps questing").
# Below 60% he stops to heal, and goes on at 70%, or more where the fights of the zone he left
# from have cost more than 60% of his health could cover: the worst of the last three there,
# plus a tenth of his health, at most 95%.
HEAL_FROM = 0.60
HEAL_TO = 0.70
FIGHT_MARGIN = 0.10
HEAL_MOST = 0.95
FIGHTS_KEPT = 3            # per zone
ZONES_KEPT = 300


def heal_target(costs) -> float:
    """The share of his health to heal to, for a zone whose last fights cost `costs` (shares of
    his health, newest last)."""
    worst = max((costs or [])[-FIGHTS_KEPT:], default=0.0)
    return round(min(HEAL_MOST, max(HEAL_TO, worst + FIGHT_MARGIN)), 3)


def fight_cost_step(learned, zone, start, end, maximum) -> tuple:
    """One duel in `zone`, from `start` to `end` health: (the costs kept, the share it cost).
    A duel lost (5% of his health or less left) cost at least all he went in with."""
    if not zone or maximum <= 0 or start is None or end is None:
        return learned, None
    lost = end <= max(1, maximum * 0.05)
    share = round(max(0.0, (start if lost else start - end) / maximum), 3)
    learned = dict(learned or {})
    costs = (list(learned.pop(zone, [])) + [share])[-FIGHTS_KEPT:]
    learned[zone] = costs   # newest zone last
    while len(learned) > ZONES_KEPT:
        learned.pop(next(iter(learned)))
    return learned, share
