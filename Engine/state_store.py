"""What the engine learns, kept between runs so that it cannot be corrupted, cannot go stale for
good, and never passes from one wizard to another.

Before this module (2026-11-26) each kind of learned verdict ("this zone is behind the membership
wall", "this person has nothing to say", "the game refused a jump here") was a bare list in a file
of its own in run/. It was written with a plain open(path, "w") that swallowed every error. Opening
a file for writing empties it, so a crash or a refused write in between left an empty or
half-written file, and code that read the list after opening it wiped the skip list on every write
(2026-11-26: each write kept only the newest name). An entry, once written, stayed for good, and
every wizard on the Mac shared every file.

Here:
- Each store is one JSON file, written whole to a temporary file next to it, flushed to disk and
  swapped in with os.replace. Under Wine the swap is refused now and then while another handle has
  the file open, so it is tried again a few times. A write that fails leaves the old file as it was,
  and the store keeps what it learned in memory and writes it all with the next change.
- Every file carries a schema version. A file written by a newer build is read and never
  overwritten (the app can roll back to an older build). A file that does not parse is moved aside,
  never deleted, and the store starts empty.
- Stores about the wizard's own progress live in a folder per wizard, named by a hash of the
  game's id for the character, never the name. Stores about the game's map are shared.
- Every entry carries the time it was learned. A verdict that has not been confirmed for its
  store's life is no longer reported, so the engine checks it again; confirmed once more, it lives
  twice as long as before (up to eight times).
- Every store has a size cap, oldest entries first out.
- The engine's own logs (events.jsonl, actions.log, lost-*.log) are kept under a set size.
- The files from before this module are read into the stores once and copied to a backup folder;
  the originals are left where they were. If an older build writes them again (after a rollback),
  the changes are read in at the next start. Those files kept no times, so an entry read in from
  one gets the time the run's own logs show for it (events.jsonl, actions.log). One the logs do
  not show is marked as learned on or before the old file's last write, never given that time as
  if it were known.

    python3 Engine/state_store.py report RUN_DIR [--json]    what was learned, for whom and why

Nothing here imports the game: the module runs under the Deimos runtime and in the tests.
"""
import bisect
import calendar
import contextlib
import copy
import glob
import hashlib
import json
import os
import re
import sys
import time


def copy_bytes(source, target):
    """Copy a file's bytes and its times. Not shutil.copy2: under Wine, Windows Python's copy calls
    KERNEL32 CopyFile2, which Wine does not implement, and the engine died at its first start
    with the learned-data store (2026-11-27 06:41Z, "Unimplemented function KERNEL32.dll.CopyFile2")."""
    with open(source, "rb") as reader, open(target, "wb") as writer:
        while True:
            chunk = reader.read(1 << 20)
            if not chunk:
                break
            writer.write(chunk)
    stat = os.stat(source)
    os.utime(target, (stat.st_atime, stat.st_mtime))

SCHEMA = 1
FOLDER = "learned"
SHARED = "shared"
MARKER = "migrated.json"
BACKUPS = "backup"
DAY = 24 * 3600

# Wine refuses os.replace now and then while another handle has the target open. The wait
# doubles after each refusal: 0.02 .. 0.32 s, about 0.6 s in all before the write is given up.
REPLACE_TRIES = 5
REPLACE_WAIT = 0.02
# A verdict confirmed again after it expired lives twice as long as before, at most 2 ** 3 times
# its store's life.
MAX_DOUBLINGS = 3
WHY_CHARS = 160
UNDATED_WHY = "learned before the store, whose old files kept no times"


class Spec:
    """One store: who it belongs to ("wizard" or "shared"), what it holds ("verdicts": keys with a
    reason; "spots": places with a time each; "record": one value), how long an entry stays in
    force with no new confirmation (None: until it is replaced), how many entries it keeps, the
    file it was kept in before this module, and what it is, for the report."""

    __slots__ = ("name", "scope", "kind", "life", "cap", "legacy", "about")

    def __init__(self, name, scope, kind, life, cap, legacy, about):
        self.name, self.scope, self.kind, self.life, self.cap, self.legacy, self.about = \
            name, scope, kind, life, cap, legacy, about


STORES = {spec.name: spec for spec in (
    # The wizard's own progress.
    Spec("walled-zones", "wizard", "verdicts", 7 * DAY, 500, "walled-zones.json",
         "zones where a membership wall stopped him"),
    Spec("walled-side-quests", "wizard", "verdicts", 3 * DAY, 500, "walled-side-quests.json",
         "side quests that led behind the wall or out of the world, or that the Quest Helper would not follow"),
    Spec("finder-dead-ends", "wizard", "verdicts", 1 * DAY, 500, "finder-dead-ends.json",
         "people a Talk To step named who showed no talk prompt"),
    Spec("given-up-steps", "wizard", "verdicts", 1 * DAY, 500, "given-up-steps.json",
         "side quest steps dropped after stalls"),
    Spec("npc-visits", "wizard", "record", 3 * DAY, 4000, "npc-visits.json",
         "who the hunt for side quests has talked to at his level"),
    Spec("hunt-skip-zones", "wizard", "verdicts", 3 * DAY, 500, "hunt-skip-zones.json",
         "zones the hunt for side quests skips: the trip there ended off the map"),
    Spec("home-world", "wizard", "record", None, None, "home-world.json",
         "the world a dialogue took him out of, until he is back"),
    Spec("potion-backoff", "wizard", "record", 1 * DAY, None, "potion-backoff.json",
         "the gold he had when a potion trip failed for lack of it"),
    Spec("places", "wizard", "record", None, None, "places.json",
         "his home and its way out, the hubs and the wisps seen in each zone (places.py)"),
    Spec("heal-rates", "wizard", "record", None, None, "heal-rates.json",
         "how fast his health comes back where he rests and out in the zones (heal_here.py)"),
    Spec("fight-costs", "wizard", "record", None, None, "fight-costs.json",
         "how much of his health the last duels in each zone took, for how far to heal (heal_here.py)"),
    # The game's map, the same for every wizard.
    Spec("teleport-refusals", SHARED, "spots", 14 * DAY, 300, "teleport-refusals.json",
         "places where the game refused or undid a jump"),
    Spec("teleport-landings", SHARED, "spots", 30 * DAY, 3000, "teleport-landings.json",
         "places where a jump landed: landings and hops prefer them"),
    Spec("collectibles", SHARED, "record", None, 2000, "collectibles.json",
         "where quest items were seen, by zone and item"),
    Spec("fountains", SHARED, "record", None, 500, "fountains.json",
         "fountains he used to get health back, and whether they gave any (dungeon.py)"),
)}

