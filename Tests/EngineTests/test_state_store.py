"""Offline tests for Engine/state_store.py, the engine's learned data. Run:
python3 -m unittest discover -s Tests/EngineTests

What package 9 of the stability plan asks of it:
- a failure in the middle of a write never leaves an empty or broken file;
- two wizards keep separate data;
- copies of today's files migrate with nothing lost, and the originals stay;
- logs stay under a set size.
"""
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
ENGINE = os.path.join(ROOT, "Engine")
sys.path.insert(0, ENGINE)
import state_store as ss  # noqa: E402

DAY = ss.DAY
WIZARD_A = 1234567890123
WIZARD_B = 9876543210987


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


class Folder(unittest.TestCase):
    def setUp(self):
        self.run = tempfile.mkdtemp(prefix="run-")
        self.addCleanup(shutil.rmtree, self.run, True)
        self.clock = Clock()
        self.events = []

    def store(self):
        return ss.Store(self.run, emit=lambda kind, **data: self.events.append((kind, data)), now=self.clock)

    def kinds(self):
        return [kind for kind, _ in self.events]

    def legacy(self, name, value):
        path = os.path.join(self.run, name)
        with open(path, "w") as f:
            json.dump(value, f)
        return path

    def files(self):
        found = []
        for folder, _dirs, names in os.walk(self.run):
            found += [os.path.relpath(os.path.join(folder, n), self.run) for n in names]
        return sorted(found)


# --------------------------------------------------------------------------- whole or not at all


