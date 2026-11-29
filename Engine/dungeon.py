"""Inside a dungeon or a small room, the enemies in the way get fought, not jumped past (not in Deimos).

Live, 2026-11-29 (Wizard City, as a member): he went into a building with a group. There was
no sigil ("it was just a building he entered"), and "the room is small". He stood about a
minute, then jumped straight to the bookcase the quest arrow pointed at and tried to take the
book without fighting the enemies around it. Two things did that. Deimos's quest step teleports
onto the arrow whatever stands in between. Team Up's walk to the fight fell back to a jump onto
the arrow on its third try. Jumping past enemies is right on a street, where walking only gets
him into fights. It is wrong in a room, where the game does not let him past (the user: "he
tries to teleport and skip the enemies even though you can't").

The game marks no enemy as required, so the engine goes by these signs, none of them a sigil:
- Where he is (`enclosed`). This is a small zone, going by the size of the zone's own walking
  map (zone.nav, read from the game's files). Or a building zone, with "Interiors" in its name
  (a backup sign). Or a dungeon he is in (`Inside`): a Team Up load-in, the game's "leave a
  Dungeon" warning, or a step from an open zone into an enclosed one. That is held through inner
  doors until he is back in a zone he was in before it, at home, or in another world.
- Which enemies (`guards`). Live enemies near the goal, or near the straight way there. In a
  small room that is nearly all of them (the user: "the room is small").
- The game's own answer. He stands beside the item and no pickup prompt shows, while enemies
  stand near it. Then the room is not cleared yet: the guards are fought and the pickup is tried
  again, in any zone.

Outside, on open streets and in big zones, nothing changes.

After a defeat (the user: "if he gets defeated he rejoins or he walks to the life fountain or
something"; "idk if this is something he can always find"), `after_defeat` decides. Back inside
the dungeon with his team still fighting, he rejoins, drinking a potion first if he is very low.
Otherwise he recovers before going on: a potion, then health wisps, then a fountain that heals
(only one seen to raise his health counts), then resting where no enemy stands near. Away from
home, resting may mean the hub or home.

Nothing here reads the game, so the choices are tested on any Python.
"""
from __future__ import annotations

import os
import struct

import teleport_governor

# A zone whose walking map is at most this wide (either way) is a room. A street of Wizard City
# runs tens of thousands of units; the zone_size event logs every zone's span, to check this.
SMALL_ROOM_SPAN = 5000.0
# A building zone counts as inside only up to this span: past it, the name alone is not enough.
BUILDING_MOST_SPAN = 15000.0
BUILDING_PART = "interiors"
# An enemy this near the goal stands guard over it: Deimos's own "not safe" distance for an item
# (questing.is_position_safe).
GUARD_RADIUS = 1000.0
# An enemy this near the straight way from him to the goal stands in the way.
IN_THE_WAY = 450.0
# An enemy this far above or below him is on another floor: not in this room's way.
OTHER_FLOOR = 450.0
# Fights started per quest step before the step goes back to Deimos's own way (a room whose
# enemies keep coming back, or one he cannot clear).
FIGHTS_PER_STEP = 8
# Outside, where enemies come back: fights per step when the game showed no pickup prompt beside
# an item with enemies near it.
FIGHTS_WITHOUT_PROMPT = 2
# Walks up to one enemy that started no fight before it is left alone for this step.
ENGAGE_TRIES = 2
# How far he walks up to an enemy, and how short of it a jump lands: teleport_governor's rules
# guard_walk_most and guard_stop_short.

# After a defeat: below this share of health, a potion before rejoining the team's fight.
REJOIN_HEALTH = 0.4
# Resting inside a dungeon: no live enemy within this, else he goes somewhere safe.
REST_CLEAR = 1500.0
# A fountain counts as healing when his health or mana rose by at least this share after using it.
FOUNTAIN_GAIN = 0.05
FOUNTAIN_WORDS = ("fountain",)

_spans: dict = {}


# --- the size of a zone, from its walking map ---------------------------------------------------

def nav_points(data: bytes) -> list:
    """The vertices of a zone.nav file as [(x, y, z)], read the way Deimos's parse_nav_data does:
    a count, the highest index, a short nobody knows, then x, y, z and an index per vertex (a
    vertex whose index is not the next one is dropped)."""
    points, offset = [], 6
    if len(data) < 6:
        return points
    highest = struct.unpack_from("<h", data, 2)[0]
    index = 0
    while index <= highest - 1 and offset + 14 <= len(data):
        x, y, z = struct.unpack_from("<fff", data, offset)
        number = struct.unpack_from("<h", data, offset + 12)[0]
        offset += 14
        if number != index:
            highest -= 1
            continue
        points.append((x, y, z))
        index += 1
    return points


def span_of(points) -> float | None:
    """How wide the walkable ground is: the larger of its spans east-west and north-south."""
    if not points:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return max(max(xs) - min(xs), max(ys) - min(ys))


