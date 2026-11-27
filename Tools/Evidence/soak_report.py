#!/usr/bin/env python3
"""A scorecard for the engine's runs: one set of numbers for "stable", so every change can be
judged by the same measure (stability plan, package 4).

    python3 Tools/Evidence/soak_report.py [RUN_DIR] [--since TIME] [--until TIME] [--local]
                                          [--json] [--out DIR] [--name NAME ...]
    python3 Tools/Evidence/soak_report.py bundle [RUN_DIR] OUT.zip [--since TIME] [--all] [--name NAME ...]

RUN_DIR is the app's run folder, by default ~/Library/Application Support/WizardModeMac/run (or
WM_RUN_DIR). The folder is only read. TIME is an ISO time in UTC ("2026-11-26T21:00") or a span
back from the newest event ("8h", "90m", "2d").

What it reads:
- events.jsonl (engine.emit), its older parts (events.1.jsonl ...) and the big logs from before
  parts existed (learned/backup/logs/events-before-*.jsonl);
- actions.log (mac_adapter.trail, the flight recorder) and its parts the same way;
- incidents.jsonl (the engine's and the app's incident records).

What it counts, per run (one engine process) and per hour:
- client drops, each with the last ten actions before it, how long after a jump it came, and how
  long until the engine was back in the world; a client the engine closed itself is a game
  restart, not a drop;
- engine stops by reason (with the stop codes the app uses), stalls by reason and length;
- the longest stretch without quest progress (a change of the quest objective), leaving out
  loading screens, duels, Team Up waits, time out of the world and time with Questing switched
  off by the user;
- teleports asked for, and how each ended: jumped, walked instead, held back (and why); jumps the
  game refused or pulled back;
- pop-ups closed and by which rule, windows left alone, windows nobody had a rule for;
- restarts of the loops, of the game and of the engine;
- world and zone changes; switches that changed without a change from the window;
- input after a stop (the flight recorder after the engine said it had detached).

The report leaves out the wizard's name: text read from the game's windows (which can hold the
wizard's or another player's name) is never copied into it, home folders, mail and IP addresses
are blanked, and each --name (or WM_REDACT_NAMES, comma-separated) is removed wherever it shows.
`bundle` writes the same report together with redacted copies of the three logs, for a bug report.

actions.log carries a time of day only. Its lines are dated from events.jsonl: lines with less
than SILENCE between them belong together, and each such stretch gets the day on which the engine
logged events at the same minutes. A stretch no day fits stays undated and is counted apart.

Nothing here imports the game or Wine; it runs with the Mac's own python3 (3.9 and later).
"""
from __future__ import annotations

import argparse
import array
import calendar
import collections
import glob
import io
import json
import math
import os
import re
import statistics
import sys
import time
import zipfile

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, os.path.join(ROOT, "Engine"))
import lifecycle  # noqa: E402  the stop codes the app reads (pure; no game, no Wine)

DAY = 24 * 3600
SILENCE = 30 * 60            # a gap in actions.log this long may hide whole days
OUT_OF_ORDER = 5             # s: a line this much earlier than the one before it is not a day later
DEFAULT_RUN_DIR = os.path.join("~", "Library", "Application Support", "WizardModeMac", "run")

# The bar for "stable" (stability plan, section 7).
BAR_NO_PROGRESS = 180        # s without quest progress, outside loading screens, duels and Team Up
BAR_BACK_AFTER_DROP = 180    # s from a drop until the engine is in the world again
BAR_DROPS = (1, 4)           # at most one drop in four hours attached
LAST_ACTIONS = 10            # actions shown before each drop
CLOSED_BY_ENGINE = 60        # s: a lost client this soon after the engine closed the game was that
ENGINE_RESTART = 10 * 60     # s: a run this soon after one that ended unasked is a restart
JUMP_BEFORE_DROP = 3600      # s: further back than this, no jump "came before" a drop
EARLY = 120                  # s: a run's flight recorder lines can come this long before its first event
STILL_RUNNING = "still running when the logs end"

# --------------------------------------------------------------------------- what the logs say

# A new engine process: the first event of a session that is not a relaunch inside the process.
START_KINDS = frozenset({"starting_client", "attach_waiting_for_module", "engine_start"})
# The engine ended the game itself; the lost client that follows is that, not a drop.
ENGINE_CLOSED_GAME = {
    "stuck_game_restarted": "stuck on one step",
    "out_of_world_game_restarted": "out of the world",
    "frozen_client_closed": "frozen screen",
    "stuck_on_loading_screen": "stuck on a loading screen",
    "relogin_failed_restarting_game": "login failed",
}
# Pop-up closers that need no fields to name their rule. Builds before the one window policy
# (PR #39) logged each closer as an event of its own; their logs are still read.
CLOSED_BY_KIND = {
    "crash_dialog_closed": "Wine crash box",
    "quest_menu_closed": "quest menu",
    "upsell_closed": "membership offer (before the window policy)",
    "social_panel_closed": "social panel (before the window policy)",
    "invitation_declined": "invitation (before the window policy)",
    "reconnect_pressed": "reconnect box (before the window policy)",
    "spiral_map_closed": "Spiral map (before the window policy)",
}
LEFT_BY_KIND = {
    "screen_popup_unmatched": "screen watchdog: no rule matched",
    "screen_popup_no_safe_button": "screen watchdog: no safe button",
    "popup_left_alone": "social pop-up (before the window policy)",
    "social_panel_left_open": "social panel (before the window policy)",
}
# Engine pauses that builds before the holds (PR #32) made by switching Questing off.
PAUSED_BY_SWITCH = {
    "membership_wall": "membership wall",
    "hunt_side_quests": "side-quest hunt",
    "navigator_world_change_refused": "Spiral door",
}
# Every event the scorecard reads. Tests/EngineTests/test_soak_report.py fails when the engine
# stops logging one of them, except the ones only older builds logged.
EVENTS_READ = frozenset(
    {"starting_client", "attach_waiting_for_module", "engine_start", "engine_stop", "stop_requested", "closed",
     "relaunching", "client_lost", "engine_error", "task_error", "flags", "state", "stalled", "stuck_diagnosed",
     "stuck_action", "loops_restarted", "loops_retired", "team_up_queue", "team_up_joined", "team_up_cancelled",
     "team_up_gave_up", "place_changed", "world_changed", "world_trip", "world_trip_done", "world_trip_failed",
     "questing_held", "window_closed", "window_left_alone", "window_unknown", "window_hold_expired",
     "screen_popup_closed", "out_of_world_action"}
    | set(ENGINE_CLOSED_GAME) | set(CLOSED_BY_KIND) | set(LEFT_BY_KIND) | set(PAUSED_BY_SWITCH))
LEGACY_EVENTS = frozenset(set(CLOSED_BY_KIND) - {"crash_dialog_closed", "quest_menu_closed"}
                          | {"popup_left_alone", "social_panel_left_open"})

# actions.log kinds. A `teleport` line is a request; what follows it until the next one says
# how it ended. Both the builds before the teleport rulebook (PR #41) and the rulebook are read.
WALKED_INSTEAD = frozenset({"short_step_walked", "walked", "teleport_avoided", "hops_walked"})
HELD_BACK = frozenset({"teleport_skipped", "teleport_blocked", "door_blocked", "teleport_too_far", "walk_skipped"})
# (The rulebook's teleport_outcome judges the jump before, so it says nothing about this request.)
JUMPED = frozenset({"hop", "teleport_refused", "walk_in"})
GATE_REFUSED = frozenset({"refused", "refused_after_stop"})   # a move refused by the engine itself
INPUT_KINDS = frozenset({"key", "click", "teleport", "hop", "walk", "walk_in", "short_step_walked",
                         "door_press_x", "lifted"})
WORLD_BUSY = frozenset({"world_busy", "world_idle"})
KEPT_KINDS = (WALKED_INSTEAD | HELD_BACK | JUMPED | GATE_REFUSED | INPUT_KINDS | WORLD_BUSY
              | {"teleport", "teleport_snapped_back", "teleport_outcome", "hop_refused"})
# Lines only the teleport rulebook writes (merged in #41, taken back out in #59 until it returns),
# and one only older builds wrote. Logs from either build can be in the run folder.
RULEBOOK_TRAIL = frozenset({"teleport_outcome", "hop_refused", "hops_walked"})
LEGACY_TRAIL = frozenset({"refused_after_stop"})

# Fields that hold text read from the game's windows: names of the wizard and of other players
# can be in them. The report never shows them; a bundle blanks them.
GAME_TEXT = "[game text removed]"
GAME_TEXT_FIELDS = frozenset({"text", "texts", "message", "prompt", "options", "windows"})
TRAIL_TEXT_FIELDS = frozenset({"text", "texts", "message", "prompt"})