# The engine's logs: (bytes before a new part is started, older parts kept). The app's log view
# follows the live file by its file number and starts over when that changes
# (ActivityFeed.LogTail), so a new part reads as a fresh file there.
LOGS = {"events.jsonl": (16_000_000, 4), "actions.log": (16_000_000, 4)}
# Copies of a lost client's game log: the newest kept, by count and by bytes in all.
LOST_LOGS = ("lost-*.log", 30, 24_000_000)

# The files from before this module kept no times. Where an entry came from shows in events.jsonl
# (engine.emit) when it was learned: store -> [(event kind, the field naming the entry, the other
# fields it must hold, the reason it gives)]. A refusal shows in actions.log instead
# (_LogTimes.refusals). Both as the builds before this module wrote them (2026-11-23 to 27): only
# their lines are read for this, so later changes to those events do not matter here. An entry no
# log shows keeps the old file's time, marked "undated": it was learned on or before then.
WITNESSES = {
    "finder-dead-ends": (("named_talk", "target", {"prompt": False}, "no talk prompt next to them"),),
    "given-up-steps": (("side_quest_given_up", "objective", {}, "stalled {stalls} times"),),
    "walled-side-quests": (("side_quest_not_tracked", "quest", {}, "tracking it did not change the quest he follows"),),
    "hunt-skip-zones": (("hunt_zone_skipped_from_now", "zone", {}, "the trip there ended in {arrived}, off the map"),),
}
# The newest bytes of each log read for those times (a log from before this module could be huge;
# about a second for 100 MB).
LOG_SCAN_BYTES = 128_000_000
# actions.log gives a time of day only (_LogTimes): a silence this long between two of its lines
# may hide whole days, and events.jsonl lines this close show the engine was running; days are
# looked for this far back.
SILENCE = 30 * 60
NEAR = 10 * 60
DAYS_BACK = 60
# A time from the logs counts for an old file's entry when it is no later than the file's last
# write (plus this much for the write itself).
WRITE_SLACK = 5.0

_owned = {"logs": False}


def own_logs(owned=True):
    """Only the engine that holds the single-instance lock starts new log parts: a second engine
    started by mistake writes a line or two and goes, and must not move the first one's file."""
    _owned["logs"] = owned


def wizard_key(character_id):
    """The folder name for one wizard's data: a hash of the game's id for him, never his name.
    None when there is no usable id."""
    with contextlib.suppress(TypeError, ValueError):
        number = int(character_id)
        if number > 0:
            return hashlib.sha256(f"wizardmodemac-wizard:{number}".encode()).hexdigest()[:16]
    return None


# ------------------------------------------------------------------------------ safe writes


def write_atomic(path, text, tries=REPLACE_TRIES, wait=REPLACE_WAIT, sleep=None, replace=None):
    """Put `text` in `path` whole or not at all: a temporary file next to it is written, flushed
    to disk and swapped in. Raises OSError when it could not be done; `path` is then as it was.
    The temporary file never stays behind."""
    sleep, replace = sleep or time.sleep, replace or os.replace
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        for attempt in range(tries):
            try:
                replace(tmp, path)
                return
            except OSError:
                if attempt == tries - 1:
                    raise
                sleep(wait * 2 ** attempt)
    finally:
        if os.path.exists(tmp):
            with contextlib.suppress(OSError):
                os.remove(tmp)


def _stamp(path):
    with contextlib.suppress(OSError):
        info = os.stat(path)
        return info.st_mtime_ns, info.st_size
    return None


def _utc(t) -> str:
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(t)) + "Z" if t else "-"


def _span(seconds) -> str:
    seconds = abs(seconds)
    for unit, size in (("d", DAY), ("h", 3600), ("min", 60)):
        if seconds >= size:
            return f"{seconds / size:.0f} {unit}"
    return f"{seconds:.0f} s"


# ------------------------------------------------------------------------------ entry rules


def verdict_life(spec, entry):
    """How long a verdict stays in force after its last confirmation (None: for good)."""
    if spec.life is None:
        return None
    return spec.life * 2 ** min(int(entry.get("checks", 0)), MAX_DOUBLINGS)


def in_force(spec, entry, now) -> bool:
    if spec.kind == "spots":
        return spec.life is None or now - entry["t"] < spec.life
    if spec.kind == "record":
        return spec.life is None or now - (entry.get("since") or 0) < spec.life
    life = verdict_life(spec, entry)
    return life is None or now - entry["last"] < life


def _trim_verdicts(spec, entries, now):
    """An expired verdict stays (the report shows it, and its count of confirmations sets its next
    life) until the cap pushes it out: the least recently confirmed go first."""
    if spec.cap and len(entries) > spec.cap:
        for key in sorted(entries, key=lambda k: entries[k]["last"])[:len(entries) - spec.cap]:
            del entries[key]


def _trim_spots(spec, entries, now):
    """The newest spots up to the cap; expired ones stay in the file until then, unused."""
    return entries[-spec.cap:] if spec.cap else entries


def _trim_record(spec, value):
    """Records stay under the cap: a dict keeps its newest keys (insertion order), and the lists
    inside it keep their last entries."""
    if not spec.cap or not isinstance(value, dict):
        return value
    if len(value) > spec.cap:
        value = dict(list(value.items())[-spec.cap:])
    return {k: (v[-spec.cap:] if isinstance(v, list) else v) for k, v in value.items()}


# ------------------------------------------------------------------------------ the store

PENDING = ""   # the owner of wizard data learned before the wizard is known; kept in memory


class _Doc:
    __slots__ = ("spec", "owner", "path", "body", "stamp", "read_only", "dirty", "failing")

    def __init__(self, spec, owner, path, body):
        self.spec, self.owner, self.path, self.body = spec, owner, path, body
        self.stamp = None
        self.read_only = False
        self.dirty = False
        self.failing = False


