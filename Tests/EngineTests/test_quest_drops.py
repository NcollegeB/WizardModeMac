"""Side quests dropped in a run, and the Membership toggle (user, 2026-11-28).

17 of the user's Wizard City side quests had been kept off for good after stalls and trips, so
the Quest Finder was chosen over quests in the book. A drop now lasts the run, in the world
chosen at the time; only quests the engine cannot follow or play stay set aside."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fakes  # noqa: E402


class Drops(fakes.EngineTestCase):
    def setUp(self):
        super().setUp()
        self.engine.state.pop("dropped_quests", None)
        self.addCleanup(self.engine.settings.update, stayWorld=self.engine.settings["stayWorld"])

    def test_a_drop_lasts_the_run_in_that_world_only(self):
        engine = self.engine
        engine.settings["stayWorld"] = "WizardCity"
        engine.drop_quest("Trouble Underfoot", "its step stalled 2 times")
        self.assertIn("Trouble Underfoot", engine.walled_quests())
        engine.settings["stayWorld"] = "Krokotopia"
        self.assertNotIn("Trouble Underfoot", engine.walled_quests(), "another world chosen: it is back")
        engine.settings["stayWorld"] = "WizardCity"
        self.assertIn("Trouble Underfoot", engine.walled_quests())

    def test_a_drop_is_not_written_to_the_lasting_store(self):
        self.engine.drop_quest("Say Cheese!", "it led behind the membership wall")
        self.assertNotIn("Say Cheese!", self.engine.WALLED_QUESTS.keys())


class Membership(fakes.EngineTestCase):
    def setUp(self):
        super().setUp()
        self.engine.WALLED_ZONES.learn("WizardCity/WC_Streets/Interiors/WC_Colossus", "a membership wall")
        self.addCleanup(self.engine.flags.update, member=self.engine.flags["member"])
        self.addCleanup(self.engine.state.pop, "member_mismatch", None)

    def test_members_skip_no_zone(self):
        engine = self.engine
        engine.flags["member"] = False
        self.assertIn("WizardCity/WC_Streets/Interiors/WC_Colossus", engine.walled_zones())
        engine.flags["member"] = True
        self.assertEqual(engine.walled_zones(), [])

    def test_the_game_asking_for_a_membership_wins(self):
        engine = self.engine
        engine.flags["member"] = True
        engine.state["member_mismatch"] = True
        self.assertIn("WizardCity/WC_Streets/Interiors/WC_Colossus", engine.walled_zones())


class MemberQuests(fakes.EngineTestCase):
    """With the Membership toggle on, quests set aside for the paywall count again (2026-11-29)."""

    def setUp(self):
        super().setUp()
        self.engine.WALLED_QUESTS.learn("Find the Smiths", "it led behind the membership wall")
        self.engine.WALLED_QUESTS.learn("Advanced Combat", "the Quest Helper would not follow it")
        self.addCleanup(self.engine.flags.update, member=self.engine.flags["member"])
        self.addCleanup(self.engine.state.pop, "member_mismatch", None)

    def test_paywall_quests_come_back_for_a_member(self):
        engine = self.engine
        engine.flags["member"] = False
        self.assertIn("Find the Smiths", engine.walled_quests())
        engine.flags["member"] = True
        self.assertNotIn("Find the Smiths", engine.walled_quests())
        self.assertIn("Advanced Combat", engine.walled_quests(), "a quest the helper refuses stays set aside")
        self.assertIn("Find the Smiths", engine.WALLED_QUESTS.keys(), "nothing is deleted")

    def test_a_wall_seen_anyway_sets_them_aside_again(self):
        engine = self.engine
        engine.flags["member"] = True
        engine.state["member_mismatch"] = True
        self.assertIn("Find the Smiths", engine.walled_quests())


class WhichQuestIsDropped(fakes.EngineTestCase):
    """A stall drop names the quest even when the book does not mark it (2026-11-29)."""

    BOOK = [
        {"name": "Say Cheese!", "goal": "Practice Photomancy in Golem Court", "main": False, "active": False},
        {"name": "To Sunken City", "goal": "Find Grubb Collect Item of Proof in Sunken City", "main": False, "active": False},
        {"name": "The Main Quest", "goal": "Talk To Professor Winthrop", "main": True, "active": False},
        {"name": "Quest Finder", "goal": "Practice Photomancy in Golem Court", "main": False, "active": False, "finder": True},
    ]

    def test_the_step_he_was_on_finds_its_quest(self):
        names = self.engine.quests_to_drop(self.BOOK, None, "Practice Photomancy in Golem Court <Yoffset;-8><image;GUI/x.dds>")
        self.assertEqual(names, ["Say Cheese!"])

    def test_a_marked_or_picked_quest_still_counts(self):
        book = [dict(e) for e in self.BOOK]
        book[1]["active"] = True
        self.assertEqual(self.engine.quests_to_drop(book, "Say Cheese!", ""), ["To Sunken City", "Say Cheese!"])

    def test_the_main_quest_and_the_finder_are_never_dropped(self):
        self.assertEqual(self.engine.quests_to_drop(self.BOOK, None, "Talk To Professor Winthrop in Altar of Kings"), [])

    def test_goal_matching(self):
        m = self.engine.goal_matches
        self.assertTrue(m("Practice Photomancy", "Practice Photomancy in Golem Court"))
        self.assertTrue(m("Practice Photomancy in Golem Court", "practice photomancy in golem court <image;x>"))
        self.assertFalse(m("", "Practice Photomancy"))
        self.assertFalse(m("Defeat Gobbler Scavenger in Colossus Boulevard", "Practice Photomancy in Golem Court"))


if __name__ == "__main__":
    unittest.main()
