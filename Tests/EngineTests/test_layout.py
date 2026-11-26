"""Engine/ holds only the modules the app runs, because scripts/build-app.sh ships every .py file
in it. Probes and one-off trials go in Tools/Probes/ (see its README). Engine tests go here, in
Tests/EngineTests, where the documented command finds them:

    python3 -m unittest discover -s Tests/EngineTests

A test file left in Engine/ is never run by that command, and a probe left there would ship
inside the app.
"""
import os
import unittest

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
ENGINE = os.path.join(ROOT, "Engine")


class Layout(unittest.TestCase):
    def test_engine_folder_holds_no_tests_or_probes(self):
        misplaced = sorted(name for name in os.listdir(ENGINE)
                           if name.endswith(".py") and name.startswith(("test_", "probe_")))
        self.assertEqual(misplaced, [], "move tests to Tests/EngineTests and probes to Tools/Probes")


if __name__ == "__main__":
    unittest.main()
