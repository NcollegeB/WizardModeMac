"""Failures from the night of 2026-11-26, replayed offline against the real engine.py and
mac_adapter.py (with fakes/ standing in for wizwalker and Deimos; no game, no fake game).

- A loop that swallows its cancellation (Deimos's bare `except:`) kept pressing keys after the
  loops were restarted, so two questing loops drove the wizard at once.
- After Stop, a zone trip went on teleporting: nothing may move the wizard once the session is
  closed, whichever route the action takes (key, timed key, hotkey, click, walk, teleport).
- A side-quest hunt that failed or was cancelled left Questing switched off.

A fourth, a refused jump right after a scene, belongs with the teleport rulebook (PR #41) and
is left to its tests.
"""
import asyncio
import contextlib
import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fakes  # noqa: E402
from fakes import CALLS  # noqa: E402


def keys_pressed(calls):
    return [call.args[1].name for call in calls if call.name == "Client.send_key"]


class Scenario(fakes.EngineTestCase):
    def setUp(self):
        super().setUp()
        gate = self.lifecycle.gate
        gate.REFUSAL_PAUSE, gate.REFUSAL_PAUSE_MAX = 0.01, 0.05   # the waits matter, not their length
        self.Keycode = sys.modules["wizwalker"].Keycode
        # cancel_all asks a task that will not stop again for `patience` seconds (20 in the engine).
        quick = self.engine.cancel_all

        async def cancel_all(tasks, patience=20.0):
            return await quick(tasks, patience=min(patience, 0.5))
        patcher = mock.patch.object(self.engine, "cancel_all", cancel_all)
        patcher.start()
        self.addCleanup(patcher.stop)


class LoopsAndStop(Scenario):
    def test_after_a_restart_only_the_new_loops_and_the_trip_move_him(self):
        engine, lifecycle, Keycode = self.engine, self.lifecycle, self.Keycode
        client = self.client()
        seen = {}

        async def scenario():
            done = asyncio.Event()

            async def old_loop(client):
                while not done.is_set():
                    try:
                        await client.send_key(Keycode.W, 0)
                        await asyncio.sleep(0.02)
                    except BaseException:  # noqa: BLE001  (Deimos's bare except: swallows cancellations too)
                        await asyncio.sleep(0.02)

            async def new_loop(client):
                while not done.is_set():
                    await client.send_key(Keycode.S, 0)
                    await asyncio.sleep(0.02)

            async def world_trip():
                with contextlib.suppress(lifecycle.Refused):
                    while not done.is_set():
                        await client.send_key(Keycode.D, 0)
                        await asyncio.sleep(0.02)

            lifecycle.gate.enforce()
            lifecycle.gate.open_session()
            with mock.patch.object(engine, "LOOPS", (old_loop,)):
                old = engine.start_loops(client)
            engine.state["world_trip_task"] = trip = lifecycle.spawn(world_trip(), name="world trip", session_level=True)
            await asyncio.sleep(0.1)
            seen["before"] = keys_pressed(CALLS)
            with mock.patch.object(engine, "LOOPS", (new_loop,)):
                new = await engine.restart_loops(client, old, {"reason": "a stall (test)"})
            mark = len(CALLS)
            await asyncio.sleep(0.2)
            seen["after"] = keys_pressed(CALLS[mark:])
            seen["old_running"] = not old[0].done()
            lifecycle.gate.close_session()   # the detach after a Stop
            mark = len(CALLS)
            await asyncio.sleep(0.2)
            seen["closed"] = keys_pressed(CALLS[mark:])
            done.set()
            await asyncio.gather(*old, *new, trip, return_exceptions=True)

        self.run_async(scenario())
        self.assertIn("W", seen["before"])
        self.assertTrue(seen["old_running"], "the old loop should still be running (it swallows cancellation)")
        self.assertNotIn("W", seen["after"], "the replaced loop pressed a key after the restart")
        self.assertIn("S", seen["after"])
        self.assertIn("D", seen["after"], "a trip beside the loops outlives a restart of the loops")
        self.assertEqual(seen["closed"], [], "a key reached the game after the session closed")
        retired = self.events("loops_retired")
        self.assertEqual([e["tasks"] for e in retired], [["old_loop"]])
        self.assertEqual([e["every_loop_stopped"] for e in self.events("loops_restarted")], [False])
        with open(os.path.join(fakes.run_folder(self.engine), "incidents.jsonl"), encoding="utf-8") as f:
            self.assertEqual(json.loads(f.readlines()[-1])["summary"], "Loops that would not stop were retired")

    def test_once_the_session_is_closed_nothing_moves_him(self):
        Keycode, lifecycle = self.Keycode, self.lifecycle
        client = self.client()
        mouse = sys.modules["wizwalker.mouse_handler"].MouseHandler()
        utils = sys.modules["wizwalker.utils"]
        actions = {
            "Client.send_key": lambda: client.send_key(Keycode.W, 0),
            "Client.goto": lambda: client.goto(1.0, 2.0),
            "MouseHandler.click": lambda: mouse.click(3, 4),
            "wizwalker.utils.timed_send_key": lambda: utils.timed_send_key(1, Keycode.W, 0.1),
            "wizwalker.utils.send_hotkey": lambda: utils.send_hotkey(1, [Keycode.CTRL], Keycode.W),
        }
        outcome = {}

        async def scenario():
            lifecycle.gate.enforce()
            lifecycle.gate.open_session()
            for action in actions.values():
                await action()
            outcome["open"] = [call.name for call in CALLS if call.name in actions]
            lifecycle.gate.close_session()
            mark = len(CALLS)
            refused = []
            for name, action in list(actions.items()) + [("teleport", lambda: client.teleport(fakes.XYZ(1, 2, 3)))]:
                try:
                    await action()
                except lifecycle.Refused:
                    refused.append(name)
            outcome["refused"] = refused
            outcome["reached"] = [call.name for call in CALLS[mark:]]

        self.run_async(scenario())
        self.assertEqual(outcome["open"], list(actions), "an open session lets every action through")
        self.assertEqual(outcome["refused"], list(actions) + ["teleport"])
        self.assertEqual(outcome["reached"], [], "an action reached the game after the session closed")


