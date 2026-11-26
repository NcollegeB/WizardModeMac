"""Offline tests for Engine/zone_volumes.py; the game-file test runs when the game is installed."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import gear_data  # noqa: E402
import zone_volumes  # noqa: E402


class Matching(unittest.TestCase):
    def test_wad_name(self):
        self.assertEqual(zone_volumes.wad_name("WizardCity/WC_Golem_Tower"), "WizardCity-WC_Golem_Tower.wad")

    def test_best_match(self):
        names = ["TheCommonsZoneEntry", "Golem Court Smith", "Teleport to Fire Cave", "WC-MYTH-C10-003Vol"]
        self.assertEqual(zone_volumes.best_match("golem court smith", names), "Golem Court Smith")
        self.assertIsNone(zone_volumes.best_match("olde town smith", names))


@unittest.skipUnless(gear_data.find_game_data(), "the game is not installed here")
class GameFiles(unittest.TestCase):
    def test_zone_display_names(self):
        self.assertEqual(zone_volumes.zone_display_name("WizardCity/WC_Hub"), "The Commons")
        self.assertTrue(zone_volumes.zone_display_name("WizardCity/WC_Ravenwood"))

    def test_golem_court_has_its_smith(self):
        spots = zone_volumes.volumes("WizardCity/WC_Golem_Tower")
        self.assertIn("Golem Court Smith", spots)
        x, y, _z = spots["Golem Court Smith"]
        self.assertTrue(abs(x) > 1 or abs(y) > 1)


if __name__ == "__main__":
    unittest.main()