def zone_span(zone: str, game_data: str | None = None) -> float | None:
    """The span of `zone`'s walking map from its archive (World-Zone.wad, zone.nav), or None
    when it cannot be read. Read once per zone; it reads a file, so the engine calls it off the
    event loop."""
    if not zone:
        return None
    if zone in _spans:
        return _spans[zone]
    import gear_data
    result = None
    root = gear_data.find_game_data(game_data)
    path = os.path.join(root, zone.replace("/", "-") + ".wad") if root else None
    if path and os.path.isfile(path):
        try:
            archive = gear_data.Wad(path)
        except (OSError, ValueError):
            archive = None
        if archive is not None:
            try:
                if "zone.nav" in archive.files:
                    result = span_of(nav_points(archive.read("zone.nav")))
            except Exception:
                result = None
            finally:
                archive.close()
    _spans[zone] = result
    return result


def is_building(zone) -> bool:
    """A building zone, by the game's own naming of zone archives ("WizardCity/Interiors/...")."""
    return BUILDING_PART in [part.lower() for part in (zone or "").split("/")]


def enclosed_here(zone, span, team_instance=False, passage=False, mobs=None) -> str | None:
    """Why `zone` counts as inside on its own, or None: "team instance", "small room" or
    "building". The dungeon he is in (Inside) is the other way to be inside.

    `passage`: the zone is a world's Spiral door room (the game data's ZONEDOOR zones), which is
    never a dungeon. Live, 2026-11-29: Krokotopia's (span 4,845) was taken for a small room.
    `mobs`: the live enemies counted in it, None when not counted. A room or building where none
    is seen has nothing to fight through, so its size and name alone do not make it a dungeon."""
    if not zone:
        return None
    if team_instance:
        return "team instance"
    if passage or mobs == 0:
        return None
    if span is not None and span <= SMALL_ROOM_SPAN:
        return "small room"
    if is_building(zone) and (span is None or span <= BUILDING_MOST_SPAN):
        return "building"
    return None


class Inside:
    """The dungeon he is in, held through its inner doors.

    It starts when he steps from an open zone into an enclosed one, or when the engine knows it
    is a dungeon (a Team Up load-in, the game's "leave a Dungeon" warning). Each zone he reaches
    from inside counts as part of it, until he is back in a zone he was in while outside, at home,
    or in another world: a defeat that sends him out, the exit, or a trip home all end it."""

    def __init__(self):
        self.reset()
        self.open_zones = set()

    def reset(self):
        self.active, self.outside, self.zones, self.why, self.since = False, None, set(), None, None

    def holds(self, zone) -> bool:
        return self.active and zone in self.zones

    def enter(self, zone, why, outside=None, now=None):
        """The engine knows `zone` is part of a dungeon. Returns the event to log, or None when
        this was known already."""
        if not zone:
            return None
        if self.active:
            if zone in self.zones:
                return None
            self.zones.add(zone)
            self.open_zones.discard(zone)
            return ("dungeon_inner_zone", {"zone": zone, "why": why, "outside": self.outside})
        self.active, self.outside, self.zones, self.why, self.since = True, outside, {zone}, why, now
        self.open_zones.discard(zone)
        return ("dungeon_entered", {"zone": zone, "why": why, "outside": outside})

    def moved(self, zone, previous, enclosed, home=False, now=None):
        """He is in `zone` now, coming from `previous`; `enclosed` is enclosed_here's answer for it.
        Returns the event to log ("dungeon_entered", "dungeon_inner_zone", "dungeon_left"), or None."""
        if not zone or zone == previous:
            return None
        if self.active:
            if zone in self.zones:
                return None
            other_world = bool(previous) and zone.split("/")[0] != previous.split("/")[0]
            # With no zone known outside (the engine started inside), an open zone ends it.
            unknown_way_out = self.outside is None and not enclosed
            if home or other_world or zone == self.outside or zone in self.open_zones or unknown_way_out:
                left = {"zone": zone, "outside": self.outside, "why": self.why,
                        "how": "home" if home else "another world" if other_world else "back outside",
                        "zones": sorted(self.zones)}
                self.reset()
                if not enclosed or home:
                    self.open_zones.add(zone)
                    return ("dungeon_left", left)
                event = self.enter(zone, enclosed, outside=previous, now=now)
                return ("dungeon_left", dict(left, then=event[1] if event else None))
            self.zones.add(zone)
            return ("dungeon_inner_zone", {"zone": zone, "why": enclosed or "a door inside", "outside": self.outside})
        if enclosed and not home:
            return self.enter(zone, enclosed, outside=previous, now=now)
        self.open_zones.add(zone)
        return None


def inside_why(zone, span, inside: Inside, team_instance=False, passage=False) -> str | None:
    """Why he counts as inside in `zone` now (the room, the building, the team's instance or the
    dungeon he is in), or None outside."""
    here = enclosed_here(zone, span, team_instance, passage)
    if here:
        return here
    if inside.holds(zone):
        return "dungeon"
    return None


# --- which enemies are in the way ---------------------------------------------------------------

def flat(a, b) -> float:
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


def segment_distance(a, b, p) -> float:
    """Distance from p to the segment a-b, on the ground plane."""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2))
    return ((p[0] - a[0] - t * dx) ** 2 + (p[1] - a[1] - t * dy) ** 2) ** 0.5


