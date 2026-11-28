"""Pauses the engine puts on questing, kept apart from the user's Questing switch.

Until 2026-11-26 the engine paused questing by writing the same flag the user's switch writes:
the side-quest hunt, a trip to the side-quest world, the membership wall and the Spiral door
each set it to off. Three things went wrong with that:
- a hunt that failed, hung or was cancelled could leave questing off for good;
- the stall check watched nothing while the flag was off, so a hunt that hung went unnoticed;
- the app read "questing off" from the status and saved it as the user's own setting, so the
  next Start began with Questing switched off.
The engine also turned questing back on when a hunt or a trip ended, even if the user had
switched it off meanwhile.

Now the user's switch is written only by the control file and at startup. The engine puts a
named hold on questing instead. Questing runs while the switch is on and no hold is active.

Each hold has:
- a reason the app shows ("Paused: looking for a side quest (40 s)");
- a limit: the longest the wizard may go without progress while it holds (no zone, position,
  objective, fight or health change). The stall check counts that time; a hold past its limit
  is released, logged as an incident and handed to stuck recovery. A hold that waits on
  purpose (the hunt's 10 minutes between rounds) renews itself with a longer limit first;
- what clears it besides its owner: a change of the Questing switch, a new Start.
A lasting hold has no limit. The membership wall and the Spiral door are lasting; the engine
stops right after it puts one on, so it only keeps questing still until then.

Pure: no game and no asyncio, so it is tested anywhere. The engine passes the clock and keeps
whatever it wants stopped with a hold (its task) in `Hold.task`; this module never touches it.
"""
from dataclasses import dataclass, field

# Events that clear holds besides their owner releasing them.
SWITCH = "switch"   # the user changed the Questing switch
START = "start"     # a new session (Start, or the engine attaching again after a lost client)

# name: (what the app shows after "Paused: ", seconds with no progress before it counts as
# stuck or None for lasting, what clears it). The limits leave room for the owner's own
# timeouts to fire first: the navigator's zone trips (300 s) in the hunt and the trip, and an
# NPC talk (70 s).
KINDS = {
    "side_quest_hunt": ("looking for a side quest", 360, (SWITCH, START)),
    "world_trip": ("going to the side-quest world", 360, (SWITCH, START)),
    "membership_wall": ("stopped at a membership wall", None, (SWITCH, START)),
    "spiral_door": ("the next quest step is in another world", None, (SWITCH, START)),
    "objective_changed": ("the objective changed (test run)", None, (SWITCH, START)),
    # The last ways out (last_resort.py): Go To Hub, the dorm button, logging out and in (150 s).
    "last_resort": ("getting him unstuck", 300, (SWITCH, START)),
}
DEFAULT_LIMIT = 360


def limit_of(name):
    """The usual limit of a kind of hold (seconds with no progress, None for lasting)."""
    return KINDS.get(name, (None, DEFAULT_LIMIT, ()))[1]


@dataclass(eq=False)
class Hold:
    name: str
    reason: str
    since: float
    limit: float | None = DEFAULT_LIMIT
    clears_on: tuple = (SWITCH, START)
    owner: str = ""
    detail: str = ""
    seen: float = 0.0      # last progress or renewal; the limit counts from here
    task: object = field(default=None, repr=False)

    @property
    def lasting(self) -> bool:
        return self.limit is None

    def overdue(self, now) -> bool:
        return self.limit is not None and now - self.seen > self.limit

    def text(self, now) -> str:
        """"looking for a side quest (40 s)", or with its detail "stopped at a membership wall:
        Colossus Boulevard"."""
        words = f"{self.reason}: {self.detail}" if self.detail else self.reason
        return words if self.lasting else f"{words} ({format_seconds(now - self.since)})"

    def as_status(self, now) -> dict:
        out = {"name": self.name, "reason": self.reason, "seconds": int(max(0, now - self.since))}
        if self.detail:
            out["detail"] = self.detail
        if self.limit is not None:
            out["limit"] = int(self.limit)
        return out


def format_seconds(seconds) -> str:
    seconds = int(max(0, seconds))
    if seconds < 90:
        return f"{seconds} s"
    if seconds < 5400:
        return f"{round(seconds / 60)} min"
    return f"{seconds // 3600} h {round(seconds % 3600 / 60)} min"


