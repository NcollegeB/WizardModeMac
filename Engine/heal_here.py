"""Healing and potions in the world the wizard is in, and the game's Mark and Recall around a trip.

The user, 2026-11-29: "is there a better way to heal rather than going all the way back to the
dorm, For example if im in krokotopia the dorm is a far way off, maybe make a waypoint every
time before he goes to the dorm". At 03:14Z that night a potion trip in Krokotopia went home to
the dorm, through Ravenwood to the Commons' vendor, and recalled back: Deimos's refill_potions
knows only that vendor.

Two things here, both decided from what the game shows, with nothing listed by hand:
- the potion vendor to use: one in the world he is in (trainer_data.potion_vendors, read from
  the game's files), in the zone he stands in, else the world's hub, else the nearest on the
  navigator's zone map. Never one in a zone he cannot enter (walled, or paid without a
  membership), and never one he failed to reach lately. On the installed game of 2026-11-29
  the only one is the Commons' Hilda Brewer (Krokotopia's shopkeepers sell other things), so
  outside Wizard City the trip is still Deimos's to her, now with the mark and Recall below;
- the waypoint: the spot he marks with the game's Mark Location (Page Down) before he leaves to
  heal or buy, so the game's Recall (Page Up) brings him back to it afterwards. A mark is
  checked when it is made (his mana went down, or the Recall button came on) and a Recall
  when it lands (the mark's zone, near the marked spot).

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
VENDOR_UNREACHED_FOR = 60 * 60   # a vendor he could not get to is passed over this long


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


def choose_vendor(vendors, zone, xyz, hub, graph, closed, unreached, now) -> dict | None:
    """The potion vendor to go to from `zone`, or None when this world has none he can get to.

    `vendors` are trainer_data.potion_vendors entries; `closed(zone)` says a zone is walled or
    paid; `unreached` maps "npc@zone" to when a trip to that vendor failed. In his zone the
    nearest to `xyz`; else the world's hub; else the nearest zone on `graph` (places.zone_graph)."""
    world = places.world_of(zone)
    usable = [v for v in vendors if places.world_of(v["zone"]) == world and not closed(v["zone"])
              and now - unreached.get(vendor_key(v), -VENDOR_UNREACHED_FOR - 1) > VENDOR_UNREACHED_FOR]
    if not usable:
        return None
    here = [v for v in usable if v["zone"] == zone]
    if here:
        return min(here, key=lambda v: flat(v["position"], xyz) if xyz is not None else 0.0)
    at_hub = [v for v in usable if v["zone"] == hub]
    if at_hub:
        return at_hub[0]
    steps = {there: n for there, n in places.by_distance(graph or {}, zone, avoid=closed)}
    near = [v for v in usable if v["zone"] in steps]
    return min(near, key=lambda v: steps[v["zone"]]) if near else None


def vendor_key(vendor) -> str:
    return f"{vendor['npc']}@{vendor['zone']}"


def names_vendor(title, vendor) -> bool:
    """The interact prompt's title is this vendor's (or shows no name to go by)."""
    words = re.sub(r"<[^>]*>", "", str(title or "")).strip().casefold()
    return not words or vendor["name"].casefold() in words or words in vendor["name"].casefold()