def guards(me, goal, mobs, radius=GUARD_RADIUS, lane=IN_THE_WAY, floor=OTHER_FLOOR, skip=()):
    """The enemies to fight before going for `goal`, nearest to him first, as [(key, (x, y, z))].

    `mobs` is [(key, (x, y, z))] of the live enemies in the zone. One counts when it stands within
    `radius` of the goal or within `lane` of the straight way from him to it, on his floor (or
    the goal's). Without a goal (a search with no arrow), every enemy within `radius` of him counts.
    Keys in `skip` (ones walked up to that started no fight) are left out."""
    found = []
    for key, at in mobs:
        if key in skip or at is None:
            continue
        floors = [abs(at[2] - me[2])] + ([abs(at[2] - goal[2])] if goal is not None else [])
        if min(floors) > floor:
            continue
        if goal is None:
            near = flat(at, me) <= radius
        else:
            near = flat(at, goal) <= radius or segment_distance(me, goal, at) <= lane
        if near:
            found.append((key, at))
    found.sort(key=lambda entry: flat(entry[1], me))
    return found


def mob_key(at) -> tuple:
    """An enemy by where it stands (enemies inside stand still): a 200-unit square."""
    return (round(at[0] / 200), round(at[1] / 200))


def landing_short(me, target, short=None):
    """Where to land for a jump towards `target`: on the line from it back towards him, `short`
    units before it, so the jump never ends past it (the user, 2026-11-28: never overshoot). None
    when he is that near already (he walks)."""
    short = teleport_governor.limit("guard_stop_short") if short is None else short
    gap = flat(me, target)
    if gap <= short:
        return None
    scale = short / gap
    return (target[0] + (me[0] - target[0]) * scale, target[1] + (me[1] - target[1]) * scale, target[2])


def how_to_reach(me, target, teammates=False, walk_most=None) -> str:
    """"walk" or "jump" (to landing_short, then walk): walking inside, as a player would; a jump
    only for a long way alone. With teammates always walking: they see him."""
    walk_most = teleport_governor.limit("guard_walk_most") if walk_most is None else walk_most
    if teammates or flat(me, target) <= walk_most:
        return "walk"
    return "jump"


class GuardTally:
    """Fights started for each quest step, and the enemies that started none when walked up to."""

    def __init__(self):
        self.steps = {}

    def _step(self, step):
        return self.steps.setdefault(step or "", {"fights": 0, "tries": {}, "told": False})

    def may_fight(self, step, most=None) -> bool:
        return self._step(step)["fights"] < (FIGHTS_PER_STEP if most is None else most)

    def fought(self, step):
        self._step(step)["fights"] += 1

    def missed(self, step, key):
        tries = self._step(step)["tries"]
        tries[key] = tries.get(key, 0) + 1

    def skip(self, step) -> set:
        return {key for key, count in self._step(step)["tries"].items() if count >= ENGAGE_TRIES}

    def fights(self, step) -> int:
        return self._step(step)["fights"]

    def tell_once(self, step) -> bool:
        """True the first time a step runs out of fights (for one log line, not one per second)."""
        entry = self._step(step)
        if entry["told"]:
            return False
        entry["told"] = True
        return True


# --- after a defeat ----------------------------------------------------------------------------

def after_defeat(still_inside, teamed, fight_going, health, max_health, potions) -> dict:
    """What to do after a lost duel: {"do": "rejoin" | "recover", "potion_first": bool, "why"}.

    Rejoin only when he came back inside the same dungeon, with a team, while its fight is still
    going; a potion first when he is very low and has one. Otherwise recover (the health guard:
    potion, wisps, a healing fountain, rest) and then go on with the quest."""
    share = health / max_health if max_health > 0 else 1.0
    if still_inside and teamed and fight_going:
        return {"do": "rejoin", "potion_first": share < REJOIN_HEALTH and potions >= 1,
                "why": "his team is still fighting in the dungeon"}
    why = ("the dungeon sent him out" if not still_inside else
           "no team with him" if not teamed else "the team's fight is over")
    return {"do": "recover", "potion_first": False, "why": why}


def rest_here(me, mobs, clear=REST_CLEAR) -> bool:
    """Whether he can stand here and get his health back: no live enemy within `clear`."""
    return all(at is None or flat(at, me) > clear for _key, at in mobs)


def fountain_named(names) -> bool:
    text = " ".join(str(n) for n in names if n).lower()
    return any(word in text for word in FOUNTAIN_WORDS)


def fountain_healed(before, after, max_health, max_mana) -> bool:
    """Whether a fountain did anything: health or mana up by FOUNTAIN_GAIN of the most."""
    (hp0, mp0), (hp1, mp1) = before, after
    return ((max_health > 0 and (hp1 - hp0) / max_health >= FOUNTAIN_GAIN)
            or (max_mana > 0 and (mp1 - mp0) / max_mana >= FOUNTAIN_GAIN))


def fountain_key(zone, at) -> str:
    return f"{zone}|{round(at[0] / 100)}|{round(at[1] / 100)}"
