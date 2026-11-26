"""Offline tests for Engine/home_world.py: the world side questing stays in, and the way back."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import home_world  # noqa: E402


class Pulls(unittest.TestCase):
    def test_a_dialogue_taking_him_out_is_written_down(self):
        # 2026-11-26 09:52Z: Baldur Goldpaws sent him from Olde Town to Grizzleheim.
        self.assertEqual(home_world.after_change(None, "WizardCity", "GrizzleheimLite"),
                         {"home": "WizardCity", "into": "GrizzleheimLite"})

    def test_back_home_clears_it(self):
        record = {"home": "WizardCity", "into": "GrizzleheimLite"}
        self.assertIsNone(home_world.after_change(record, "GrizzleheimLite", "WizardCity"))

    def test_taken_on_from_there_home_stays_home(self):
        record = {"home": "WizardCity", "into": "GrizzleheimLite"}
        self.assertEqual(home_world.after_change(record, "GrizzleheimLite", "Krokotopia"),
                         {"home": "WizardCity", "into": "Krokotopia"})

    def test_no_change_without_two_worlds(self):
        record = {"home": "WizardCity", "into": "GrizzleheimLite"}
        self.assertEqual(home_world.after_change(record, "GrizzleheimLite", "GrizzleheimLite"), record)
        self.assertEqual(home_world.after_change(record, None, "GrizzleheimLite"), record)
        self.assertIsNone(home_world.after_change(None, "WizardCity", ""))

    def test_away_until_back(self):
        record = {"home": "WizardCity", "into": "GrizzleheimLite"}
        self.assertTrue(home_world.away(record, "GrizzleheimLite"))
        self.assertFalse(home_world.away(record, "WizardCity"))
        self.assertFalse(home_world.away(record, ""))          # loading: not judged
        self.assertFalse(home_world.away(None, "GrizzleheimLite"))


class Restarts(unittest.TestCase):
    def test_a_restart_where_he_was_taken_keeps_the_way_home(self):
        record = {"home": "WizardCity", "into": "GrizzleheimLite"}
        self.assertEqual(home_world.at_start(record, "GrizzleheimLite"), record)

    def test_a_restart_at_home_or_elsewhere_drops_it(self):
        record = {"home": "WizardCity", "into": "GrizzleheimLite"}
        self.assertIsNone(home_world.at_start(record, "WizardCity"))
        # Moved by the player while the engine was off: his choice, no way "home" kept.
        self.assertIsNone(home_world.at_start(record, "Krokotopia"))
        self.assertIsNone(home_world.at_start(None, "WizardCity"))


class File(unittest.TestCase):
    def test_saved_loaded_and_removed(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "home-world.json")
            self.assertIsNone(home_world.load(path))
            home_world.save(path, {"home": "WizardCity", "into": "GrizzleheimLite"})
            self.assertEqual(home_world.load(path), {"home": "WizardCity", "into": "GrizzleheimLite"})
            home_world.save(path, None)
            self.assertFalse(os.path.exists(path))
            home_world.save(path, None)   # nothing to remove: no error

    def test_a_broken_file_is_no_record(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "home-world.json")
            with open(path, "w") as f:
                f.write("{")
            self.assertIsNone(home_world.load(path))
            with open(path, "w") as f:
                f.write('{"into": "GrizzleheimLite"}')
            self.assertIsNone(home_world.load(path))


if __name__ == "__main__":
    unittest.main()
