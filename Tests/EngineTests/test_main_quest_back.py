"""Main questing goes back to the main quest when the game tracked a side quest (engine.py,
back_to_main_quest), checked in the game's quest data, not assumed from the book's click.

Live, 2026-11-29: with "side quests in one world only" off, the game had tracked a Wizard City
side quest again, and the main quest was in Krokotopia, on no page of the book the engine read.
The book side (World Select) is tested in test_book_world_select.py.
"""
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fakes  # noqa: E402

MAIN_ID = 1234
KROKOTOPIA_GOAL = "Krokotopia/KT_Hub"


class BackToTheMainQuest(fakes.EngineTestCase):
    def setUp(self):
        super().setUp()
        engine = self.engine
        engine.flags["questing"], engine.flags["stayInWorld"], engine.flags["member"] = True, False, True
        engine.state["world_list"] = [("WizardCity", "Wizard City"), ("Krokotopia", "Krokotopia")]
        self.tracked = {"mainline": False, "goal_worlds": ["WizardCity"]}
        self.main_after = {"id": MAIN_ID, "tracked": True, "zones": [KROKOTOPIA_GOAL], "worlds": ["Krokotopia"]}
        self.book = mock.AsyncMock(return_value={"name": "Digging in the Dirt"})
        self.client_ = self.client()
        self.client_.zone_name = mock.AsyncMock(return_value="WizardCity/WC_Hub")
        engine.state["clients"] = [self.client_]
        engine.apply_questing()
        before = {"id": MAIN_ID, "tracked": False, "zones": [KROKOTOPIA_GOAL], "worlds": ["Krokotopia"]}
        reads = []

        async def main_quest_facts(client):
            reads.append(1)
            return before if len(reads) % 2 else self.main_after

        async def tracked_quest_facts(client):
            return self.tracked
        for patcher in (mock.patch.object(engine, "MAIN_QUEST_SETTLE", 0),
                        mock.patch.object(engine, "is_free", mock.AsyncMock(return_value=True)),
                        mock.patch.object(engine, "read_objective", mock.AsyncMock(return_value="Talk to someone")),
                        mock.patch.object(engine, "tracked_quest_facts", tracked_quest_facts),
                        mock.patch.object(engine, "main_quest_facts", main_quest_facts),
                        mock.patch.object(engine.quest_book, "track_main_quest", self.book)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def back(self):
        return self.run_async(self.engine.back_to_main_quest(self.client_))

    def test_the_main_quest_in_another_world_is_tracked_again(self):
        self.assertTrue(self.back())
        self.assertEqual(self.book.call_args.kwargs["world"], "Krokotopia", "the book is turned to its world")
        tracked = self.events("main_quest_tracked")
        self.assertEqual([e["quest"] for e in tracked], ["Digging in the Dirt"])

    def test_the_quest_data_decides_not_the_books_click(self):
        self.main_after = dict(self.main_after, tracked=False)
        self.assertFalse(self.back())
        self.assertEqual([e["tries"] for e in self.events("main_quest_not_tracked")], [1])
        self.assertEqual(self.events("main_quest_tracked"), [])

    def test_after_three_misses_it_is_left_alone_and_the_user_told(self):
        self.main_after = dict(self.main_after, tracked=False)
        for _ in range(4):
            self.back()
        self.assertEqual(self.book.await_count, 3, "a fourth try waits out the pause")
        self.assertIn("could not track his main quest", self.engine.state["notice"]["text"])

    def test_with_side_quests_in_one_world_on_it_does_nothing(self):
        self.engine.flags["stayInWorld"] = True
        self.assertFalse(self.back())
        self.book.assert_not_awaited()

    def test_with_the_main_quest_tracked_already_it_does_nothing(self):
        self.tracked = {"mainline": True}
        self.assertFalse(self.back())
        self.book.assert_not_awaited()

    def test_a_side_quest_the_engine_picked_itself_is_left_for_a_while(self):
        self.engine.state["side_quest_switched"] = time.time()
        self.assertFalse(self.back())
        self.book.assert_not_awaited()

    def test_behind_the_membership_wall_it_does_nothing(self):
        self.engine.flags["member"] = False
        with mock.patch.object(self.engine, "walled_zones", lambda: [KROKOTOPIA_GOAL]):
            self.assertFalse(self.back())
        self.book.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
