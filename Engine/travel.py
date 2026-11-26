"""How the wizard gets from place to place inside a zone: one jump, short hops, or on foot.

The user picks it in the app (2026-11-25: "maybe we can have a toggle for walking vs
teleporting"). Teleporting is what they prefer; walking is there for when teleports
cost too many clients.

- "jump": one teleport straight onto the target. The server undoes jumps much past
          FARTHEST_JUMP, so longer ones are refused before they are made.
- "hops": teleports of at most HOP_UNITS along the zone's navigation points, each one
          closer to the target and never past it, the last one onto the target.
- "walk": on foot along the zone's navigation graph. Where the graph has no way there, or
          walls stop him twice, the rest is done in short hops 3 s apart (long jumps lost
          the client on 2026-11-26).

A move shorter than WALK_FROM (a lift out of the ground, a step onto an NPC) is always a
teleport. Doors between zones are handled by the caller (mac_adapter's walk-in), and
questing's transit follows the same choice (engine.walking_teleport).
"""
from __future__ import annotations

import contextlib
import heapq

MODES = ("jump", "hops", "walk")
# The user prefers teleporting ("the teleporting works much better"). Hops 3 s apart, counted
# from the last jump, lost 1 client in about 170 jumps on 2026-11-25; walking lost none and
# stays one click away in the app.
DEFAULT = "hops"
HOP_UNITS = 1500.0
FARTHEST_JUMP = 10000.0
WALK_FROM = 300.0      # nearer than this a move is always a teleport
ARRIVED = 200.0
OFF_GRAPH = 1500.0     # farther than this from every navigation point, walking is not tried
BLOCKED_IN_A_ROW = 2

current = {"mode": DEFAULT}
_graphs = {}


def set_mode(name) -> bool:
    """Switch the way of moving; returns True when it changed."""
    if name not in MODES or name == current["mode"]:
        return False
    current["mode"] = name
    return True


def mode() -> str:
    return current["mode"]


def final_jump_limit(hop_limit: float) -> float:
    """How far the one plain jump at the end of a teleport may go.

    In jump mode, up to the server's reach (with the old 20% slack). In hops and walk mode,
    at most two hops: when no chain of hops gets closer, the jump used to go up to 12,000
    units anyway, the size that lost the client in Triton (2026-11-25, PR #25). Refusing
    leaves him in place, and the stuck handling takes over."""
    if hop_limit >= FARTHEST_JUMP:
        return FARTHEST_JUMP * 1.2
    return hop_limit * 2


def hop_limit() -> float:
    """The longest single teleport the current mode allows."""
    # Walk mode's fallback hops short too: on 2026-11-26 (01:30Z) walking found no way across
    # Triton Avenue and the fallback went in two 9,900-unit jumps; the second lost the client.
    return FARTHEST_JUMP if current["mode"] == "jump" else HOP_UNITS


def flat(a, b) -> float:
    return ((a.x - b.x) ** 2 + (a.y - b.y) ** 2) ** 0.5


class Graph:
    """A zone's navigation points and the links between them."""

    def __init__(self, vertices, edges):
        self.v = list(vertices)
        self.links = {i: set() for i in range(len(self.v))}
        for a, b in edges:
            if a in self.links and b in self.links and a != b:
                self.links[a].add(b)
                self.links[b].add(a)

    def nearest(self, xyz):
        return min(range(len(self.v)), key=lambda i: flat(self.v[i], xyz)) if self.v else None

    def route(self, start, goal):
        """Shortest chain of point indexes from start to goal, or None if they do not connect."""
        best, back, queue = {start: 0.0}, {}, [(0.0, start)]
        while queue:
            cost, here = heapq.heappop(queue)
            if here == goal:
                break
            if cost > best.get(here, float("inf")):
                continue
            for other in self.links[here]:
                step = cost + flat(self.v[here], self.v[other])
                if step < best.get(other, float("inf")):
                    best[other], back[other] = step, here
                    heapq.heappush(queue, (step, other))
        if goal != start and goal not in back:
            return None
        path = [goal]
        while path[-1] != start:
            path.append(back[path[-1]])
        return path[::-1]


