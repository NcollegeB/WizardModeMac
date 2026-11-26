"""Offline tests for Engine/holds.py, and a check that only the user writes the Questing switch.
Run: python3 -m unittest discover -s Tests/EngineTests"""
import ast
import asyncio
import os
import sys
import unittest

ENGINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine")
sys.path.insert(0, ENGINE)
import holds  # noqa: E402

HUNT = "side_quest_hunt"
LIMIT = holds.limit_of(HUNT)


class PutAndRelease(unittest.TestCase):
    def test_questing_runs_only_with_the_switch_on_and_nothing_held(self):
        h = holds.Holds()
        self.assertTrue(holds.questing_runs(True, h))
        self.assertFalse(holds.questing_runs(False, h))
        h.put(HUNT, 0)
        self.assertFalse(holds.questing_runs(True, h))
        h.release(HUNT)
        self.assertTrue(holds.questing_runs(True, h))
        self.assertFalse(holds.questing_runs(True, h, stopping=True))

    def test_change_is_reported_on_put_and_release_not_on_renewal(self):
        calls = []
        h = holds.Holds(on_change=lambda: calls.append(len(h)))
        h.put(HUNT, 0)
        h.put(HUNT, 5)          # the same hold again: no change in what holds questing
        h.renew(HUNT, 9)
        h.release(HUNT)
        self.assertEqual(calls, [1, 0])

    def test_put_again_keeps_the_start_time(self):
        h = holds.Holds()
        h.put(HUNT, 10)
        h.put(HUNT, 50)
        self.assertEqual(h.get(HUNT).since, 10)
        self.assertEqual(h.get(HUNT).seen, 50)

    def test_a_late_owner_does_not_release_its_successor(self):
        h = holds.Holds()
        old = h.put(HUNT, 0)
        h.release(old)
        new = h.put(HUNT, 100)
        self.assertIsNone(h.release(old))
        self.assertIs(h.get(HUNT), new)
        self.assertIs(h.release(new), new)
        self.assertFalse(h)

    def test_releasing_what_is_not_held_does_nothing(self):
        calls = []
        h = holds.Holds(on_change=lambda: calls.append(1))
        self.assertIsNone(h.release(HUNT))
        self.assertEqual(calls, [])

    def test_known_kinds_bring_their_reason_and_limit(self):
        h = holds.Holds()
        hunt = h.put(HUNT, 0)
        self.assertEqual(hunt.reason, "looking for a side quest")
        self.assertEqual(hunt.limit, LIMIT)
        self.assertTrue(h.put("membership_wall", 0).lasting)
        self.assertTrue(h.put("spiral_door", 0).lasting)

    def test_unknown_kind_needs_a_reason(self):
        h = holds.Holds()
        with self.assertRaises(ValueError):
            h.put("something_new", 0)
        self.assertEqual(h.put("something_new", 0, reason="waiting").limit, holds.DEFAULT_LIMIT)

    def test_active_is_oldest_first(self):
        h = holds.Holds()
        h.put("world_trip", 20)
        h.put(HUNT, 10)
        self.assertEqual([x.name for x in h.active()], [HUNT, "world_trip"])
        self.assertEqual(h.names(), (HUNT, "world_trip"))


class Limits(unittest.TestCase):
    def test_overdue_after_the_limit_with_no_progress(self):
        h = holds.Holds()
        h.put(HUNT, 0)
        self.assertEqual(h.overdue(LIMIT), [])
        self.assertEqual([x.name for x in h.overdue(LIMIT + 1)], [HUNT])
        self.assertTrue(h, "overdue holds stay on until the engine ends them")

    def test_progress_restarts_the_limit(self):
        h = holds.Holds()
        h.put(HUNT, 0)
        h.progress(LIMIT - 10)
        self.assertEqual(h.overdue(LIMIT + 1), [])
        self.assertEqual(len(h.overdue(2 * LIMIT)), 1)

    def test_a_wait_on_purpose_renews_with_a_longer_limit(self):
        # The hunt stands still for 10 minutes between rounds.
        h = holds.Holds()
        h.put(HUNT, 0)
        h.renew(HUNT, 100, limit=600 + LIMIT)
        self.assertEqual(h.overdue(100 + 600 + 10), [])
        h.renew(HUNT, 700, limit=LIMIT)
        self.assertEqual(h.overdue(700 + LIMIT), [])
        self.assertEqual(len(h.overdue(700 + LIMIT + 1)), 1)

    def test_renewing_what_is_not_held(self):
        self.assertFalse(holds.Holds().renew(HUNT, 0))

    def test_lasting_holds_never_run_out(self):
        h = holds.Holds()
        h.put("membership_wall", 0)
        self.assertEqual(h.overdue(10 ** 7), [])

    def test_overdue_reason_names_the_pause(self):
        h = holds.Holds()
        h.put(HUNT, 0)
        self.assertEqual(holds.overdue_reason(h.overdue(LIMIT + 1), LIMIT + 1),
                         "paused for “looking for a side quest” with no progress for 6 min")


