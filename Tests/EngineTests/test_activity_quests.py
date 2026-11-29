"""Quests the engine cannot play (fishing, photos), and the stalls they caused (2026-11-29 runs).

- 00:05Z: a fishing quest the Quest Finder had tracked was not marked active in the book, so it
  was not set aside, and the book picked it again two minutes later;
- 00:08Z: that pick was skipped every 5 s for 30 s (the switch made moments ago counted as done);
- 00:42-00:58Z and 01:25-01:33Z: the photo quest "Say Cheese!" stalled ten minutes each run;
- 00:58 and 01:32Z: the second stall sent him to the dorm at full health while the stalled quest
  was being swapped for another anyway.

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import time
import unittest
from unittest import mock

import fakes

FISHING = "Catch Frost Dekoi in The Commons <Yoffset;-8><image;GUI/Buttons/Button_Fishing_C"
PHOTO = "Practice Photomancy in Golem Court <Yoffset;-8><image;GUI/QuestButtons/Art_Quest_Photomancy.dds;32;32;FFFFFFFF>"
NEXT = "Defeat Skeletal Warrior in Firecat Alley"


class Swap(fakes.EngineTestCase):
    def setUp(self):
        super().setUp()
        engine = self.engine
        self.objective = [FISHING]
        self.picks = []

        async def track_side_quest(_client, seen_out=None, **_kwargs):
            seen_out.extend([
                {"name": "A River Runs Through It", "goal": "Catch Frost Dekoi in The Commons", "main": False, "active": False},
                {"name": "Cold Hard Steel", "goal": NEXT, "main": False, "active": False},
                {"name": "Main Story", "goal": "Talk To Vidar Silverthread in Northguard", "main": True, "active": False},
            ])
            self.picks.append(time.time())
            self.objective[0] = NEXT
            return {"name": "Cold Hard Steel", "world": "Firecat Alley"}

        async def read_objective(_client):
            return self.objective[0]

        async def no(*_a, **_k):
            return False

        async def asleep(_seconds):
            return None

        for target, name, value in ((engine.quest_book, "track_side_quest", track_side_quest),
                                    (engine, "read_objective", read_objective),
                                    (engine, "taken_out_of_home_world", no),
                                    (engine.asyncio, "sleep", asleep)):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for key in ("side_quest_switched", "side_quest_tried", "side_quest_picked", "hunt_task", "side_quest_lock"):
            engine.state.pop(key, None)

    def test_the_quest_he_was_on_is_found_by_its_step_and_set_aside(self):
        engine = self.engine
        client = self.client()
        swapped = self.run_async(engine._side_quest_instead(client, after_wall=True, keep=True,
                                                            why="it is a fishing quest, which the engine does not play"))
        self.assertTrue(swapped)
        self.assertIn("A River Runs Through It", engine.WALLED_QUESTS.keys(),
                      "not marked in the book, but its step is the one he was on")
        self.assertNotIn("Cold Hard Steel", engine.WALLED_QUESTS.keys())
        self.assertNotIn("Main Story", engine.WALLED_QUESTS.keys())

    def test_an_activity_tracked_moments_ago_is_swapped_without_the_30_s_wait(self):
        engine = self.engine
        client = self.client()
        engine.state["side_quest_switched"] = time.time() - engine.ACTIVITY_SWITCH_WAIT - 1
        self.assertTrue(self.run_async(engine._side_quest_instead(client, after_wall=True, keep=True, why="fishing")))
        self.assertEqual(len(self.picks), 1, "the book was read and another quest tracked")
        engine.state["side_quest_switched"] = time.time() - engine.ACTIVITY_SWITCH_WAIT - 1
        self.assertTrue(self.run_async(engine._side_quest_instead(client, after_wall=True, why="the paywall")))
        self.assertEqual(len(self.picks), 1, "anything else still waits 30 s after a switch")

    def test_a_photo_step_counts_as_an_activity(self):
        self.objective[0] = PHOTO
        self.assertEqual(self.run_async(self.engine.tracked_quest_activity(self.client())), "photomancy")
        self.assertIn("photomancy", self.engine.UNDOABLE_ACTIVITIES)


class NoDormBeforeASwap(fakes.EngineTestCase):
    """The second stall on a step starts him from the dorm, unless the step is being left."""

    def setUp(self):
        super().setUp()
        engine = self.engine

        async def read_objective(_client):
            return "Talk To Boris Tallstaff in Wizard City Library"

        async def cancel_all(_tasks, **_kwargs):
            return True

        for target, name, value in ((engine, "read_objective", read_objective), (engine, "cancel_all", cancel_all),
                                    (engine, "start_loops", lambda _client: []),
                                    (engine, "apply_questing", lambda _client: None),
                                    (engine, "is_visible_by_path", mock.AsyncMock(return_value=False))):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        engine.state.pop("reset_position", None)
        self.addCleanup(engine.state.pop, "reset_position", None)

    def restart(self, then):
        self.run_async(self.engine.restart_loops(self.client(), [], {"reason": "nothing changed", "attempt": 2, "then": then}))
        return self.engine.state.pop("reset_position", False)

    def test_a_step_being_swapped_gets_no_dorm_trip(self):
        for then in ("switch_side_quest", "find_quest", "go_home"):
            self.assertFalse(self.restart(then), then)

    def test_a_step_tried_again_starts_from_the_dorm(self):
        for then in (None, "reset_position", "close_windows"):
            self.assertTrue(self.restart(then), then)


class OffTheMap(fakes.EngineTestCase):
    """2026-11-29 03:52Z: walking up the Chamber of Fire's ramp (no navigation points up there)
    read as off the map, and the rescue sent him to the hub at full health."""

    def due(self, idle, off=True, rescued_ago=600):
        engine = self.engine
        engine.state["off_map_rescue"] = time.time() - rescued_ago
        self.addCleanup(engine.state.pop, "off_map_rescue", None)
        with mock.patch.object(engine, "idle_seconds", lambda: idle), \
                mock.patch.object(engine.mac_adapter, "off_the_map", mock.AsyncMock(return_value=off)):
            return self.run_async(engine.off_map_rescue_due(self.client()))

    def test_not_while_he_is_getting_somewhere(self):
        self.assertFalse(self.due(idle=4))

    def test_once_nothing_moves_him_on(self):
        self.assertTrue(self.due(idle=self.engine.OFF_MAP_IDLE_SECONDS))
        self.assertFalse(self.due(idle=120, off=False))
        self.assertFalse(self.due(idle=120, rescued_ago=30), "one rescue a minute at most")


if __name__ == "__main__":
    unittest.main()
