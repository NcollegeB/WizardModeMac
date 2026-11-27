"""Where the wizard rests, finds wisps and goes home: from the game's data and from what he has
seen, never from a list of Wizard City places (not in Deimos).

The engine used to name its places: the dorm room and two spots in it, the Commons as the one
place to rest, Ravenwood as the one place to walk through, three streets with mana wisps, the
Commons as the end of the potion trip. None of that holds for a wizard whose home is a house, or
in the next world. So each of them now comes from one of these:

- Home is the zone the game's own home teleport (the dorm button, the Home key) lands in, kept
  with the spot it put him on in the engine's learned data for this wizard (state_store.py). Until the engine has used it once, the homes
  Deimos's own potion route knows (the zone names in its navigate_to_ravenwood) stand in for it.
  The way out is the home zone's door data (door_map.py: a door seen, a named door, else the
  zone file's door-like volume nearest that spot).
- Rest zones are the worlds' hubs: the zone the game's Go To Hub key lands in (learned), and the
  hubs Deimos's own world trip knows (the zone names in its to_world).
- A zone to walk through is the zone home's door leads to, when it is not a hub itself and the
  navigator's zone map puts a hub next to it. Health comes back slowly there, and the way on
  leads through the hub, where it comes back faster.
- Wisps are looked for where he is, then in the zones of the same world nearest on the
  navigator's zone map (wizsprinter's traversalData/zoneMap.txt), never through a walled zone.
  What each look found is kept, and while questing the engine counts the wisps of every zone he
  arrives in: a zone where wisps were seen counts one step nearer, and one that had none on a
  full look, or could not be reached, is left out for a while.

Pure data: nothing here imports wizwalker or touches the running game.
"""
from __future__ import annotations

import collections
import json
import math
import os
import re
import time

VERSION = 1
ZONE_PATH = re.compile(r"^[A-Za-z]\w*(?:/\w+)+$")
EMPTY_FOR = 6 * 3600             # a zone that had no wisps of a kind is looked at again after this
UNREACHED_FOR = 24 * 3600        # a zone the navigator could not reach is tried again after this
SEEN_BONUS = 1                   # a zone where wisps were seen counts this many steps nearer


def world_of(zone) -> str:
    """"Krokotopia" for "Krokotopia/KT_Hub": the first part of a zone's path."""
    return (zone or "").split("/")[0]


# --- what Deimos's own code knows -------------------------------------------------------------

def zones_in(code) -> list:
    """The zone paths among a function's constants (its code object or the function itself), in
    the order they appear, nested functions and constant lists included.

    Deimos keeps the places its routes use inside its functions rather than as named settings:
    navigate_to_ravenwood matches the homes it knows, to_world lists each world's hub, and
    refill_potions checks for the zone its potion trip ends in. Reading them from there keeps
    the engine in step with the Deimos it runs, with no copy of the names in this repository."""
    code = getattr(code, "__code__", code)
    out = []

    def visit(value):
        if isinstance(value, str):
            if ZONE_PATH.match(value) and value not in out:
                out.append(value)
        elif isinstance(value, (tuple, frozenset)):
            for item in value:
                visit(item)
        elif hasattr(value, "co_consts"):
            for item in value.co_consts:
                visit(item)

    if code is not None:
        visit(code)
    return out


# --- the navigator's zone map -------------------------------------------------------------------

def zone_graph(lines, world=None) -> dict:
    """{zone: [neighbouring zones]} from wizsprinter's traversalData/zoneMap.txt, whose lines
    "A;B" (indented by depth) link two zones a wizard walks between. Only `world`'s zones when
    given. The links go both ways, in the file's order."""
    graph = collections.defaultdict(list)
    for line in lines:
        parts = [part.strip() for part in line.strip().split(";")]
        if len(parts) != 2 or not all(ZONE_PATH.match(part) for part in parts):
            continue
        a, b = parts
        if a == b or (world and (world_of(a) != world or world_of(b) != world)):
            continue
        if b not in graph[a]:
            graph[a].append(b)
        if a not in graph[b]:
            graph[b].append(a)
    return dict(graph)