_HOME = re.compile(r"(?i)(/Users/|/home/|drive_c/users/|[A-Z]:\\{1,2}users\\{1,2})([^/\\\s\"',;:)]+)")
_MAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_IPV4 = re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])")


class Redactor:
    """Removes what names the player: the given names (any case), home folders, mail and IP
    addresses. Text read from the game is dropped by the callers (GAME_TEXT_FIELDS)."""

    def __init__(self, names=()):
        names = sorted({n.strip() for n in names if n and n.strip()}, key=len, reverse=True)
        self.names = re.compile("|".join(re.escape(n) for n in names), re.I) if names else None

    def text(self, value):
        if not isinstance(value, str):
            return value
        value = _HOME.sub(lambda m: m.group(1) + "<user>", value)
        value = _MAIL.sub("<mail>", value)
        value = _IPV4.sub("<ip>", value)
        if self.names is not None:
            value = self.names.sub("<name>", value)
        return value

    def value(self, value, key=None):
        """Any JSON value, with game text blanked and every string cleaned."""
        if key in GAME_TEXT_FIELDS and value not in (None, "", [], {}):
            return GAME_TEXT
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, list):
            if key in ("last_actions", "lines"):
                return [self.line(v) if isinstance(v, str) else self.value(v) for v in value]
            return [self.value(v) for v in value]
        if isinstance(value, dict):
            return {self.text(k): self.value(v, k) for k, v in value.items()}
        return value

    def trail(self, line):
        """One actions.log line with game text blanked and the rest cleaned."""
        parsed = parse_trail_line(line)
        if parsed is None:
            return self.text(line)
        pairs = parsed[2]
        stamp, kind = line.split(" ", 2)[:2]
        rest = " ".join(f"{k}={GAME_TEXT if k in TRAIL_TEXT_FIELDS and v else v}" for k, v in pairs)
        return self.text(f"{stamp} {kind} {rest}".rstrip())

    def line(self, line):
        """A line of an incident or of last_actions: an event, a trail line or plain text."""
        stripped = line.strip()
        if stripped.startswith("{"):
            try:
                body = json.loads(stripped)
            except ValueError:
                return self.text(line)
            if isinstance(body, dict):
                return json.dumps(self.value(body), sort_keys=True)
        if parse_trail_line(line) is not None:
            return self.trail(line)
        return self.text(line)


# --------------------------------------------------------------------------- reading the logs

def iso_seconds(text):
    """engine.emit's "2026-11-26T21:19:03.123Z" (or a plain "2026-11-26T21:19") as epoch seconds."""
    if not isinstance(text, str):
        return None
    m = re.match(r"^(\d{4})-(\d\d)-(\d\d)[T ](\d\d):(\d\d)(?::(\d\d)(?:\.(\d+))?)?Z?$", text.strip())
    if not m:
        return None
    y, mo, d, h, mi = (int(m.group(i)) for i in range(1, 6))
    s = int(m.group(6) or 0)
    try:
        seconds = calendar.timegm((y, mo, d, h, mi, s, 0, 0, 0))
    except (ValueError, OverflowError):
        return None
    return seconds + (float("0." + m.group(7)) if m.group(7) else 0.0)


def log_parts(run_dir, name):
    """Every part of one of the engine's logs, oldest first (state_store.RotatingLog): the big logs
    from before parts existed, then NAME.4.EXT .. NAME.1.EXT, then the live NAME.EXT. Ordered by
    name, not by file time: a copied folder loses the times."""
    base, ext = os.path.splitext(name)
    parts = sorted(glob.glob(os.path.join(run_dir, "learned", "backup", "logs", f"{base}-before-*{ext}")))
    numbered = []
    for path in glob.glob(os.path.join(run_dir, f"{base}.*{ext}")):
        middle = os.path.basename(path)[len(base) + 1:len(os.path.basename(path)) - len(ext)]
        if middle.isdigit():
            numbered.append((int(middle), path))
    parts += [path for _, path in sorted(numbered, reverse=True)]
    live = os.path.join(run_dir, name)
    if os.path.isfile(live):
        parts.append(live)
    return parts


def _lines(path):
    with open(path, "rb") as f:
        for raw in f:
            yield raw.decode("utf-8", "replace").rstrip("\r\n")


def read_events(paths):
    """(events oldest first, each with "_t" in epoch seconds; lines that were not events)."""
    events, bad = [], 0
    for path in paths:
        for line in _lines(path):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except ValueError:
                bad += 1
                continue
            t = iso_seconds(event.get("t")) if isinstance(event, dict) else None
            if t is None or not isinstance(event.get("kind"), str):
                bad += 1
                continue
            event["_t"] = t
            events.append(event)
    events.sort(key=lambda e: e["_t"])   # stable: lines of the same millisecond keep their order
    return events, bad


_TRAIL = re.compile(r"^(\d\d):(\d\d):(\d\d)(?:\.(\d{1,6}))? (\S+)(?: (.*))?$")


def parse_trail_line(line):
    """mac_adapter.trail's "HH:MM:SS.mmm kind k=v k=v" as (time of day in s, kind, [(k, v)]). A
    token without "=" belongs to the value before it (values may hold spaces), as the app reads it
    (ActivityText.parseAction)."""
    m = _TRAIL.match(line.rstrip("\r\n"))
    if not m:
        return None
    h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if h > 23 or mi > 59 or s > 60:
        return None
    tod = h * 3600 + mi * 60 + s + (float("0." + m.group(4)) if m.group(4) else 0.0)
    pairs = []
    for token in (m.group(6) or "").split(" "):
        eq = token.find("=")
        if eq > 0:
            pairs.append([token[:eq], token[eq + 1:]])
        elif pairs:
            pairs[-1][1] += " " + token
    return tod, m.group(5), [tuple(p) for p in pairs]


class Action:
    """One line of actions.log the scorecard looks at. `t` is set by dating (None: undated)."""
    __slots__ = ("index", "tod", "kind", "rest", "t", "_fields")

    def __init__(self, index, tod, kind, rest):
        self.index, self.tod, self.kind, self.rest, self.t, self._fields = index, tod, kind, rest, None, None

    @property
    def fields(self):
        if self._fields is None:
            parsed = parse_trail_line("00:00:00.000 " + self.kind + (" " + self.rest if self.rest else ""))
            self._fields = dict(parsed[2]) if parsed else {}
        return self._fields

    def line(self):
        stamp = time.strftime("%H:%M:%S", time.gmtime(self.tod)) + f".{int(round(self.tod * 1000)) % 1000:03d}"
        return f"{stamp} {self.kind} {self.rest}".rstrip()


def read_actions(paths):
    """(every line's time of day, in file order; the lines worth keeping as Actions; bad lines).
    Only the kinds the scorecard counts are kept, so a log of a million lines stays small."""
    tods, kept, bad = array.array("d"), [], 0
    for path in paths:
        for line in _lines(path):
            if not line.strip():
                continue
            m = _TRAIL.match(line)
            if not m:
                bad += 1
                continue
            h, mi, s = int(m.group(1)), int(m.group(2)), int(m.group(3))
            tod = h * 3600 + mi * 60 + s + (float("0." + m.group(4)) if m.group(4) else 0.0)
            if m.group(5) in KEPT_KINDS:
                kept.append(Action(len(tods), tod, sys.intern(m.group(5)), m.group(6) or ""))
            tods.append(tod)
    return tods, kept, bad