def _empty(spec, owner):
    body = {"schema": SCHEMA, "store": spec.name, "kind": spec.kind, "owner": owner or None, "saved": None}
    if spec.kind == "record":
        body.update(value=None, since=None)
    else:
        body["entries"] = {} if spec.kind == "verdicts" else []
    return body


def _fits(spec, body) -> bool:
    if not isinstance(body, dict) or not isinstance(body.get("schema"), int):
        return False
    if spec.kind == "verdicts":
        entries = body.get("entries")
        return isinstance(entries, dict) and all(isinstance(e, dict) and isinstance(e.get("last"), (int, float))
                                                 for e in entries.values())
    if spec.kind == "spots":
        entries = body.get("entries")
        return isinstance(entries, list) and all(isinstance(e, dict) and isinstance(e.get("t"), (int, float))
                                                 for e in entries)
    return "value" in body


class Store:
    """Every store of one run folder. `run_dir` None keeps everything in memory (probes, tests)."""

    def __init__(self, run_dir, emit=None, now=time.time, stores=None):
        self.run_dir = run_dir
        self.root = os.path.join(run_dir, FOLDER) if run_dir else None
        self.emit = emit or (lambda kind, **data: None)
        self.now = now
        self.stores = stores or STORES
        self.wizard = None
        self._docs = {}
        self._migrated = set()
        self._logs = None

    # -- where things are

    def folder(self, owner):
        if not self.root or owner == PENDING:
            return None
        return os.path.join(self.root, SHARED if owner == SHARED else f"wizard-{owner}")

    def owner_of(self, spec):
        return SHARED if spec.scope == SHARED else (self.wizard or PENDING)

    def handle(self, name):
        if name not in self.stores:
            raise KeyError(f"no learned-data store called {name!r}")
        return Learned(self, name)

    # -- the wizard

    def set_wizard(self, character_id) -> dict:
        """Data about his own progress goes to this wizard's folder from now on. What was learned
        before he was known is added to it, and the files from before this module are read in for
        the first wizard seen. Returns a summary for the event log."""
        key = wizard_key(character_id)
        summary = {"wizard": key}
        if key is None:
            summary["error"] = "no character id; his own data is kept in memory for this session"
            self.wizard = None
            return summary
        pending = {name: doc for (owner, name), doc in self._docs.items() if owner == PENDING}
        self.wizard = key
        summary["migrated"] = self._migrate(key) + self._migrate(SHARED)
        for name, early in pending.items():
            if early.dirty:   # written to while he was not known (a record set to None included)
                self._merge(self._doc(name), early.body, replace_record=True, clear=True)
            del self._docs[(PENDING, name)]
        summary["stores"] = {name: self.count(name) for name in sorted(self.stores)}
        return summary

    # -- reading and writing documents

    def _doc(self, name, owner=None):
        spec = self.stores[name]
        owner = self.owner_of(spec) if owner is None else owner
        if owner == SHARED and SHARED not in self._migrated:
            self._migrate(SHARED)
        key = (owner, name)
        doc = self._docs.get(key)
        folder = self.folder(owner)
        if folder is None:
            if doc is None:
                doc = self._docs[key] = _Doc(spec, owner, None, _empty(spec, owner))
            return doc
        path = os.path.join(folder, name + ".json")
        if doc is not None and (doc.dirty or doc.stamp == _stamp(path)):
            return doc
        doc = self._docs[key] = self._read(spec, owner, path)
        return doc

    def _read(self, spec, owner, path, set_aside=True):
        doc = _Doc(spec, owner, path, _empty(spec, owner))
        stamp = _stamp(path)
        if stamp is None:
            return doc
        doc.stamp = stamp
        try:
            with open(path, encoding="utf-8") as f:
                body = json.load(f)
        except (OSError, ValueError) as exc:
            body, error = None, type(exc).__name__
        else:
            error = None
        if isinstance(body, dict) and isinstance(body.get("schema"), int) and body["schema"] > SCHEMA:
            # Written by a newer build (the app can roll back): use what fits, never overwrite it.
            doc.read_only = True
            if _fits(spec, body):
                doc.body = body
            if set_aside:
                self.emit("learned_store_newer", store=spec.name, schema=body["schema"])
            return doc
        if error is None and not _fits(spec, body):
            error = "not a store of this kind"
        if error is not None:
            if set_aside:
                moved = self._set_aside(path)
                doc.stamp = None
                self.emit("learned_store_unreadable", store=spec.name, error=error, kept_as=moved)
            return doc
        doc.body = body
        return doc

    def _set_aside(self, path):
        """A file that does not parse is kept next to the store under another name, never deleted."""
        aside = f"{path}.broken-{time.strftime('%Y%m%d-%H%M%S', time.gmtime(self.now()))}"
        with contextlib.suppress(OSError):
            os.replace(path, aside)
            return os.path.basename(aside)
        return None

    def _write(self, doc):
        """Save one document. A failure is reported once and tried again with the next change."""
        doc.dirty = True
        if doc.path is None or doc.read_only:
            return False
        doc.body["saved"] = self.now()
        try:
            write_atomic(doc.path, json.dumps(doc.body, indent=1, sort_keys=True, default=str))
        except (OSError, TypeError, ValueError) as exc:
            if not doc.failing:
                self.emit("learned_write_failed", store=doc.spec.name, error=f"{type(exc).__name__}: {exc}"[:200])
            doc.failing = True
            return False
        if doc.failing:
            self.emit("learned_write_recovered", store=doc.spec.name)
        doc.failing = doc.dirty = False
        doc.stamp = _stamp(doc.path)
        return True

    # -- verdicts

    def keys(self, name) -> list:
        doc, now = self._doc(name), self.now()
        return sorted(k for k, e in doc.body["entries"].items() if in_force(doc.spec, e, now))

    def reasons(self, name) -> dict:
        """{key: why} for the verdicts in force."""
        doc, now = self._doc(name), self.now()
        return {k: str(e.get("why", "")) for k, e in sorted(doc.body["entries"].items()) if in_force(doc.spec, e, now)}

    def has(self, name, key) -> bool:
        doc = self._doc(name)
        entry = doc.body["entries"].get(key)
        return entry is not None and in_force(doc.spec, entry, self.now())

    def learn(self, name, key, why=""):
        """Learn a verdict, or confirm it: a verdict confirmed after it had expired lives longer."""
        if not key:
            return
        doc, now = self._doc(name), self.now()
        entries = doc.body["entries"]
        entry = entries.get(key)
        if entry is None:
            entries[key] = {"first": now, "last": now, "checks": 0, "why": str(why)[:WHY_CHARS]}
        else:
            if not in_force(doc.spec, entry, now):
                entry["checks"] = int(entry.get("checks", 0)) + 1
            entry["last"] = now
            if why:
                entry["why"] = str(why)[:WHY_CHARS]
        _trim_verdicts(doc.spec, entries, now)
        self._write(doc)

    # -- spots

    def spots(self, name) -> list:
        """[(zone, x, y)] in force, oldest first."""
        doc, now = self._doc(name), self.now()
        return [(e["zone"], e["x"], e["y"]) for e in doc.body["entries"] if in_force(doc.spec, e, now)]

    def add_spot(self, name, zone, x, y, why=""):
        if not zone:
            return
        doc, now = self._doc(name), self.now()
        entry = {"zone": zone, "x": x, "y": y, "t": now}
        if why:
            entry["why"] = str(why)[:WHY_CHARS]
        doc.body["entries"] = _trim_spots(doc.spec, doc.body["entries"] + [entry], now)
        self._write(doc)

    # -- records

    def record(self, name, default=None):
        """The record's value (a copy), or `default` when there is none or it has expired."""
        doc = self._doc(name)
        if doc.body.get("value") is None or not in_force(doc.spec, doc.body, self.now()):
            return default
        return copy.deepcopy(doc.body["value"])

    def set_record(self, name, value):
        doc = self._doc(name)
        doc.body["value"] = _trim_record(doc.spec, copy.deepcopy(value))
        doc.body["since"] = self.now() if value is not None else None
        self._write(doc)

    # -- the shape of the old helpers: a list of keys, a list of [zone, x, y], or a value

    def load(self, name, default=None):
        spec = self.stores[name]
        if spec.kind == "verdicts":
            return self.keys(name)
        if spec.kind == "spots":
            return [list(spot) for spot in self.spots(name)]
        return self.record(name, default)

    def save(self, name, value):
        spec = self.stores[name]
        if spec.kind == "verdicts":
            for key in value or []:
                if not self.has(name, key):
                    self.learn(name, key)
        elif spec.kind == "spots":
            for zone, x, y in _new_spots(self.spots(name), value or []):
                self.add_spot(name, zone, x, y)
        else:
            self.set_record(name, value)

    def count(self, name) -> int:
        spec = self.stores[name]
        if spec.kind == "record":
            return int(self.record(name) is not None)
        return len(self.keys(name) if spec.kind == "verdicts" else self.spots(name))

    # -- the files from before this module

    def _merge(self, doc, body, replace_record=False, why="", clear=False):
        """Add what `body` holds to `doc`: verdicts and spots are added to, a record is replaced
        when asked to or when the store has none (by an empty one only when `clear`)."""
        spec, now = doc.spec, self.now()
        if spec.kind == "verdicts":
            for key, entry in body["entries"].items():
                mine = doc.body["entries"].get(key)
                if mine is None:
                    doc.body["entries"][key] = dict(entry, why=entry.get("why") or why)
                    continue
                if (entry.get("first") or entry["last"]) < (mine.get("first") or mine["last"]):
                    mine["first"] = entry.get("first") or entry["last"]
                    if entry.get("undated"):
                        mine["undated"] = True   # the earlier time is a bound, not a known time
                    else:
                        mine.pop("undated", None)
                mine["checks"] = max(int(mine.get("checks", 0)), int(entry.get("checks", 0)))
                if entry["last"] > mine["last"]:
                    mine["last"] = entry["last"]
                    mine["why"] = entry.get("why") or mine.get("why") or why
            _trim_verdicts(spec, doc.body["entries"], now)
        elif spec.kind == "spots":
            left = [(e["zone"], e["x"], e["y"]) for e in doc.body["entries"]]
            added = []
            for entry in body["entries"]:
                spot = (entry["zone"], entry["x"], entry["y"])
                if spot in left:
                    left.remove(spot)   # already here; two refusals at one spot stay two
                else:
                    added.append(entry)
            doc.body["entries"] = _trim_spots(spec, sorted(doc.body["entries"] + added, key=lambda e: e["t"]), now)
        elif body.get("value") is not None and (replace_record or doc.body.get("value") is None):
            doc.body["value"] = _trim_record(spec, body["value"])
            doc.body["since"] = body.get("since") or now
        elif body.get("value") is None and clear:
            doc.body["value"] = doc.body["since"] = None
        self._write(doc)

    def _migrate(self, owner) -> list:
        """Read the old files of this owner's stores (shared ones, or the first wizard's) into
        the stores, once, and again only when a file changed since (an older build wrote it).
        Each is copied to the backup folder first; the original stays where it was."""
        if not self.root or owner in self._migrated:
            return []
        self._migrated.add(owner)
        marker = self._marker()
        done = marker.setdefault("files", {})
        moved, redated = [], False
        for spec in self.stores.values():
            if (spec.scope == SHARED) != (owner == SHARED) or not spec.legacy:
                continue
            old = os.path.join(self.run_dir, spec.legacy)
            stamp = _stamp(old)
            seen = done.get(spec.legacy)
            if seen and "dated" not in seen and seen.get("owner") == (None if owner == SHARED else owner):
                # Read in by a build that gave every entry the file's time (2026-11-27): dated now.
                # (A record's time is its file's last write, which is when it was set.)
                seen["dated"] = 0 if spec.kind == "record" else self._redate(spec, owner, seen)
                redated = True
            if stamp is None or (seen and seen.get("stamp") == list(stamp)):
                continue
            if seen and owner != SHARED and seen.get("owner") not in (None, owner):
                continue   # another wizard's file from before the store; it stays his
            try:
                backup = self._backup(old)
                with open(old, encoding="utf-8") as f:
                    value = json.load(f)
                body = _from_legacy(spec, value, stamp[0] / 1e9)
            except (OSError, ValueError, TypeError) as exc:
                self.emit("learned_migration_failed", file=spec.legacy, error=type(exc).__name__)
                continue
            dated = self._date_old(spec, body, stamp[0] / 1e9)
            self._merge(self._doc(spec.name, owner), body, replace_record=True, why=UNDATED_WHY)
            done[spec.legacy] = {"stamp": list(stamp), "at": self.now(), "owner": None if owner == SHARED else owner,
                                 "backup": backup, "store": spec.name, "dated": dated}
            moved.append(spec.legacy)
        if moved or redated:
            self._save_marker(marker)
        return moved

    def _log_times(self):
        """The run's logs, read once for the times of entries from old files (a second or two)."""
        if self._logs is None:
            began = time.monotonic()
            self._logs = _LogTimes(self.run_dir)
            self.emit("learned_logs_read", seconds=round(time.monotonic() - began, 2),
                      refusals=len(self._logs.refusals), events=sum(len(v) for v in self._logs.events.values()))
        return self._logs

    def _date_old(self, spec, body, file_time) -> int:
        """Give the undated entries of `body` (read from an old file last written at `file_time`)
        the times the run's logs show for them. Returns how many got one. The rest stay undated,
        with the tightest bound known: a refusal is no later than the next one in its file (the
        old file kept them in order)."""
        undated = [e for e in (body["entries"].values() if spec.kind == "verdicts" else body["entries"])
                   if e.get("undated")] if spec.kind != "record" else []
        if not undated or not self.run_dir or (spec.kind == "verdicts" and spec.name not in WITNESSES):
            return 0
        logs, latest, dated = self._log_times(), file_time + WRITE_SLACK, 0
        if spec.kind == "spots":
            seen = [r for r in logs.refusals if r[0] is not None and r[0] <= latest]
            left, bound = len(seen), latest
            for entry in reversed(undated):
                for i in range(left - 1, -1, -1):
                    t, zone, spots, what = seen[i]
                    if t <= bound and zone == entry["zone"] and (entry["x"], entry["y"]) in spots:
                        entry.update(t=t, why=entry.get("why") or what)
                        entry.pop("undated")
                        left, bound, dated = i, t, dated + 1
                        break
                else:
                    entry["t"] = min(entry["t"], bound)
            return dated
        for key, entry in body["entries"].items():
            if not entry.get("undated"):
                continue
            seen = []
            for kind, field, must, why in WITNESSES[spec.name]:
                for t, event in logs.events.get(kind, []):
                    if t <= latest and _plain(event.get(field)) == _plain(key) \
                            and all(event.get(k) == v for k, v in must.items()):
                        seen.append((t, why, event))
            if seen:
                seen.sort(key=lambda row: row[0])
                t, why, event = seen[-1]
                with contextlib.suppress(KeyError, IndexError, ValueError):
                    why = why.format(**event)
                # A confirmation since the old file (an earlier read of it) is kept.
                entry.update(first=seen[0][0], last=entry["last"] if entry["last"] > latest else t,
                             why=str(why)[:WHY_CHARS])
                entry.pop("undated")
                dated += 1
        return dated

    def _redate(self, spec, owner, seen) -> int:
        """The entries an earlier read of an old file stamped with the file's own time (those
        still at that time), dated from the logs like a new read."""
        with contextlib.suppress(TypeError, ValueError, IndexError):
            file_time = seen["stamp"][0] / 1e9
            doc = self._doc(spec.name, owner)
            if doc.read_only:
                return 0
            entries = doc.body["entries"]
            old = [e for e in (entries.values() if spec.kind == "verdicts" else entries)
                   if abs((e.get("first") or e.get("last") or 0) - file_time) < 0.01
                   or abs(e.get("t", 0) - file_time) < 0.01]
            if not old:
                return 0
            for entry in old:
                entry["undated"] = True
                if str(entry.get("why", "")).startswith("learned before the store"):
                    entry["why"] = ""
            dated = self._date_old(spec, doc.body, file_time)
            for entry in old:
                if entry.get("undated") and not entry.get("why"):
                    entry["why"] = UNDATED_WHY
            if spec.kind == "spots":
                doc.body["entries"].sort(key=lambda e: e["t"])
            self._write(doc)
            return dated
        return 0

    def _marker(self) -> dict:
        with contextlib.suppress(OSError, ValueError):
            with open(os.path.join(self.root, MARKER), encoding="utf-8") as f:
                body = json.load(f)
            if isinstance(body, dict):
                return body
        return {"schema": SCHEMA}

    def _save_marker(self, marker):
        with contextlib.suppress(OSError):
            write_atomic(os.path.join(self.root, MARKER), json.dumps(marker, indent=1, sort_keys=True))

    def _backup(self, path) -> str:
        """A copy of an old file in learned/backup/<UTC time>/; returns its path below learned/."""
        stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime(self.now()))
        relative = os.path.join(BACKUPS, stamp, os.path.basename(path))
        target = os.path.join(self.root, relative)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if not os.path.exists(target):
            copy_bytes(path, target)
        return relative

    # -- the lost client's game logs

    def keep_lost_logs(self, pattern=LOST_LOGS[0], most=LOST_LOGS[1], most_bytes=LOST_LOGS[2]) -> list:
        """Keep the newest copies of lost clients' game logs, by count and by size in all. The
        first time, older copies from before this module are moved to the backup folder rather
        than removed. Returns the names that went."""
        if not self.run_dir:
            return []
        files = sorted(glob.glob(os.path.join(self.run_dir, pattern)), key=os.path.getmtime, reverse=True)
        kept, total, extra = 0, 0, []
        for path in files:
            size = os.path.getsize(path)
            if kept < most and total + size <= most_bytes:
                kept, total = kept + 1, total + size
            else:
                extra.append(path)
        if not extra:
            return []
        marker = self._marker()
        first_time = not marker.get("lost_logs_capped")
        gone = []
        for path in extra:
            with contextlib.suppress(OSError):
                if first_time:
                    self._backup(path)
                os.remove(path)
                gone.append(os.path.basename(path))
        if first_time:
            marker["lost_logs_capped"] = self.now()
            self._save_marker(marker)
        return gone

    # -- the report

    def report(self) -> dict:
        """Everything learned, by owner and store, with why and until when; read-only."""
        now = self.now()
        owners = []
        if self.root and os.path.isdir(self.root):
            for entry in sorted(os.listdir(self.root)):
                if entry == SHARED:
                    owners.append(SHARED)
                elif entry.startswith("wizard-"):
                    owners.append(entry[len("wizard-"):])
        out = {"folder": self.root, "schema": SCHEMA, "now": now, "owners": []}
        for owner in owners:
            stores = []
            for spec in self.stores.values():
                if (spec.scope == SHARED) != (owner == SHARED):
                    continue
                path = os.path.join(self.folder(owner), spec.name + ".json")
                if os.path.exists(path):
                    stores.append(_describe(self._read(spec, owner, path, set_aside=False), now))
            out["owners"].append({"owner": owner, "stores": stores})
        marker = self._marker() if self.root else {}
        out["old_files"] = [{"file": name, **info} for name, info in sorted(marker.get("files", {}).items())]
        out["logs"] = _log_sizes(self.run_dir) if self.run_dir else []
        return out


