"""Offline tests for Engine/team_up_rules.py: when Team Up is used.

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import team_up_rules as rules  # noqa: E402

BOSS = "Defeat Lord Nightshade in Haunted Cave"
TALK = "Talk to Daisy Willowmancer in Haunted Cave"
NOW = 1_000_000.0


class TeamUpRulesTest(unittest.TestCase):
    def test_off_by_default(self):
        self.assertFalse(rules.enabled({}))
        self.assertFalse(rules.due({}, None, set(), BOSS, NOW, entering=True))

    def test_after_loss_only_for_the_lost_objective(self):
        flags = {"teamUpAfterLoss": True}
        armed = {"objective": BOSS + "<color;ff0000>", "at": NOW - 60}
        self.assertTrue(rules.due(flags, armed, set(), BOSS, NOW))
        self.assertFalse(rules.due(flags, armed, set(), "Defeat Foulgaze in Olde Town", NOW, entering=True))
        self.assertFalse(rules.due(flags, None, set(), BOSS, NOW, entering=True), "no loss, no Team Up")

    def test_after_loss_expires(self):
        flags = {"teamUpAfterLoss": True}
        armed = {"objective": BOSS, "at": NOW - rules.ARMED_FOR - 1}
        self.assertFalse(rules.due(flags, armed, set(), BOSS, NOW))

    def test_armed_loss_needs_its_option(self):
        armed = {"objective": BOSS, "at": NOW}
        self.assertFalse(rules.due({"teamUpAlways": False}, armed, set(), BOSS, NOW))

    def test_always_first_without_a_loss(self):
        flags = {"teamUpAlways": True}
        self.assertTrue(rules.enabled(flags))
        self.assertTrue(rules.due(flags, None, set(), BOSS, NOW), "on the way to a fight")
        self.assertTrue(rules.due(flags, None, set(), "Go to the Entrance in Haunted Cave", NOW, entering=True),
                        "questing pressed X at a sigil")

    def test_always_leaves_passing_objectives_alone(self):
        self.assertFalse(rules.due({"teamUpAlways": True}, None, set(), TALK, NOW),
                         "a talk step that only passes an entrance does not queue")

    def test_always_tries_once_per_objective(self):
        spent = {rules.objective_key(BOSS)}
        self.assertFalse(rules.due({"teamUpAlways": True}, None, spent, BOSS + "<color;00ff00>", NOW, entering=True))
        self.assertTrue(rules.due({"teamUpAlways": True}, None, spent, "Defeat Foulgaze in Olde Town", NOW))

    def test_a_loss_after_a_spent_try_still_rearms_with_both_options(self):
        flags = {"teamUpAlways": True, "teamUpAfterLoss": True}
        spent = {rules.objective_key(BOSS)}
        self.assertTrue(rules.due(flags, {"objective": BOSS, "at": NOW}, spent, BOSS, NOW))

    def test_no_objective(self):
        self.assertFalse(rules.due({"teamUpAlways": True, "teamUpAfterLoss": True}, {"objective": "", "at": NOW},
                                   set(), "", NOW, entering=True))

    def test_objective_key_strips_markup(self):
        self.assertEqual(rules.objective_key("Defeat Foulgaze <image;quest> in Olde Town"), "Defeat Foulgaze")
        self.assertEqual(rules.objective_key(None), "")
        self.assertTrue(rules.looks_like_a_fight("  defeat Rattlebones"))
        self.assertFalse(rules.looks_like_a_fight("Collect Rotting Fodder"))


if __name__ == "__main__":
    unittest.main()