def date_lines(tods, event_times):
    """A time for each actions.log line (NaN when no day fits), from its time of day.

    Lines less than SILENCE apart are one stretch: their times follow from the gaps between them
    (a line up to OUT_OF_ORDER earlier than the one before it was written out of order, not a day
    later).
    Each stretch takes the day on which events.jsonl shows the engine running at the most of the
    stretch's minutes, never earlier than the stretch before it. A stretch no day fits follows on
    from the stretch before it as if no day had passed; with none before it, it stays undated."""
    times = array.array("d", [math.nan]) * len(tods)
    if not len(tods):
        return times
    near = set()
    for t in event_times:
        m = int(t // 60)
        near.update((m - 1, m, m + 1))
    days = sorted({m // 1440 for m in near} | {m // 1440 - 1 for m in near})
    stretches, start, offsets, at = [], 0, [0.0], 0.0
    for i in range(1, len(tods)):
        gap = (tods[i] - tods[i - 1]) % DAY
        if gap > DAY - OUT_OF_ORDER:
            gap -= DAY          # written a moment out of order
        if gap >= SILENCE:
            stretches.append((start, offsets))
            start, offsets, at = i, [0.0], 0.0
        else:
            at += gap
            offsets.append(at)
    stretches.append((start, offsets))
    floor, last_end, last_tod = -math.inf, None, None
    for start, offsets in stretches:
        tod0 = tods[start]
        minutes = {int((tod0 + off) // 60) for off in offsets}
        best, best_score = None, 0
        for day in days:
            base = day * DAY + tod0
            if base < floor + SILENCE - 1:
                continue        # it began at least SILENCE after the stretch before it
            score = sum(1 for m in minutes if day * 1440 + m in near)
            if score > best_score:
                best, best_score = base, score
        if best is None and last_end is not None:
            best = last_end + (tod0 - last_tod) % DAY
        if best is None:
            continue
        for k, off in enumerate(offsets):
            times[start + k] = best + off
        floor = last_end = best + offsets[-1]
        last_tod = tods[start + len(offsets) - 1]
    return times


def read_incidents(path):
    incidents, bad = [], 0
    if not os.path.isfile(path):
        return incidents, bad
    for line in _lines(path):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
            record["_t"] = float(record["time"])
        except (ValueError, KeyError, TypeError):
            bad += 1
            continue
        incidents.append(record)
    incidents.sort(key=lambda r: r["_t"])
    return incidents, bad


class Logs:
    """Everything read from one run folder, actions dated."""

    def __init__(self, run_dir):
        self.run_dir = run_dir
        self.event_paths = log_parts(run_dir, "events.jsonl")
        self.action_paths = log_parts(run_dir, "actions.log")
        self.events, self.bad_events = read_events(self.event_paths)
        self.tods, self.actions, self.bad_actions = read_actions(self.action_paths)
        self.times = date_lines(self.tods, [e["_t"] for e in self.events])
        for action in self.actions:
            t = self.times[action.index]
            action.t = None if math.isnan(t) else t
        self.incidents, self.bad_incidents = read_incidents(os.path.join(run_dir, "incidents.jsonl"))

    def limit(self, since=None, until=None):
        if since is None and until is None:
            return
        lo = -math.inf if since is None else since
        hi = math.inf if until is None else until
        self.events = [e for e in self.events if lo <= e["_t"] <= hi]
        self.actions = [a for a in self.actions if a.t is None or lo <= a.t <= hi]
        self.incidents = [r for r in self.incidents if lo <= r["_t"] <= hi]


# --------------------------------------------------------------------------- runs

class Run:
    """One engine process: from its first event to its last. Sessions inside it are attaches:
    a lost client is followed by `relaunching` and a new session in the same process."""

    def __init__(self, number):
        self.number = number
        self.events = []
        self.phase = "starting"      # starting, attached, closed, relaunching
        self.stop_asked = False
        self.cut = False             # a new engine started while this one was still attached
        self.refused_only = False    # a second engine that never got the lock
        self.second_engines = []     # times another engine was refused while this one ran

    @property
    def start(self):
        return self.events[0]["_t"]

    @property
    def end(self):
        return self.events[-1]["_t"]


def _another_engine(event):
    return event["kind"] == "engine_error" and lifecycle.ANOTHER_ENGINE in str(event.get("error", ""))


def split_runs(events):
    """Events into runs. A run ends at its `closed` unless `relaunching` follows; a session start
    in a run that is attached, or that was asked to stop, is a new process (the old one ended
    without its closing lines). A refused second engine is noted in the run that holds the lock,
    or is a run of its own when none is open (a stopped engine still held it)."""
    runs, cur = [], None
    for event in events:
        kind = event["kind"]
        if _another_engine(event):
            if cur is not None and cur.phase != "closed":
                cur.second_engines.append(event["_t"])
                continue
            cur = Run(len(runs) + 1)
            cur.events.append(event)
            cur.refused_only, cur.phase = True, "closed"
            runs.append(cur)
            continue
        new = (cur is None or (cur.phase == "closed" and kind != "relaunching")
               or (kind in START_KINDS and (cur.phase == "attached" or cur.stop_asked)))
        if new:
            if cur is not None and cur.phase == "attached":
                cur.cut = True
            cur = Run(len(runs) + 1)
            runs.append(cur)
        cur.events.append(event)
        if kind == "engine_start":
            cur.phase = "attached"
        elif kind == "closed":
            cur.phase = "closed"
        elif kind == "relaunching":
            cur.phase = "relaunching"
        elif kind == "stop_requested":
            cur.stop_asked = True
    return runs


def how_it_ended(run, last):
    """(reason, code, how) for a run. `last`: it is the newest run in the logs."""
    if run.refused_only:
        return lifecycle.ANOTHER_ENGINE, "another_engine", "not started: another engine held the lock"
    reason = None
    for event in run.events:
        if event["kind"] == "stop_requested" and reason is None:
            reason = event.get("reason")
        elif event["kind"] == "engine_stop" and event.get("reason"):
            reason = event["reason"]
    kinds = [e["kind"] for e in run.events]
    closed = [e for e in run.events if e["kind"] == "closed"]
    if reason:
        how = "stopped" if run.phase == "closed" else "asked to stop, no closing record"
        return reason, lifecycle.stop_code(reason), how
    errors = [e for e in run.events if e["kind"] == "engine_error"]
    if errors and kinds[-1] in ("engine_error", "closed"):
        reason = "engine error: " + str(errors[-1].get("error", ""))[:80]
        return reason, "engine_error", "stopped"
    if closed and run.phase == "closed" and closed[-1].get("game_running") is False:
        relaunches = [e["_t"] for e in run.events if e["kind"] == "relaunching"]
        recent = [t for t in relaunches if run.end - t < 3600]
        reason = "the game closed too often" if len(recent) >= 3 else "the game closed"
        return reason, lifecycle.stop_code(reason), "game closed"
    if run.phase == "closed":
        return None, None, "closed without a reason"
    if last and not run.cut:
        return None, None, STILL_RUNNING
    return None, None, "no closing record (the process ended or was ended)"


# --------------------------------------------------------------------------- one run's numbers

def _norm(text, size=80):
    """A reason as a key: numbers folded, so "held for 45 s" and "held for 50 s" count together."""
    text = re.sub(r"\d+(?:\.\d+)?", "N", str(text or "?")).strip()
    return text[:size] or "?"


def _merge(intervals):
    out = []
    for a, b in sorted(intervals):
        if b <= a:
            continue
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _overlap(merged, a, b):
    total = 0.0
    for x, y in merged:
        if y <= a:
            continue
        if x >= b:
            break
        total += min(b, y) - max(a, x)
    return total


def _flag_values(event):
    return {k: v for k, v in event.items()
            if isinstance(v, bool) and k not in ("foreground", "battle", "ok", "game_running", "detached")}


class RunCard:
    """The numbers of one run. `marks` are (time, metric, key) for the per-hour table."""

    def __init__(self, run, actions, incidents, previous, last, redactor):
        self.run, self.actions, self.incidents = run, actions, incidents
        self.clean = redactor.text
        self.redactor = redactor
        self.marks = []
        self.counts = collections.Counter()
        self.reason, self.code, self.how = how_it_ended(run, last)
        self.drops, self.closed_by_engine, self.stalls = [], [], []
        self.stall_reasons, self.diagnoses, self.stuck_actions = (collections.Counter() for _ in range(3))
        self.loop_restarts, self.game_restarts, self.task_errors = (collections.Counter() for _ in range(3))
        self.popups_closed, self.popups_left = collections.Counter(), collections.Counter()
        self.unknown_windows, self.held_back, self.jump_outcomes = [], collections.Counter(), collections.Counter()
        self.world_changes, self.switch_changes, self.user_switches = [], [], []
        self.input_after_stop, self.refused_after_stop = [], 0
        self.flags = dict(previous.flags) if previous is not None else {}
        self.previous = previous
        self.sessions = []           # (engine_start, end) times
        self.progress = []           # (time, objective) of each quest step
        self.excluded = []           # (start, end) left out of the time without progress
        self.ended_by = None         # how the last session ended
        self.longest = None          # the longest stretch without quest progress
        self.over_bar = 0            # stretches over BAR_NO_PROGRESS
        self.engine_restart = False
        self.unexpected_stop_notices = 0
        self.closed_at = None        # the run's last `closed`, when the run ended there
        self._events()
        self._actions()
        self._incidents()
        if previous is not None and not previous.run.refused_only and previous.code != "requested" \
                and previous.how != STILL_RUNNING \
                and 0 <= run.start - previous.run.end <= ENGINE_RESTART:
            self.engine_restart = True
            self.mark(run.start, "engine_restarts")

    def mark(self, t, metric, key=None):
        self.counts[metric] += 1
        self.marks.append((t, metric, key))

    # ------------------------------------------------------------------ events
    def _events(self):
        zone = objective = None
        battle = False
        session = None                         # engine_start time of the open session
        progress = self.progress               # (time, objective) of each quest step
        excluded = self.excluded               # intervals left out of "without progress"
        since = {}                             # open exclusions: name -> start
        engine_closed = None                   # (time, why) of the engine's last close of the game
        closed_at = None
        questing = True

        def open_(name, t):
            since.setdefault(name, t)

        def close(name, t):
            if name in since:
                excluded.append((since.pop(name), t))

        def end_session(t, how):
            # Between sessions (a lost client, its relaunch and login) nothing can progress:
            # that time is left out, and the drop is counted on its own.
            nonlocal session
            if session is None:
                return
            for name in list(since):
                close(name, t)
            self.sessions.append((session, t))
            self.ended_by = how
            open_("between sessions", t)
            session = None

        for event in self.run.events:
            t, kind = event["_t"], event["kind"]
            if kind == "engine_start":
                end_session(t, "next session")
                close("between sessions", t)
                session = t
                zone = event.get("zone") or zone
                start_objective = event.get("objective")
                if isinstance(start_objective, str) and start_objective.strip():
                    if objective is not None and start_objective != objective and self.sessions:
                        progress.append((t, start_objective))   # moved on while the client was away
                        self.mark(t, "quest_steps")
                    objective = start_objective
                values = _flag_values(event)
                self._switches_at_start(t, values)
                questing = values.get("questing", questing)
                if not questing:
                    open_("questing off", t)
                battle = False
            elif kind == "flags":
                values = _flag_values(event)
                for name, value in sorted(values.items()):
                    if name in self.flags and self.flags[name] != value:
                        self.user_switches.append({"time": t, "switch": name, "to": value})
                self.flags.update(values)
                if "questing" in values and session is not None:
                    questing = values["questing"]
                    (close if questing else open_)("questing off", t)
            elif kind == "state":
                if event.get("zone") and event.get("zone") != zone:
                    if zone is not None:
                        self.mark(t, "zone_changes")
                    zone = event["zone"]
                if "battle" in event:
                    now = bool(event["battle"])
                    if now and not battle:
                        self.mark(t, "duels")
                        open_("duel", t)
                    elif battle and not now:
                        close("duel", t)
                    battle = now
                new = event.get("objective")
                if isinstance(new, str) and new.strip() and new != objective:
                    if objective is not None and session is not None:
                        progress.append((t, new))
                        self.mark(t, "quest_steps")
                    objective = new
            elif kind == "team_up_queue":
                open_("Team Up wait", t)
            elif kind in ("team_up_joined", "team_up_cancelled", "team_up_gave_up"):
                close("Team Up wait", t)
            elif kind == "place_changed":
                if event.get("place") in ("character", "login", "unreadable"):
                    open_("out of the world", t)
                elif event.get("place") == "world":
                    close("out of the world", t)
            elif kind == "stalled":
                self._stall(t, event, zone, objective)
            elif kind == "stuck_diagnosed":
                self.diagnoses[_norm(event.get("cause"))] += 1
            elif kind == "stuck_action":
                self.stuck_actions[_norm(event.get("action"))] += 1
            elif kind == "loops_restarted":
                self.loop_restarts[_norm(event.get("reason"))] += 1
                self.mark(t, "loop_restarts", _norm(event.get("reason")))
            elif kind == "loops_retired":
                self.mark(t, "loops_retired")
            elif kind in ENGINE_CLOSED_GAME:
                if kind != "stuck_on_loading_screen" and event.get("ok") is False:
                    self.mark(t, "game_restarts_failed")
                    continue
                engine_closed = (t, ENGINE_CLOSED_GAME[kind])
            elif kind == "client_lost":
                self._lost(t, event, zone, objective, engine_closed)
                engine_closed = None
                end_session(t, "client lost")
            elif kind == "relaunching":
                self.mark(t, "relaunches")
            elif kind == "closed":
                end_session(t, "closed")
                closed_at = t
            elif kind == "task_error":
                self.task_errors[_norm(f"{event.get('task')}: {str(event.get('error', '')).split('(')[0]}")] += 1
                self.mark(t, "task_errors")
            elif kind == "engine_error" and not _another_engine(event):
                self.task_errors["engine error: " + _norm(str(event.get("error", "")).split("(")[0])] += 1
                self.mark(t, "engine_errors")
            elif kind == "world_changed":
                self.world_changes.append({"time": t, "from": self.clean(str(event.get("before"))),
                                           "to": self.clean(str(event.get("after")))})
                self.mark(t, "world_changes")
            elif kind in ("world_trip", "world_trip_done", "world_trip_failed"):
                self.mark(t, kind + "s" if kind == "world_trip" else kind)
            elif kind in PAUSED_BY_SWITCH:
                self._paused_by_switch(t, event)
            self._popup(t, event)
        end_session(self.run.end, "end of the run")
        since.pop("between sessions", None)
        if self.run.phase == "closed":
            self.closed_at = closed_at

    def _switches_at_start(self, t, values):
        """At a session's start the engine reports every switch. One that differs from what the
        logs last showed changed without a `flags` event: in an earlier session of this process
        the engine changed it itself; at a new run's start the window or the app did while the
        engine was stopped (the app saved the engine's value in builds before the holds)."""
        for name, value in sorted(values.items()):
            if name in self.flags and self.flags[name] != value:
                inside = any(s for s in self.sessions)
                self.switch_changes.append({
                    "time": t, "switch": name, "from": self.flags[name], "to": value,
                    "how": ("changed by the engine during the run" if inside
                            else "changed while the engine was stopped (no change from the window was logged)")})
                self.mark(t, "switch_changes", name)
        self.flags.update(values)

    def _paused_by_switch(self, t, event):
        """Builds before the holds switched Questing off for these. A build with holds logs
        `questing_held` close by instead, and that is a pause, not a switch change."""
        held = any(e["kind"] == "questing_held" and abs(e["_t"] - t) <= 60 for e in self.run.events)
        if held or not self.flags.get("questing", True):
            return
        self.switch_changes.append({"time": t, "switch": "questing", "from": True, "to": False,
                                    "how": "switched off by the engine (" + PAUSED_BY_SWITCH[event["kind"]] + ")"})
        self.mark(t, "switch_changes", "questing")
        if event["kind"] == "hunt_side_quests":
            return   # the hunt switched it back on when it ended
        self.flags["questing"] = False

    def _stall(self, t, event, zone, objective):
        reason = _norm(event.get("reason"))
        seconds = event.get("seconds")
        self.stall_reasons[reason] += 1
        self.stalls.append({"time": t, "reason": reason, "seconds": seconds if isinstance(seconds, (int, float)) else None,
                            "attempt": event.get("attempt"), "failed": bool(event.get("failed")),
                            "zone": self.clean(event.get("zone") or zone),
                            "objective": self.clean(event.get("objective") or objective)})
        self.mark(t, "stalls", reason)

    def _lost(self, t, event, zone, objective, engine_closed):
        lines = [x for x in event.get("last_actions") or [] if isinstance(x, str)]
        if not lines:   # an event without them (a read error): the flight recorder up to the loss
            lines = [a.line() for a in self.actions if a.t is not None and a.t <= t][-LAST_ACTIONS:]
        if engine_closed is not None and 0 <= t - engine_closed[0] <= CLOSED_BY_ENGINE:
            self.closed_by_engine.append({"time": t, "why": engine_closed[1]})
            self.game_restarts[engine_closed[1]] += 1
            self.mark(t, "game_restarts", engine_closed[1])
            return
        jump = None
        for line in reversed(lines):
            parsed = parse_trail_line(line)
            if parsed and parsed[1] in ("teleport", "hop"):
                gap = (t % DAY - parsed[0]) % DAY
                if gap <= JUMP_BEFORE_DROP:
                    jump = round(gap, 1)
                break
        back = next((e["_t"] - t for e in self.run.events if e["kind"] == "engine_start" and e["_t"] > t), None)
        self.drops.append({"time": t, "zone": self.clean(zone), "objective": self.clean(objective),
                           "seconds_after_jump": jump, "back_after": None if back is None else round(back),
                           "error": self.clean(str(event["error"])[:120]) if event.get("error") else None,
                           "last_actions": [self.redactor.trail(x) for x in lines[-LAST_ACTIONS:]]})
        self.mark(t, "client_drops")

    def _popup(self, t, event):
        kind = event["kind"]
        if kind == "window_closed":
            by, rule = event.get("by"), event.get("rule")
            key = f"{by or '?'}: {rule or '?'}" if (by or rule) else "window sweep (before the window policy)"
            self.popups_closed[self.clean(key)] += 1
            self.mark(t, "popups_closed", key)
        elif kind == "window_left_alone":
            key = f"{event.get('by') or 'window sweep'}: {event.get('rule') or 'gave up'}"
            self.popups_left[self.clean(key)] += 1
            self.mark(t, "popups_left", key)
        elif kind == "window_unknown":
            self.unknown_windows.append({"time": t, "window": self.clean(str(event.get("window"))),
                                         "kind": event.get("window_kind"), "seconds": event.get("seconds")})
            self.mark(t, "unknown_windows")
        elif kind == "window_hold_expired":
            self.popups_left[self.clean(f"opened by the engine, held too long: {event.get('owner')}")] += 1
            self.mark(t, "popups_left", "held too long")
        elif kind == "screen_popup_closed":
            key = "screen watchdog: " + str(event.get("popup_kind") or "?")
            self.popups_closed[key] += 1
            self.mark(t, "popups_closed", key)
        elif kind == "out_of_world_action" and event.get("action") == "close_menus":
            menu = re.sub(r"\s*\(\d+ s\)$", "", str(event.get("menu") or "?"))
            key = "menu left open: " + self.clean(menu)
            self.popups_closed[key] += 1
            self.mark(t, "popups_closed", key)
        elif kind in CLOSED_BY_KIND:
            self.popups_closed[CLOSED_BY_KIND[kind]] += 1
            self.mark(t, "popups_closed", CLOSED_BY_KIND[kind])
        elif kind in LEFT_BY_KIND:
            self.popups_left[LEFT_BY_KIND[kind]] += 1
            self.mark(t, "popups_left", LEFT_BY_KIND[kind])

    def _loading(self):
        """Loading screens from the flight recorder (world_state: world_busy reason=loading)."""
        spans, since = [], None
        for action in self.actions:
            if action.kind not in WORLD_BUSY or action.t is None:
                continue
            loading = action.kind == "world_busy" and action.fields.get("reason") == "loading"
            if loading and since is None:
                since = action.t
            elif not loading and since is not None:
                spans.append((since, action.t))
                since = None
        if since is not None:
            spans.append((since, self.run.end))
        return spans

    def _stretches(self):
        """Stretches without quest progress from the run's first attach to its last detach, with
        the excluded time left out (loading screens come from the flight recorder)."""
        if not self.sessions:
            return
        start, end = self.sessions[0][0], self.sessions[-1][1]
        merged = _merge(list(self.excluded) + list(self._loading_spans))
        edges = [start] + [t for t, _ in self.progress] + [end]
        for i in range(len(edges) - 1):
            a, b = edges[i], edges[i + 1]
            counted = (b - a) - _overlap(merged, a, b)
            if counted > BAR_NO_PROGRESS:
                self.over_bar += 1
            if self.longest is None or counted > self.longest["seconds"]:
                self.longest = {"seconds": round(counted), "from": a, "to": b, "wall_seconds": round(b - a),
                                "ended_by": "quest progress" if i < len(self.progress) else self.ended_by}

    # ------------------------------------------------------------------ actions
    def _actions(self):
        self._loading_spans = self._loading()
        closed_at = self.closed_at
        stop_at = next((e["_t"] for e in self.run.events if e["kind"] == "stop_requested"), None)
        request = None
        for i, action in enumerate(self.actions):
            kind, t = action.kind, action.t
            if kind == "teleport" and request is not None and action.fields.get("purpose") == "landing":
                pass    # the rulebook's jump short of a door is part of the move that asked for the door
            elif kind == "teleport":
                self._settle(request)
                request = {"t": t, "walked": False, "jumped": False, "held": None, "gate": False}
                self.mark(t, "teleports")
            elif request is not None:
                if kind in WALKED_INSTEAD:
                    request["walked"] = True
                elif kind in JUMPED:
                    request["jumped"] = True
                elif kind in HELD_BACK and request["held"] is None:
                    request["held"] = kind
                    request["reason"] = action.fields.get("reason")
                elif kind in GATE_REFUSED:
                    request["gate"] = True
            if kind == "teleport_refused":
                self.mark(t, "jumps_refused")
            elif kind == "teleport_snapped_back":
                self.mark(t, "pulled_back")
            elif kind == "teleport_outcome":
                outcome = action.fields.get("outcome", "?")
                self.jump_outcomes[outcome] += 1
                following = self.actions[i + 1].kind if i + 1 < len(self.actions) else None
                if outcome == "pulled back" and following != "teleport_snapped_back":
                    self.mark(t, "pulled_back")
            elif kind == "lifted":
                self.mark(t, "lifted")
            if t is not None and closed_at is not None and t > closed_at:
                if kind in INPUT_KINDS:
                    self.input_after_stop.append(action)
                    self.mark(t, "input_after_stop", kind)
            if kind in GATE_REFUSED and t is not None and stop_at is not None and t >= stop_at:
                self.refused_after_stop += 1
        self._settle(request)
        # The quest steps were read from the events; the loading screens come from the actions.
        self._stretches()

    def _settle(self, request):
        if request is None:
            return
        t = request["t"]
        if request["walked"]:
            self.mark(t, "walked_instead")
        elif request["jumped"]:
            self.mark(t, "jumped")
        elif request["gate"]:
            self.held_back["refused by the engine (stopping or an old loop)"] += 1
            self.mark(t, "held_back", "refused by the engine")
        elif request["held"] is not None:
            key = {"teleport_skipped": "skipped: " + _norm(request.get("reason"), 60),
                   "walk_skipped": "walk skipped: " + _norm(request.get("reason"), 60),
                   "teleport_blocked": "blocked after refusals there",
                   "door_blocked": "door blocked after refusals there",
                   "teleport_too_far": "too far for one jump"}[request["held"]]
            self.held_back[self.clean(key)] += 1
            self.mark(t, "held_back", key)
        else:
            self.mark(t, "jumped")

    # ------------------------------------------------------------------ incidents
    def _incidents(self):
        self.incident_counts = collections.Counter()
        for record in self.incidents:
            summary = str(record.get("summary", ""))
            component = str(record.get("component", "?"))
            self.incident_counts[(component, _norm(self.clean(summary), 90))] += 1
            self.mark(record["_t"], "incidents", component)
            if component == "engine" and summary.startswith("The engine stopped without a reason"):
                self.unexpected_stop_notices += 1

    # ------------------------------------------------------------------ out
    def attached_seconds(self):
        return sum(end - start for start, end in self.sessions)

    def summary(self, stamp):
        hours = max(self.run.end - self.run.start, 0) / 3600
        attached = self.attached_seconds() / 3600
        c = self.counts
        teleports = {
            "asked": c["teleports"], "jumped": c["jumped"], "walked_instead": c["walked_instead"],
            "held_back": c["held_back"], "held_back_by_reason": dict(self.held_back.most_common()),
            "refused_by_the_game": c["jumps_refused"], "pulled_back": c["pulled_back"],
            "outcomes_judged": dict(self.jump_outcomes.most_common()), "lifted_from_under_the_map": c["lifted"]}
        stall_lengths = [s["seconds"] for s in self.stalls if s["seconds"] is not None]
        longest = None
        if self.longest is not None:
            longest = dict(self.longest, **{"from": stamp(self.longest["from"]), "to": stamp(self.longest["to"])})
        return {
            "run": self.run.number,
            "start": stamp(self.run.start), "end": stamp(self.run.end),
            "hours": round(hours, 2), "attached_hours": round(attached, 2),
            "sessions": len(self.sessions),
            "ended": {"reason": self.clean(self.reason), "code": self.code, "how": self.how},
            "engine_restart": self.engine_restart,
            "second_engines_refused": len(self.run.second_engines),
            "client_drops": [dict(d, time=stamp(d["time"])) for d in self.drops],
            "game_closed_by_engine": [dict(d, time=stamp(d["time"])) for d in self.closed_by_engine],
            "stalls": {"count": len(self.stalls), "by_reason": dict(self.stall_reasons.most_common()),
                       "median_seconds": round(statistics.median(stall_lengths)) if stall_lengths else None,
                       "longest_seconds": round(max(stall_lengths)) if stall_lengths else None,
                       "diagnosed": dict(self.diagnoses.most_common()), "actions": dict(self.stuck_actions.most_common()),
                       "list": [dict(s, time=stamp(s["time"])) for s in self.stalls]},
            "no_progress": {"longest": longest, f"stretches_over_{BAR_NO_PROGRESS}_s": self.over_bar,
                            "quest_steps": c["quest_steps"]},
            "teleports": teleports,
            "popups": {"closed": sum(self.popups_closed.values()), "closed_by_rule": dict(self.popups_closed.most_common()),
                       "left": sum(self.popups_left.values()), "left_by_rule": dict(self.popups_left.most_common()),
                       "unknown_windows": [dict(w, time=stamp(w["time"])) for w in self.unknown_windows]},
            "restarts": {"loops": sum(self.loop_restarts.values()), "loops_by_reason": dict(self.loop_restarts.most_common()),
                         "loops_retired": c["loops_retired"],
                         "game_closed_by_engine": sum(self.game_restarts.values()),
                         "game_by_reason": dict(self.game_restarts.most_common()),
                         "game_restart_failed": c["game_restarts_failed"],
                         "game_relaunched": c["relaunches"], "engine": int(self.engine_restart)},
            "world": {"world_changes": [dict(w, time=stamp(w["time"])) for w in self.world_changes],
                      "zone_changes": c["zone_changes"], "world_trips": c["world_trips"],
                      "world_trips_done": c["world_trip_done"], "world_trips_failed": c["world_trip_failed"]},
            "switches": {"changed_without_the_window": [dict(s, time=stamp(s["time"])) for s in self.switch_changes],
                         "changed_from_the_window": [dict(s, time=stamp(s["time"])) for s in self.user_switches]},
            "after_stop": {"input": len(self.input_after_stop),
                           "input_kinds": dict(collections.Counter(a.kind for a in self.input_after_stop)),
                           "first": [self.redactor.trail(a.line()) for a in self.input_after_stop[:LAST_ACTIONS]],
                           "moves_refused_by_the_engine": self.refused_after_stop},
            "errors": dict(self.task_errors.most_common()),
            "incidents": [{"component": k[0], "summary": k[1], "count": n} for k, n in self.incident_counts.most_common()],
            "unexpected_stop_notices": self.unexpected_stop_notices,
            "per_hour": {name: round(c[name] / attached, 2) if attached > 0 else None
                         for name in ("client_drops", "stalls", "loop_restarts", "game_restarts", "quest_steps",
                                      "teleports", "jumps_refused", "pulled_back", "popups_closed")},
        }


# --------------------------------------------------------------------------- the whole report

PER_HOUR_COLUMNS = (
    ("client_drops", "Drops"), ("stalls", "Stalls"), ("loop_restarts", "Loop restarts"),
    ("game_restarts", "Game closed by engine"), ("relaunches", "Game relaunched"), ("engine_stops", "Engine stops"),
    ("quest_steps", "Quest steps"), ("duels", "Duels"), ("teleports", "Teleports asked"),
    ("jumps_refused", "Refused"), ("pulled_back", "Pulled back"), ("walked_instead", "Walked instead"),
    ("popups_closed", "Pop-ups closed"), ("world_changes", "World changes"),
)


class Clock:
    """How times are shown: UTC by default, the Mac's own time with --local."""

    def __init__(self, local=False):
        self.local = local

    def stamp(self, t):
        if t is None:
            return None
        if self.local:
            return time.strftime("%Y-%m-%d %H:%M:%S %Z", time.localtime(t))
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))

    def hour(self, t):
        parts = time.localtime(t) if self.local else time.gmtime(t)
        return time.strftime("%Y-%m-%d %H:00", parts) + ("" if self.local else "Z")


def build_report(logs, names=(), local=False):
    redactor = Redactor(names)
    clock = Clock(local)
    runs = split_runs(logs.events)
    cards, previous = [], None
    # Each run owns what happened from a little before its first event (an attach writes the
    # hooks before the engine says anything) until a little before the next run's.
    edges = [-math.inf] + [run.start - EARLY for run in runs[1:]] + [math.inf]
    dated = [a for a in logs.actions if a.t is not None]
    undated = [a for a in logs.actions if a.t is None]
    for i, run in enumerate(runs):
        lo, hi = edges[i], edges[i + 1]
        actions = [a for a in dated if lo <= a.t < hi]
        incidents = [r for r in logs.incidents if lo <= r["_t"] < hi]
        card = RunCard(run, actions, incidents, previous, i == len(runs) - 1, redactor)
        if card.how != STILL_RUNNING:
            card.mark(run.end, "engine_stops", card.code)
        cards.append(card)
        previous = card
    return Report(logs, cards, undated, clock)


class Report:
    def __init__(self, logs, cards, undated, clock):
        self.logs, self.cards, self.undated, self.clock = logs, cards, undated, clock

    def data(self):
        logs, stamp = self.logs, self.clock.stamp
        runs = [card.summary(stamp) for card in self.cards]
        start = logs.events[0]["_t"] if logs.events else None
        end = logs.events[-1]["_t"] if logs.events else None
        attached = sum(card.attached_seconds() for card in self.cards) / 3600
        totals = collections.Counter()
        for card in self.cards:
            totals.update(card.counts)
        drops = [d for r in runs for d in r["client_drops"]]
        hours = collections.OrderedDict()
        for card in self.cards:
            for t, metric, _key in card.marks:
                if t is not None:
                    hours.setdefault(self.clock.hour(t), collections.Counter())[metric] += 1
        ended = [r for r in runs if r["ended"]["how"] != STILL_RUNNING]
        stops = collections.Counter((r["ended"]["code"] or r["ended"]["how"]) for r in ended)
        stop_reasons = collections.Counter((r["ended"]["reason"] or r["ended"]["how"]) for r in ended)
        bar = self._bar(runs, totals, attached, drops)
        return {
            "source": {"event_lines": len(logs.events), "event_parts": len(logs.event_paths),
                       "unreadable_event_lines": logs.bad_events,
                       "action_lines": len(logs.tods), "action_parts": len(logs.action_paths),
                       "undated_action_lines": sum(1 for t in logs.times if math.isnan(t)),
                       "incidents": len(logs.incidents), "times": "local" if self.clock.local else "UTC"},
            "period": {"start": stamp(start), "end": stamp(end),
                       "hours": round((end - start) / 3600, 2) if start is not None else 0,
                       "attached_hours": round(attached, 2)},
            "bar": bar,
            "totals": {"runs": len(runs), "client_drops": len(drops), "stalls": totals["stalls"],
                       "engine_stops_by_code": dict(stops.most_common()),
                       "engine_stops_by_reason": dict(stop_reasons.most_common()),
                       "engine_restarts": totals["engine_restarts"],
                       "loop_restarts": totals["loop_restarts"], "game_closed_by_engine": totals["game_restarts"],
                       "game_relaunched": totals["relaunches"], "quest_steps": totals["quest_steps"],
                       "teleports_asked": totals["teleports"], "jumped": totals["jumped"],
                       "walked_instead": totals["walked_instead"], "held_back": totals["held_back"],
                       "refused_by_the_game": totals["jumps_refused"], "pulled_back": totals["pulled_back"],
                       "popups_closed": totals["popups_closed"], "popups_left": totals["popups_left"],
                       "unknown_windows": totals["unknown_windows"], "world_changes": totals["world_changes"],
                       "switch_changes_without_the_window": totals["switch_changes"],
                       "input_after_stop": totals["input_after_stop"],
                       "undated_teleport_lines": sum(1 for a in self.undated if a.kind == "teleport")},
            "runs": runs,
            "hours": [{"hour": h, **{name: c[name] for name, _ in PER_HOUR_COLUMNS}} for h, c in hours.items()],
        }

    def _bar(self, runs, totals, attached, drops):
        def check(name, value, ok, target, unit=None):
            return {"check": name, "value": value, "pass": ok, "bar": target, "unit": unit}
        longest = max((r["no_progress"]["longest"]["seconds"] for r in runs if r["no_progress"]["longest"]), default=0)
        over = sum(r["no_progress"][f"stretches_over_{BAR_NO_PROGRESS}_s"] for r in runs)
        allowed = attached / BAR_DROPS[1] * BAR_DROPS[0]
        slow = [d for d in drops if d["back_after"] is None or d["back_after"] > BAR_BACK_AFTER_DROP]
        leftovers = sum(1 for c in self.cards if c.run.refused_only) + sum(r["second_engines_refused"] for r in runs)
        return [
            check("Input after a stop", totals["input_after_stop"], totals["input_after_stop"] == 0, "none"),
            check("A new engine found another one still attached", leftovers, leftovers == 0, "none"),
            check("\"Stopped\" notices that were not a real stop", sum(c.unexpected_stop_notices for c in self.cards),
                  sum(c.unexpected_stop_notices for c in self.cards) == 0, "none"),
            check("Client drops", len(drops), len(drops) <= max(BAR_DROPS[0], math.floor(allowed)),
                  f"at most {BAR_DROPS[0]} in {BAR_DROPS[1]} hours attached ({attached:.1f} h attached)"),
            check("Drops not back in the world within 3 minutes", len(slow), not slow, "none"),
            check("Longest stretch without quest progress", longest, longest <= BAR_NO_PROGRESS,
                  f"{BAR_NO_PROGRESS} s, outside loading screens, duels and Team Up waits", unit="s"),
            check(f"Stretches over {BAR_NO_PROGRESS} s without quest progress", over, over == 0, "none"),
            check("Switches changed without a change from the window", totals["switch_changes"],
                  totals["switch_changes"] == 0, "none"),
            check("Windows on screen 60 s with no rule", totals["unknown_windows"], totals["unknown_windows"] == 0, "none"),
        ]


# --------------------------------------------------------------------------- Markdown

def _table(headers, rows):
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join(" --- " for _ in headers) + "|"]
    for row in rows:
        out.append("| " + " | ".join(_cell(v) for v in row) + " |")
    return "\n".join(out)


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:g}"
    return str(value).replace("|", "\\|").replace("\n", " ")


def _n(count, word, plural=None):
    return f"{count} {word if count == 1 else (plural or word + 's')}"


def _counts(counter):
    return ", ".join(f"{k} {v}" for k, v in counter.items()) if counter else "none"


def _duration(seconds):
    if seconds is None:
        return ""
    seconds = int(round(seconds))
    if seconds < 120:
        return f"{seconds} s"
    if seconds < 7200:
        return f"{seconds // 60} min {seconds % 60} s"
    return f"{seconds // 3600} h {seconds % 3600 // 60} min"


def markdown(data):
    src, period, totals = data["source"], data["period"], data["totals"]
    out = ["# Run scorecard", ""]
    out.append(f"{period['start'] or '?'} to {period['end'] or '?'}: {period['hours']} h, "
               f"{period['attached_hours']} h attached to the game, {_n(totals['runs'], 'engine run')}. "
               f"Times in {src['times']}.")
    out.append(f"Read {_n(src['event_lines'], 'event')} ({_n(src['event_parts'], 'file')}), "
               f"{_n(src['action_lines'], 'flight recorder line')} ({_n(src['action_parts'], 'file')}, "
               f"{src['undated_action_lines']} undated) and {_n(src['incidents'], 'incident')}.")
    out += ["", "## The bar for \"stable\"", ""]
    out.append(_table(["Check", "Measured", "Bar", "Pass"],
                      [[b["check"], _duration(b["value"]) if b.get("unit") == "s" else b["value"], b["bar"],
                        "pass" if b["pass"] else "FAIL"] for b in data["bar"]]))
    out += ["", "## Totals", ""]
    out.append(_table(["What", "Count"], [
        ["Client drops", totals["client_drops"]],
        ["Engine stops", _counts(totals["engine_stops_by_reason"])],
        ["Engine restarted after a stop it did not ask for", totals["engine_restarts"]],
        ["Stalls", totals["stalls"]],
        ["Loops restarted", totals["loop_restarts"]],
        ["Game closed by the engine / relaunched", f"{totals['game_closed_by_engine']} / {totals['game_relaunched']}"],
        ["Quest steps", totals["quest_steps"]],
        ["Teleports asked / jumped / walked instead / held back",
         f"{totals['teleports_asked']} / {totals['jumped']} / {totals['walked_instead']} / {totals['held_back']}"],
        ["Jumps refused / pulled back by the game", f"{totals['refused_by_the_game']} / {totals['pulled_back']}"],
        ["Pop-ups closed / left alone / no rule after 60 s",
         f"{totals['popups_closed']} / {totals['popups_left']} / {totals['unknown_windows']}"],
        ["World changes", totals["world_changes"]],
        ["Switches changed without the window", totals["switch_changes_without_the_window"]],
        ["Input after a stop", totals["input_after_stop"]],
    ]))
    runs = data["runs"]
    out += ["", "## Runs", ""]
    out.append(_table(
        ["Run", "Start", "Hours", "Ended", "Drops", "Stalls", "Longest without progress", "Quest steps",
         "Teleports (refused / pulled back)", "Pop-ups closed", "Loop / game restarts"],
        [[r["run"], r["start"], r["hours"], r["ended"]["reason"] or r["ended"]["how"], len(r["client_drops"]),
          r["stalls"]["count"], _duration((r["no_progress"]["longest"] or {}).get("seconds")),
          r["no_progress"]["quest_steps"],
          f"{r['teleports']['asked']} ({r['teleports']['refused_by_the_game']} / {r['teleports']['pulled_back']})",
          r["popups"]["closed"], f"{r['restarts']['loops']} / {r['restarts']['game_closed_by_engine']}"]
         for r in runs]))
    drops = [(r["run"], d) for r in runs for d in r["client_drops"]]
    out += ["", "## Client drops", ""]
    if not drops:
        out.append("None.")
    for number, d in drops:
        after = f"{d['seconds_after_jump']} s after a jump" if d["seconds_after_jump"] is not None else "no jump just before"
        back = f"back in the world after {_duration(d['back_after'])}" if d["back_after"] is not None else "not back in this run"
        out.append(f"### {d['time']} (run {number}): {d['zone'] or '?'}")
        out.append(f"Objective: {d['objective'] or '?'}. {after}; {back}." + (f" Error: {d['error']}." if d["error"] else ""))
        if d["last_actions"]:
            out += ["", "```", *d["last_actions"], "```"]
        out.append("")
    closed = [(r["run"], d) for r in runs for d in r["game_closed_by_engine"]]
    if closed:
        out += ["Closed by the engine itself (not counted as drops): "
                + ", ".join(f"{d['time']} {d['why']}" for _, d in closed), ""]
    out += ["## Engine stops", ""]
    out.append(_table(["Run", "End", "Reason", "Code", "How", "Restart of the one before"],
                      [[r["run"], r["end"], r["ended"]["reason"], r["ended"]["code"], r["ended"]["how"],
                        r["engine_restart"]] for r in runs]))
    out += ["", "## Stalls", ""]
    stall_rows = [[r["run"], s["time"], s["reason"], _duration(s["seconds"]), s["attempt"], s["failed"], s["zone"],
                   s["objective"]] for r in runs for s in r["stalls"]["list"]]
    out.append(_table(["Run", "Time", "Reason", "Length", "Attempt", "Gave up", "Zone", "Objective"], stall_rows)
               if stall_rows else "None.")
    diagnosed = collections.Counter()
    for r in runs:
        diagnosed.update(r["stalls"]["diagnosed"])
    if diagnosed:
        out += ["", "Diagnosed causes: " + _counts(dict(diagnosed.most_common()))]
    out += ["", "## Without quest progress", "",
            "Quest progress is a change of the quest objective. Loading screens, duels, Team Up waits, time out of "
            "the world and time with Questing switched off from the window are left out.", ""]
    out.append(_table(["Run", "Longest", "From", "To", "Wall clock", "Ended by", f"Over {BAR_NO_PROGRESS} s"],
                      [[r["run"], _duration(l["seconds"]), l["from"], l["to"], _duration(l["wall_seconds"]), l["ended_by"],
                        r["no_progress"][f"stretches_over_{BAR_NO_PROGRESS}_s"]]
                       for r in runs for l in [r["no_progress"]["longest"]] if l]))
    out += ["", "## Teleports", ""]
    out.append(_table(["Run", "Asked", "Jumped", "Walked instead", "Held back", "Refused", "Pulled back", "Lifted"],
                      [[r["run"], t["asked"], t["jumped"], t["walked_instead"], t["held_back"], t["refused_by_the_game"],
                        t["pulled_back"], t["lifted_from_under_the_map"]] for r in runs for t in [r["teleports"]]]))
    held = collections.Counter()
    outcomes = collections.Counter()
    for r in runs:
        held.update(r["teleports"]["held_back_by_reason"])
        outcomes.update(r["teleports"]["outcomes_judged"])
    out += ["", "Held back: " + _counts(dict(held.most_common()))]
    if outcomes:
        out.append("Jumps judged by the teleport rulebook: " + _counts(dict(outcomes.most_common())))
    out += ["", "## Pop-ups and windows", ""]
    closed_by, left_by = collections.Counter(), collections.Counter()
    for r in runs:
        closed_by.update(r["popups"]["closed_by_rule"])
        left_by.update(r["popups"]["left_by_rule"])
    out.append(_table(["Closed by", "Count"], sorted(closed_by.items(), key=lambda kv: -kv[1])) if closed_by else "None closed.")
    if left_by:
        out += ["", "Left alone: " + _counts(dict(left_by.most_common()))]
    unknown = [w for r in runs for w in r["popups"]["unknown_windows"]]
    if unknown:
        out += ["", "No rule after 60 s: " + ", ".join(f"{w['time']} {w['window']} ({w['kind']})" for w in unknown)]
    out += ["", "## Restarts", ""]
    loops, games = collections.Counter(), collections.Counter()
    for r in runs:
        loops.update(r["restarts"]["loops_by_reason"])
        games.update(r["restarts"]["game_by_reason"])
    out.append(f"Loops: {sum(loops.values())} ({_counts(dict(loops.most_common()))}). "
               f"Game closed by the engine: {sum(games.values())} ({_counts(dict(games.most_common()))}). "
               f"Game relaunched: {totals['game_relaunched']}. Engine restarted after a stop it did not ask for: "
               f"{totals['engine_restarts']}.")
    out += ["", "## Worlds and switches", ""]
    worlds = [w for r in runs for w in r["world"]["world_changes"]]
    out.append("World changes: " + (", ".join(f"{w['time']} {w['from']} to {w['to']}" for w in worlds) or "none") + ".")
    changes = [s for r in runs for s in r["switches"]["changed_without_the_window"]]
    out.append("Switches changed without a change from the window: "
               + ("; ".join(f"{s['time']} {s['switch']} {s['from']} to {s['to']}, {s['how']}" for s in changes) or "none") + ".")
    out += ["", "## After a stop", ""]
    after = [(r["run"], r["after_stop"]) for r in runs]
    rows = [[n, a["input"], _counts(a["input_kinds"]), a["moves_refused_by_the_engine"]] for n, a in after
            if a["input"] or a["moves_refused_by_the_engine"]]
    out.append(_table(["Run", "Input after the engine detached", "Kinds", "Moves the engine refused after Stop"], rows)
               if rows else "No input after a stop.")
    firsts = [line for _, a in after for line in a["first"]]
    if firsts:
        out += ["", "```", *firsts[:LAST_ACTIONS], "```"]
    incidents = collections.Counter()
    for r in runs:
        for i in r["incidents"]:
            incidents[(i["component"], i["summary"])] += i["count"]
    out += ["", "## Incidents", ""]
    out.append(_table(["Component", "Summary", "Count"], [[c, s, n] for (c, s), n in incidents.most_common()])
               if incidents else "None.")
    out += ["", "## Per hour", ""]
    out.append(_table(["Hour"] + [label for _, label in PER_HOUR_COLUMNS],
                      [[h["hour"]] + [h[name] for name, _ in PER_HOUR_COLUMNS] for h in data["hours"]]))
    return "\n".join(out).rstrip() + "\n"


# --------------------------------------------------------------------------- the bundle

def bundle(run_dir, out_path, names=(), since=None, until=None, local=False):
    """A zip for a bug report: the report, and the three logs with game text and anything that
    names the player removed. Written with zipfile, never shutil (which reaches CopyFile2 under
    Wine)."""
    logs = Logs(run_dir)
    logs.limit(since, until)
    report = build_report(logs, names, local)
    data = report.data()
    redactor = Redactor(names)
    lo = -math.inf if since is None else since
    hi = math.inf if until is None else until
    with zipfile.ZipFile(out_path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("README.txt", (
            "WizardModeMac diagnostics, made by Tools/Evidence/soak_report.py bundle.\n"
            "Text read from the game's windows is replaced by \"" + GAME_TEXT + "\"; home folders, mail and IP\n"
            "addresses and the names given with --name are removed. Look through it before you share it.\n"
            f"Period: {data['period']['start']} to {data['period']['end']}.\n"))
        z.writestr("report.md", markdown(data))
        z.writestr("report.json", json.dumps(data, indent=1, sort_keys=True))
        events = io.StringIO()
        for event in logs.events:
            body = {k: v for k, v in event.items() if k != "_t"}
            events.write(json.dumps(redactor.value(body), sort_keys=True) + "\n")
        z.writestr("events.jsonl", events.getvalue())
        actions = io.StringIO()
        index = 0
        for path in logs.action_paths:
            for line in _lines(path):
                if not line.strip():
                    continue
                if _TRAIL.match(line):
                    t = logs.times[index] if index < len(logs.times) else math.nan
                    index += 1
                    if not math.isnan(t) and not lo <= t <= hi:
                        continue
                    if math.isnan(t) and since is not None:
                        continue
                actions.write(redactor.trail(line) + "\n")
        z.writestr("actions.log", actions.getvalue())
        incidents = io.StringIO()
        for record in logs.incidents:
            body = {k: v for k, v in record.items() if k != "_t"}
            body["details"] = redactor.value(body.get("details") or {})
            body["lines"] = [redactor.line(x) for x in body.get("lines") or [] if isinstance(x, str)]
            body["summary"] = redactor.text(body.get("summary"))
            incidents.write(json.dumps(body, sort_keys=True) + "\n")
        z.writestr("incidents.jsonl", incidents.getvalue())
    return data


# --------------------------------------------------------------------------- command line

def parse_time(text, newest):
    """An ISO time in UTC, or a span back from `newest` ("8h", "90m", "2d")."""
    if text is None:
        return None
    m = re.match(r"^(\d+(?:\.\d+)?)\s*([smhd])$", text.strip())
    if m:
        if newest is None:
            return None
        return newest - float(m.group(1)) * {"s": 1, "m": 60, "h": 3600, "d": DAY}[m.group(2)]
    t = iso_seconds(text)
    if t is None:
        raise SystemExit(f"not a time: {text!r} (use 2026-11-26T21:00 in UTC, or 8h, 90m, 2d)")
    return t


def _names(given):
    names = list(given or [])
    names += [n for n in os.environ.get("WM_REDACT_NAMES", "").split(",") if n.strip()]
    return names


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "bundle":
        parser = argparse.ArgumentParser(prog="soak_report.py bundle",
                                         description="A redacted diagnostics zip for a bug report.")
        parser.add_argument("paths", nargs="+", metavar="[RUN_DIR] OUT.zip")
        parser.add_argument("--since", help="ISO time (UTC) or a span back from the newest event; default 24h")
        parser.add_argument("--until")
        parser.add_argument("--all", action="store_true", help="every line the logs still hold")
        parser.add_argument("--name", action="append", help="a name to remove wherever it shows (repeatable)")
        parser.add_argument("--local", action="store_true", help="show times in the Mac's own time zone")
        args = parser.parse_args(argv[1:])
        if len(args.paths) > 2:
            parser.error("give at most a run folder and the zip to write")
        run_dir = os.path.expanduser(args.paths[0] if len(args.paths) == 2 else os.environ.get("WM_RUN_DIR", DEFAULT_RUN_DIR))
        newest = _newest_event(run_dir)
        since = None if args.all else parse_time(args.since or "24h", newest)
        data = bundle(run_dir, args.paths[-1], _names(args.name), since, parse_time(args.until, newest), args.local)
        print(f"wrote {args.paths[-1]}: {data['period']['start']} to {data['period']['end']}, "
              f"{data['totals']['runs']} runs, {data['totals']['client_drops']} client drops")
        return 0
    parser = argparse.ArgumentParser(prog="soak_report.py", description=__doc__.split("\n\n")[0])
    parser.add_argument("run_dir", nargs="?", default=os.environ.get("WM_RUN_DIR", DEFAULT_RUN_DIR))
    parser.add_argument("--since", help="ISO time (UTC), or a span back from the newest event (8h, 90m, 2d)")
    parser.add_argument("--until")
    parser.add_argument("--json", action="store_true", help="print JSON instead of Markdown")
    parser.add_argument("--out", help="write soak-report.md and soak-report.json into this folder")
    parser.add_argument("--name", action="append", help="a name to remove wherever it shows (repeatable)")
    parser.add_argument("--local", action="store_true", help="show times in the Mac's own time zone")
    args = parser.parse_args(argv)
    run_dir = os.path.expanduser(args.run_dir)
    if not os.path.isdir(run_dir):
        parser.error(f"no run folder at {run_dir}")
    logs = Logs(run_dir)
    newest = logs.events[-1]["_t"] if logs.events else None
    logs.limit(parse_time(args.since, newest), parse_time(args.until, newest))
    data = build_report(logs, _names(args.name), args.local).data()
    text = markdown(data)
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        with open(os.path.join(args.out, "soak-report.md"), "w", encoding="utf-8") as f:
            f.write(text)
        with open(os.path.join(args.out, "soak-report.json"), "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1, sort_keys=True)
        print(f"wrote {os.path.join(args.out, 'soak-report.md')} and soak-report.json")
    elif args.json:
        print(json.dumps(data, indent=1, sort_keys=True))
    else:
        sys.stdout.write(text)
    return 0


def _newest_event(run_dir):
    paths = log_parts(run_dir, "events.jsonl")
    for path in reversed(paths):
        last = None
        for line in _lines(path):
            if line.strip():
                last = line
        if last:
            try:
                return iso_seconds(json.loads(last).get("t"))
            except (ValueError, AttributeError):
                continue
    return None


if __name__ == "__main__":
    sys.exit(main())
