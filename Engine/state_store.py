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
  the changes are read in at the next start.

    python3 Engine/state_store.py report RUN_DIR [--json]    what was learned, for whom and why

Nothing here imports the game: the module runs under the Deimos runtime and in the tests.
"""
import contextlib
import copy
import glob
import hashlib
import json
import os
import shutil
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
    # The game's map, the same for every wizard.
    Spec("teleport-refusals", SHARED, "spots", 14 * DAY, 300, "teleport-refusals.json",
         "places where the game refused or undid a jump"),
    Spec("collectibles", SHARED, "record", None, 2000, "collectibles.json",
         "where quest items were seen, by zone and item"),
)}

# The engine's logs: (bytes before a new part is started, older parts kept). The app's log view
# follows the live file by its file number and starts over when that changes
# (ActivityFeed.LogTail), so a new part reads as a fresh file there.
LOGS = {"events.jsonl": (16_000_000, 4), "actions.log": (16_000_000, 4)}
# Copies of a lost client's game log: the newest kept, by count and by bytes in all.
LOST_LOGS = ("lost-*.log", 30, 24_000_000)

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
                mine["first"] = min(mine.get("first") or mine["last"], entry.get("first") or entry["last"])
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
        moved = []
        for spec in self.stores.values():
            if (spec.scope == SHARED) != (owner == SHARED) or not spec.legacy:
                continue
            old = os.path.join(self.run_dir, spec.legacy)
            stamp = _stamp(old)
            seen = done.get(spec.legacy)
            if stamp is None or (seen and seen.get("stamp") == list(stamp)):
                continue
            if seen and owner != SHARED and seen.get("owner") not in (None, owner):
                continue   # another wizard's file from before the store; it stays his
            try:
                backup = self._backup(old)
                with open(old, encoding="utf-8") as f:
                    value = json.load(f)
                body = _from_legacy(spec, value, os.path.getmtime(old))
            except (OSError, ValueError, TypeError) as exc:
                self.emit("learned_migration_failed", file=spec.legacy, error=type(exc).__name__)
                continue
            self._merge(self._doc(spec.name, owner), body, replace_record=True,
                        why=f"learned before the store (file of {_utc(os.path.getmtime(old))})")
            done[spec.legacy] = {"stamp": list(stamp), "at": self.now(), "owner": None if owner == SHARED else owner,
                                 "backup": backup, "store": spec.name}
            moved.append(spec.legacy)
        if moved:
            self._save_marker(marker)
        return moved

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
    value. The old files kept no times; each entry gets the file's own time."""
    body = _empty(spec, None)
    if spec.kind == "verdicts":
        if not isinstance(value, list):
            raise TypeError("expected a list")
        body["entries"] = {str(k): {"first": mtime, "last": mtime, "checks": 0, "why": ""} for k in value if k}
    elif spec.kind == "spots":
        if not isinstance(value, list):
            raise TypeError("expected a list")
        body["entries"] = [{"zone": z, "x": x, "y": y, "t": mtime} for z, x, y in value]
    else:
        body.update(value=value, since=mtime)
    return body


def _describe(doc, now) -> dict:
    spec = doc.spec
    row = {"store": spec.name, "about": spec.about, "kind": spec.kind,
           "life_days": None if spec.life is None else spec.life / DAY, "saved": doc.body.get("saved"),
           "read_only": doc.read_only, "entries": []}
    if spec.kind == "verdicts":
        for key, e in sorted(doc.body["entries"].items(), key=lambda kv: -kv[1]["last"]):
            life = verdict_life(spec, e)
            row["entries"].append({"key": key, "why": e.get("why", ""), "first": e.get("first"), "last": e["last"],
                                   "checks": e.get("checks", 0), "in_force": in_force(spec, e, now),
                                   "until": None if life is None else e["last"] + life})
    elif spec.kind == "spots":
        for e in reversed(doc.body["entries"]):
            row["entries"].append({"key": f"{e['zone']} ({e['x']}, {e['y']})", "why": e.get("why", ""),
                                   "last": e["t"], "in_force": in_force(spec, e, now),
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
                lines.append(f"    - {e['key']}  [{state}; learned {_utc(e.get('first') or e['last'])}, "
                             f"last seen {_utc(e['last'])}{checks}]{why}")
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