class SideQuestHunt(Scenario):
    def setUp(self):
        super().setUp()
        folder = tempfile.mkdtemp(prefix="engine-hunt-test-")
        self.addCleanup(shutil.rmtree, folder, True)
        self.control = os.path.join(folder, "control.json")
        patcher = mock.patch.object(self.engine.args, "control", self.control)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client_ = self.client()
        self.engine.state["clients"] = [self.client_]
        self.engine.flags["questing"] = True
        self.engine.apply_questing()

    def switch(self, questing, stamp):
        with open(self.control, "w", encoding="utf-8") as f:
            json.dump({"questing": questing}, f)
        os.utime(self.control, (stamp, stamp))
        self.engine.read_control(self.client_)

    def hunt(self, hunt_side_quests, during=None):
        """Run the engine's side-quest hunt with `hunt_side_quests` standing in for the search."""
        engine, lifecycle = self.engine, self.lifecycle
        seen = {}

        async def scenario():
            with mock.patch.object(engine, "hunt_side_quests", hunt_side_quests):
                task = lifecycle.spawn(engine.run_side_quest_hunt(self.client_), name="side quest hunt",
                                       session_level=True)
                engine.state["hunt_task"] = task
                await asyncio.sleep(0.05)
                seen["held"] = self.client_.questing_status
                seen["holds"] = engine.quest_holds.names()
                if during is not None:
                    during(task)
                await asyncio.wait([task], timeout=5)
                seen["done"] = task.done()
                seen["cancelled"] = task.cancelled()

        self.run_async(scenario())
        return seen

    def assert_questing_back_on(self):
        engine = self.engine
        self.assertIs(engine.flags["questing"], True, "the user's switch was changed")
        self.assertEqual(engine.quest_holds.names(), ())
        self.assertIs(self.client_.questing_status, True)
        self.assertIsNone(engine.state["hunt_task"])

    def test_a_hunt_that_fails_leaves_questing_on(self):
        self.client_.in_battle = mock.AsyncMock(return_value=True)   # ends the hunt after one try
        seen = self.hunt(mock.AsyncMock(side_effect=RuntimeError("the quest book could not be read")))
        self.assertTrue(seen["done"])
        self.assertEqual([e["error"] for e in self.events("hunt_failed")], ["RuntimeError"])
        self.assert_questing_back_on()

    def test_a_hunt_that_is_cancelled_leaves_questing_on(self):
        async def endless(client):
            await asyncio.Event().wait()
        seen = self.hunt(endless, during=lambda task: task.cancel())
        self.assertIs(seen["held"], False, "questing should wait while the hunt runs")
        self.assertEqual(seen["holds"], ("side_quest_hunt",))
        self.assertTrue(seen["cancelled"])
        self.assert_questing_back_on()

    def test_switching_questing_off_ends_the_hunt_and_on_brings_questing_back(self):
        async def endless(client):
            await asyncio.Event().wait()
        stamp = time.time() - 100
        seen = self.hunt(endless, during=lambda task: self.switch(False, stamp))
        self.assertTrue(seen["done"], "the hunt went on after Questing was switched off")
        self.assertIs(self.engine.flags["questing"], False)
        self.assertIs(self.client_.questing_status, False)
        self.assertEqual(self.engine.quest_holds.names(), ())
        self.assertEqual([e["why"] for e in self.events("questing_released")][:1], ["questing switched off"])
        self.switch(True, stamp + 1)
        self.assertIs(self.client_.questing_status, True)


class ZonesWithoutMobs(Scenario):
    """Teleport mode walks a hold on teleports only where no mob can pull him into a duel: the
    game lists no mob in the zone, and he has never been in a duel there (the soak of c04c837,
    2026-11-28: waiting out every hold made trips across zones take 4.5 to 5.5 minutes)."""

    def test_no_mob_shown_and_no_duel_there_before(self):
        engine, mac = self.engine, self.mac_adapter
        mobs = []

        class Sprinter:
            def __init__(self, client):
                pass

            async def get_mobs(self):
                return list(mobs)
        client, zone = self.client(), "World/Hub_Of_Tests"
        sprinty = sys.modules["src.sprinty_client"]
        # In a run both hold the one store of the run folder (state_store.open_store); another
        # test may have pointed the adapter at a folder of its own.
        with mock.patch.object(sprinty, "SprintyClient", Sprinter, create=True), \
                mock.patch.dict(mac._fights, {"store": engine.FIGHT_ZONES}), \
                mock.patch.dict(mac._mob_check, {"zone": None, "at": 0.0, "free": False}):
            self.assertTrue(self.run_async(mac.mob_free(client, zone)))
            mobs.append(object())
            self.assertTrue(self.run_async(mac.mob_free(client, zone)), "a look holds MOB_CHECK_EVERY seconds")
            mac._mob_check["at"] = 0.0
            self.assertFalse(self.run_async(mac.mob_free(client, zone)), "a mob shows")
            mobs.clear()
            mac._mob_check["at"] = 0.0
            self.assertTrue(self.run_async(mac.mob_free(client, zone)))
            engine.FIGHT_ZONES.learn(zone, "a duel began here")
            self.assertFalse(self.run_async(mac.mob_free(client, zone)), "a duel began here once")
            self.assertFalse(self.run_async(mac.mob_free(client, None)))


if __name__ == "__main__":
    unittest.main()