class Holds:
    """The active holds. `on_change` is called with no arguments whenever one is put on or
    released, so the engine can tell the questing loop at once."""

    def __init__(self, on_change=None):
        self._holds = {}
        self.on_change = on_change

    def _changed(self):
        if self.on_change is not None:
            self.on_change()

    def put(self, name, now, reason=None, limit=..., clears_on=None, owner="", detail="", task=None) -> Hold:
        """Hold questing under `name`. A hold of that name already on keeps its start time and
        is replaced (a new owner, task or limit). Unknown names need a reason; their limit
        defaults to DEFAULT_LIMIT. Returns the hold, which its owner hands back to release()."""
        kind_reason, kind_limit, kind_clears = KINDS.get(name, (None, DEFAULT_LIMIT, (SWITCH, START)))
        reason = reason or kind_reason
        if not reason:
            raise ValueError(f"hold {name!r} needs a reason")
        before = self._holds.get(name)
        hold = Hold(name=name, reason=reason, since=before.since if before else now,
                    limit=kind_limit if limit is ... else limit,
                    clears_on=tuple(kind_clears if clears_on is None else clears_on),
                    owner=owner, detail=detail, seen=now, task=task)
        self._holds[name] = hold
        if before is None:
            self._changed()
        return hold

    def release(self, which) -> Hold | None:
        """Take a hold off, by name or by the Hold put() returned. Given a Hold, nothing happens
        when another hold of the same name has replaced it since (an owner that was cancelled
        and finishes late must not release its successor's hold)."""
        name = which.name if isinstance(which, Hold) else which
        hold = self._holds.get(name)
        if hold is None or (isinstance(which, Hold) and hold is not which):
            return None
        del self._holds[name]
        self._changed()
        return hold

    def renew(self, name, now, limit=...) -> bool:
        """Its owner is still on it: the limit counts again from now (with a new limit if
        given, for a wait on purpose). False when no such hold is on."""
        hold = self._holds.get(name)
        if hold is None:
            return False
        hold.seen = now
        if limit is not ...:
            hold.limit = limit
        return True

    def progress(self, now):
        """The wizard made progress (the stall check saw a change): every limit counts again."""
        for hold in self._holds.values():
            hold.seen = now

    def get(self, name) -> Hold | None:
        return self._holds.get(name)

    def active(self) -> list:
        """The holds on, oldest first."""
        # A copy first: the engine's heartbeat thread reads the status while the loop changes holds.
        return sorted(list(self._holds.values()), key=lambda h: h.since)

    def __bool__(self):
        return bool(self._holds)

    def __len__(self):
        return len(self._holds)

    def overdue(self, now) -> list:
        """Holds past their limit, oldest first. They are still on: the caller releases them."""
        return [hold for hold in self.active() if hold.overdue(now)]

    def clear(self, event) -> list:
        """Release every hold that `event` (SWITCH, START) clears; the released ones, oldest
        first, so the caller can stop their tasks."""
        gone = [hold for hold in self.active() if event in hold.clears_on]
        for hold in gone:
            del self._holds[hold.name]
        if gone:
            self._changed()
        return gone

    def status(self, now) -> list:
        """For the status file: [{"name", "reason", "seconds", "limit"?, "detail"?}], oldest first."""
        return [hold.as_status(now) for hold in self.active()]

    def text(self, now) -> str | None:
        """"Paused: looking for a side quest (40 s)", or None when nothing holds questing."""
        holds = self.active()
        return "Paused: " + "; ".join(hold.text(now) for hold in holds) if holds else None

    def names(self) -> tuple:
        """The names on, sorted: part of the stall check's progress mark."""
        return tuple(sorted(self._holds))


def questing_runs(switch_on, holds, stopping=False) -> bool:
    """Questing runs while the user's switch is on, nothing holds it and the engine is not
    stopping."""
    return bool(switch_on) and not holds and not stopping


def overdue_reason(overdue, now) -> str:
    """The stall reason for holds past their limit, for the incident log and the notice."""
    parts = [f"paused for “{hold.reason}” with no progress for {format_seconds(now - hold.seen)}"
             for hold in overdue]
    return "; ".join(parts)