class AtomicWrites(Folder):
    def test_a_write_that_fails_half_way_leaves_the_old_file(self):
        path = os.path.join(self.run, "x.json")
        ss.write_atomic(path, json.dumps({"n": 1}))

        real_open = open

        def failing_open(file, mode="r", *args, **kwargs):
            handle = real_open(file, mode, *args, **kwargs)
            if "w" in mode and str(file).endswith(".tmp"):
                original = handle.write

                def write(text):
                    original(text[: len(text) // 2])   # half of it reaches the disk
                    raise OSError(28, "No space left on device")
                handle.write = write
            return handle

        with mock.patch("builtins.open", failing_open):
            with self.assertRaises(OSError):
                ss.write_atomic(path, json.dumps({"n": 2, "pad": "x" * 1000}))
        with open(path) as f:
            self.assertEqual(json.load(f), {"n": 1})
        self.assertEqual(self.files(), ["x.json"], "no temporary file stays behind")

    def test_a_crash_before_the_swap_leaves_the_old_file(self):
        path = os.path.join(self.run, "x.json")
        ss.write_atomic(path, "[1]")
        with mock.patch.object(ss.os, "fsync", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                ss.write_atomic(path, "[1, 2]")
        with open(path) as f:
            self.assertEqual(f.read(), "[1]")
        self.assertEqual(self.files(), ["x.json"])

    def test_wine_refusing_the_swap_is_tried_again(self):
        path = os.path.join(self.run, "x.json")
        calls = []

        def replace(src, dst):
            calls.append(1)
            if len(calls) < 3:
                raise PermissionError(13, "Access denied")   # another handle has it open
            os.replace(src, dst)

        ss.write_atomic(path, "[3]", replace=replace, sleep=lambda s: None)
        self.assertEqual(len(calls), 3)
        with open(path) as f:
            self.assertEqual(f.read(), "[3]")

    def test_a_swap_refused_for_good_raises_and_keeps_the_old_file(self):
        path = os.path.join(self.run, "x.json")
        ss.write_atomic(path, "[1]")
        with self.assertRaises(PermissionError):
            ss.write_atomic(path, "[2]", replace=mock.Mock(side_effect=PermissionError(13, "denied")), sleep=lambda s: None)
        with open(path) as f:
            self.assertEqual(f.read(), "[1]")
        self.assertEqual(self.files(), ["x.json"])

    def test_every_injected_failure_leaves_a_whole_file(self):
        """Fail each step of many writes in turn: the store file always parses and holds either
        what it held before or the new entry."""
        store = self.store()
        store.set_wizard(WIZARD_A)
        steps = ["open", "write", "fsync", "replace"]
        real_open = open
        for i in range(40):
            step = steps[i % len(steps)]
            before = self.read_store("walled-zones")
            patches = {
                "open": mock.patch("builtins.open", lambda f, m="r", *a, **k: (_ for _ in ()).throw(OSError(5, "io"))
                                   if "w" in m else real_open(f, m, *a, **k)),
                "write": mock.patch.object(ss.json, "dumps", side_effect=ValueError("boom")),
                "fsync": mock.patch.object(ss.os, "fsync", side_effect=OSError(5, "io")),
                "replace": mock.patch.object(ss.os, "replace", side_effect=PermissionError(13, "denied")),
            }
            with patches[step], mock.patch.object(ss.time, "sleep"):
                store.learn("walled-zones", f"zone-{i}", "test")
            after = self.read_store("walled-zones")
            self.assertTrue(after is None or isinstance(after.get("entries"), dict), f"broken after a failed {step}")
            self.assertEqual(before, after, f"a failed {step} changed the file")
        # Once writes work again, everything learned meanwhile is written with the next change.
        store.learn("walled-zones", "zone-last", "test")
        self.assertEqual(len(self.read_store("walled-zones")["entries"]), 41)
        self.assertIn("learned_write_failed", self.kinds())
        self.assertIn("learned_write_recovered", self.kinds())
        self.assertEqual([n for n in self.files() if n.endswith(".tmp")], [])

    def read_store(self, name, wizard=WIZARD_A):
        path = os.path.join(self.run, "learned", f"wizard-{ss.wizard_key(wizard)}", name + ".json")
        if not os.path.exists(path):
            return None
        with open(path) as f:
            return json.load(f)

    def test_one_failure_is_reported_once(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        with mock.patch.object(ss.os, "replace", side_effect=PermissionError(13, "denied")), \
                mock.patch.object(ss.time, "sleep"):
            for i in range(5):
                store.learn("finder-dead-ends", f"someone {i}")
        self.assertEqual(self.kinds().count("learned_write_failed"), 1)
        self.assertEqual(len(store.keys("finder-dead-ends")), 5, "what was learned is kept in memory meanwhile")


class Schema(Folder):
    def test_every_file_carries_the_schema(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        store.learn("walled-zones", "Some/Zone", "test")
        store.add_spot("teleport-refusals", "Some/Zone", 10, 20)
        store.set_record("home-world", {"home": "A", "into": "B"})
        for name in self.files():
            if name.startswith("learned/wizard-") or name.startswith("learned/shared"):
                with open(os.path.join(self.run, name)) as f:
                    self.assertEqual(json.load(f)["schema"], ss.SCHEMA, name)

    def test_a_file_from_a_newer_build_is_read_and_never_overwritten(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        store.learn("walled-zones", "Old/Zone", "test")
        path = os.path.join(self.run, "learned", f"wizard-{ss.wizard_key(WIZARD_A)}", "walled-zones.json")
        with open(path) as f:
            body = json.load(f)
        body["schema"] = ss.SCHEMA + 1
        with open(path, "w") as f:
            json.dump(body, f)
        with open(path) as f:
            written = f.read()
        store = self.store()
        store.set_wizard(WIZARD_A)
        self.assertEqual(store.keys("walled-zones"), ["Old/Zone"])
        store.learn("walled-zones", "New/Zone", "test")
        self.assertEqual(store.keys("walled-zones"), ["New/Zone", "Old/Zone"], "used in memory for this run")
        with open(path) as f:
            self.assertEqual(f.read(), written)
        self.assertIn("learned_store_newer", self.kinds())

    def test_a_newer_file_of_another_shape_is_left_alone(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        folder = os.path.join(self.run, "learned", f"wizard-{ss.wizard_key(WIZARD_A)}")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "walled-zones.json")
        with open(path, "w") as f:
            json.dump({"schema": ss.SCHEMA + 1, "zones": ["X"]}, f)
        self.assertEqual(store.keys("walled-zones"), [])
        self.assertTrue(os.path.exists(path), "never moved aside")

    def test_a_broken_file_is_kept_aside_and_the_store_starts_empty(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        folder = os.path.join(self.run, "learned", f"wizard-{ss.wizard_key(WIZARD_A)}")
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "given-up-steps.json"), "w") as f:
            f.write('{"schema": 1, "entries": {"a": {"last"')   # cut short by a crash of the old kind
        self.assertEqual(store.keys("given-up-steps"), [])
        store.learn("given-up-steps", "read the book", "test")
        names = os.listdir(folder)
        self.assertTrue(any(n.startswith("given-up-steps.json.broken-") for n in names), names)
        self.assertEqual(store.keys("given-up-steps"), ["read the book"])
        self.assertIn("learned_store_unreadable", self.kinds())


# --------------------------------------------------------------------------- one folder per wizard


class Wizards(Folder):
    def test_two_wizards_keep_separate_data(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        store.learn("walled-zones", "Zone/A", "test")
        store.learn("given-up-steps", "step a", "test")
        store.set_record("npc-visits", {"level": 5, "talked": ["x"], "never": []})
        store.set_wizard(WIZARD_B)
        self.assertEqual(store.keys("walled-zones"), [])
        self.assertEqual(store.keys("given-up-steps"), [])
        self.assertIsNone(store.record("npc-visits"))
        store.learn("walled-zones", "Zone/B", "test")
        again = self.store()
        again.set_wizard(WIZARD_A)
        self.assertEqual(again.keys("walled-zones"), ["Zone/A"])
        again.set_wizard(WIZARD_B)
        self.assertEqual(again.keys("walled-zones"), ["Zone/B"])

    def test_the_map_is_shared(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        store.add_spot("teleport-refusals", "Some/Zone", 100, 200)
        store.set_wizard(WIZARD_B)
        self.assertEqual(store.spots("teleport-refusals"), [("Some/Zone", 100, 200)])

    def test_folders_hold_a_hash_never_the_id(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        store.learn("walled-zones", "Zone/A", "test")
        key = ss.wizard_key(WIZARD_A)
        self.assertRegex(key, r"^[0-9a-f]{16}$")
        self.assertEqual(key, ss.wizard_key(str(WIZARD_A)), "the same wizard, the same folder")
        self.assertNotEqual(key, ss.wizard_key(WIZARD_B))
        for name in self.files():
            self.assertNotIn(str(WIZARD_A), name)
            with open(os.path.join(self.run, name)) as f:
                self.assertNotIn(str(WIZARD_A), f.read())

    def test_no_id_no_folder(self):
        for bad in (None, 0, "", "abc", -5):
            self.assertIsNone(ss.wizard_key(bad))
        store = self.store()
        summary = store.set_wizard(None)
        self.assertIsNone(summary["wizard"])
        store.learn("walled-zones", "Zone/X", "test")
        self.assertEqual(store.keys("walled-zones"), ["Zone/X"], "kept in memory")
        self.assertFalse(any(n.startswith("learned/wizard-") for n in self.files()))

    def test_a_record_cleared_before_he_was_known_is_cleared_for_him(self):
        """A world chosen in the app at startup clears the way-home record before the session
        knows who he is (engine.read_control); that still applies once he is known."""
        store = self.store()
        store.set_wizard(WIZARD_A)
        store.set_record("home-world", {"home": "WorldA", "into": "WorldB"})
        again = self.store()
        again.set_record("home-world", None)
        self.assertIsNone(again.record("npc-visits"), "only read, so not carried over")
        again.set_wizard(WIZARD_A)
        self.assertIsNone(again.record("home-world"))
        third = self.store()
        third.set_wizard(WIZARD_A)
        self.assertIsNone(third.record("home-world"), "and it is written to his folder")

    def test_what_was_learned_before_he_was_known_goes_to_him(self):
        store = self.store()
        store.learn("finder-dead-ends", "Someone", "no talk prompt")
        store.set_record("home-world", None)
        store.set_wizard(WIZARD_A)
        self.assertEqual(store.keys("finder-dead-ends"), ["Someone"])
        store.set_wizard(WIZARD_B)
        self.assertEqual(store.keys("finder-dead-ends"), [])


# --------------------------------------------------------------------------- times and caps


class Expiry(Folder):
    def test_an_old_verdict_is_checked_again(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        life = ss.STORES["walled-zones"].life
        store.learn("walled-zones", "Zone/W", "a membership wall")
        self.clock.t += life - 60
        self.assertTrue(store.has("walled-zones", "Zone/W"))
        self.clock.t += 120
        self.assertFalse(store.has("walled-zones", "Zone/W"), "old: the engine goes and checks again")
        self.assertEqual(store.keys("walled-zones"), [])
        # Checked again, and it still holds: it lives twice as long this time.
        store.learn("walled-zones", "Zone/W", "a membership wall")
        self.clock.t += 2 * life - 60
        self.assertTrue(store.has("walled-zones", "Zone/W"))
        self.clock.t += 120
        self.assertFalse(store.has("walled-zones", "Zone/W"))

    def test_confirming_a_verdict_in_force_does_not_lengthen_its_life(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        for _ in range(10):
            store.learn("given-up-steps", "a step", "stalled")
        entry = store._doc("given-up-steps").body["entries"]["a step"]
        self.assertEqual(entry["checks"], 0)

    def test_the_life_stops_growing(self):
        spec = ss.STORES["finder-dead-ends"]
        self.assertEqual(ss.verdict_life(spec, {"checks": 50}), spec.life * 2 ** ss.MAX_DOUBLINGS)

    def test_expired_verdicts_stay_on_file_until_the_cap(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        life = ss.STORES["given-up-steps"].life
        store.learn("given-up-steps", "old step", "stalled")
        self.clock.t += life * 30
        store.learn("given-up-steps", "new step", "stalled")
        self.assertEqual(store.keys("given-up-steps"), ["new step"])
        self.assertEqual(sorted(store._doc("given-up-steps").body["entries"]), ["new step", "old step"],
                         "kept for the report and for its count of confirmations")

    def test_refusals_expire_one_by_one(self):
        store = self.store()
        life = ss.STORES["teleport-refusals"].life
        store.add_spot("teleport-refusals", "Z/A", 1, 2)
        self.clock.t += life / 2
        store.add_spot("teleport-refusals", "Z/A", 3, 4)
        self.clock.t += life / 2 + 1
        self.assertEqual(store.spots("teleport-refusals"), [("Z/A", 3, 4)])

    def test_a_record_expires(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        store.set_record("potion-backoff", {"gold": 50})
        self.assertEqual(store.record("potion-backoff"), {"gold": 50})
        self.clock.t += ss.STORES["potion-backoff"].life + 1
        self.assertIsNone(store.record("potion-backoff"))
        self.assertEqual(store.record("potion-backoff", {}), {})

    def test_records_without_a_life_stay(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        store.set_record("home-world", {"home": "A", "into": "B"})
        self.clock.t += 365 * DAY
        self.assertEqual(store.record("home-world"), {"home": "A", "into": "B"})
        store.set_record("home-world", None)
        self.assertIsNone(store.record("home-world"))

    def test_a_record_is_a_copy(self):
        store = self.store()
        store.set_record("collectibles", {"Z|cog": [[1, 2, 3]]})
        got = store.record("collectibles")
        got["Z|cog"].append([4, 5, 6])
        self.assertEqual(store.record("collectibles"), {"Z|cog": [[1, 2, 3]]})


class Caps(Folder):
    def test_verdicts_keep_the_newest(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        cap = ss.STORES["walled-side-quests"].cap
        for i in range(cap + 25):
            self.clock.t += 1
            store.learn("walled-side-quests", f"quest {i:04d}", "test")
        keys = store.keys("walled-side-quests")
        self.assertEqual(len(keys), cap)
        self.assertNotIn("quest 0000", keys)
        self.assertIn(f"quest {cap + 24:04d}", keys)

    def test_refusals_keep_the_newest_300(self):
        store = self.store()
        for i in range(350):
            self.clock.t += 1
            store.add_spot("teleport-refusals", "Z/A", i, i)
        spots = store.spots("teleport-refusals")
        self.assertEqual(len(spots), ss.STORES["teleport-refusals"].cap)
        self.assertEqual(spots[-1], ("Z/A", 349, 349))

    def test_records_stay_under_their_cap(self):
        store = self.store()
        cap = ss.STORES["collectibles"].cap
        store.set_record("collectibles", {f"Z|item {i}": [[i, i, 0]] for i in range(cap + 10)})
        value = store.record("collectibles")
        self.assertEqual(len(value), cap)
        self.assertNotIn("Z|item 0", value)
        store.set_wizard(WIZARD_A)
        talked = [f"Z|npc {i}" for i in range(ss.STORES["npc-visits"].cap + 5)]
        store.set_record("npc-visits", {"level": 3, "talked": talked, "never": []})
        self.assertEqual(len(store.record("npc-visits")["talked"]), ss.STORES["npc-visits"].cap)


# --------------------------------------------------------------------------- today's files


TODAY = {
    "walled-zones.json": ["WorldA/WA_Gate", "WorldA/WA_Tower"],
    "walled-side-quests.json": ["Quest Behind A Wall", "A Quest Elsewhere"],
    "finder-dead-ends.json": ["Someone Silent"],
    "given-up-steps.json": ["read the history of magic"],
    "hunt-skip-zones.json": ["WorldA/WA_Arena"],
    "npc-visits.json": {"level": 14, "talked": ["WorldA/WA_Street|Someone"], "never": ["WorldA/WA_Town|Traveller"]},
    "home-world.json": {"home": "WorldA", "into": "WorldB"},
    "potion-backoff.json": {"gold": 120},
    "teleport-refusals.json": [["WorldA/WA_Street", -37005, 3289], ["WorldA/WA_Street", -37005, 3289],
                               ["WorldA/WA_Hub", 10, 20]],
    "collectibles.json": {"WorldA/WA_Street|cog": [[1.0, 2.0, 3.0]]},
}


class Migration(Folder):
    def setUp(self):
        super().setUp()
        self.originals = {}
        for name, value in TODAY.items():
            path = self.legacy(name, value)
            os.utime(path, (self.clock.t - 3600, self.clock.t - 3600))
            with open(path, "rb") as f:
                self.originals[name] = (f.read(), os.stat(path).st_mtime_ns)

    def test_nothing_is_lost(self):
        store = self.store()
        summary = store.set_wizard(WIZARD_A)
        self.assertEqual(sorted(summary["migrated"]), sorted(TODAY))
        self.assertEqual(store.keys("walled-zones"), sorted(TODAY["walled-zones.json"]))
        self.assertEqual(store.keys("walled-side-quests"), sorted(TODAY["walled-side-quests.json"]))
        self.assertEqual(store.keys("finder-dead-ends"), TODAY["finder-dead-ends.json"])
        self.assertEqual(store.keys("given-up-steps"), TODAY["given-up-steps.json"])
        self.assertEqual(store.keys("hunt-skip-zones"), TODAY["hunt-skip-zones.json"])
        self.assertEqual(store.record("npc-visits"), TODAY["npc-visits.json"])
        self.assertEqual(store.record("home-world"), TODAY["home-world.json"])
        self.assertEqual(store.record("potion-backoff"), TODAY["potion-backoff.json"])
        self.assertEqual(store.record("collectibles"), TODAY["collectibles.json"])
        self.assertEqual(store.spots("teleport-refusals"), [tuple(s) for s in TODAY["teleport-refusals.json"]],
                         "two refusals at one spot stay two")
        entry = store._doc("walled-zones").body["entries"]["WorldA/WA_Gate"]
        self.assertEqual(entry["last"], self.clock.t - 3600, "the old file's time")
        self.assertIn("learned before the store", entry["why"])

    def test_originals_stay_and_a_copy_is_kept(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        for name, (data, mtime) in self.originals.items():
            path = os.path.join(self.run, name)
            with open(path, "rb") as f:
                self.assertEqual(f.read(), data, f"{name} changed")
            self.assertEqual(os.stat(path).st_mtime_ns, mtime, f"{name} touched")
        backups = [n for n in self.files() if n.startswith("learned/backup/")]
        self.assertEqual(sorted(os.path.basename(n) for n in backups), sorted(TODAY))
        for name in backups:
            with open(os.path.join(self.run, name), "rb") as f:
                self.assertEqual(f.read(), self.originals[os.path.basename(name)][0])

    def test_once_only_and_never_to_a_second_wizard(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        store.learn("walled-zones", "WorldA/WA_New", "test")
        again = self.store()
        self.assertEqual(again.set_wizard(WIZARD_B)["migrated"], [])
        self.assertEqual(again.keys("walled-zones"), [])
        self.assertIsNone(again.record("home-world"))
        self.assertEqual(again.set_wizard(WIZARD_A)["migrated"], [])
        self.assertEqual(again.keys("walled-zones"), sorted(TODAY["walled-zones.json"] + ["WorldA/WA_New"]))

    def test_an_old_build_writing_again_is_read_in_at_the_next_start(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        self.clock.t += 600
        for name, value in (("walled-zones.json", TODAY["walled-zones.json"] + ["WorldA/WA_Rollback"]),
                            ("teleport-refusals.json", TODAY["teleport-refusals.json"] + [["WorldA/WA_Hub", 10, 20]])):
            os.utime(self.legacy(name, value), (self.clock.t, self.clock.t))
        again = self.store()
        self.assertEqual(sorted(again.set_wizard(WIZARD_A)["migrated"]), ["teleport-refusals.json", "walled-zones.json"])
        self.assertIn("WorldA/WA_Rollback", again.keys("walled-zones"))
        self.assertEqual(again.spots("teleport-refusals").count(("WorldA/WA_Hub", 10, 20)), 2)
        self.assertEqual(again.spots("teleport-refusals").count(("WorldA/WA_Street", -37005, 3289)), 2)

    def test_an_old_file_of_weeks_ago_migrates_whole(self):
        os.utime(os.path.join(self.run, "finder-dead-ends.json"), (self.clock.t - 60 * DAY, self.clock.t - 60 * DAY))
        store = self.store()
        store.set_wizard(WIZARD_A)
        self.assertEqual(store.keys("finder-dead-ends"), [], "too old to be trusted: checked again")
        self.assertEqual(sorted(store._doc("finder-dead-ends").body["entries"]), TODAY["finder-dead-ends.json"],
                         "but nothing is lost")

    def test_a_broken_old_file_is_skipped_and_kept(self):
        path = os.path.join(self.run, "given-up-steps.json")
        with open(path, "w") as f:
            f.write("[\"read the hist")   # the old writer's half-written file
        store = self.store()
        summary = store.set_wizard(WIZARD_A)
        self.assertNotIn("given-up-steps.json", summary["migrated"])
        self.assertTrue(os.path.exists(path))
        self.assertIn("learned_migration_failed", self.kinds())

    def test_shared_stores_migrate_before_he_is_known(self):
        store = self.store()
        self.assertEqual(len(store.spots("teleport-refusals")), 3)
        self.assertEqual(store.keys("walled-zones"), [], "his own data waits for him")


# --------------------------------------------------------------------------- the times of today's entries


def trail_line(t, kind, text=""):
    """A line of actions.log as mac_adapter.trail writes it: time of day (UTC), no date."""
    return time.strftime("%H:%M:%S", time.gmtime(t)) + f".{int(t * 1000) % 1000:03d} {kind} {text}".rstrip() + "\n"


def event_line(t, kind, **data):
    """A line of events.jsonl as engine.emit writes it."""
    data.update(kind=kind, t=time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + f".{int(t * 1000) % 1000:03d}Z")
    return json.dumps(data, sort_keys=True) + "\n"


class MigrationTimes(Folder):
    """The old files kept no times. Each entry gets the time the run's logs show for it, and one
    they do not show is learned "on or before" the file's last write, never at that time."""

    def setUp(self):
        super().setUp()
        self.file_time = self.clock.t - 3600
        for name, value in TODAY.items():
            os.utime(self.legacy(name, value), (self.file_time, self.file_time))
        f = self.file_time
        # Two days before the others the engine ran for a while and stopped: one refusal then, and
        # a day and more of nothing. Today it ran for the three hours before the file's last write.
        self.refused_at = [f - 2 * DAY - 4 * 3600, f - 600, f - 1]
        self.actions = [
            (self.refused_at[0] - 3, "teleport", "zone=WorldA/WA_Street start=(0,0,0) to=(-30000,3000,0) distance=30000"),
            (self.refused_at[0] - 2, "hop", "to=(-37005,3289,10) length=4000 left=7000"),
            (self.refused_at[0], "teleport_refused", "hold_seconds=4"),
        ] + [(t, "walked", "outcome=arrived at=(1,2,3) to=(1,2,3)") for t in range(int(f) - 3 * 3600, int(f) - 900, 1200)] + [
            (f - 900, "teleport", "zone=WorldA/WA_Hub start=(0,0,0) to=(500,700,0) distance=860"),
            (f - 899, "teleport_refused", "hold_seconds=4"),            # in a duel: not kept
            (f - 601, "teleport", "zone=WorldA/WA_Street start=(0,0,0) to=(-1000,-1000,0) distance=1400"),
            (self.refused_at[1], "teleport_snapped_back", "to=(-37005,3289,12)"),
            (f - 2, "teleport", "zone=WorldA/WA_Hub start=(900,900,0) to=(10,20,5) distance=1200"),
            (self.refused_at[2], "teleport_refused", "hold_seconds=4"),
            (f + 400, "teleport_done", "to=(10,20,5)"),
        ]
        self.event_lines = [
            event_line(self.refused_at[0] - 20, "state", zone="WorldA/WA_Street"),
            event_line(self.refused_at[0] + 60, "engine_stop", reason="stopped by the user"),
            event_line(f - 3 * 3600 - 300, "engine_start"),
            event_line(f - 3 * 3600, "named_talk", target="Someone Silent", prompt=False),
            event_line(f - 7200, "side_quest_given_up", objective="Read The History of Magic <icon>", stalls=3),
            event_line(f - 1800, "named_talk", target="Someone Silent", prompt=False),
            event_line(f - 1000, "side_quest_not_tracked", quest="A Quest Elsewhere", objective="x"),
            event_line(f - 900, "hunt_zone_skipped_from_now", zone="WorldA/WA_Arena", arrived="WorldA/WA_Tutorial"),
            event_line(f - 700, "state", zone="WorldA/WA_Hub"),
            event_line(f - 100, "named_talk", target="Someone Silent", prompt=True),
            event_line(f + 600, "named_talk", target="Someone Silent", prompt=False),   # after the file: not its time
        ]

    def write_logs(self, actions=True, events=True):
        if actions:
            with open(os.path.join(self.run, "actions.log"), "w") as f:
                f.writelines(trail_line(t, kind, text) for t, kind, text in self.actions)
            os.utime(os.path.join(self.run, "actions.log"), (self.actions[-1][0], self.actions[-1][0]))
        if events:
            with open(os.path.join(self.run, "events.jsonl"), "w") as f:
                f.writelines(self.event_lines)

    def entries(self, store, name):
        return store._doc(name).body["entries"]

    def test_refusals_keep_their_own_times(self):
        self.write_logs()
        store = self.store()
        store.set_wizard(WIZARD_A)
        spots = self.entries(store, "teleport-refusals")
        self.assertEqual([(e["zone"], e["x"], e["y"]) for e in spots], [tuple(s) for s in TODAY["teleport-refusals.json"]])
        self.assertEqual([e["t"] for e in spots], self.refused_at, "the times actions.log shows, on the right days")
        self.assertFalse(any(e.get("undated") for e in spots))
        self.assertEqual([e["why"] for e in spots],
                         ["the game refused the jump", "the game undid the jump", "the game refused the jump"])

    def test_verdicts_take_their_times_from_the_events(self):
        self.write_logs()
        store = self.store()
        store.set_wizard(WIZARD_A)
        f = self.file_time
        silent = self.entries(store, "finder-dead-ends")["Someone Silent"]
        self.assertEqual((silent["first"], silent["last"]), (f - 3 * 3600, f - 1800),
                         "first and last seen; a talk prompt and a time after the file do not count")
        self.assertEqual(silent["why"], "no talk prompt next to them")
        step = self.entries(store, "given-up-steps")["read the history of magic"]
        self.assertEqual((step["first"], step["why"]), (f - 7200, "stalled 3 times"))
        arena = self.entries(store, "hunt-skip-zones")["WorldA/WA_Arena"]
        self.assertEqual((arena["first"], arena["why"]), (f - 900, "the trip there ended in WorldA/WA_Tutorial, off the map"))
        quests = self.entries(store, "walled-side-quests")
        self.assertEqual(quests["A Quest Elsewhere"]["first"], f - 1000)
        self.assertTrue(quests["Quest Behind A Wall"].get("undated"), "no event names it")
        for zone in TODAY["walled-zones.json"]:
            entry = self.entries(store, "walled-zones")[zone]
            self.assertTrue(entry.get("undated"))
            self.assertEqual(entry["first"], f, "a bound: learned on or before the file's last write")
        for name in ("finder-dead-ends", "given-up-steps", "hunt-skip-zones"):
            self.assertFalse(any(e.get("undated") for e in self.entries(store, name).values()), name)

    def test_without_logs_every_entry_is_on_or_before_the_file(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        spots = self.entries(store, "teleport-refusals")
        self.assertTrue(all(e.get("undated") and e["t"] == self.file_time for e in spots))
        self.assertEqual(len(store.spots("teleport-refusals")), 3, "still in force: a bound keeps it")
        text = ss.report_text(self.store().report())
        refusals = [line for line in text.splitlines() if "(-37005, 3289)" in line or "(10, 20)" in line]
        self.assertEqual(len(refusals), 3)
        for line in refusals:
            self.assertIn(f"learned on or before {ss._utc(self.file_time)} (the old file kept no times)", line)

    def test_a_day_events_jsonl_does_not_show_is_not_guessed(self):
        self.write_logs(events=False)
        store = self.store()
        store.set_wizard(WIZARD_A)
        spots = self.entries(store, "teleport-refusals")
        self.assertEqual([bool(e.get("undated")) for e in spots], [True, False, False],
                         "across the day of silence nothing tells the day; today's lines run on from the last write")
        self.assertEqual([e["t"] for e in spots], [self.refused_at[1], self.refused_at[1], self.refused_at[2]],
                         "the undated one: on or before the refusal after it")

    def test_a_silence_with_the_engine_running_keeps_the_day(self):
        f = self.file_time
        self.actions = [(f - 5000, "teleport", "zone=WorldA/WA_Hub start=(0,0,0) to=(10,20,5) distance=1200"),
                        (f - 4999, "teleport_refused", "hold_seconds=4"),
                        (f - 30, "walked", "outcome=arrived at=(1,2,3) to=(1,2,3)")]
        self.event_lines = [event_line(f - 4990, "stalled", reason="no progress"), event_line(f - 40, "state", zone="x")]
        os.utime(self.legacy("teleport-refusals.json", [["WorldA/WA_Hub", 10, 20]]), (f, f))
        self.write_logs()
        store = self.store()
        self.assertEqual([e["t"] for e in self.entries(store, "teleport-refusals")], [f - 4999])

    def test_a_hidden_day_is_found_in_events_jsonl(self):
        f = self.file_time
        self.actions = [(f - DAY - 5000, "teleport", "zone=WorldA/WA_Hub start=(0,0,0) to=(10,20,5) distance=1200"),
                        (f - DAY - 4999, "teleport_refused", "hold_seconds=4"),
                        (f - 30, "walked", "outcome=arrived at=(1,2,3) to=(1,2,3)")]
        self.event_lines = [event_line(f - DAY - 4990, "engine_stop"), event_line(f - 600, "engine_start")]
        os.utime(self.legacy("teleport-refusals.json", [["WorldA/WA_Hub", 10, 20]]), (f, f))
        self.write_logs()
        store = self.store()
        self.assertEqual([e["t"] for e in self.entries(store, "teleport-refusals")], [f - DAY - 4999])

    def test_a_refusal_the_logs_miss_is_bounded_by_the_next_one(self):
        f = self.file_time
        os.utime(self.legacy("teleport-refusals.json", [["WorldA/WA_Street", -37005, 3289], ["WorldA/WA_Gone", 1, 2],
                                                         ["WorldA/WA_Hub", 10, 20]]), (f, f))
        self.write_logs()
        store = self.store()
        spots = self.entries(store, "teleport-refusals")
        self.assertEqual([e["t"] for e in spots], [self.refused_at[1], self.refused_at[2], self.refused_at[2]],
                         "each the latest refusal there before the next one; the missing one bounded by it")
        self.assertEqual([bool(e.get("undated")) for e in spots], [False, True, False])

    def test_the_report_tells_known_times_from_bounds(self):
        self.write_logs()
        store = self.store()
        store.set_wizard(WIZARD_A)
        text = ss.report_text(self.store().report())
        self.assertIn(f"WorldA/WA_Street (-37005, 3289)  [in force for", text)
        self.assertIn(f"learned {ss._utc(self.refused_at[0])}]  why: the game refused the jump", text)
        self.assertIn(f"learned {ss._utc(self.file_time - 3 * 3600)}, last seen {ss._utc(self.file_time - 1800)}", text)
        self.assertIn(f"learned on or before {ss._utc(self.file_time)} (the old file kept no times)", text)

    def test_what_the_first_build_read_in_is_dated_at_the_next_start(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        # As the first build left it (2026-11-27): every entry at the file's time, no mark.
        marker_path = os.path.join(self.run, "learned", ss.MARKER)
        with open(marker_path) as f:
            marker = json.load(f)
        for info in marker["files"].values():
            info.pop("dated")
        with open(marker_path, "w") as f:
            json.dump(marker, f)
        for name in ("teleport-refusals", "finder-dead-ends", "walled-zones"):
            doc = store._doc(name)
            for entry in (doc.body["entries"].values() if isinstance(doc.body["entries"], dict) else doc.body["entries"]):
                entry.pop("undated", None)
                if "why" in entry:
                    entry["why"] = f"learned before the store (file of {ss._utc(self.file_time)})"
            store._write(doc)
        self.clock.t += 60
        store.add_spot("teleport-refusals", "WorldA/WA_Hub", 10, 20)            # learned since, with its time
        store.learn("finder-dead-ends", "Someone Silent", "no talk prompt next to them")   # confirmed since

        self.write_logs()
        again = self.store()
        again.set_wizard(WIZARD_A)
        spots = self.entries(again, "teleport-refusals")
        self.assertEqual([e["t"] for e in spots], self.refused_at + [self.clock.t])
        silent = self.entries(again, "finder-dead-ends")["Someone Silent"]
        self.assertEqual((silent["first"], silent["last"]), (self.file_time - 3 * 3600, self.clock.t),
                         "dated, and the confirmation since is kept")
        gate = self.entries(again, "walled-zones")["WorldA/WA_Gate"]
        self.assertTrue(gate["undated"])
        self.assertEqual(gate["why"], ss.UNDATED_WHY)
        with open(marker_path) as f:
            self.assertTrue(all("dated" in info for info in json.load(f)["files"].values()))
        with mock.patch.object(ss, "_LogTimes", side_effect=AssertionError("logs read again")):
            self.store().set_wizard(WIZARD_A)

    def test_logs_are_read_once_and_only_when_needed(self):
        self.write_logs()
        with mock.patch.object(ss, "_LogTimes", wraps=ss._LogTimes) as reads:
            store = self.store()
            store.set_wizard(WIZARD_A)
            self.assertEqual(reads.call_count, 1)
            self.store().set_wizard(WIZARD_A)
            self.assertEqual(reads.call_count, 1, "nothing left to date")

    def test_only_the_newest_logs_are_read(self):
        self.write_logs()
        old = os.path.join(self.run, "actions.1.log")
        with open(old, "w") as f:
            f.write("x" * 1000)
        os.utime(old, (self.file_time - 30 * DAY, self.file_time - 30 * DAY))
        live = os.path.join(self.run, "actions.log")
        with mock.patch.object(ss, "LOG_SCAN_BYTES", os.path.getsize(live)):
            self.assertEqual(ss._log_files(self.run, "actions.log"), [(live, 0)])
        with mock.patch.object(ss, "LOG_SCAN_BYTES", os.path.getsize(live) + 10):
            self.assertEqual(ss._log_files(self.run, "actions.log"), [(old, 990), (live, 0)], "the newest bytes only")
        self.assertEqual(ss._log_files(self.run, "actions.log"), [(old, 0), (live, 0)])

    def test_a_log_read_from_part_way_starts_at_a_whole_line(self):
        path = os.path.join(self.run, "some.log")
        with open(path, "wb") as f:
            f.write(b"first line\nsecond line\nthird\n")
        self.assertEqual(b"".join(ss._whole_lines(path, 3)), b"second line\nthird\n")
        self.assertEqual(b"".join(ss._whole_lines(path, 11)), b"second line\nthird\n")
        self.assertEqual(b"".join(ss._whole_lines(path, 0, size=4)), b"first line\nsecond line\nthird\n")


# --------------------------------------------------------------------------- the report


class Report(Migration):
    def test_lists_what_was_learned_and_why(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        store.learn("walled-zones", "WorldA/WA_Other", "a membership wall (window) on the way to the gate")
        self.clock.t += ss.STORES["walled-zones"].life - 1800   # the migrated ones are past their life now
        text = ss.report_text(self.store().report())
        self.assertIn(f"Wizard {ss.wizard_key(WIZARD_A)}", text)
        self.assertIn("why: a membership wall (window) on the way to the gate", text)
        self.assertIn("due for a new check", text)
        self.assertIn("teleport-refusals", text)
        self.assertIn("walled-zones.json -> walled-zones", text)
        self.assertIn("events.jsonl", text)
        self.assertNotIn(str(WIZARD_A), text)

    def test_the_report_changes_nothing(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        folder = os.path.join(self.run, "learned", f"wizard-{ss.wizard_key(WIZARD_A)}")
        with open(os.path.join(folder, "given-up-steps.json"), "w") as f:
            f.write("{broken")
        before = {n: os.stat(os.path.join(self.run, n)).st_mtime_ns for n in self.files()}
        ss.report_text(self.store().report())
        self.assertEqual({n: os.stat(os.path.join(self.run, n)).st_mtime_ns for n in self.files()}, before)

    def test_the_command(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(ss.main(["report", self.run]), 0)
        self.assertIn("Learned data in", out.getvalue())
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(ss.main(["report", self.run, "--json"]), 0)
        self.assertIn("owners", json.loads(out.getvalue()))
        with mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(ss.main([]), 2)
            self.assertEqual(ss.main(["report", os.path.join(self.run, "nowhere")]), 1)


# --------------------------------------------------------------------------- logs


class Logs(Folder):
    def setUp(self):
        super().setUp()
        ss.own_logs(True)
        self.addCleanup(ss.own_logs, False)

    def test_a_log_stays_under_its_size(self):
        path = os.path.join(self.run, "events.jsonl")
        log = ss.RotatingLog(path, 1000, 3)
        line = json.dumps({"kind": "state", "pad": "x" * 80}) + "\n"
        for _ in range(500):
            log.write(line)
            log.flush()
        log.close()
        names = sorted(os.listdir(self.run))
        self.assertEqual(names, ["events.1.jsonl", "events.2.jsonl", "events.3.jsonl", "events.jsonl"])
        total = sum(os.path.getsize(os.path.join(self.run, n)) for n in names)
        self.assertLessEqual(total, 4 * (1000 + len(line)))
        for name in names:
            with open(os.path.join(self.run, name)) as f:
                for text in f:
                    json.loads(text)   # whole lines only

    def test_a_big_log_from_before_is_kept_in_the_backup_folder(self):
        path = os.path.join(self.run, "events.jsonl")
        before = "{}\n" * 5000   # 15 kB of events from before logs had a size
        with open(path, "w") as f:
            f.write(before)
        log = ss.RotatingLog(path, 1000, 2)
        for _ in range(200):
            log.write(json.dumps({"kind": "state", "pad": "x" * 40}) + "\n")
        log.close()
        kept = os.listdir(os.path.join(self.run, "learned", "backup", "logs"))
        self.assertEqual(len(kept), 1)
        self.assertTrue(kept[0].startswith("events-before-") and kept[0].endswith(".jsonl"), kept)
        with open(os.path.join(self.run, "learned", "backup", "logs", kept[0])) as f:
            self.assertTrue(f.read().startswith(before), "all of it")
        self.assertEqual(sorted(n for n in os.listdir(self.run) if n.startswith("events")),
                         ["events.1.jsonl", "events.2.jsonl", "events.jsonl"])

    def test_only_the_engine_with_the_lock_starts_a_new_part(self):
        ss.own_logs(False)
        path = os.path.join(self.run, "actions.log")
        log = ss.RotatingLog(path, 100, 2)
        for _ in range(20):
            log.write("12:00:00.000 teleport x=1\n")
        log.close()
        self.assertEqual(os.listdir(self.run), ["actions.log"])

    def test_a_part_that_cannot_be_moved_is_tried_again_later(self):
        path = os.path.join(self.run, "actions.log")
        log = ss.RotatingLog(path, 100, 2)
        with mock.patch.object(ss.os, "replace", side_effect=PermissionError(13, "denied")):
            for _ in range(10):
                log.write("x" * 30 + "\n")
        self.assertEqual(os.listdir(self.run), ["actions.log"])
        for _ in range(10):
            log.write("x" * 30 + "\n")
        log.close()
        self.assertIn("actions.1.log", os.listdir(self.run))

    def test_open_log_sizes(self):
        log = ss.open_log(os.path.join(self.run, "actions.log"))
        self.assertEqual((log.most_bytes, log.keep), ss.LOGS["actions.log"])
        log.close()

    def make_lost(self, count, size=1000):
        for i in range(count):
            path = os.path.join(self.run, f"lost-20261126-{i:06d}.log")
            with open(path, "wb") as f:
                f.write(b"x" * size)
            os.utime(path, (1000 + i, 1000 + i))

    def test_lost_logs_keep_the_newest(self):
        self.make_lost(8)
        store = self.store()
        gone = store.keep_lost_logs(most=5, most_bytes=10_000_000)
        self.assertEqual(len(gone), 3)
        left = sorted(n for n in os.listdir(self.run) if n.startswith("lost-"))
        self.assertEqual(left, [f"lost-20261126-{i:06d}.log" for i in range(3, 8)])
        backup = [n for n in self.files() if n.startswith("learned/backup/")]
        self.assertEqual(len(backup), 3, "the first time, the old copies are moved to the backup folder")
        self.make_lost(10)
        gone = store.keep_lost_logs(most=5, most_bytes=10_000_000)
        self.assertEqual(len([n for n in self.files() if n.startswith("learned/backup/")]), 3,
                         "after that, they go")
        self.assertEqual(len([n for n in os.listdir(self.run) if n.startswith("lost-")]), 5)

    def test_lost_logs_stay_under_a_size(self):
        self.make_lost(6, size=4000)
        self.store().keep_lost_logs(most=30, most_bytes=10_000)
        self.assertEqual(len([n for n in os.listdir(self.run) if n.startswith("lost-")]), 2)


# --------------------------------------------------------------------------- the engine's use


class Handles(Folder):
    def test_the_shape_of_the_old_helpers(self):
        store = self.store()
        store.set_wizard(WIZARD_A)
        zones = store.handle("walled-zones")
        self.assertEqual(zones.load([]), [])
        zones.save(["Z/A", "Z/B"])
        zones.save(["Z/A", "Z/B", "Z/C"])
        self.assertEqual(zones.load([]), ["Z/A", "Z/B", "Z/C"])
        visits = store.handle("npc-visits")
        self.assertEqual(visits.load({}), {})
        visits.save({"level": 2, "talked": [], "never": []})
        self.assertEqual(visits.load({}), {"level": 2, "talked": [], "never": []})
        refusals = store.handle("teleport-refusals")
        refusals.save([["Z/A", 1, 2]])
        refusals.save([["Z/A", 1, 2], ["Z/A", 1, 2]])
        self.assertEqual(refusals.load(), [["Z/A", 1, 2], ["Z/A", 1, 2]])
        with self.assertRaises(KeyError):
            store.handle("no-such-store")

    def test_one_store_per_run_folder(self):
        self.assertIs(ss.open_store(self.run), ss.open_store(os.path.join(self.run, ".")))
        emit = mock.Mock()
        self.assertIs(ss.open_store(self.run, emit=emit).emit, emit)

    def test_home_world_through_the_store(self):
        import home_world
        store = self.store()
        store.set_wizard(WIZARD_A)
        handle = store.handle("home-world")
        self.assertIsNone(home_world.load(handle))
        home_world.save(handle, {"home": "WorldA", "into": "WorldB"})
        self.assertEqual(home_world.load(handle), {"home": "WorldA", "into": "WorldB"})
        home_world.save(handle, None)
        self.assertIsNone(home_world.load(handle))


class PlacesPerWizard(Folder):
    """places.py keeps home, hubs and wisps in the wizard's own learned data: a wizard with a
    house has another home than one in a dorm."""

    def places(self, store):
        import places
        return places.Places(store=store.handle("places"))

    def test_each_wizard_has_his_own_home(self):
        store = self.store()
        mine = self.places(store)            # made before anyone logs in, as the engine does
        store.set_wizard(WIZARD_A)
        mine.reload()
        mine.learn_home("WorldA/WA_Dorm", (1.0, 2.0, 3.0))
        mine.learn_hub("WorldA", "WorldA/WA_Hub")
        store.set_wizard(WIZARD_B)
        mine.reload()
        self.assertIsNone(mine.home())
        mine.learn_home("Housing_Two/Interior")
        store.set_wizard(WIZARD_A)
        mine.reload()
        self.assertEqual(mine.home(), "WorldA/WA_Dorm")
        self.assertEqual(mine.arrival(), (1.0, 2.0, 3.0))
        self.assertEqual(mine.hub_of("WorldA"), "WorldA/WA_Hub")
        again = self.store()
        again.set_wizard(WIZARD_B)
        self.assertEqual(self.places(again).home(), "Housing_Two/Interior", "kept between runs")

    def test_todays_places_file_goes_to_the_first_wizard(self):
        body = {"version": 1, "home": {"zone": "WorldA/WA_Dorm", "arrival": [1, 2, 3], "leads_to": "WorldA/WA_Yard",
                                       "at": 1}, "hubs": {"WorldA": "WorldA/WA_Hub"}, "wisps": {"WorldA/WA_Yard": {"mana": 3}}}
        path = self.legacy("places.json", body)
        with open(path, "rb") as f:
            before = f.read()
        store = self.store()
        mine = self.places(store)
        self.assertIn("places.json", store.set_wizard(WIZARD_A)["migrated"])
        mine.reload()
        self.assertEqual(mine.home(), "WorldA/WA_Dorm")
        self.assertEqual(mine.leads_to(), "WorldA/WA_Yard")
        self.assertEqual(mine.data["wisps"], body["wisps"])
        with open(path, "rb") as f:
            self.assertEqual(f.read(), before, "the original stays as it was")
        store.set_wizard(WIZARD_B)
        mine.reload()
        self.assertIsNone(mine.home(), "a second wizard does not inherit it")

    def test_a_store_that_fails_never_stops_places(self):
        import places
        broken = mock.Mock()
        broken.read.side_effect = RuntimeError("disk")
        broken.write.side_effect = RuntimeError("disk")
        mine = places.Places(store=broken, home_zones=["WorldA/WA_Dorm"], hubs=["WorldA/WA_Hub"])
        self.assertEqual(mine.home(), "WorldA/WA_Dorm")
        mine.learn_hub("WorldA", "WorldA/WA_Hub2")
        self.assertEqual(mine.hub_of("WorldA"), "WorldA/WA_Hub2", "kept in memory")


class NoOtherWriter(unittest.TestCase):
    """Every learned-data file is read and written by state_store alone: the old file names
    appear nowhere else in the shipped engine."""

    def test_old_file_names_only_in_the_store(self):
        names = [spec.legacy for spec in ss.STORES.values() if spec.legacy]
        found = []
        for name in sorted(os.listdir(ENGINE)):
            if name.endswith(".py") and name != "state_store.py":
                with open(os.path.join(ENGINE, name), encoding="utf-8") as f:
                    text = f.read()
                found += [f"Engine/{name}: {legacy}" for legacy in names if re.search(re.escape(legacy), text)]
        self.assertEqual(found, [], "read and write learned data through state_store")

    def test_no_file_copy_wine_lacks(self):
        """shutil's copies call KERNEL32 CopyFile2 under Windows Python, and Wine does not have it:
        the first start with the learned-data store died on one (2026-11-27 06:41Z). Copy bytes
        (state_store.copy_bytes) and move with os.replace."""
        import ast
        banned = {"copy", "copy2", "copyfile", "copytree", "move"}
        found = []
        for folder, _dirs, names in os.walk(ENGINE):
            for name in sorted(n for n in names if n.endswith(".py")):
                path = os.path.join(folder, name)
                with open(path, encoding="utf-8") as f:
                    tree = ast.parse(f.read())
                for node in ast.walk(tree):
                    if isinstance(node, ast.Attribute) and node.attr in banned \
                            and isinstance(node.value, ast.Name) and node.value.id == "shutil":
                        found.append(f"{os.path.relpath(path, ROOT)}:{node.lineno} shutil.{node.attr}")
                    elif isinstance(node, ast.ImportFrom) and node.module == "shutil":
                        found += [f"{os.path.relpath(path, ROOT)}:{node.lineno} from shutil import {a.name}"
                                  for a in node.names if a.name in banned or a.name == "*"]
        self.assertEqual(found, [])

    def test_no_plain_write_of_a_learned_file(self):
        """The engine's JSON helpers no longer open a file for writing themselves."""
        with open(os.path.join(ENGINE, "engine.py"), encoding="utf-8") as f:
            source = f.read()
        helpers = source[source.index("def _load_json"):source.index("async def identify_wizard")]
        self.assertNotIn("open(", helpers)


if __name__ == "__main__":
    unittest.main()
