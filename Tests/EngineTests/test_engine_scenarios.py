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
import importlib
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


class TeleportModeTransit(Scenario):
    """Teleport mode passes through zones door to door and does not walk the rest of the way
    after a failed landing (the user, 2026-11-28: no walking unless it is necessary)."""

    def standing(self, zone, at):
        client = self.client()

        async def zone_name():
            return zone

        async def no():
            return False

        async def position():
            return at
        client.zone_name, client.is_loading, client.in_battle = zone_name, no, no
        client.body = mock.Mock(position=position)
        return client

    def test_a_failed_landing_is_jumped_again_not_walked_far(self):
        engine = self.engine
        client = self.standing("World/Street", fakes.XYZ(0, 0, 0))   # each jump leaves him where he was
        jumps = []

        async def teleport(_client, xyz, *args, **kwargs):
            jumps.append(xyz)
        with mock.patch.object(type(client), "teleport", teleport), \
                mock.patch.object(engine.travel, "mode", lambda: "jump"), \
                mock.patch.object(engine.NavWalker, "for_zone", side_effect=AssertionError("walked the rest")):
            self.run_async(engine.walking_teleport(client)(fakes.XYZ(5000, 0, 0)))
        self.assertEqual(len(jumps), 2, "the landing once more, then left short")
        self.assertIn("transit_left_short", "\n".join(self.mac_adapter.last_actions()))

    def test_passing_through_goes_door_to_door(self):
        engine = self.engine
        client = self.standing("World/Hub_Street", fakes.XYZ(0, 0, 0))
        quester = mock.Mock(client=client)
        trip = mock.AsyncMock(return_value=True)
        arrow = mock.AsyncMock()

        async def no(*_args, **_kwargs):
            return False

        async def yes(*_args, **_kwargs):
            return True

        async def objective(_client):
            return "Talk to the Smith in Golem Court"
        patches = [mock.patch.object(engine, name, value) for name, value in (
            ("at_home", lambda zone: False), ("health_guard", no), ("in_team_up_instance", lambda zone: False),
            ("read_objective", objective), ("in_objective_zone", lambda zone, objective: False), ("is_free", yes),
            ("travel_to_quest_zone", trip), ("_auto_quest_solo", arrow))]
        patches += [mock.patch.object(engine.spell_training, "step", no), mock.patch.object(engine.deck_update, "step", no),
                    mock.patch.object(engine.auto_equip, "step", no)]
        for patcher in patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        with mock.patch.object(engine.travel, "mode", lambda: "jump"):
            self.run_async(engine.guarded_auto_quest_solo(quester))
        trip.assert_awaited_once_with(client, "Talk to the Smith in Golem Court", arrow=True)
        arrow.assert_not_awaited()
        trip.reset_mock()
        trip.return_value = False   # an unknown place: the arrow leads, as before
        with mock.patch.object(engine.travel, "mode", lambda: "jump"):
            self.run_async(engine.guarded_auto_quest_solo(quester))
        arrow.assert_awaited_once()
        trip.reset_mock()
        arrow.reset_mock()
        with mock.patch.object(engine.travel, "mode", lambda: "hops"):
            self.run_async(engine.guarded_auto_quest_solo(quester))
        trip.assert_not_awaited()
        arrow.assert_awaited_once()

    def test_an_unknown_place_is_left_to_the_arrow(self):
        engine = self.engine
        client = self.standing("World/Hub_Street", fakes.XYZ(0, 0, 0))
        navigator = importlib.import_module("wizwalker.extensions.wizsprinter.wiz_navigator")
        to_zone = mock.AsyncMock()
        with mock.patch.object(engine, "known_travel_zones", lambda zone: {"World/Hub_Street", "World/Golem_Court"}), \
                mock.patch.object(engine, "display_zones", lambda: []), \
                mock.patch.object(engine.worlds, "zone_for_place", lambda *args: None), \
                mock.patch.object(navigator, "toZone", to_zone, create=True), \
                mock.patch.dict(engine.state, {"travel_tried": {}}):
            self.assertFalse(self.run_async(engine.travel_to_quest_zone(client, "Talk to Someone in Nowhere", arrow=True)))
            self.assertNotIn("travel_unknown", engine.state)
            self.assertEqual(engine.state["travel_tried"], {}, "the place may be tried again at once")
        to_zone.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
