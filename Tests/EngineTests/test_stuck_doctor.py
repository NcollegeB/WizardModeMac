"""Offline tests for Engine/stuck_doctor.py: what stopped the wizard, and the way out that fits.

Each case is a stall seen live (dates in the names' comments)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import stuck_doctor  # noqa: E402


def facts(**extra):
    base = {"world": "WizardCity", "stay_in_world": True, "questing": True, "objective": "Talk To Boris Tallstaff in Wizard City Library",
            "goal_worlds": ["WizardCity"], "reason": "nothing changed", "stalls": 1}
    base.update(extra)
    return base


class Diagnose(unittest.TestCase):
    def test_taken_to_grizzleheim(self):
        # 2026-11-26 09:52Z: Baldur Goldpaws' talk sent him to Grizzleheim; he stood in its hub.
        d = stuck_doctor.diagnose(facts(world="GrizzleheimLite", home_world="WizardCity",
                                        objective="Talk To Professor Winthrop in Altar of Kings", goal_worlds=["Krokotopia"]))
        self.assertEqual((d["cause"], d["action"]), ("wrong_world", "go_home"))
        self.assertIn("Grizzleheim Lite", d["words"])
        self.assertIn("Wizard City", d["words"])

    def test_an_ok_box_is_closed_first(self):
        # The Quest Finder's box stayed up, and the game ignored the dorm button under it.
        d = stuck_doctor.diagnose(facts(world="GrizzleheimLite", home_world="WizardCity",
                                        box_text="There are no available quests in this world.", box_buttons=["OK"]))
        self.assertEqual((d["cause"], d["action"]), ("box", "close_box"))

    def test_a_box_asking_something_gets_its_no(self):
        d = stuck_doctor.diagnose(facts(box_text="If you leave a Dungeon you will lose all your progress. Are you sure?",
                                        box_buttons=["Yes", "No"]))
        self.assertEqual(d["action"], "decline_box")

    def test_a_quest_offer_gets_accept(self):
        # The user, 2026-11-26: "accept every quest it can".
        d = stuck_doctor.diagnose(facts(box_text="Would you like to take the quest Colossal Trouble?",
                                        box_buttons=["Accept", "Decline"]))
        self.assertEqual(d["action"], "accept_quest")

    def test_a_box_that_sells_gets_no_yes(self):
        d = stuck_doctor.diagnose(facts(box_text="Sell this item?", box_buttons=["Yes", "No"]))
        self.assertEqual(d["action"], "decline_box")

    def test_a_box_with_no_safe_answer_is_reported(self):
        d = stuck_doctor.diagnose(facts(box_text="Choose one", box_buttons=["Fire", "Ice"]))
        self.assertEqual(d["action"], "report_box")

    def test_an_open_window(self):
        # 2026-11-26: the wizard sat in a shop's sell page.
        d = stuck_doctor.diagnose(facts(windows=["ShopWindow"]))
        self.assertEqual((d["cause"], d["action"]), ("window", "close_windows"))

    def test_main_quest_in_another_world_with_side_quests_on(self):
        d = stuck_doctor.diagnose(facts(objective="Talk To Professor Winthrop in Altar of Kings", goal_worlds=["Krokotopia"]))
        self.assertEqual((d["cause"], d["action"]), ("other_world_step", "switch_side_quest"))

    def test_no_quest_tracked(self):
        d = stuck_doctor.diagnose(facts(objective="", goal_worlds=[]))
        self.assertEqual((d["cause"], d["action"]), ("no_quest", "find_quest"))

    def test_a_fishing_quest(self):
        # 2026-11-26 08:51Z: the Quest Finder gave "Catch Frost Dekoi".
        d = stuck_doctor.diagnose(facts(objective="Catch Frost Dekoi", activity="fishing"))
        self.assertEqual((d["cause"], d["action"]), ("activity", "switch_side_quest"))

    def test_a_photo_quest_by_its_icon(self):
        # 2026-11-29 00:42-00:58Z and 01:25-01:33Z: "Say Cheese!" stalled ten minutes each run.
        # The quest data has no activity type for photos; the step's icon tells.
        step = "Practice Photomancy in Golem Court <Yoffset;-8><image;GUI/QuestButtons/Art_Quest_Photomancy.dds;32;32;FFFFFFFF>"
        self.assertEqual(stuck_doctor.activity_from_objective(step), "photomancy")
        d = stuck_doctor.diagnose(facts(objective=step))
        self.assertEqual((d["cause"], d["action"]), ("activity", "switch_side_quest"))
        self.assertIn("photomancy", d["words"])

    def test_other_icons_are_ordinary_steps(self):
        for step in ("Find Grubb Collect Item of Proof in Sunken City <Yoffset;-8><image;GUI/NpcPortraits/Art_Portrait_GhoulGrave_Green.dds;32;32;FFFFFFFF>",
                     "Find Magic Item Within the Tower in Sunken City <Yoffset;-8><image;GUI/QuestButtons/Quest_Death_Tower.dds;32;32;FFFFFFFF>",
                     "Talk To Photomancy Fan in Golem Court <image;GUI/NpcPortraits/Art_Portrait_Photomancy_Fan.dds;32;32;FFFFFFFF>",
                     "Practice Photomancy in Golem Court", ""):
            self.assertEqual(stuck_doctor.activity_from_objective(step), "", step)

    def test_nobody_to_talk_to(self):
        # 2026-11-26: Abner K. Doodle had nothing to say.
        d = stuck_doctor.diagnose(facts(dead_end=True))
        self.assertEqual((d["cause"], d["action"]), ("dead_end", "switch_side_quest"))

    def test_a_place_the_engine_cannot_find(self):
        # 2026-11-26 10:11Z: "Read The History of Magic in Fireglobe Theatre", no zone named so.
        d = stuck_doctor.diagnose(facts(objective="Read The History of Magic in Fireglobe Theatre", place_unknown="fireglobe theatre"))
        self.assertEqual((d["cause"], d["action"]), ("unknown_place", "switch_side_quest"))
        self.assertIn("fireglobe theatre", d["words"])
        main = stuck_doctor.diagnose(facts(stay_in_world=False, mainline=True, place_unknown="fireglobe theatre"))
        self.assertEqual(main["action"], "restart_loops")

    def test_side_quest_step_stalled_twice_is_dropped(self):
        d = stuck_doctor.diagnose(facts(stalls=2, reason="same objective and no fight"))
        self.assertEqual((d["cause"], d["action"]), ("same_step", "switch_side_quest"))
        self.assertIn("kept moving", d["words"])

    def test_main_quest_step_stalled_twice_restarts_from_safety(self):
        d = stuck_doctor.diagnose(facts(stay_in_world=False, mainline=True, stalls=2))
        self.assertEqual((d["cause"], d["action"]), ("same_step", "reset_position"))

    def test_first_stall_restarts_the_loops(self):
        self.assertEqual(stuck_doctor.diagnose(facts())["action"], "restart_loops")
        self.assertEqual(stuck_doctor.diagnose(facts(reason="same objective and no fight"))["cause"], "same_step")

    def test_duel_loading_and_dialogue(self):
        self.assertEqual(stuck_doctor.diagnose(facts(battle=True))["cause"], "battle")
        self.assertEqual(stuck_doctor.diagnose(facts(loading=True))["cause"], "loading")
        self.assertEqual(stuck_doctor.diagnose(facts(dialogue=True))["cause"], "dialogue")

    def test_home_only_matters_with_side_quests_on(self):
        d = stuck_doctor.diagnose(facts(stay_in_world=False, world="Krokotopia", home_world="WizardCity",
                                        goal_worlds=["Krokotopia"]))
        self.assertNotEqual(d["action"], "go_home")

    def test_every_action_has_words(self):
        for action in ("close_box", "accept_quest", "decline_box", "report_box", "close_windows", "go_home", "switch_side_quest",
                       "find_quest", "restart_loops", "reset_position"):
            self.assertIn(action, stuck_doctor.ACTIONS)


if __name__ == "__main__":
    unittest.main()