def _new_spots(have, wanted) -> list:
    """The spots of `wanted` not already in `have`, counting repeats (two refusals at one spot
    are two)."""
    left = list(have)
    extra = []
    for spot in [tuple(s) for s in wanted]:
        if spot in left:
            left.remove(spot)
        else:
            extra.append(spot)
    return extra


def _from_legacy(spec, value, mtime) -> dict:
    """A store body from a file of the old shape: a list of keys, a list of [zone, x, y], or a
    value. The old files kept no times: each entry gets the file's last write, marked "undated"
    (learned on or before then) until the logs give it its own time (Store._date_old). A record
    was set when the file was last written, so its time is known."""
    body = _empty(spec, None)
    if spec.kind == "verdicts":
        if not isinstance(value, list):
            raise TypeError("expected a list")
        body["entries"] = {str(k): {"first": mtime, "last": mtime, "checks": 0, "why": "", "undated": True}
                           for k in value if k}
    elif spec.kind == "spots":
        if not isinstance(value, list):
            raise TypeError("expected a list")
        body["entries"] = [{"zone": z, "x": x, "y": y, "t": mtime, "undated": True} for z, x, y in value]
    else:
        body.update(value=value, since=mtime)
    return body


def _plain(value) -> str:
    """A name as the engine compares it: no layout tags, no case (engine.step_key)."""
    return str(value or "").split("<")[0].strip().lower()


