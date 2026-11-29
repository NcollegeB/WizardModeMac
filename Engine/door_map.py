"""Doors between zones, for trips to a trainer: from the zone files' own names, and from doors seen.

Where a door leads is decided by the game server; no client file says it. Three sources:

1. Named doors. Every zone's volumes.xml and triggers.xml name the volumes a wizard walks into.
   Building interiors name their way out after the zone outside, for example "TeleportVol_
   Teleport location (FireSchool Ravenwood Exit)", and the zone outside names its way in after
   the building, "(to FireSchool)", or a trigger does ("TriggerTeleportLifeSchool"). Matching
   those names links the two zones. A building whose way in has another word ("IceSchool"
   outside, "FrostSchool" inside) is paired with the one way in left over that shares a word.
   On 2026-11-24 the five Ravenwood school doors and their exits matched this way were walked
   live (Docs/Spell-Training.md). Volumes named "...ZoneEntry" are left out: they are the
   regions that put a place's name on the screen, not doors (Ravenwood's "The Commons Zone
   Entry" has its centre 200 units from the Commons door). Except one that a trigger named
   after the same place fires and that the place's own exit pairs with: the Commons' way into
   Nightside is "NightsideZoneEntry", fired by "NightsideZoneEntryTrigger", and Nightside's way
   out is "(Nightside Hub Exit)". Questing walked through it into Nightside on 2026-11-29
   (01:37Z); without it no trip reached Mortis, or Dworgyn in the Death school past Nightside.
2. The navigator's gates. Deimos's own navigator ships the doors between the main zones of
   each world (wizsprinter's traversalData/gates_list.txt). Each one is put on the door-like
   volume next to it when there is one, so the wizard walks through the game's own door.
3. Doors seen. While the engine runs, door_watch notes every zone change: the door-like volume
   (teleport, entrance, exit, door, portal) nearest to where the wizard last stood, and the zone
   he arrived in. Questing walks through most doors of a world sooner or later, so the map
   grows by itself. Kept in the run folder; a door seen wins over the other two.

A door is walked through, not landed on: the wizard lands on a point in front of it, worked
out from the zone's navigation mesh (zone.nav), and walks on past the door's spot. Those
points came out within 20 degrees of the ones proven live.

Pure data, apart from reading the game's files; nothing here touches the running game.
"""
import collections
import json
import math
import os
import re
import struct

import gear_data
from gear_data import as_text, load_object, props
from trainer_data import zone_of_wad, world_of

P_TRIGGER_NAME = 0xB8C90C10
P_TRIGGER_EVENT = 0xA7BEADF6
V_X, V_Y, V_Z = 0x7DB3F828, 0x7DB3F829, 0x7DB3F82A
DOORISH = re.compile(r"(?i)teleport|entrance|exit|door|portal")
EXIT_NAME = re.compile(r"\((\S+) (\S+) Exit\)$")
TO_NAME = re.compile(r"\(to (\S+)\)$")
FRONT = 350.0          # how far in front of a door the wizard lands before walking through
NEAR_DOOR = 600.0      # a zone change is put down to the door-like volume this near
NAV_AROUND = 700.0
APPROACH = 40.0        # how far a wizard must have closed in on a door for a zone change to be put down to it


def _words(text) -> set:
    """"FrostSchool" -> {"frost", "school"}; "Krok_Hub" -> {"krok", "hub"}."""
    return {w.casefold() for w in re.findall(r"[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+", text or "")}


def short_name(zone) -> str:
    """"WizardCity/WC_NightSide" -> "nightside" (the world's prefix dropped)."""
    last = (zone or "").split("/")[-1]
    return re.sub(r"^[A-Za-z]{2,4}_", "", last).casefold()