def by_distance(graph, start, avoid=lambda zone: False) -> list:
    """[(zone, steps)] of every zone reachable from `start` on the map, nearest first (the map's
    own order breaks ties), `start` left out. A zone to avoid (walled) is neither listed nor
    walked through."""
    if start not in graph:
        return []
    seen, out, queue = {start}, [], collections.deque([(start, 0)])
    while queue:
        here, steps = queue.popleft()
        for there in graph.get(here, ()):
            if there in seen:
                continue
            seen.add(there)
            if avoid(there):
                continue
            out.append((there, steps + 1))
            queue.append((there, steps + 1))
    return out


# --- the way out of home ------------------------------------------------------------------------

def flat(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def exit_door(zone, known, doorish, near) -> dict | None:
    """The door to walk out of `zone` by.

    `known` are the doors door_map knows out of it (a door seen wins, then a named one, then the
    navigator's gate); `doorish` is the zone file's door-like volumes, {name: (x, y, z)}, used when
    no door out is known yet: the one nearest `near` (the spot the home teleport puts him on, or
    where he stands). Returns a door as door_map writes them ("to" is None when not known yet)."""
    known = [door for door in known or () if door.get("from") == zone and door.get("spot")]
    for source in ("seen", "named", "navigator"):
        for door in known:
            if door.get("source") == source:
                return door
    if known:
        return known[0]
    if not doorish:
        return None
    if near is None:
        if len(doorish) != 1:
            return None   # several doors and nothing to tell them apart: not guessed
        name, spot = next(iter(doorish.items()))
    else:
        name, spot = min(doorish.items(), key=lambda item: (flat(item[1], near), item[0]))
    return {"from": zone, "to": None, "spot": list(spot), "volume": name, "source": "zone file"}


# --- what has been learned ----------------------------------------------------------------------

class Places:
    """Home, hubs and wisps, learned while the engine runs and kept between runs: in `store`, the
    engine's learned-data record for the wizard (state_store.Learned, written whole, one per
    wizard), or in `store_file`.

    `home_zones` are the homes Deimos's potion route knows, `hubs` the hubs its world trip knows
    (both from zones_in). Both stand in until the game has shown the engine its own."""

    def __init__(self, store_file=None, home_zones=(), hubs=(), now=time.time, store=None):
        self.store_file = store_file
        self.store = store
        self.home_zones = [zone for zone in home_zones if zone]
        self.deimos_hubs = {}
        for zone in hubs:
            self.deimos_hubs.setdefault(world_of(zone), zone)
        self.now = now
        self.data = self._load()

    # home

    def home(self) -> str | None:
        """The zone the home teleport lands in: as seen, else the home Deimos knows that lies in a
        world with a hub (the others it knows are houses, outside every world), else None."""
        learned = (self.data.get("home") or {}).get("zone")
        if learned:
            return learned
        return next((zone for zone in self.home_zones if world_of(zone) in self.deimos_hubs), None)

    def is_home(self, zone) -> bool:
        """True in the home zone, and in any home Deimos knows (a wizard in one leaves by its door)."""
        return bool(zone) and (zone == self.home() or zone in self.home_zones)

    def home_in(self, world) -> bool:
        """True when home lies in `world`: there the home teleport keeps him in the world he is in."""
        return bool(world) and world_of(self.home()) == world

    def arrival(self):
        """The spot the home teleport put him on, (x, y, z), or None when not seen yet."""
        home = self.data.get("home") or {}
        spot = home.get("arrival")
        return tuple(spot) if spot and home.get("zone") == self.home() else None

    def leads_to(self) -> str | None:
        """The zone home's door led to the last time he walked out of it."""
        home = self.data.get("home") or {}
        return home.get("leads_to") if home.get("zone") == self.home() else None

    def learn_home(self, zone, arrival=None) -> bool:
        """The home teleport put him in `zone`, at `arrival`. True when that is news."""
        if not zone:
            return False
        old = self.data.get("home") or {}
        spot = [round(float(v), 2) for v in arrival] if arrival else old.get("arrival") if old.get("zone") == zone else None
        new = {"zone": zone, "arrival": spot, "leads_to": old.get("leads_to") if old.get("zone") == zone else None,
               "at": self.now()}
        changed = old.get("zone") != zone or old.get("arrival") != spot
        self.data["home"] = new
        self._save()
        return changed

    def learn_home_exit(self, zone, leads_to) -> None:
        """He walked out of home `zone` into `leads_to`."""
        if not zone or not leads_to or zone == leads_to:
            return
        home = self.data.get("home") or {}
        if home.get("zone") not in (None, zone):
            return
        if home.get("zone") is None:
            home = {"zone": zone, "arrival": None, "leads_to": None, "at": self.now()}
        if home.get("leads_to") != leads_to:
            home["leads_to"] = leads_to
            self.data["home"] = home
            self._save()

    # hubs, rest and walking through

    def learn_hub(self, world, zone) -> None:
        """The Go To Hub key put him in `zone`, in `world`."""
        if not world or not zone or world_of(zone) != world:
            return
        hubs = self.data.setdefault("hubs", {})
        if hubs.get(world) != zone:
            hubs[world] = zone
            self._save()

    def hub_of(self, world) -> str | None:
        return (self.data.get("hubs") or {}).get(world) or self.deimos_hubs.get(world)

    def rest_zones(self) -> set:
        return set((self.data.get("hubs") or {}).values()) | set(self.deimos_hubs.values())

    def is_rest(self, zone) -> bool:
        """A world's hub: no mobs, and health comes back quickest there."""
        return bool(zone) and zone in self.rest_zones()

    def is_pass_through(self, zone, graph, leads_to=None) -> bool:
        """The zone home's door leads to (`leads_to` when the door data says so, else as last
        walked), when it is not a hub and a hub is next to it on the map."""
        if not zone or zone != (leads_to or self.leads_to()) or self.is_rest(zone):
            return False
        return any(self.is_rest(next_to) for next_to in (graph or {}).get(zone, ()))

    # wisps

    def note_wisps(self, zone, mana=None, health=None) -> None:
        """What a look in `zone` found: how many mana and health wisps were there at all."""
        if not zone:
            return
        entry = dict((self.data.setdefault("wisps", {})).get(zone) or {})
        for kind, count in (("mana", mana), ("health", health)):
            if count is not None:
                entry[kind] = int(count)
                entry[kind + "_at"] = self.now()
        entry.pop("unreached_at", None)
        self.data["wisps"][zone] = entry
        self._save()

    def note_unreached(self, zone) -> None:
        if not zone:
            return
        entry = dict((self.data.setdefault("wisps", {})).get(zone) or {})
        entry["unreached_at"] = self.now()
        self.data["wisps"][zone] = entry
        self._save()

    def wisp_zones(self, graph, start, kind="mana", avoid=lambda zone: False, most=4) -> list:
        """The zones to look for `kind` wisps in, best first: nearest on the map, a zone where
        they were seen counting SEEN_BONUS steps nearer (and first among zones as near). Left out:
        walled zones (`avoid`), zones that had none within EMPTY_FOR, zones not reached within
        UNREACHED_FOR."""
        now = self.now()
        known = self.data.get("wisps") or {}
        picked = []
        for order, (zone, steps) in enumerate(by_distance(graph, start, avoid)):
            entry = known.get(zone) or {}
            if now - entry.get("unreached_at", -UNREACHED_FOR) < UNREACHED_FOR:
                continue
            count, at = entry.get(kind), entry.get(kind + "_at", 0)
            if count == 0 and now - at < EMPTY_FOR:
                continue
            picked.append((steps - (SEEN_BONUS if count else 0), 0 if count else 1, steps, order, zone))
        return [zone for *_rank, zone in sorted(picked)[:most]]

    # the file

    def reload(self) -> None:
        """Read what was learned again: the engine calls this once it knows which wizard is
        logged in, as each wizard has his own home."""
        self.data = self._load()

    def _load(self) -> dict:
        if self.store is not None:
            try:
                body = self.store.read()
            except Exception:  # noqa: BLE001 - nothing learned is better than a stopped engine
                body = None
        elif self.store_file:
            try:
                with open(self.store_file, encoding="utf-8") as f:
                    body = json.load(f)
            except (OSError, ValueError):
                return {"version": VERSION}
        else:
            return {"version": VERSION}
        if not isinstance(body, dict) or body.get("version") != VERSION:
            return {"version": VERSION}
        for key in ("home", "hubs", "wisps"):
            if key in body and not isinstance(body[key], dict):
                body.pop(key)
        return body

    def _save(self) -> None:
        if self.store is not None:
            try:
                self.store.write(self.data)
            except Exception:  # noqa: BLE001 - kept in memory, written with the next change
                pass
            return
        if not self.store_file:
            return
        try:
            with open(self.store_file + ".tmp", "w", encoding="utf-8") as f:
                json.dump(self.data, f, indent=1, sort_keys=True)
            os.replace(self.store_file + ".tmp", self.store_file)
        except OSError:
            pass