def _iso_time(text):
    """engine.emit's time ("2026-11-26T21:19:03.123Z") as seconds, or None."""
    with contextlib.suppress(TypeError, ValueError):
        seconds = calendar.timegm(time.strptime(text[:19], "%Y-%m-%dT%H:%M:%S"))
        return seconds + (int(text[20:23]) / 1000 if text[19:20] == "." else 0)
    return None


def _log_files(run_dir, name) -> list:
    """Every part of one of the engine's logs still on disk, oldest first, as (path, where to start
    reading): big logs from before this module (kept in the backup folder), the older parts, the
    live one. Only their newest LOG_SCAN_BYTES are read: the oldest part read may start part way."""
    base, ext = os.path.splitext(name)
    paths = glob.glob(os.path.join(run_dir, FOLDER, BACKUPS, "logs", f"{base}-before-*{ext}"))
    paths += glob.glob(os.path.join(run_dir, f"{base}.[0-9]*{ext}")) + [os.path.join(run_dir, name)]
    found = []
    for path in paths:
        with contextlib.suppress(OSError):
            found.append((os.path.getmtime(path), os.path.getsize(path), path))
    kept, left = [], LOG_SCAN_BYTES
    for _mtime, size, path in sorted(found, reverse=True):
        if left <= 0:
            break
        kept.append((path, max(0, size - left)))
        left -= size
    return kept[::-1]


