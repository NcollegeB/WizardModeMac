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


if __name__ == "__main__":
    unittest.main()
