"""Where the mobs of a zone walk: each one's patrol path, from its positions seen over time.

The user, 2026-11-29, after patrols walked into him while he waited out a jump's hold: "I thought
we were mapping enemy paths" "and going around them", then "cant he just walk around that said
path" "until he can jump" "and then after jumping make sure hes not in line with the parth".
A landing clear of where a mob stands at the moment of the jump is not enough: mobs walk a beat,
and he stands at the landing for the whole hold. So every read of the zone's mobs during a move
goes in here, and each mob's recent positions make its patrol path. A moving mob's way ahead
(AHEAD along its last heading) counts as its path too: that is where it walks next.

Danger is what the rulebook measures against: every point of those paths, plus where the mobs
stand now and where they head. Landings keep clear of it (teleport_governor.clear_landing), walks
are routed around it (travel.Graph.route's extra cost) and wait while a mob is on the way ahead
(travel.walk's look).

Plain logic on plain values: nothing here reads the game.
"""
from __future__ import annotations

import collections
import math

KEEP_SECONDS = 600.0      # a beat seen in the last ten minutes counts
MOST_POINTS = 80          # per mob
STEP = 250.0              # spacing of the points laid along a path
LOST_SECONDS = 120.0      # a mob not seen this long (killed, or gone) no longer counts
AHEAD = 1500.0            # a moving mob's way ahead, along its last heading, counts as its path
MOVED = 40.0              # a mob that moved less than this between two reads stood still
CELL = 1000.0             # grid cell of Danger's lookups
HEADING_FRESH = 10.0      # a mob seen walking this recently still walks (reads come every few seconds)


def flat(a, b) -> float:
    return math.hypot(a[0] - b[0], a[1] - b[1])


def _to_segment(a, b, p) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


def _along(a, b, step=STEP):
    """Points from a to b (b included, a not), at most `step` apart."""
    pieces = max(1, int(math.ceil(flat(a, b) / step)))
    return [(a[0] + (b[0] - a[0]) * i / pieces, a[1] + (b[1] - a[1]) * i / pieces) for i in range(1, pieces + 1)]


class Danger:
    """Points to keep clear of, flat (x, y), with quick nearest-distance lookups."""

    def __init__(self, points=(), cell=CELL):
        self.cell = cell
        self.points = [(float(p[0]), float(p[1])) for p in points]
        self.grid = collections.defaultdict(list)
        for p in self.points:
            self.grid[(int(p[0] // cell), int(p[1] // cell))].append(p)

    def __len__(self):
        return len(self.points)

    def clearance(self, xy, cap=math.inf) -> float:
        """xy's flat distance from the nearest point (cap or more when none is nearer than cap)."""
        if not self.points:
            return math.inf
        if cap == math.inf:
            return min(flat(p, xy) for p in self.points)
        rings = int(math.ceil(cap / self.cell))
        cx, cy = int(xy[0] // self.cell), int(xy[1] // self.cell)
        best = math.inf
        for ix in range(cx - rings, cx + rings + 1):
            for iy in range(cy - rings, cy + rings + 1):
                for p in self.grid.get((ix, iy), ()):
                    d = flat(p, xy)
                    if d < best:
                        best = d
        return best

    def way_clearance(self, a, b, cap=math.inf) -> float:
        """The least clearance along the straight way from a to b."""
        return min([self.clearance(a, cap)] + [self.clearance(p, cap) for p in _along(a, b, 200.0)])


class Patrols:
    def __init__(self, keep=KEEP_SECONDS):
        self.keep = keep
        self.zones = {}       # zone -> {mob key: deque of (t, x, y, z)}, t when last seen there
        self.moved = {}       # (zone, mob key) -> when it was last seen to move
        self.latest = {}      # zone -> (t, [(x, y, z)] of the mobs, his (x, y, z) or None)

    def see(self, zone, now, mobs, me=None):
        """A read of the zone's mobs: [(key, x, y, z)], the key telling one mob from another;
        `me` is where he stood then."""
        if not zone:
            return
        beats = self.zones.setdefault(zone, {})
        for key, x, y, z in mobs:
            track = beats.setdefault(key, collections.deque(maxlen=MOST_POINTS))
            if not track or flat(track[-1][1:3], (x, y)) > MOVED:
                track.append((now, float(x), float(y), float(z)))
                if len(track) > 1:
                    self.moved[(zone, key)] = now
            else:   # it stood still: its spot, seen now
                track[-1] = (now,) + track[-1][1:]
        self.latest[zone] = (now, [(float(x), float(y), float(z)) for _key, x, y, z in mobs], me)
        self._forget(zone, now)

    def _forget(self, zone, now):
        beats = self.zones.get(zone, {})
        for key in list(beats):
            track = beats[key]
            while len(track) > 1 and now - track[0][0] > self.keep:
                track.popleft()
            if not track or now - track[-1][0] > LOST_SECONDS:
                beats.pop(key, None)
                self.moved.pop((zone, key), None)

    def paths(self, zone, now):
        """Each mob's patrol path: its recent (x, y, z), oldest first."""
        self._forget(zone, now)
        return [[p[1:] for p in track] for track in self.zones.get(zone, {}).values() if track]

    def heading(self, zone, now):
        """[(x, y, dx, dy)] of each mob seen walking in the last HEADING_FRESH seconds: where it is
        and its heading (a unit vector)."""
        self._forget(zone, now)
        out = []
        for key, track in self.zones.get(zone, {}).items():
            if len(track) < 2 or now - self.moved.get((zone, key), -math.inf) > HEADING_FRESH:
                continue
            a, b = track[-2][1:], track[-1][1:]
            span = flat(a, b)
            if span > MOVED:
                out.append((b[0], b[1], (b[0] - a[0]) / span, (b[1] - a[1]) / span))
        return out

    def now_at(self, zone, now, fresh=10.0):
        """Where the mobs stood at the last read, if it is at most `fresh` seconds old."""
        when, spots, _me = self.latest.get(zone, (None, [], None))
        return list(spots) if when is not None and now - when <= fresh else []

    def danger(self, zone, now, spare=None, spare_radius=0.0, paths=True, moving=False):
        """Danger of the zone: where its mobs stand and head now (each heading AHEAD long), and with
        `paths` every patrol path seen; with `moving` only the mobs that walk, where they are and
        head. Points within spare_radius of `spare` (x, y) are left out."""
        points = []
        if not moving:
            for spot in self.now_at(zone, now, fresh=math.inf):
                points.append(spot[:2])
        for x, y, dx, dy in self.heading(zone, now):
            points.append((x, y))
            points.extend(_along((x, y), (x + dx * AHEAD, y + dy * AHEAD)))
        if paths and not moving:
            for path in self.paths(zone, now):
                points.append(path[0][:2])
                for a, b in zip(path, path[1:]):
                    points.extend(_along(a, b))
        if spare is not None and spare_radius > 0:
            points = [p for p in points if flat(p, spare) > spare_radius]
        return Danger(points)

    def before_duel(self, zone, now, fresh=15.0):
        """At the last read before a duel: (where he stood, the nearest mob's distance then, how
        many seconds ago), or None."""
        when, spots, me = self.latest.get(zone, (None, [], None))
        if when is None or me is None or now - when > fresh:
            return None
        nearest = min((flat(s, me) for s in spots), default=math.inf)
        return me, nearest, now - when