def _whole_lines(path, start=0, size=1 << 23):
    """A file's bytes from `start` on (from the first whole line there), in pieces of whole lines."""
    with open(path, "rb") as f:
        rest = b""
        if start:
            f.seek(start - 1)
            if f.read(1) != b"\n":
                f.readline()   # the rest of a line cut in two
        while True:
            data = f.read(size)
            if not data:
                if rest:
                    yield rest
                return
            data = rest + data
            cut = data.rfind(b"\n") + 1
            rest = data[cut:]
            if cut:
                yield data[:cut]


_EVENT_MINUTE = re.compile(rb'"t": "(\d{4}-\d\d-\d\dT\d\d:\d\d)')
# mac_adapter.trail writes "HH:MM:SS.mmm kind k=v ...", UTC, with no date. The kinds a refusal shows in:
_TRAIL_KINDS = {b"teleport", b"hop", b"teleport_refused", b"teleport_snapped_back"}
_TRAIL_ZONE = re.compile(r"\bzone=(.*?) start=")
_TRAIL_TO = re.compile(r"\bto=\((-?\d+),(-?\d+),(-?\d+)\)")


class _LogTimes:
    """What the run's own logs tell about when things happened: read once, and only when an entry
    from an old file needs its time.

    - `minutes`: every minute ("2026-11-26T21:19") with a line in events.jsonl: the engine ran then;
    - `events`: kind -> [(time, fields)] for the kinds in WITNESSES;
    - `refusals`: [(time or None, zone, [(x, y)], what)] from actions.log, oldest first.

    A line of actions.log has a time of day and no date. A file's last line was written at the
    file's last write, and each line before it is dated back from the one after it. Lines a few
    minutes apart are the same running engine. A silence of SILENCE or more may hide whole days
    (the engine was off), so the line before it is moved back by as many days as it takes for
    events.jsonl to show the engine running within NEAR of it. When no day fits, that line and
    every one before it stay undated (None): a time is never guessed."""

    def __init__(self, run_dir):
        self.minutes, self.events, self.refusals = set(), {}, []
        kinds = sorted({w[0] for witnesses in WITNESSES.values() for w in witnesses})
        wanted = re.compile(rb'^[^\n]*"kind": "(?:' + b"|".join(re.escape(k.encode()) for k in kinds) + rb')"[^\n]*$', re.M)
        for path, start in _log_files(run_dir, "events.jsonl"):
            with contextlib.suppress(OSError):
                for chunk in _whole_lines(path, start):
                    self.minutes.update(m.group(1).decode() for m in _EVENT_MINUTE.finditer(chunk))
                    for m in wanted.finditer(chunk):
                        with contextlib.suppress(ValueError):
                            event = json.loads(m.group(0))
                            t = _iso_time(event.get("t")) if isinstance(event, dict) else None
                            if t is not None:
                                self.events.setdefault(event.get("kind"), []).append((t, event))
        for path, start in _log_files(run_dir, "actions.log"):
            with contextlib.suppress(OSError):
                self.refusals += self._refusals_in(path, start)

    def running(self, start, end) -> bool:
        """events.jsonl has a line between `start` and `end`, to the minute."""
        t = start - start % 60
        while t <= end:
            if time.strftime("%Y-%m-%dT%H:%M", time.gmtime(t)) in self.minutes:
                return True
            t += 60
        return False

    def _refusals_in(self, path, start=0) -> list:
        rows, silences, at, last = [], [], None, None   # `at`: seconds since the first line
        for chunk in _whole_lines(path, start):
            for line in chunk.split(b"\n"):
                if len(line) < 14 or line[2:3] != b":" or line[12:13] != b" ":
                    continue
                try:
                    tod = int(line[0:2]) * 3600 + int(line[3:5]) * 60 + int(line[6:8]) + int(line[9:12]) / 1000
                except ValueError:
                    continue
                if at is None:
                    at = 0.0
                else:
                    gap = (tod - last) % DAY
                    if gap >= SILENCE:
                        silences.append(at)
                    at += gap
                last = tod
                kind, _, rest = line[13:].rstrip(b"\r").partition(b" ")
                if kind in _TRAIL_KINDS:
                    rows.append((at, kind.decode(), rest.decode("utf-8", "replace")))
        if at is None or not rows:
            return []
        written = os.path.getmtime(path)
        offset = written - (written % DAY - last) % DAY - at   # the last line's time, less its `at`
        bounds, shifts, shift = [], [], 0.0
        for before in reversed(silences):
            t = before + offset - shift
            days = next((d for d in range(DAYS_BACK) if self.running(t - d * DAY - NEAR, t - d * DAY + NEAR)), None)
            bounds.append(before)
            if days is None:
                shifts.append(None)
                break
            shift += days * DAY
            shifts.append(shift)
        bounds.reverse()
        shifts.reverse()
        found, zone, target, hop = [], None, None, None
        for at, kind, rest in rows:
            i = bisect.bisect_left(bounds, at)
            moved = 0.0 if i == len(bounds) else shifts[i]
            t = None if moved is None else at + offset - moved
            to = _TRAIL_TO.search(rest)
            spot = (int(to.group(1)), int(to.group(2))) if to else None
            if kind == "teleport":
                named = _TRAIL_ZONE.search(rest)
                zone, target, hop = (named.group(1) if named else None), spot, None
            elif kind == "hop":
                hop = spot
            elif kind == "teleport_refused" and zone:
                found.append((t, zone, [s for s in (hop, target) if s], "the game refused the jump"))
            elif kind == "teleport_snapped_back" and zone and spot:
                found.append((t, zone, [spot], "the game undid the jump"))
        return found