def flat(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


class Zone:
    """What one zone's files say about its doors and its ground."""

    def __init__(self, zone, volumes, triggers, nav):
        self.zone = zone
        self.volumes = volumes      # name -> (x, y, z)
        self.triggers = triggers    # [(trigger name, volume name)]
        self.nav = nav              # [(x, y, z)] walkable points

    def doorish(self):
        names = {name for name in self.volumes if DOORISH.search(name)}
        names |= {volume for trigger, volume in self.triggers if volume in self.volumes and DOORISH.search(trigger)}
        return {name: self.volumes[name] for name in names}


def read_zone(game_data, wad_file):
    archive = gear_data.Wad(os.path.join(game_data, wad_file))
    try:
        volumes, triggers, nav = {}, [], []
        if "volumes.xml" in archive.files:
            for obj in _walk(load_object(archive.read("volumes.xml"))):
                fields = props(obj)
                names = [as_text(v) for _k, v in obj["props"] if isinstance(v, (bytes, bytearray)) and as_text(v)]
                names = [n for n in names if n not in ("STATIC_CLIENT_SERVER", "Sphere", "Box", "Cylinder")]
                if names and V_X in fields:
                    volumes.setdefault(names[0], tuple(round(gear_data.as_float(fields.get(k)), 1) for k in (V_X, V_Y, V_Z)))
        if "triggers.xml" in archive.files:
            for obj in _walk(load_object(archive.read("triggers.xml"))):
                fields = props(obj)
                name, event = as_text(fields.get(P_TRIGGER_NAME)), fields.get(P_TRIGGER_EVENT)
                if name and isinstance(event, (bytes, bytearray)):
                    found = re.search(rb"Enter_(.+)$", bytes(event))
                    if found:
                        triggers.append((name, found.group(1).decode("latin-1")))
        if "zone.nav" in archive.files:
            nav = parse_nav(archive.read("zone.nav"))
    finally:
        archive.close()
    return Zone(zone_of_wad(wad_file), volumes, triggers, nav)


def _walk(value):
    if isinstance(value, dict):
        yield value
        for _key, inner in value["props"]:
            yield from _walk(inner)
    elif isinstance(value, list):
        for item in value:
            yield from _walk(item)


def parse_nav(data):
    """The walkable points of a zone.nav file (the layout Deimos's teleport_math reads)."""
    points = []
    try:
        _count, highest, _unknown = struct.unpack_from("<hhh", data, 0)
        offset, index = 6, 0
        while index <= highest - 1:
            x, y, z, at = struct.unpack_from("<fffh", data, offset)
            offset += 14
            if at != index:
                highest -= 1
                continue
            points.append((x, y, z))
            index += 1
    except struct.error:
        pass
    return points


def named_doors(zones) -> list:
    """Doors linked by the zone files' names, for the zones of one world (see the module text)."""
    by_short = collections.defaultdict(list)
    for zone in zones.values():
        by_short[short_name(zone.zone)].append(zone)
    doors, ways_in = [], collections.defaultdict(list)   # parent zone -> [(interior, key)]
    for zone in zones.values():
        for name, spot in zone.volumes.items():
            found = EXIT_NAME.search(name)
            if not found:
                continue
            key, outside = found.groups()
            parents = by_short.get(outside.casefold(), [])
            if len(parents) == 1 and parents[0] is not zone:
                doors.append({"from": zone.zone, "to": parents[0].zone, "spot": list(spot), "volume": name, "source": "named"})
                ways_in[parents[0].zone].append((zone, key))
    for parent_name, interiors in ways_in.items():
        parent = zones[parent_name]
        claimed, waiting = set(), []
        for interior, key in interiors:
            match = [name for name in parent.volumes
                     if key.casefold() in name.casefold() and not EXIT_NAME.search(name) and not name.endswith("ZoneEntry")]
            match += [volume for trigger, volume in parent.triggers
                      if key.casefold() in trigger.casefold() and volume in parent.volumes and volume not in match
                      and not volume.endswith("ZoneEntry")]
            if not match:   # the one named region its own trigger fires (see the module text)
                match = [volume for trigger, volume in parent.triggers
                         if trigger.casefold() == f"{key}ZoneEntryTrigger".casefold()
                         and volume.casefold() == f"{key}ZoneEntry".casefold() and volume in parent.volumes]
            if len(match) == 1:
                claimed.add(match[0])
                doors.append({"from": parent.zone, "to": interior.zone, "spot": list(parent.volumes[match[0]]),
                              "volume": match[0], "source": "named"})
            else:
                waiting.append((interior, key))
        # A way in named with another word: the one unclaimed "(to X)" sharing a word with it.
        for interior, key in waiting:
            left = [name for name in parent.volumes if TO_NAME.search(name) and name not in claimed
                    and _words(TO_NAME.search(name).group(1)) & _words(key)]
            if len(left) == 1:
                claimed.add(left[0])
                doors.append({"from": parent.zone, "to": interior.zone, "spot": list(parent.volumes[left[0]]),
                              "volume": left[0], "source": "named"})
    # "TeleportTo<Zone>" triggers that name a zone of the same world: the Commons' way to Ravenwood.
    for zone in zones.values():
        for trigger, volume in zone.triggers:
            found = re.match(r"(?i)TeleportTo([A-Za-z]+?)(?:Trigger)?$", trigger)
            targets = by_short.get(found.group(1).casefold(), []) if found else []
            if len(targets) == 1 and targets[0] is not zone and volume in zone.volumes:
                doors.append({"from": zone.zone, "to": targets[0].zone, "spot": list(zone.volumes[volume]),
                              "volume": volume, "source": "named"})
    return doors


def gate_kind_read(kind) -> bool:
    """A gate kind the door map uses: walk-through doors ("standard") and the doors and rides
    that want X pressed at them ("xNoWait", "xSkipRideKrok1", ...). Dungeon entrances and
    exits are left to questing, which knows when one is wanted."""
    return kind == "standard" or kind.startswith("x")


def pressed(kind) -> bool:
    """The gate is used by pressing X at its spot, not by walking through it."""
    return kind != "standard"


def ride(kind) -> bool:
    """Pressing X starts a ride, which the game lets him skip with X once it is on its way:
    two zone changes, not one (Krokotopia's boat to the Sphinx, Marleybone's coaches)."""
    return "SkipRide" in kind


def read_gates(path) -> list:
    """(from, to, spot, kind) for every gate the door map uses in a navigator gates_list.txt."""
    out = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                parts = [part.strip() for part in line.strip().split(";")]
                if len(parts) == 6 and gate_kind_read(parts[0]):
                    try:
                        spot = [float(parts[1]), float(parts[2]), float(parts[3])]
                    except ValueError:
                        continue
                    out.append((parts[4], parts[5], spot, parts[0]))
    except OSError:
        pass
    return out


def navigator_folder():
    """Deimos's navigator data, where the engine's import path puts it (None if it is not there)."""
    try:
        import wizwalker.extensions.wizsprinter as sprinter
        folder = os.path.join(os.path.dirname(os.path.abspath(sprinter.__file__)), "traversalData")
        return folder if os.path.isdir(folder) else None
    except Exception:
        return None


class DoorMap:
    """Named doors, the navigator's gates and the doors the engine has seen, for every world."""

    def __init__(self, game_data=None, store_file=None, navigator_dir=None):
        self.game_data = gear_data.find_game_data(game_data)
        self.store_file = store_file
        self.navigator_dir = navigator_dir
        self._zones = {}       # zone -> Zone
        self._named = {}       # world -> [door]
        self._gates = None
        self._seen = self._load()

    def available(self) -> bool:
        return self.game_data is not None

    def _wads(self, world):
        prefix = world + "-"
        return sorted(name for name in os.listdir(self.game_data)
                      if name.startswith(prefix) and name.endswith(".wad") and "WorldData" not in name)

    def zone(self, zone):
        if zone not in self._zones:
            found = None
            wad_file = zone.replace("/", "-") + ".wad"
            if self.game_data and os.path.exists(os.path.join(self.game_data, wad_file)):
                try:
                    found = read_zone(self.game_data, wad_file)
                except (OSError, ValueError, KeyError):
                    found = None
            self._zones[zone] = found
        return self._zones[zone]

    def named(self, world) -> list:
        if world not in self._named:
            zones = {}
            for wad_file in self._wads(world) if self.game_data else ():
                read = self.zone(zone_of_wad(wad_file))
                if read:
                    zones[read.zone] = read
            self._named[world] = named_doors(zones)
        return self._named[world]

    def gates(self, world) -> list:
        if self._gates is None:
            self._gates = []
            path = os.path.join(self.navigator_dir, "gates_list.txt") if self.navigator_dir else None
            for start, goal, spot, kind in read_gates(path) if path else ():
                door = {"from": start, "to": goal, "spot": spot, "volume": "", "source": "navigator"}
                if pressed(kind):
                    # Stood at and pressed, not walked through: its spot is where X is offered.
                    door.update(press=True, ride=ride(kind), kind=kind)
                    self._gates.append(door)
                    continue
                read = self.zone(start)
                if read:
                    near = [(flat(at, spot), name, at) for name, at in read.doorish().items() if flat(at, spot) <= NEAR_DOOR]
                    if near:
                        _gap, name, at = min(near)
                        door.update(spot=list(at), volume=name)
                self._gates.append(door)
        return [door for door in self._gates if world_of(door["from"]) == world]

    def doors(self, world) -> list:
        """Every known door of a world; for each (zone, volume) only the best source is kept.
        A door that wants X pressed comes first for its pair of zones: walking at a boat or an
        X door does nothing, whatever volume a trip through it was put down to."""
        out, taken = [], set()
        gates = self.gates(world)
        press = [d for d in gates if d.get("press")]
        pressed_pairs = {(d["from"], d["to"]) for d in press}
        rest = [d for d in self._seen if world_of(d["from"]) == world] + self.named(world) + [d for d in gates if not d.get("press")]
        for door in press + [d for d in rest if (d["from"], d["to"]) not in pressed_pairs]:
            key = (door["from"], door["volume"] or tuple(door["spot"]))
            pair = (door["from"], door["to"])
            if key in taken or (door["source"] == "navigator" and pair in {(d["from"], d["to"]) for d in out}):
                continue
            taken.add(key)
            out.append(door)
        return out

    def route(self, start, goal, avoid=lambda zone: False):
        """The doors from `start` to `goal` (fewest first), or None when no way is known."""
        if start == goal:
            return []
        if world_of(start) != world_of(goal):
            return None
        links = collections.defaultdict(list)
        for door in self.doors(world_of(start)):
            links[door["from"]].append(door)
        back, queue = {start: None}, collections.deque([start])
        while queue:
            here = queue.popleft()
            for door in links[here]:
                there = door["to"]
                if there in back or (there != goal and avoid(there)) or (there == goal and avoid(goal)):
                    continue
                back[there] = door
                if there == goal:
                    path = []
                    while back[there] is not None:
                        path.append(back[there])
                        there = back[there]["from"]
                    return path[::-1]
                queue.append(there)
        return None

    def exit_from(self, zone):
        """A known door out of a building zone, back toward where its route came from."""
        out = [door for door in self.doors(world_of(zone)) if door["from"] == zone]
        return out[0] if out else None

    def front(self, door):
        """Where to land before walking through a door: FRONT units from its spot, toward the
        walkable points around it."""
        spot = door["spot"]
        read = self.zone(door["from"])
        around = [p for p in (read.nav if read else ()) if flat(p, spot) < NAV_AROUND]
        if not around and read and read.nav:
            around = [min(read.nav, key=lambda p: flat(p, spot))]
        if not around:
            return None
        cx, cy = sum(p[0] for p in around) / len(around), sum(p[1] for p in around) / len(around)
        length = math.hypot(cx - spot[0], cy - spot[1])
        if length < 1:
            return None
        return [round(spot[0] + (cx - spot[0]) / length * FRONT, 1), round(spot[1] + (cy - spot[1]) / length * FRONT, 1), spot[2]]

    # --- doors seen ---------------------------------------------------------------------------

    def learn(self, from_zone, last_positions, to_zone):
        """A zone change was seen: put it down to the door-like volume nearest the last places he
        stood. Returns the door, or None when no such volume is near (then nothing is kept).

        Only a wizard who was walking toward that volume went through it. One standing still
        (or walking away) was moved by something else: the Home, Go To Hub or Recall key, a
        trip home for health or mana. Those are not doors and are not kept."""
        if not from_zone or not to_zone or from_zone == to_zone or world_of(from_zone) != world_of(to_zone):
            return None
        read = self.zone(from_zone)
        if not read:
            return None
        best = None
        for name, spot in read.doorish().items():
            gap = min((flat(spot, p) for p in last_positions), default=float("inf"))
            if gap <= NEAR_DOOR and (best is None or gap < best[0]):
                best = (gap, name, spot)
        if best is None or not walked_toward(best[2], last_positions):
            return None
        door = {"from": from_zone, "to": to_zone, "spot": list(best[2]), "volume": best[1], "source": "seen"}
        self._seen = [d for d in self._seen if (d["from"], d["volume"]) != (from_zone, best[1])] + [door]
        self._store()
        return door

    def _load(self):
        if not self.store_file:
            return []
        try:
            with open(self.store_file, encoding="utf-8") as f:
                body = json.load(f)
            return [d for d in body.get("doors", []) if isinstance(d, dict) and {"from", "to", "spot", "volume"} <= set(d)]
        except (OSError, ValueError, AttributeError):
            return []

    def _store(self):
        if not self.store_file:
            return
        try:
            with open(self.store_file + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"version": 1, "doors": self._seen}, f, indent=1)
            os.replace(self.store_file + ".tmp", self.store_file)
        except OSError:
            pass


def walked_toward(spot, positions, by=APPROACH) -> bool:
    """True when the positions, oldest first, close in on the spot by at least `by` units."""
    if len(positions) < 2:
        return False
    return flat(spot, positions[-1]) <= flat(spot, positions[0]) - by


class DoorWatch:
    """Fed the zone and position about twice a second; reports each zone change once."""

    def __init__(self, keep=8):
        self.zone = None
        self.recent = collections.deque(maxlen=keep)

    def feed(self, zone, position):
        """Returns (zone left, last positions there, zone arrived in) on a change, else None."""
        if not zone:
            return None  # loading
        if zone != self.zone:
            left, positions = self.zone, list(self.recent)
            self.zone = zone
            self.recent.clear()
            if position:
                self.recent.append(tuple(position))
            return (left, positions, zone) if left else None
        if position:
            self.recent.append(tuple(position))
        return None
