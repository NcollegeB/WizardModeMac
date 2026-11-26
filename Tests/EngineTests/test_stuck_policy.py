"""Offline tests for Engine/stuck_policy.py. Run: python3 -m unittest discover -s Tests/EngineTests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import stuck_policy as sp  # noqa: E402


class Reason(unittest.TestCase):
    def test_nothing_changed(self):
        self.assertEqual(sp.stuck_reason(sp.STALL_SECONDS + 1, 0, 0, False), "nothing changed")

    def test_circling_only_while_questing(self):
        self.assertIsNone(sp.stuck_reason(0, sp.CIRCLING_SECONDS + 1, 0, False))
        self.assertEqual(sp.stuck_reason(0, sp.CIRCLING_SECONDS + 1, 0, True), "same objective and no fight")

    def test_fight_loop_on_one_objective_counts(self):
        # The eel loop: fights keep resetting the circling clock, the objective never moves.
        self.assertIsNone(sp.stuck_reason(30, 120, sp.LOOPING_SECONDS - 1, True))
        self.assertIn("fights included", sp.stuck_reason(30, 120, sp.LOOPING_SECONDS + 1, True))

    def test_progress_is_not_stuck(self):
        self.assertIsNone(sp.stuck_reason(10, 10, 10, True))


class Escalation(unittest.TestCase):
    def test_loops_first(self):
        for count in range(1, sp.RESTARTS_BEFORE_FAILED + 1):
            self.assertEqual(sp.escalation(count, True, 0), "restart_loops")

    def test_then_the_game_if_allowed(self):
        self.assertEqual(sp.escalation(sp.RESTARTS_BEFORE_FAILED + 1, True, 0), "restart_game")
        self.assertEqual(sp.escalation(sp.RESTARTS_BEFORE_FAILED + 1, False, 0), "give_up")

    def test_game_restarts_are_limited(self):
        self.assertEqual(sp.escalation(sp.RESTARTS_BEFORE_FAILED + 1, True, sp.GAME_RESTARTS_PER_OBJECTIVE), "give_up")


if __name__ == "__main__":
    unittest.main()