def _describe(doc, now) -> dict:
    spec = doc.spec
    row = {"store": spec.name, "about": spec.about, "kind": spec.kind,
           "life_days": None if spec.life is None else spec.life / DAY, "saved": doc.body.get("saved"),
           "read_only": doc.read_only, "entries": []}
    if spec.kind == "verdicts":
        for key, e in sorted(doc.body["entries"].items(), key=lambda kv: -kv[1]["last"]):
            life = verdict_life(spec, e)
            row["entries"].append({"key": key, "why": e.get("why", ""), "first": e.get("first"), "last": e["last"],
                                   "undated": bool(e.get("undated")),
                                   "checks": e.get("checks", 0), "in_force": in_force(spec, e, now),
                                   "until": None if life is None else e["last"] + life})
    elif spec.kind == "spots":
        for e in reversed(doc.body["entries"]):
            row["entries"].append({"key": f"{e['zone']} ({e['x']}, {e['y']})", "why": e.get("why", ""),
                                   "first": e["t"], "last": e["t"], "undated": bool(e.get("undated")),
                                   "in_force": in_force(spec, e, now),
                                   "until": None if spec.life is None else e["t"] + spec.life})
    else:
        value = doc.body.get("value")
        if value is not None:
            row["entries"].append({"key": _summary(value), "why": "",
                                   "last": doc.body.get("since"), "in_force": in_force(spec, doc.body, now),
                                   "until": None if spec.life is None else (doc.body.get("since") or 0) + spec.life})
    return row


def _summary(value) -> str:
    """A record in one line: a dict's keys with their values, or the size of those that are lists."""
    if isinstance(value, dict):
        parts = [f"{k}: {len(v)} {'entry' if len(v) == 1 else 'entries'}" if isinstance(v, (list, dict)) else f"{k}: {v}"
                 for k, v in value.items()]
        if len(parts) > 6:
            parts = parts[:6] + [f"{len(value)} keys in all"]
        return "; ".join(parts)
    return json.dumps(value, default=str)[:200]


def _log_sizes(run_dir) -> list:
    rows = []
    for name in LOGS:
        base, ext = os.path.splitext(name)
        parts = sorted(glob.glob(os.path.join(run_dir, f"{base}.[0-9]*{ext}")))
        live = os.path.join(run_dir, name)
        rows.append({"log": name, "bytes": os.path.getsize(live) if os.path.exists(live) else 0,
                     "older_parts": len(parts), "older_bytes": sum(os.path.getsize(p) for p in parts),
                     "cap": LOGS[name][0] * (LOGS[name][1] + 1)})
    lost = glob.glob(os.path.join(run_dir, LOST_LOGS[0]))
    rows.append({"log": LOST_LOGS[0], "bytes": sum(os.path.getsize(p) for p in lost), "files": len(lost),
                 "cap": LOST_LOGS[2]})
    return rows


class Learned:
    """One store of a Store, by name: what engine code holds on to (WALLED_ZONES.learn(...))."""

    __slots__ = ("store", "name")

    def __init__(self, store, name):
        self.store, self.name = store, name

    def keys(self):
        return self.store.keys(self.name)

    def reasons(self):
        return self.store.reasons(self.name)

    def has(self, key):
        return self.store.has(self.name, key)

    def learn(self, key, why=""):
        self.store.learn(self.name, key, why)

    def spots(self):
        return self.store.spots(self.name)

    def add_spot(self, zone, x, y, why=""):
        self.store.add_spot(self.name, zone, x, y, why)

    def read(self, default=None):
        return self.store.record(self.name, default)

    def write(self, value):
        self.store.set_record(self.name, value)

    def load(self, default=None):
        return self.store.load(self.name, default)

    def save(self, value):
        self.store.save(self.name, value)

    def __repr__(self):
        return f"<learned {self.name}>"