class Clearing(unittest.TestCase):
    def test_the_switch_and_a_new_start_clear_every_kind(self):
        for event in (holds.SWITCH, holds.START):
            h = holds.Holds()
            for name in holds.KINDS:
                h.put(name, 0)
            gone = h.clear(event)
            self.assertEqual(sorted(x.name for x in gone), sorted(holds.KINDS))
            self.assertFalse(h)

    def test_clear_returns_the_tasks_to_stop(self):
        h = holds.Holds()
        h.put(HUNT, 0, task="hunt task")
        self.assertEqual([x.task for x in h.clear(holds.SWITCH)], ["hunt task"])

    def test_a_hold_can_outlast_a_switch_change_if_asked(self):
        h = holds.Holds()
        h.put("custom", 0, reason="waiting", clears_on=(holds.START,))
        self.assertEqual(h.clear(holds.SWITCH), [])
        self.assertEqual(len(h.clear(holds.START)), 1)


class Status(unittest.TestCase):
    def test_status_shape(self):
        h = holds.Holds()
        h.put(HUNT, 100)
        h.put("membership_wall", 120, detail="Colossus Boulevard")
        self.assertEqual(h.status(140), [
            {"name": HUNT, "reason": "looking for a side quest", "seconds": 40, "limit": LIMIT},
            {"name": "membership_wall", "reason": "stopped at a membership wall", "seconds": 20,
             "detail": "Colossus Boulevard"},
        ])
        self.assertEqual(holds.Holds().status(0), [])

    def test_text(self):
        h = holds.Holds()
        self.assertIsNone(h.text(0))
        h.put(HUNT, 100)
        self.assertEqual(h.text(140), "Paused: looking for a side quest (40 s)")
        self.assertEqual(h.text(100 + 600), "Paused: looking for a side quest (10 min)")
        h.release(HUNT)
        h.put("membership_wall", 0, detail="Colossus Boulevard")
        self.assertEqual(h.text(50), "Paused: stopped at a membership wall: Colossus Boulevard")


