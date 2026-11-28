"""The last ways out, when nothing the engine does moves the wizard any more (not in Deimos).

On 2026-11-28 (20:26-20:40Z) a door took him out of the zone a search was planned for, the search
kept jumping to that zone's points, and he ended 27,000 units out in the void beside the dorm. From
there every teleport home was too far or blocked, there was no door in front of him, the dorm
button did nothing (he was home already) and the stall check only restarted the loops, four times.
The user: "you gotta fix this thing" "if you notice this and nothing is working".

Three signs that nothing works:
- off the map: he has stood far from every walkable point of his zone (its navigation graph),
  rooms included, for OFF_MAP_SECONDS;
- dead moves: DEAD_MOVES teleports in a row, over DEAD_MOVES_SECONDS at least, each aimed
  somewhere else, left him where he stood;
- home: leaving home failed HOME_EXIT_FAILS times in a row.

The ways out (ladder()), tried in order until one works:
- "relog": logging out to the character screen and back in;
- "hub": the game's Go To Hub key, out of any zone (the dorm included) to the hub of his world;
- "dorm": the game's dorm button, home (it does nothing at home, so it is not tried there).
Off the map, or when his position will not change, logging out and in comes first: past the
dorm's bounds on 2026-11-28 the game refused every change of position, the engine's jumps and
eight jumps back alike, and the hub button never loaded a zone. For a home exit that keeps
failing while he stands on the map, the game's own teleports come first.
One worked when afterwards he stands on his zone's map and the zone or his spot changed
(worked()); logging out and in worked when he is back in the world on its map, wherever he
stands (the game puts him back where he logged out). Then the planned routes are dropped and the loops start over, so questing plans
from where he is. A way out tried in the last RETRY_WINDOW seconds is not tried again: if the
same sign comes back soon after one worked, the next one is used. When every one was tried
lately, the user is told and nothing more is tried until the window has passed.

Pure: no game and no asyncio, so it is tested anywhere.
"""

OFF_MAP_SECONDS = 45.0
DEAD_MOVES = 8
DEAD_MOVES_SECONDS = 180.0
DEAD_MOVE_FROM = 600.0    # a teleport aimed at least this far off counts when it leaves him in place
DEAD_MOVE_STILL = 100.0   # ...and he moved less than this
HOME_EXIT_FAILS = 4
RETRY_WINDOW = 600.0
MOVED = 300.0             # a way out that leaves him in his zone must move him at least this far
# Off the map: farther than this from every walkable point of the zone, as teleport_governor's
# off_graph limit, which refuses jumps to such places (the tests keep the two equal).
OFF_MAP = 2500.0

WORDS = {"hub": "the Go To Hub key", "dorm": "the dorm button", "relog": "logging out and back in"}


def reason(off_map_for, dead_moves, dead_for, home_exit_fails):
    """(sign, why in plain words) when nothing works, else None. Signs: "off_map", "dead_moves", "home".

    off_map_for: seconds he has stood off his zone's map (0: on it, or not known);
    dead_moves, dead_for: teleports in a row that left him in place, and the seconds since the first;
    home_exit_fails: tries in a row to leave home that failed."""
    if off_map_for >= OFF_MAP_SECONDS:
        return "off_map", f"he has stood off the zone's map for {round(off_map_for)} s"
    if dead_moves >= DEAD_MOVES and dead_for >= DEAD_MOVES_SECONDS:
        return "dead_moves", f"{dead_moves} teleports in a row left him where he stood"
    if home_exit_fails >= HOME_EXIT_FAILS:
        return "home", f"leaving home failed {home_exit_fails} times in a row"
    return None


def ladder(sign, at_home, in_home_world):
    """The ways out to try for `sign` where he is, in order."""
    if at_home:
        teleports = ("hub",)   # the dorm button does nothing at home (2026-11-28 20:34-20:40Z: six presses)
    elif in_home_world:
        teleports = ("dorm", "hub")
    else:
        teleports = ("hub", "dorm")
    if sign == "home":
        return teleports + ("relog",)
    return ("relog",) + teleports   # the game takes no change of position from him: no teleport of its own either


def left_to_try(history, rungs, now):
    """The ways out of `rungs` not tried in the last RETRY_WINDOW seconds. history: (when, rung, worked)."""
    lately = {rung for when, rung, _worked in history if now - when <= RETRY_WINDOW}
    return [rung for rung in rungs if rung not in lately]


def worked(before, after, after_off_map, rung=None):
    """Whether a way out got him somewhere. before/after: (zone, x, y), or None when unreadable;
    after_off_map: his distance from the zone's map afterwards (None: not known)."""
    if after is None or not after[0]:
        return False
    if after_off_map is not None and after_off_map > OFF_MAP:
        return False
    if rung == "relog" or before is None or after[0] != before[0]:
        return True
    return ((after[1] - before[1]) ** 2 + (after[2] - before[2]) ** 2) ** 0.5 >= MOVED



class DeadMoves:
    """Teleports in a row that left him where he stood (mac_adapter counts each one)."""

    def __init__(self):
        self.count, self.since, self.last = 0, None, None

    def note(self, before, after, target, now):
        """One teleport: before/after are (zone, x, y) or None, target (x, y)."""
        if before is None or after is None:
            return
        last, self.last = self.last, after
        if last is not None and _moved(last, before):
            self.count, self.since = 0, None   # something else moved him since the last one
        if _moved(before, after):
            self.count, self.since = 0, None
            return
        if ((target[0] - before[1]) ** 2 + (target[1] - before[2]) ** 2) ** 0.5 < DEAD_MOVE_FROM:
            return   # aimed where he stands: staying there is no sign
        self.count += 1
        self.since = now if self.since is None else self.since

    def seconds(self, now):
        return 0.0 if self.since is None else now - self.since

    def reset(self):
        self.count, self.since, self.last = 0, None, None


def _moved(a, b):
    return a[0] != b[0] or ((b[1] - a[1]) ** 2 + (b[2] - a[2]) ** 2) ** 0.5 > DEAD_MOVE_STILL