_stores = {}


def open_store(run_dir, emit=None) -> Store:
    """The one Store of a run folder in this process (the engine and mac_adapter share it)."""
    key = os.path.abspath(run_dir) if run_dir else None
    store = _stores.get(key)
    if store is None:
        store = _stores[key] = Store(run_dir, emit=emit)
    elif emit is not None:
        store.emit = emit
    return store


# ------------------------------------------------------------------------------ logs


def part_name(path, number) -> str:
    """events.jsonl -> events.1.jsonl, the part before the live one."""
    base, ext = os.path.splitext(path)
    return f"{base}.{number}{ext}"


class RotatingLog:
    """An append-only log that starts a new part once it passes `most_bytes`: the full one
    becomes NAME.1.EXT, the one before NAME.2.EXT, and the oldest beyond `keep` parts goes (a log
    that grew big before this module is moved to the backup folder instead). Lines are written
    and flushed as they come, as with a plain file."""

    def __init__(self, path, most_bytes, keep, owned=lambda: _owned["logs"]):
        self.path, self.most_bytes, self.keep, self.owned = path, most_bytes, keep, owned
        self.handle = open(path, "a", encoding="utf-8")
        self.size = os.path.getsize(path)
        self.next_try = most_bytes

    def write(self, text):
        self.handle.write(text)
        self.size += len(text)
        if self.size > self.next_try and self.owned():
            self.rotate()

    def flush(self):
        self.handle.flush()

    def rotate(self):
        self.handle.close()
        try:
            for number in range(self.keep, 0, -1):
                older = part_name(self.path, number)
                if os.path.exists(older):
                    if number < self.keep:
                        os.replace(older, part_name(self.path, number + 1))
                    elif os.path.getsize(older) > 2 * self.most_bytes:
                        self._keep_old(older)
                    else:
                        os.remove(older)
            os.replace(self.path, part_name(self.path, 1))
        except OSError:
            pass   # tried again once another part's worth has been written
        finally:
            self.handle = open(self.path, "a", encoding="utf-8")
            self.size = os.path.getsize(self.path)
            self.next_try = self.size + self.most_bytes if self.size > self.most_bytes else self.most_bytes

    def _keep_old(self, part):
        """A part far bigger than this log's parts grew before logs had a size (before this module).
        It goes to the backup folder, never away."""
        folder = os.path.join(os.path.dirname(os.path.abspath(self.path)), FOLDER, BACKUPS, "logs")
        os.makedirs(folder, exist_ok=True)
        base, ext = os.path.splitext(os.path.basename(self.path))
        os.replace(part, os.path.join(folder, f"{base}-before-{time.strftime('%Y%m%d-%H%M%S', time.gmtime())}{ext}"))

    def close(self):
        with contextlib.suppress(Exception):
            self.handle.close()


def open_log(path):
    """The engine's log at `path`, as a RotatingLog with its size from LOGS."""
    most_bytes, keep = LOGS.get(os.path.basename(path), (LOGS["events.jsonl"]))
    return RotatingLog(path, most_bytes, keep)


# ------------------------------------------------------------------------------ the report command


def report_text(report) -> str:
    now = report["now"]
    lines = [f"Learned data in {report['folder']} (schema {report['schema']})", ""]
    if not report["owners"]:
        lines += ["Nothing learned yet.", ""]
    for owner in report["owners"]:
        title = "Shared: the game's map, the same for every wizard" if owner["owner"] == SHARED \
            else f"Wizard {owner['owner']} (a hash of the game's id for him)"
        lines.append(title)
        for row in owner["stores"]:
            live = sum(1 for e in row["entries"] if e["in_force"])
            life = "kept until replaced" if row["life_days"] is None else f"checked again after {row['life_days']:g} d"
            note = ", read only: written by a newer build" if row["read_only"] else ""
            lines.append(f"  {row['store']}: {row['about']} ({life}{note})")
            lines.append(f"    {live} in force, {len(row['entries']) - live} due for a new check")
            for e in row["entries"]:
                if e["until"] is None:
                    state = "in force"
                elif e["in_force"]:
                    state = f"in force for {_span(e['until'] - now)} more"
                else:
                    state = "due for a new check"
                checks = f", confirmed again {e['checks']}x" if e.get("checks") else ""
                why = f"  why: {e['why']}" if e.get("why") else ""
                first = e.get("first") or e["last"]
                if e.get("undated"):
                    # From a file of before the store: the file's last write is all that is known.
                    when = f"learned on or before {_utc(first)} (the old file kept no times)"
                else:
                    when = f"learned {_utc(first)}"
                if e["last"] and first and e["last"] - first >= 60:
                    when += f", last seen {_utc(e['last'])}"
                lines.append(f"    - {e['key']}  [{state}; {when}{checks}]{why}")
        lines.append("")
    if report["old_files"]:
        lines.append("Files from before the store (read in; left in place, a copy in the backup folder)")
        for row in report["old_files"]:
            lines.append(f"  {row['file']} -> {row.get('store')}, read in {_utc(row.get('at'))}, copy: {row.get('backup')}")
        lines.append("")
    if report["logs"]:
        lines.append("Logs")
        for row in report["logs"]:
            extra = f", {row['older_parts']} older parts of {row['older_bytes'] / 1e6:.1f} MB" if "older_parts" in row \
                else f" in {row['files']} files"
            lines.append(f"  {row['log']}: {row['bytes'] / 1e6:.1f} MB{extra} (cap {row['cap'] / 1e6:.0f} MB)")
    return "\n".join(lines).rstrip() + "\n"


def main(argv) -> int:
    if len(argv) < 2 or argv[0] != "report":
        print("usage: state_store.py report RUN_DIR [--json]", file=sys.stderr)
        return 2
    run_dir = os.path.expanduser(argv[1])
    if not os.path.isdir(run_dir):
        print(f"no such folder: {run_dir}", file=sys.stderr)
        return 1
    report = Store(run_dir).report()
    if "--json" in argv[2:]:
        print(json.dumps(report, indent=1, sort_keys=True, default=str))
    else:
        sys.stdout.write(report_text(report))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