def route_hop(graph, here, target, limit):
    """The point to hop to next along the walking route from `here` to `target`: the one
    furthest along the route that is within `limit` of `here` (and past where he stands), or
    None. Straight-line hops get stuck where a street winds (2026-11-26, Triton Avenue: after
    two hops no point within 5,000 units was nearer the exit, and he walked the rest for
    8 minutes)."""
    if not graph.v:
        return None
    start, goal = graph.nearest(here), graph.nearest(target)
    path = graph.route(start, goal)
    if not path or len(path) < 2:
        return None
    best = None
    for index, vertex in enumerate(path):
        if index == 0:
            continue
        point = graph.v[vertex]
        dx, dy, dz = point.x - here.x, point.y - here.y, point.z - here.z
        if (dx * dx + dy * dy + dz * dz) ** 0.5 <= limit:
            best = point
    return best


async def graph_for(client):
    zone = await client.zone_name()
    if zone not in _graphs:
        graph = Graph([], [])
        with contextlib.suppress(Exception):
            from src.teleport_math import load_wad, parse_nav_data
            wad = await load_wad(zone)
            vertices, edges = parse_nav_data(await wad.get_file("zone.nav"))
            graph = Graph(vertices, edges)
        _graphs[zone] = graph
    return _graphs[zone]


def _segment_distance(ax, ay, bx, by, px, py) -> float:
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    return ((px - (ax + t * dx)) ** 2 + (py - (ay + t * dy)) ** 2) ** 0.5


async def walk(client, xyz, trail=None, doors=()) -> str:
    """Walk to xyz along the zone's graph.

    Returns "arrived", "interrupted" (a duel, a loading screen or another zone), or why
    walking could not get there ("off the graph", "no way there", "blocked", "mode changed",
    "door in the way"): the caller then does the rest by teleport. `doors` are (x, y, clearance)
    of door volumes the walk must not pass through (a walk to the Myth school area went in
    through Bartleby's door, again and again: 2026-11-26 09:28Z)."""
    note = trail or (lambda *_a, **_k: None)
    mode_at_start = current["mode"]
    zone = await client.zone_name()
    graph = await graph_for(client)
    if not graph.v:
        return "off the graph"
    here = await client.body.position()
    start, goal = graph.nearest(here), graph.nearest(xyz)
    if flat(graph.v[start], here) > OFF_GRAPH:
        return "off the graph"
    path = graph.route(start, goal)
    if path is None:
        return "no way there"
    blocked = 0
    for index in path + [None]:
        if current["mode"] != mode_at_start:
            # The user switched travel mode in the app mid-walk: a 21,000-unit walk across
            # Cyclops Lane went on for 40 s after the switch to teleport (2026-11-26).
            note("walk_stopped", reason="travel mode changed", mode=current["mode"])
            return "mode changed"
        if await client.in_battle() or await client.is_loading() or await client.zone_name() != zone:
            return "interrupted"
        point = xyz if index is None else graph.v[index]
        here = await client.body.position()
        before = flat(here, point)
        if before < 60:
            continue
        if any(_segment_distance(here.x, here.y, point.x, point.y, dx, dy) < clearance for dx, dy, clearance in doors):
            note("walk_stopped", reason="a door is in the way")
            return "door in the way"
        note("walk", start=f"({here.x:.0f},{here.y:.0f})", to=f"({point.x:.0f},{point.y:.0f})")
        await client.goto(point.x, point.y)
        if await client.in_battle() or await client.is_loading() or await client.zone_name() != zone:
            return "interrupted"
        after = flat(await client.body.position(), point)
        if after > 150 and after > before * 0.6:
            blocked += 1
            note("walk_blocked", left=round(after))
            if blocked >= BLOCKED_IN_A_ROW:
                return "blocked"
        else:
            blocked = 0
    return "arrived" if flat(await client.body.position(), xyz) <= ARRIVED else "blocked"
