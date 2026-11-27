"""Offline tests for Engine/quest_book.py's choice of side quest."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import quest_book  # noqa: E402


def e(name, world, zone, main=False):
    return {"name": name, "world": world, "zone": zone, "goal": "Talk To", "main": main}


class PickSideQuest(unittest.TestCase):
    def test_first_wizard_city_side_quest(self):
        book = [e("Main", "Krokotopia", "Altar of Kings", main=True), e("Far", "Krokotopia", "Oasis"),
                e("Colossal Trouble", "Shopping District", "Wizard City"), e("Hey, Penny", "Ravenwood", "Wizard City")]
        self.assertEqual(quest_book.pick_side_quest(book, "wizard city")["name"], "Colossal Trouble")

    def test_main_quests_and_skipped_ones_are_passed_over(self):
        book = [e("Main", "Ravenwood", "Wizard City", main=True), e("Done", "Ravenwood", "Wizard City")]
        self.assertIsNone(quest_book.pick_side_quest(book, "wizard city", skip=("Done",)))

    def test_the_walled_tracked_quest_is_passed_over(self):
        book = [dict(e("Colossal Trouble", "Shopping District", "Wizard City"), active=True),
                e("Hey, Penny", "Ravenwood", "Wizard City")]
        self.assertEqual(quest_book.pick_side_quest(book, "wizard city")["name"], "Colossal Trouble")
        self.assertEqual(quest_book.pick_side_quest(book, "wizard city", skip_tracked=True)["name"], "Hey, Penny")

    def test_any_world_by_its_book_label_and_none_assumed(self):
        book = [e("Main", "Moonvale", "Old Quay", main=True), e("Tides", "Old Quay", "Moonvale"),
                e("Colossal Trouble", "Shopping District", "Wizard City")]
        self.assertEqual(quest_book.pick_side_quest(book, "moonvale")["name"], "Tides")
        self.assertIsNone(quest_book.pick_side_quest(book, ""), "no world given: nothing is picked, not a default world")
        self.assertIsNone(quest_book.pick_side_quest(book, None))

    def test_npcs_to_talk_to(self):
        rows = [("Malorn", ["ClientEquipmentBehavior", "NPCBehavior", "AnimationBehavior"]),
                ("Wisp", ["NPCBehavior", "PathBehaviorClient", "PathMovementBehavior"]),
                ("Sign", ["ObjectStateBehavior", "RenderBehavior"])]
        self.assertEqual([r[0] for r in quest_book.quest_npc_candidates(rows)], ["Malorn"])

    def test_world_label_from_the_book_title(self):
        self.assertEqual(quest_book.world_label("<center>Wizard City Quests</center>"), "wizard city")
        self.assertEqual(quest_book.world_label("Krokotopia Quests"), "krokotopia")

    def test_the_quest_finder_entry_is_not_a_side_quest(self):
        book = [dict(e("Quest Finder", "", ""), finder=True), e("Hey, Penny", "The Commons", "Wizard City")]
        self.assertEqual(quest_book.pick_side_quest(book, "wizard city")["name"], "Hey, Penny")

    def test_world_from_zone(self):
        self.assertEqual(quest_book.world_from_zone("WizardCity/WC_Hub"), "wizard city")
        self.assertEqual(quest_book.world_from_zone("Krokotopia/KT_Hub"), "krokotopia")

    def test_message_box_answers(self):
        # Live text, 2026-11-26: the Quest Finder in Grizzleheim, and the Quest Helper's refusal.
        words = ("not allowed", quest_book.NO_QUESTS_HERE)
        self.assertEqual(quest_book.box_says("There are no available quests in this world.", words),
                         quest_book.NO_QUESTS_HERE)
        self.assertEqual(quest_book.box_says("Quest Helper is not allowed for this quest.", words), "not allowed")
        self.assertEqual(quest_book.box_says("Are you sure you want to leave now?", words), "")
        self.assertEqual(quest_book.box_says("", words), "")

    def test_clean(self):
        self.assertEqual(quest_book.clean("<center>Hey, Penny</center>"), "Hey, Penny")


if __name__ == "__main__":
    unittest.main()
