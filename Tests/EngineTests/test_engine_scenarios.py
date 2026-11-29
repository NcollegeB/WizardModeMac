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


STREET, HUB, DORM = "World/Street", "World/Hub", "World/Interiors/Dorm"


class InZone(Scenario):
    """He stands at self.where (zone and spot), with the last resort's state and the rulebook's
    ledger fresh, and asyncio's sleeps short."""

    def setUp(self):
        super().setUp()
        engine = self.engine
        self.where = {"zone": STREET, "at": fakes.XYZ(0, 0, 0)}
        real_sleep = asyncio.sleep

        async def quick(seconds, *args, **kwargs):
            await real_sleep(0)
        for patcher in (mock.patch.dict(engine.LAST_RESORT, {"history": [], "off_map_since": None, "checked": 0.0,
                                                             "told": 0.0, "task": None}),
                        mock.patch.object(engine.teleport_governor, "LEDGER", engine.teleport_governor.Ledger()),
                        mock.patch.object(self.mac_adapter, "DEAD_MOVES", engine.last_resort.DeadMoves()),
                        mock.patch.object(engine.asyncio, "sleep", quick)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def standing(self):
        client = self.client()
        where = self.where

        async def zone_name():
            return where["zone"]

        async def no():
            return False

        async def position():
            return where["at"]
        client.zone_name, client.is_loading, client.in_battle = zone_name, no, no
        client.body = mock.Mock(position=position)
        return client


class Stranded(InZone):
    """2026-11-28 20:25-20:40Z: a search point of Unicorn Way lay in its door, the search went on
    with that zone's points in the Commons and then in the dorm, and seven jumps left him 27,000
    units out in the void. Nothing got him back: every teleport home was too far or blocked, the
    dorm button does nothing at home, and the stall check only restarted the loops. The user:
    "you gotta fix this thing" "if you notice this and nothing is working"."""

    def map_reads(self, off_by_zone):
        where = self.where

        async def off_map_distance(_client):
            return where["zone"], off_by_zone.get(where["zone"])
        return mock.patch.object(self.mac_adapter, "off_map_distance", off_map_distance)

    def test_the_search_ends_when_a_door_takes_him_out_of_its_zone(self):
        engine, where = self.engine, self.where
        client = self.standing()
        jumps = []

        async def teleport(_client, xyz, *args, **kwargs):
            jumps.append(xyz.x)
            if len(jumps) == 2:   # this point lay in the zone's door
                where["zone"] = HUB

        async def search(_quester, client):
            for x in (1000, 2000, 3000, 4000):
                await client.teleport(fakes.XYZ(x, 0, 0))

        async def objective(_client):
            return "Collect 3 Lost Souls in Street"

        async def no(*_args):
            return False
        with mock.patch.object(type(client), "teleport", teleport), \
                mock.patch.object(engine, "read_objective", objective), \
                mock.patch.object(engine.worlds, "zone_named_in", lambda *args, **kwargs: True), \
                mock.patch.object(engine, "display_zones", lambda: []), \
                mock.patch.object(engine, "_search_keeps_restarting", no), \
                mock.patch.object(engine, "search_on_foot", lambda: False), \
                mock.patch.object(engine, "collect_by_name", mock.AsyncMock()), \
                mock.patch.object(engine, "visit_known_collectibles", mock.AsyncMock()), \
                mock.patch.object(engine, "_auto_collect_rewrite", search):
            self.run_async(engine.guarded_auto_collect_rewrite(mock.Mock(client=client), client))
        self.assertEqual(jumps, [1000, 2000], "no point planned for the street is jumped to from the hub")
        self.assertEqual([e["now"] for e in self.events("zone_search_left_zone")], [HUB])
        self.assertNotIn("teleport", client.__dict__, "the client's own teleport is back")

    def test_search_points_in_a_door_are_left_out(self):
        engine = self.engine
        client = self.standing()
        nav = importlib.import_module("src.teleport_math")
        ground = [fakes.XYZ(x, 0, 0) for x in (0, 2000, 4000, 6000)]

        async def cells(_quester):
            return [fakes.XYZ(v.x, v.y, 0) for v in ground]

        async def load_wad(_zone):
            return mock.Mock(get_file=mock.AsyncMock(return_value=b""))
        quester = mock.Mock(client=client, load_wad=load_wad)
        with mock.patch.object(engine, "_get_zone_chunks", cells), \
                mock.patch.object(nav, "parse_nav_data", lambda data: (ground, []), create=True), \
                mock.patch.object(engine.zone_volumes, "volumes", lambda zone: {"Door_ToHub": (4100, 50, 0),
                                                                                 "Fountain": (2000, 0, 0)}), \
                mock.patch.object(engine.zone_volumes, "is_door_name", lambda name: name.startswith("Door")):
            points = self.run_async(engine.surface_zone_chunks(quester))
        self.assertEqual(sorted(p.x for p in points), [0, 2000, 6000])
        self.assertEqual(self.events("zone_search_points")[-1]["by_doors"], 1)

    def test_off_the_map_he_logs_out_and_in_first_and_questing_plans_again(self):
        engine, where = self.engine, self.where
        where.update(zone=DORM, at=fakes.XYZ(-22498, 16292, 0))
        client = self.standing()
        go_to_hub, go_to_dorm = mock.AsyncMock(), mock.AsyncMock()

        async def relog(_client):
            where.update(at=fakes.XYZ(30, 4, 0))   # back in at the dorm's arrival spot
        engine.state.update(travel_tried={"Unicorn Way": time.time()}, home_exit_streak=3, home_exit_fails=3)
        engine.teleport_governor.LEDGER.failed(fakes.XYZ(30, 4, 0), time.time())
        self.mac_adapter.DEAD_MOVES.note((DORM, 0, 0), (DORM, 0, 0), (9000, 0), time.time())
        with self.map_reads({DORM: 27800.0}), mock.patch.object(engine, "at_home", lambda zone: zone == DORM), \
                mock.patch.object(engine, "go_to_hub", go_to_hub), mock.patch.object(engine, "go_to_dorm", go_to_dorm), \
                mock.patch.object(engine.deimos_utils, "logout_and_in", relog, create=True):
            reads = {DORM: 27800.0}

            async def off_map(_client):   # off the map until the relog put him on the floor
                return where["zone"], 20.0 if where["at"].x == 30 else reads[DORM]
            with mock.patch.object(self.mac_adapter, "off_map_distance", off_map):
                self.assertTrue(self.run_async(engine.take_last_resort(client, "he has stood off the zone's map for 45 s",
                                                                       "off_map")))
        go_to_hub.assert_not_awaited()
        go_to_dorm.assert_not_awaited()
        self.assertEqual([(rung, ok) for _, rung, ok in engine.LAST_RESORT["history"]], [("relog", True)])
        self.assertNotIn("travel_tried", engine.state)
        self.assertEqual((engine.state["home_exit_streak"], engine.state["home_exit_fails"]), (0, 0))
        self.assertEqual(self.mac_adapter.DEAD_MOVES.count, 0)
        ledger = engine.teleport_governor.LEDGER
        self.assertEqual(ledger.failures, {}, "the targets that failed in the void are forgotten")
        self.assertGreater(ledger.cooling(time.time()), 0, "the next teleport waits out the cool-down")
        self.assertTrue(engine.state["restart_loops"]["reason"].startswith("nothing works"))
        self.assertEqual([e["hold"] for e in self.events("questing_held")], ["last_resort"])
        self.assertEqual([e["hold"] for e in self.events("questing_released")], ["last_resort"])
        self.assertFalse(engine.quest_holds.active(), "questing goes on afterwards")

    def test_a_failed_home_exit_takes_go_to_hub_then_logs_out_and_in(self):
        engine, where = self.engine, self.where
        where.update(zone=DORM, at=fakes.XYZ(30, 4, 0))
        client = self.standing()
        go_to_hub = mock.AsyncMock()   # no loading screen

        async def relog(_client):
            where.update(at=fakes.XYZ(-400, 300, 0))
        with self.map_reads({DORM: 10.0}), mock.patch.object(engine, "at_home", lambda zone: zone == DORM), \
                mock.patch.object(engine, "go_to_hub", go_to_hub), \
                mock.patch.object(engine.deimos_utils, "logout_and_in", relog, create=True):
            self.assertTrue(self.run_async(engine.take_last_resort(client, "leaving home failed 4 times in a row", "home")))
        go_to_hub.assert_awaited_once()
        self.assertEqual([(rung, ok) for _, rung, ok in engine.LAST_RESORT["history"]], [("hub", False), ("relog", True)])

    def test_when_nothing_works_the_user_is_told_and_it_is_not_repeated_at_once(self):
        engine, where = self.engine, self.where
        where.update(zone=DORM, at=fakes.XYZ(-22498, 16292, 0))
        client = self.standing()
        go_to_hub, relog = mock.AsyncMock(), mock.AsyncMock()
        with self.map_reads({DORM: 27800.0}), mock.patch.object(engine, "at_home", lambda zone: zone == DORM), \
                mock.patch.object(engine, "go_to_hub", go_to_hub), \
                mock.patch.object(engine.deimos_utils, "logout_and_in", relog, create=True):
            self.assertFalse(self.run_async(engine.take_last_resort(client, "he has stood off the zone's map for 45 s")))
            self.assertIn("He may need a hand", engine.state["notice"]["text"])
            self.assertFalse(self.run_async(engine.take_last_resort(client, "he has stood off the zone's map for 45 s")))
        self.assertEqual((relog.await_count, go_to_hub.await_count), (1, 1), "each way out once in its window")
        self.assertEqual([rung for _, rung, _ in engine.LAST_RESORT["history"]], ["relog", "hub"])
        self.assertEqual(len(self.events("last_resort_exhausted")), 1)
        self.assertFalse(engine.quest_holds.active(), "questing is never left held")

    def test_a_relog_is_judged_once_he_is_back_in_the_world(self):
        # 2026-11-28 21:21Z: judged 9 s in, with no zone yet; the dorm button's wait then took the
        # login for the home teleport and learned the Commons as his home.
        engine, where = self.engine, self.where
        where.update(zone=HUB, at=fakes.XYZ(-84, 1412, 0))
        client = self.standing()
        reads = {"left": 0}

        async def zone_name():
            if reads["left"] > 0:
                reads["left"] -= 1
                return ""
            return where["zone"]
        client.zone_name = zone_name

        async def relog(_client):
            reads["left"] = 4   # the character screen and the loading screen
        go_to_dorm = mock.AsyncMock()
        with self.map_reads({HUB: 20.0}), mock.patch.object(engine, "at_home", lambda zone: False), \
                mock.patch.object(engine, "go_to_dorm", go_to_dorm), \
                mock.patch.object(engine.deimos_utils, "logout_and_in", relog, create=True):
            self.assertTrue(self.run_async(engine.take_last_resort(client, "8 teleports in a row left him where he stood",
                                                                   "dead_moves")))
        self.assertEqual([(rung, ok) for _, rung, ok in engine.LAST_RESORT["history"]], [("relog", True)])
        go_to_dorm.assert_not_awaited()

    def test_the_dorm_button_learns_no_home_from_a_login(self):
        engine, where = self.engine, self.where
        where.update(zone="", at=fakes.XYZ(0, 0, 0))
        client = self.standing()
        learned = mock.Mock()

        async def click(*_args, **_kwargs):
            where.update(zone=HUB)   # the login ends; no home teleport happened
        with mock.patch.object(engine, "click_window_by_path", click), mock.patch.object(engine, "note_home", learned):
            self.run_async(engine.go_to_dorm(client, 100, why="last_resort_dorm"))
        learned.assert_not_called()

    def test_landings_are_remembered_per_zone_on_a_coarse_grid(self):
        adapter = self.mac_adapter
        store = self.engine.state_store.Store(None).handle("teleport-landings")
        with mock.patch.dict(adapter._landings, {"store": store}):
            adapter.remember_landing(HUB, fakes.XYZ(1234, -567, 0))
            adapter.remember_landing(HUB, fakes.XYZ(1210, -590, 0))   # the same square
            adapter.remember_landing(STREET, fakes.XYZ(10, 10, 0))
            self.assertEqual(adapter.landings_in(HUB), [(1200, -600)])
            self.assertEqual(adapter.landings_in(STREET), [(0, 0)])

    def test_the_rulebook_reads_how_far_the_target_is_from_the_zones_map(self):
        client = self.standing()
        room = [fakes.XYZ(x, y, 0) for x in (-600, 0, 600) for y in (-600, 0, 600)]

        async def vertices(_client):
            return DORM, room
        with mock.patch.object(self.mac_adapter, "_zone_vertices", vertices):
            near = self.run_async(self.mac_adapter._Hands(client).read(fakes.XYZ(30, 4, 0)))
            far = self.run_async(self.mac_adapter._Hands(client).read(fakes.XYZ(-9027, 2852, 29)))
        self.assertLess(near.target_off_graph, 100)
        self.assertGreater(far.target_off_graph, self.engine.teleport_governor.limit("off_graph"))

    def test_teleports_that_leave_him_in_place_are_counted(self):
        where = self.where
        where.update(zone=DORM, at=fakes.XYZ(-22498, 16292, 0))
        client = self.standing()
        dead = self.mac_adapter.DEAD_MOVES
        with mock.patch.object(self.mac_adapter.teleport_governor, "go", mock.AsyncMock(return_value="too far")):
            for _ in range(3):
                self.run_async(type(client).teleport(client, fakes.XYZ(30, 4, 0)))
            self.assertEqual(dead.count, 3)
            where.update(zone=HUB, at=fakes.XYZ(0, 0, 0))   # the next one finds him moved: a fresh count
            self.run_async(type(client).teleport(client, fakes.XYZ(5000, 0, 0)))
        self.assertEqual(dead.count, 1)
        with mock.patch.object(self.mac_adapter.teleport_governor, "go", mock.AsyncMock(return_value="skipped")):
            self.run_async(type(client).teleport(client, fakes.XYZ(5000, 0, 0)))
        self.assertEqual(dead.count, 1, "a move the rulebook skipped (a point of another zone, a long hold) is no sign")

    def test_the_watch_starts_it_after_45_s_off_the_map_while_questing(self):
        engine, where = self.engine, self.where
        where.update(zone=DORM, at=fakes.XYZ(-22498, 16292, 0))
        client = self.standing()
        started = mock.AsyncMock()

        async def yes(_client):
            return True
        with self.map_reads({DORM: 27800.0}), mock.patch.object(engine, "is_free", yes), \
                mock.patch.object(engine, "take_last_resort", started), \
                mock.patch.dict(engine.state, {"phase": "running"}), mock.patch.dict(engine.flags, {"questing": True}):
            async def watch():
                await engine.check_stranded(client)
                self.assertIsNotNone(engine.LAST_RESORT["off_map_since"], "the off-map clock starts")
                started.assert_not_called()
                engine.LAST_RESORT.update(checked=0.0, off_map_since=time.time() - 46)
                await engine.check_stranded(client)
                await engine.LAST_RESORT["task"]
            self.run_async(watch())
            started.assert_awaited_once()
            self.assertIn("off the zone's map", started.await_args.args[1])
            self.assertEqual(started.await_args.args[2], "off_map")
            engine.LAST_RESORT.update(checked=0.0, task=None, off_map_since=time.time() - 46)
            started.reset_mock()
            with mock.patch.dict(engine.flags, {"questing": False}):
                self.run_async(engine.check_stranded(client))
            started.assert_not_called()
            self.assertIsNone(engine.LAST_RESORT["off_map_since"], "with Questing off it watches nothing")


class CollectStepInTeleportMode(InZone):
    """2026-11-28 (21:48-22:09Z): he reached Cyclops Lane twice on "Collect Dirt Mound in Cyclops
    Lane" in Teleport mode, and nothing was ever found or tried: a search that jumps had only
    Deimos's matcher and pickup (which refuses whenever a mob is near), and duels every few
    minutes started the stall clock over, so the step was never flagged or dropped."""

    def test_the_items_object_name_runs_its_words_together(self):
        named = self.engine.item_named
        self.assertTrue(named("dirt mound", ["WC_PetDirtMound"]))
        self.assertTrue(named("Dirt Mound", ["", "Dirt Mound"]), "or its display name")
        self.assertTrue(named("cog", ["WC_TritonCog_01"]))
        self.assertTrue(named("lost souls", ["LostSoul-02"]), "one of several")
        self.assertFalse(named("dirt mound", ["WC_Hub_Fountain", "Fountain"]))
        self.assertFalse(named("ab", ["ab"]), "too short to tell")

    def search_in_street(self, collect, points=(1000, 2000, 3000)):
        engine = self.engine
        client = self.standing()
        jumps = []

        async def teleport(_client, xyz, *args, **kwargs):
            jumps.append(xyz.x)

        async def search(_quester, client):
            for x in points:
                await client.teleport(fakes.XYZ(x, 0, 0))

        async def objective(_client):
            return "Collect Dirt Mound in Street (0 of 3)"

        async def no(*_args):
            return False
        with mock.patch.object(type(client), "teleport", teleport), \
                mock.patch.object(engine, "read_objective", objective), \
                mock.patch.object(engine.worlds, "zone_named_in", lambda *args, **kwargs: True), \
                mock.patch.object(engine, "display_zones", lambda: []), \
                mock.patch.object(engine, "_search_keeps_restarting", no), \
                mock.patch.object(engine, "search_on_foot", lambda: False), \
                mock.patch.object(engine, "collect_by_name", collect), \
                mock.patch.object(engine, "visit_known_collectibles", mock.AsyncMock()), \
                mock.patch.object(engine, "_auto_collect_rewrite", search):
            self.run_async(engine.guarded_auto_collect_rewrite(mock.Mock(client=client), client))
        return client, jumps

    def test_a_search_that_jumps_picks_up_by_name_at_each_point(self):
        seen = []

        async def collect(_quester, _client, tally):
            seen.append(tally)
        client, jumps = self.search_in_street(collect)
        self.assertEqual(jumps, [1000, 2000, 3000])
        self.assertEqual(len(seen), 4, "once where he stands, then after each jump")
        self.assertTrue(all(tally is seen[0] for tally in seen), "one tally of tries for the whole search")
        self.assertNotIn("teleport", client.__dict__, "the client's own teleport is back")

    def test_a_pickup_ends_the_search(self):
        engine = self.engine
        calls = []

        async def collect(_quester, _client, _tally):
            calls.append(1)
            if len(calls) == 2:
                raise engine.CollectibleTaken()
        client, jumps = self.search_in_street(collect)
        self.assertEqual(jumps, [1000], "no more points once it was picked up")
        self.assertEqual(self.events("zone_search_done")[-1]["on_foot"], False)
        self.assertNotIn("teleport", client.__dict__)


class StallClockAndDuels(Scenario):
    """The circling clock (stuck_policy) pauses for a duel instead of starting over, and a duel
    no longer starts the count of stalls over (2026-11-28, Cyclops Lane: see above)."""

    def setUp(self):
        super().setUp()
        engine = self.engine
        self.clock = [10000.0]
        client = self.client()

        async def position():
            return fakes.XYZ(0, 0, 0)
        client.body = mock.Mock(position=position)
        self.watched = client
        for patcher in (mock.patch.object(engine.time, "time", lambda: self.clock[0]),
                        mock.patch.dict(engine.state, {}, clear=False),
                        mock.patch.dict(engine.flags, {"questing": True}),
                        mock.patch.dict(engine.stuck, {"objective": None, "count": 0, "failed": False, "text": None,
                                                       "at": 0.0, "game_restarts": 0, "loop_count": 0}),
                        mock.patch.object(engine, "last_resort_running", lambda: False)):
            patcher.start()
            self.addCleanup(patcher.stop)
        for key in ("progress_at", "quest_progress_at", "objective_since", "quest_objective", "progress_mark",
                    "stall_looked_at", "restart_loops"):
            engine.state.pop(key, None)

    def look(self, seconds, battle=False, objective="Collect Dirt Mound in Street (0 of 3)"):
        """Watch every second for `seconds`, he moving a little each time (so not idle)."""
        engine = self.engine
        for _ in range(int(seconds)):
            self.clock[0] += 1.0
            now = {"zone": STREET, "objective": objective, "battle": battle, "health": self.clock[0]}
            self.run_async(engine.watch_for_stall(self.watched, now))

    def circling(self):
        return self.clock[0] - self.engine.state["quest_progress_at"]

    def test_a_duel_pauses_the_circling_clock(self):
        self.look(600)
        self.look(120, battle=True)
        self.assertAlmostEqual(self.circling(), 600, delta=2, msg="the duel's two minutes do not count, the ten before do")
        self.look(310)
        self.assertEqual(self.events("stalled")[-1]["reason"], "same objective and no fight")

    def test_a_duel_does_not_start_the_count_of_stalls_over(self):
        engine = self.engine
        self.look(910)
        self.assertEqual(engine.stuck["count"], 1)
        self.look(60, battle=True)
        self.assertEqual(engine.stuck["count"], 1, "the same step, still")
        self.look(910)
        self.assertEqual(engine.stuck["count"], 2, "the second stall on this step: a side quest step is dropped")

    def test_progress_starts_both_over(self):
        engine = self.engine
        self.look(910)
        self.look(5, objective="Collect Dirt Mound in Street (1 of 3)")
        self.assertEqual(engine.stuck["count"], 0)
        self.assertLess(self.circling(), 10)


class VerifiedPickup(InZone):
    """The user, 2026-11-28, watching "Collect Dirt Mound in Cyclops Lane" fail: "Are you
    verifying that when he gets to the location that one is there." "and the pickup button is
    actually there." "VERIFICATION." A pickup is tried only with the item beside him and the
    game's prompt up; a spot where it is not is skipped and forgotten, and a step whose
    verified pickups do not count is dropped for another side quest."""

    OBJECTIVE = "Collect Dirt Mound in Street"

    def setUp(self):
        super().setUp()
        engine = self.engine
        self.items = []            # (object name, XYZ) the game lists
        self.prompt = [False]      # the interact prompt shows
        self.objective = [self.OBJECTIVE]
        self.pressed, self.walked_up = [], []
        client = self.standing()
        test = self

        class Item:
            def __init__(self, name, at):
                self.name, self.at = name, at

            async def object_template(self):
                return mock.Mock(object_name=mock.AsyncMock(return_value=self.name),
                                 display_name=mock.AsyncMock(return_value=""))

            async def location(self):
                return self.at

        async def entities():
            return [Item(name, at) for name, at in test.items]

        async def send_key(key, seconds=0.1):
            test.pressed.append(key)

        async def goto(x, y):
            test.walked_up.append((x, y))
            test.where["at"] = fakes.XYZ(x, y, 0)
            test.prompt[0] = True

        client.get_base_entity_list, client.send_key, client.goto = entities, send_key, goto
        client.cache_handler = mock.Mock(get_langcode_name=mock.AsyncMock(return_value=""))
        self.watched = client

        async def objective(_client):
            return test.objective[0]

        async def free(_client):
            return True

        async def visible(_client, _path):
            return test.prompt[0]
        known = {}
        for patcher in (mock.patch.object(engine, "read_objective", objective),
                        mock.patch.object(engine, "is_free", free),
                        mock.patch.object(engine, "is_visible_by_path", visible),
                        mock.patch.object(engine, "COLLECTIBLES",
                                          mock.Mock(read=lambda default=None: known, write=lambda value: None)),
                        mock.patch.dict(engine.state, {"collect_tally": {"key": None, "failed": 0, "empty": 0},
                                                       "collect_given_up": None, "doctor_task": None,
                                                       "pet_windows_logged": None})):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.known = known
        self.quester = mock.Mock(get_collect_quest_object_name=mock.AsyncMock(return_value="Dirt Mound"))

    def collect(self):
        tally = self.engine.SearchTally()
        with contextlib.suppress(self.engine.CollectibleTaken):
            self.run_async(self.engine.collect_by_name(self.quester, self.watched, tally))
        return tally

    def test_a_spot_where_it_is_not_is_skipped_and_forgotten(self):
        engine = self.engine
        self.items = [("WC_PetDirtMound", fakes.XYZ(100, 0, 0))]
        self.known[f"{STREET}|dirt mound"] = [[100.0, 0.0, 0.0]]

        async def gone(*args):
            return None
        with mock.patch.object(engine, "item_still_there", gone):
            self.collect()
        self.assertEqual(self.pressed, [], "no X where nothing is")
        self.assertEqual([e["away"] for e in self.events("collectible_not_there")], [100])
        self.assertEqual(self.events("collectible_tried"), [], "not counted as a failed pickup")
        self.assertEqual(self.known[f"{STREET}|dirt mound"], [], "the spot is forgotten")

    def test_no_prompt_he_steps_up_to_it_before_pressing(self):
        self.items = [("WC_PetDirtMound", fakes.XYZ(150, 0, 0))]
        self.objective_after_x = "Talk to Someone"

        async def send_key(key, seconds=0.1):
            self.pressed.append(key)
            self.objective[0] = self.objective_after_x
        self.watched.send_key = send_key
        self.collect()
        self.assertEqual(self.walked_up, [(150, 0)], "stepped up to it when no prompt showed")
        self.assertEqual(len(self.events("collectible_no_prompt")), 1)
        self.assertTrue(self.pressed, "X once the prompt showed")
        self.assertEqual(self.events("collectible_tried")[-1]["taken"], True)

    def test_x_is_never_pressed_without_the_prompt(self):
        self.items = [("WC_PetDirtMound", fakes.XYZ(150, 0, 0))]

        async def goto(x, y):
            self.walked_up.append((x, y))   # the prompt never shows
        self.watched.goto = goto
        self.collect()
        self.assertEqual(self.pressed, [])
        self.assertEqual(self.events("collectible_tried")[-1]["pressed"], 0)
        self.assertEqual(self.engine.state["collect_tally"]["failed"], 0, "no verified try, nothing counted")

    def test_beside_it_with_no_prompt_is_a_checked_failure(self):
        """2026-11-28 22:49-22:50Z: 4 to 31 units from WC_PetDirtMound-Cyclops3, no prompt, no
        key pressed, and the user saw no mound: it shows only to a wizard playing as his pet."""
        self.items = [("WC_PetDirtMound-Cyclops3", fakes.XYZ(30, 0, 0))]

        async def goto(x, y):
            self.walked_up.append((x, y))
            self.where["at"] = fakes.XYZ(x - 10, y, 0)   # beside it; the prompt never shows
        self.watched.goto = goto
        tally = self.collect()
        self.assertEqual(self.pressed, [], "nothing to press")
        beside = self.events("collectible_no_prompt_beside")
        self.assertEqual([(e["away"], e["pet"]) for e in beside], [(10, True)])
        self.assertEqual(self.events("collectible_tried")[-1]["refused"], True)
        self.assertEqual(self.engine.state["collect_tally"]["failed"], 1, "counted against the step")
        self.assertEqual(len(self.events("pet_windows")), 1, "what the game offers for playing as the pet")
        self.assertEqual(self.walked_up, [(30, 0)], "one step up, then no more looks at that one")
        self.assertEqual(max(tally.tried.values()), 99, "that spot is not tried again in this search")
        self.collect()
        self.assertEqual(len(self.events("pet_windows")), 1, "logged once per step")

    def test_pet_named_reads_the_game_object_name(self):
        named = self.engine.pet_named
        self.assertTrue(named(["WC_PetDirtMound-Cyclops3", "Dirt Mound"]))
        self.assertTrue(named(["PetBone"]))
        self.assertFalse(named(["WC_Carpet-1"]))
        self.assertFalse(named(["WC_Petal_Flower"]))
        self.assertFalse(named(["Dirt Mound", "WC_PetDirtMound"]), "the object name comes first")

    def test_verified_pickups_that_do_not_count_drop_a_side_quest_step(self):
        engine = self.engine
        self.prompt[0] = True
        spawned = []

        async def facts(_client):
            return {"mainline": False}
        with mock.patch.object(engine, "tracked_quest_facts", facts), \
                mock.patch.object(engine, "doctor_action", mock.Mock(return_value=None)) as doctor, \
                mock.patch.object(engine.lifecycle, "spawn", lambda coro, **kw: spawned.append(coro) or coro.close()):
            for x in (100, 2000, 4000):
                self.items = [("WC_PetDirtMound", fakes.XYZ(x, 0, 0))]
                self.where["at"] = fakes.XYZ(x, 0, 0)
                self.collect()
            self.assertEqual(engine.state["collect_tally"]["failed"], engine.COLLECT_GIVE_UP_FAILED)
            self.assertEqual(len(self.pressed), 3 * engine.COLLECT_TRIES * 5, "three presses of X, five keys each, per item")
            self.assertEqual(len(self.events("collect_step_given_up")), 1, "dropped right after the third, not at a stall")
            self.assertEqual(len(spawned), 1)
            with self.assertRaises(engine.CollectStepHopeless):
                self.run_async(engine.collect_by_name(self.quester, self.watched, engine.SearchTally()))
            hopeless = self.run_async(engine._collect_step_hopeless(self.watched, self.OBJECTIVE.lower()))
        self.assertTrue(hopeless)
        self.assertEqual(self.events("collect_step_given_up")[-1]["side"], True)
        self.assertEqual(len(spawned), 1, "the side quest is switched (stuck_doctor's way out)")
        doctor.assert_called_once()
        self.assertEqual(doctor.call_args.args[1]["action"], "switch_side_quest")

    def beside_but_no_prompt(self, mainline):
        """Two mounds, each 10 units off once he steps up, and never a prompt (2026-11-28 23:27
        and 23:28Z); returns how each visit ended and the switches spawned."""
        engine, ends, spawned = self.engine, [], []

        async def goto(x, y):
            self.where["at"] = fakes.XYZ(x - 10, y, 0)
        self.watched.goto = goto

        async def facts(_client):
            return {"mainline": mainline}
        with mock.patch.object(engine, "tracked_quest_facts", facts), \
                mock.patch.object(engine, "doctor_action", mock.Mock(return_value=None)), \
                mock.patch.object(engine.lifecycle, "spawn", lambda coro, **kw: spawned.append(coro) or coro.close()):
            for x in (-12045, -8830):
                self.items = [("WC_PetDirtMound-Cyclops", fakes.XYZ(x, 0, 0))]
                self.where["at"] = fakes.XYZ(x + 100, 0, 0)
                try:
                    self.run_async(engine.collect_by_name(self.quester, self.watched, engine.SearchTally()))
                    ends.append("searching on")
                except engine.CollectStepHopeless:
                    ends.append("dropped")
        return ends, spawned

    def test_beside_two_with_no_prompt_drops_a_side_quest_step_at_once(self):
        ends, spawned = self.beside_but_no_prompt(mainline=False)
        self.assertEqual(ends, ["searching on", "dropped"])
        given_up = self.events("collect_step_given_up")
        self.assertEqual([(e["refused"], e["side"]) for e in given_up], [(2, True)])
        self.assertEqual(len(spawned), 1, "switched to another side quest straight away")
        self.assertEqual(self.pressed, [])

    def test_beside_two_with_no_prompt_keeps_a_main_quest_search_going(self):
        ends, spawned = self.beside_but_no_prompt(mainline=True)
        self.assertEqual(ends, ["searching on", "searching on"])
        self.assertEqual([e["side"] for e in self.events("collect_step_given_up")], [False])
        self.assertEqual(spawned, [])

    def test_a_main_quest_step_is_kept_and_the_user_told(self):
        engine = self.engine
        engine.state["collect_tally"].update(key=engine.step_key(self.OBJECTIVE), failed=3)

        async def facts(_client):
            return {"mainline": True}
        with mock.patch.object(engine, "tracked_quest_facts", facts):
            hopeless = self.run_async(engine._collect_step_hopeless(self.watched, self.OBJECTIVE.lower()))
        self.assertFalse(hopeless, "the searches go on")
        self.assertEqual(self.events("collect_step_given_up")[-1]["side"], False)


class WalledZoneSideQuest(InZone):
    """2026-11-28 23:49-23:54Z: "Go To Colossus Boulevard Smith in Colossus Boulevard", a side
    quest into a zone known to be behind the paywall, was left to the quest arrow, which led
    nowhere; he stood still in Triton Avenue for five minutes until the stall check."""

    COLOSSUS = "World/Streets/Colossus"
    OBJECTIVE = "Go To Colossus Boulevard Smith in Colossus Boulevard"

    def setUp(self):
        super().setUp()
        engine = self.engine
        self.watched = self.standing()
        self.swapped = mock.AsyncMock(return_value=True)
        walled = [self.COLOSSUS]
        real_load = engine._load_json
        for patcher in (mock.patch.object(engine, "known_travel_zones", lambda zone: {zone}),
                        mock.patch.object(engine, "display_zones", lambda: []),
                        mock.patch.object(engine.worlds, "zone_for_place", lambda zones, world, place: self.COLOSSUS),
                        mock.patch.object(engine, "_load_json",
                                          lambda store, default: walled if store is engine.WALLED_ZONES else real_load(store, default)),
                        mock.patch.object(engine, "_side_quest_instead", self.swapped),
                        mock.patch.dict(engine.state, {"travel_tried": {}})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_step_the_arrow_leads_is_swapped_at_once(self):
        engine = self.engine
        with mock.patch.dict(engine.flags, {"stayInWorld": True}):
            moved_on = self.run_async(engine.travel_to_quest_zone(self.watched, self.OBJECTIVE, arrow=True))
        self.assertTrue(moved_on, "the arrow is not followed this round")
        self.swapped.assert_awaited_once()
        self.assertEqual([e["step"] for e in self.events("travel_to_walled_zone_skipped")], ["arrow"])

    def test_without_side_quests_in_one_world_the_arrow_is_left_to_it(self):
        engine = self.engine
        with mock.patch.dict(engine.flags, {"stayInWorld": False}):
            moved_on = self.run_async(engine.travel_to_quest_zone(self.watched, self.OBJECTIVE, arrow=True))
        self.assertFalse(moved_on)
        self.swapped.assert_not_awaited()


class StoryIntoTheNextWorld(InZone):
    """The user, 2026-11-29: "im gonna get a membership". With the Membership switch on and side
    quests not kept to one world, a quest that leads into another world is followed there through
    the Spiral door (world_trip) instead of stopping at the door."""

    def setUp(self):
        super().setUp()
        engine = self.engine
        self.where["zone"] = "WizardCity/WC_Hub"
        self.watched = self.standing()
        self.trips, self.stops = [], []

        async def facts(_client):
            return {"mainline": True, "goal_worlds": ["Krokotopia"]}

        async def trip(client, world):
            self.trips.append(world)
        for patcher in (mock.patch.object(engine, "tracked_quest_facts", facts),
                        mock.patch.object(engine, "world_trip", trip),
                        mock.patch.object(engine, "questing_running", lambda: True),
                        mock.patch.object(engine, "request_stop", lambda why: self.stops.append(why)),
                        mock.patch.object(engine, "notify", lambda text: None),
                        mock.patch.dict(engine.state, {"world_trip_task": None, "world_trip_tries": {},
                                                       "member_mismatch": None, "clients": [self.watched]})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def at_the_door(self, member, stay_in_world=False, args=()):
        engine = self.engine

        async def scenario():
            with mock.patch.dict(engine.flags, {"member": member, "stayInWorld": stay_in_world}):
                done = await engine.refuse_other_world(*args)
            task = engine.state.get("world_trip_task")
            if task is not None:
                await task
            return done
        return self.run_async(scenario())

    def test_a_member_is_taken_to_the_quests_world(self):
        self.assertTrue(self.at_the_door(member=True, args=(mock.Mock(spec=[]), self.watched)))
        self.assertEqual(self.trips, ["Krokotopia"])
        self.assertEqual(self.stops, [], "no stop at the Spiral door")
        self.assertEqual([e["world"] for e in self.events("story_world_trip")], ["Krokotopia"])

    def test_without_membership_he_stops_at_the_door_as_before(self):
        self.at_the_door(member=False)
        self.assertEqual(self.trips, [])
        self.assertEqual(len(self.stops), 1)

    def test_after_the_game_asked_a_member_for_a_membership_he_stops(self):
        self.engine.state["member_mismatch"] = True
        self.at_the_door(member=True)
        self.assertEqual(self.trips, [])
        self.assertEqual(len(self.stops), 1)

    def test_side_quests_in_one_world_are_not_left_for_the_story(self):
        engine = self.engine
        with mock.patch.object(engine, "_side_quest_instead", mock.AsyncMock(return_value=True)):
            self.at_the_door(member=True, stay_in_world=True)
        self.assertEqual(self.trips, [])
        self.assertEqual(self.stops, [])

    def test_trips_that_keep_failing_pause_as_the_world_list_does(self):
        engine = self.engine
        engine.state["world_trip_tries"] = {"Krokotopia": engine.WORLD_TRIP_TRIES}
        engine.state["world_trip_failed_at"] = time.time()
        self.at_the_door(member=True)
        self.assertEqual(self.trips, [])
        self.assertEqual(len(self.stops), 1, "then he stops and the user is told, as before")


if __name__ == "__main__":
    unittest.main()
