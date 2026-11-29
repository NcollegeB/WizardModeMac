"""How the wizard gets from place to place inside a zone: one jump, short hops, or on foot.

The user picks it in the app (2026-11-25: "maybe we can have a toggle for walking vs
teleporting"). Teleporting is what they prefer; walking is there for when teleports
cost too many clients.

- "jump": one teleport straight onto the target, up to the rulebook's jump_reach; the
          server undoes longer ones, so they are refused before they are made. When a rule
          holds the jump he waits for it, never a chain of hops (chains lost the client at their
          3rd to 5th hop, 2026-11-27) and never a walk instead (walks led him into fights,
          2026-11-28); a goal beyond one jump is reached in jumps a minute apart.
- "hops": teleports of at most hop_reach along the zone's walking route, never back to a
          place the same move has been, the last one onto the target; what the hops cannot
          get closer to is walked.
- "walk": on foot along the zone's navigation graph. Where the graph has no way there, or
          walls stop him twice, the rest is done in short hops (long jumps lost the client
          on 2026-11-26).

Every limit on teleports (how far, how often, when to walk instead) is in the rulebook,
teleport_governor.py; this module keeps the mode, the zone's navigation graph and the walk.
Doors between zones are handled by the rulebook's walk-in, and questing's transit follows
the same choice (engine.walking_teleport).
"""
from __future__ import annotations

import asyncio
import contextlib
import heapq

MODES = ("jump", "hops", "walk")
# The user prefers teleporting ("the teleporting works much better"). Hops 3 s apart, counted
# from the last jump, lost 1 client in about 170 jumps on 2026-11-25; walking lost none and
# stays one click away in the app.
DEFAULT = "hops"
ARRIVED = 200.0
OFF_GRAPH = 1500.0     # farther than this from every navigation point, walking is not tried
BLOCKED_IN_A_ROW = 2
LOOK_MOST = 60.0       # a walk's look-ahead never holds one stretch longer than this (its own limit is shorter)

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

    def nearest(self, xyz, height=False):
        """The index of the point nearest xyz, by x and y (or in 3D with height=True)."""
        if not self.v:
            return None
        if height:
            return min(range(len(self.v)), key=lambda i: flat(self.v[i], xyz) ** 2 + (self.v[i].z - xyz.z) ** 2)
        return min(range(len(self.v)), key=lambda i: flat(self.v[i], xyz))

    def route(self, start, goal, extra=None):
        """Shortest chain of point indexes from start to goal, or None if they do not connect.
        `extra(a, b)`, when given, adds to the length of the link from point a to point b: how a
        walk is routed around the mobs' patrol paths (teleport_governor.route_extra)."""
        best, back, queue = {start: 0.0}, {}, [(0.0, start)]
        while queue:
            cost, here = heapq.heappop(queue)
            if here == goal:
                break
            if cost > best.get(here, float("inf")):
                continue
            for other in self.links[here]:
                step = cost + flat(self.v[here], self.v[other])
                if extra is not None:
                    step += extra(self.v[here], self.v[other])
                if step < best.get(other, float("inf")):
                    best[other], back[other] = step, here
                    heapq.heappush(queue, (step, other))
        if goal != start and goal not in back:
            return None
        path = [goal]
        while path[-1] != start:
            path.append(back[path[-1]])
        return path[::-1]


def route_hop(graph, here, target, limit, avoid=None):
    """The point to hop to next along the walking route from `here` to `target`: the one
    furthest along the route that is within `limit` of `here` (and past where he stands), or
    None. Straight-line hops get stuck where a street winds (2026-11-26, Triton Avenue: after
    two hops no point within 5,000 units was nearer the exit, and he walked the rest for
    8 minutes). Points for which `avoid(point)` is true are passed over. The route starts and
    ends at the points nearest in height too: Triton Avenue has streets 2,000 units under
    others, and the nearest point by x and y alone can be on the wrong one."""
    if not graph.v:
        return None
    start, goal = graph.nearest(here, height=True), graph.nearest(target, height=True)
    path = graph.route(start, goal)
    if not path or len(path) < 2:
        return None
    best = None
    for index, vertex in enumerate(path):
        if index == 0:
            continue
        point = graph.v[vertex]
        dx, dy, dz = point.x - here.x, point.y - here.y, point.z - here.z
        if (dx * dx + dy * dy + dz * dz) ** 0.5 <= limit and not (avoid and avoid(point)):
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


def approach(graph, here, door, farthest):
    """The points of the walking route from `here` to `door` within `farthest` of the door, from
    the door back toward him: where he comes from, never past the door. On 2026-11-28 (21:17Z)
    the walkable point nearest 450 units from the Cyclops Lane door of the Commons lay 536 units
    past it, behind the gate; every jump there was put back by the game. Empty when the zone has
    no route there."""
    if not graph.v:
        return []
    start, goal = graph.nearest(here, height=True), graph.nearest(door, height=True)
    path = graph.route(start, goal)
    if not path:
        return []
    out = []
    for index in reversed(path):
        point = graph.v[index]
        if flat(point, door) > farthest:
            break
        out.append(point)
    return out


def _segment_distance(ax, ay, bx, by, px, py) -> float:
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
    return ((px - (ax + t * dx)) ** 2 + (py - (ay + t * dy)) ** 2) ** 0.5


async def walk(client, xyz, trail=None, doors=(), extra=None, look=None, check=None) -> str:
    """Walk to xyz along the zone's graph.

    Returns "arrived", "interrupted" (a duel, a loading screen or another zone), or why
    walking could not get there ("off the graph", "no way there", "blocked", "mode changed",
    "door in the way"): the caller then does the rest by teleport. `doors` are (x, y, clearance)
    of door volumes the walk must not pass through (a walk to the Myth school area went in
    through Bartleby's door, again and again: 2026-11-26 09:28Z). `extra` is the route's added
    cost (Graph.route). `look(here, point)`, when given, is asked before each stretch: the
    seconds to wait before walking it (a patrol on the way ahead), 0 to walk now. `check(here,
    points)`, when given, is asked once about the whole route: a reason not to walk it (it goes
    through a mob's patrol path), and the walk is then not made ("patrol in the way")."""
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
    path = graph.route(start, goal, extra)
    if path is None:
        return "no way there"
    if check is not None:
        reason = check(here, [graph.v[i] for i in path] + [xyz])
        if reason:
            note("walk_stopped", reason=reason)
            return "patrol in the way"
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
        if look is not None:
            waited = 0.0
            pause = await look(here, point)
            while pause > 0 and waited < LOOK_MOST:
                await asyncio.sleep(pause)
                waited += pause
                if await client.in_battle() or await client.is_loading() or await client.zone_name() != zone:
                    return "interrupted"
                here = await client.body.position()
                pause = await look(here, point)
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