class HuntPattern(unittest.TestCase):
    """The way engine.run_side_quest_hunt uses a hold: put on inside its task, released in its
    finally. However the hunt ends, the user's switch is untouched and nothing is left held."""

    def setUp(self):
        self.switch = {"questing": True}
        self.holds = holds.Holds()

    async def hunt(self, body):
        mine = self.holds.put(HUNT, 0, task=asyncio.current_task())
        try:
            self.assertFalse(holds.questing_runs(self.switch["questing"], self.holds))
            await body()
        finally:
            self.holds.release(mine)

    def assert_questing_back(self):
        self.assertEqual(self.switch, {"questing": True})
        self.assertTrue(holds.questing_runs(self.switch["questing"], self.holds))

    def test_a_hunt_that_finds_a_quest(self):
        async def found():
            await asyncio.sleep(0)
        asyncio.run(self.hunt(found))
        self.assert_questing_back()

    def test_a_hunt_that_raises(self):
        async def fails():
            raise RuntimeError("navigator")
        with self.assertRaises(RuntimeError):
            asyncio.run(self.hunt(fails))
        self.assert_questing_back()

    def test_a_hunt_that_is_cancelled(self):
        async def main():
            task = asyncio.ensure_future(self.hunt(lambda: asyncio.sleep(3600)))
            await asyncio.sleep(0.01)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        asyncio.run(main())
        self.assert_questing_back()

    def test_a_hunt_that_hangs_is_found_by_its_limit(self):
        # The stall check: no progress past the limit, the hold's task is stopped and the hold
        # released (engine.end_overdue_holds), and questing runs again.
        async def main():
            task = asyncio.ensure_future(self.hunt(lambda: asyncio.sleep(3600)))
            await asyncio.sleep(0.01)
            self.assertEqual(self.holds.overdue(LIMIT), [])
            late = self.holds.overdue(LIMIT + 1)
            self.assertEqual([x.task for x in late], [task])
            for hold in late:
                hold.task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await hold.task
                self.holds.release(hold)
        asyncio.run(main())
        self.assert_questing_back()

    def test_switching_off_ends_the_hunt_and_it_does_not_switch_back_on(self):
        # Before holds, the hunt's end wrote questing back on over the user's "off".
        async def main():
            task = asyncio.ensure_future(self.hunt(lambda: asyncio.sleep(3600)))
            await asyncio.sleep(0.01)
            self.switch["questing"] = False             # read_control
            for hold in self.holds.clear(holds.SWITCH):  # engine.clear_holds
                hold.task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        asyncio.run(main())
        self.assertEqual(self.switch, {"questing": False})
        self.assertFalse(self.holds)


def _engine_tree():
    with open(os.path.join(ENGINE, "engine.py"), encoding="utf-8") as f:
        return ast.parse(f.read())


def _functions_and_nodes(tree):
    """(name of the innermost enclosing function or "<module>", node) for every node."""
    out = []

    def walk(node, where):
        for child in ast.iter_child_nodes(node):
            inner = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else where
            out.append((inner, child))
            walk(child, inner)

    walk(tree, "<module>")
    return out


def _is_questing_key(node):
    return (isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id == "flags"
            and isinstance(node.slice, ast.Constant) and node.slice.value == "questing")


class OnlyTheUserWritesTheSwitch(unittest.TestCase):
    """flags["questing"] is the user's switch: set from the arguments at startup and changed by
    read_control (the control file the app writes). The engine pauses with holds."""

    def test_no_assignment_to_the_questing_switch(self):
        writes = []
        for where, node in _functions_and_nodes(_engine_tree()):
            targets = []
            if isinstance(node, ast.Assign):
                targets = node.targets
            elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
                targets = [node.target]
            for target in targets:
                for part in ast.walk(target):
                    if _is_questing_key(part):
                        writes.append((where, node.lineno))
        self.assertEqual(writes, [], "pause questing with hold_questing(), not by writing the switch")

    def test_flags_update_only_at_startup_or_from_the_control_file(self):
        found = []
        for where, node in _functions_and_nodes(_engine_tree()):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "update"
                    and isinstance(node.func.value, ast.Name) and node.func.value.id == "flags"):
                keywords = {k.arg for k in node.keywords}
                if where == "<module>" and "questing" not in keywords and not node.args:
                    continue
                found.append((where, node.lineno))
        self.assertEqual([where for where, _ in found], ["read_control"])

    def test_questing_status_is_only_set_from_the_switch_and_holds(self):
        # Deimos's questing runs on client.questing_status. Only apply_questing() may turn it
        # on; elsewhere it may only be turned off (the stop sequence).
        stray = []
        for where, node in _functions_and_nodes(_engine_tree()):
            if not isinstance(node, ast.Assign):
                continue
            for target in node.targets:
                if isinstance(target, ast.Attribute) and target.attr == "questing_status":
                    off = isinstance(node.value, ast.Constant) and node.value.value is False
                    if where != "apply_questing" and not off:
                        stray.append((where, node.lineno))
        self.assertEqual(stray, [])

    def test_no_other_engine_module_writes_it(self):
        for name in sorted(os.listdir(ENGINE)):
            if name.endswith(".py") and name != "engine.py":
                with open(os.path.join(ENGINE, name), encoding="utf-8") as f:
                    text = f.read()
                self.assertNotIn('flags["questing"] =', text, name)
                self.assertNotIn(".questing_status =", text, name)


if __name__ == "__main__":
    unittest.main()
