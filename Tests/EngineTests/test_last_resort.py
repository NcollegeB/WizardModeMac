"""Offline tests for Engine/last_resort.py: when nothing works any more, and the ways out.

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import last_resort as lr  # noqa: E402

DORM = "World/Interiors/Dorm"
HUB = "World/Hub"


class Signs(unittest.TestCase):
    def test_nothing_is_wrong(self):
        self.assertIsNone(lr.reason(0, 0, 0, 0))
        self.assertIsNone(lr.reason(lr.OFF_MAP_SECONDS - 1, lr.DEAD_MOVES - 1, 1000, lr.HOME_EXIT_FAILS - 1))

    def test_off_the_map(self):
        sign, words = lr.reason(lr.OFF_MAP_SECONDS, 0, 0, 0)
        self.assertEqual(sign, "off_map")
        self.assertIn("off the zone's map", words)

    def test_dead_moves_need_both_the_count_and_the_time(self):
        self.assertIsNone(lr.reason(0, lr.DEAD_MOVES, lr.DEAD_MOVES_SECONDS - 1, 0), "a burst of blocked retries")
        self.assertIsNone(lr.reason(0, lr.DEAD_MOVES - 1, lr.DEAD_MOVES_SECONDS * 3, 0))
        sign, words = lr.reason(0, lr.DEAD_MOVES, lr.DEAD_MOVES_SECONDS, 0)
        self.assertEqual(sign, "dead_moves")
        self.assertIn("left him where he stood", words)

    def test_leaving_home_failed(self):
        sign, words = lr.reason(0, 0, 0, lr.HOME_EXIT_FAILS)
        self.assertEqual(sign, "home")
        self.assertIn("leaving home failed", words)

    def test_dead_moves_outlast_a_blocked_target(self):
        import teleport_governor as gov
        self.assertGreater(lr.DEAD_MOVES_SECONDS, gov.limit("target_block_seconds"),
                           "a target blocked for its while is not by itself a sign")


class Ladder(unittest.TestCase):
    def test_where_his_position_will_not_change_he_logs_out_and_in_first(self):
        # 2026-11-28, past the dorm's bounds: the game refused every change of position, the
        # engine's jumps and eight jumps back alike, and the hub button never loaded a zone.
        for sign in ("off_map", "dead_moves"):
            self.assertEqual(lr.ladder(sign, at_home=True, in_home_world=True), ("relog", "hub"), sign)
            self.assertEqual(lr.ladder(sign, at_home=False, in_home_world=True), ("relog", "dorm", "hub"), sign)
            self.assertEqual(lr.ladder(sign, at_home=False, in_home_world=False), ("relog", "hub", "dorm"), sign)

    def test_a_home_exit_that_keeps_failing_takes_the_games_teleports_first(self):
        # 2026-11-28 20:34-20:40Z: six presses of the dorm button at home, no loading screen.
        self.assertEqual(lr.ladder("home", at_home=True, in_home_world=True), ("hub", "relog"))

    def test_in_home_world_home_first_elsewhere_its_hub(self):
        self.assertEqual(lr.ladder("home", at_home=False, in_home_world=True), ("dorm", "hub", "relog"))
        self.assertEqual(lr.ladder("home", at_home=False, in_home_world=False), ("hub", "dorm", "relog"))

    def test_a_way_out_tried_lately_is_not_tried_again(self):
        rungs = lr.ladder("home", at_home=True, in_home_world=True)
        self.assertEqual(lr.left_to_try([], rungs, 1000.0), ["hub", "relog"])
        history = [(1000.0, "hub", True)]
        self.assertEqual(lr.left_to_try(history, rungs, 1200.0), ["relog"], "the sign came back: the next one")
        history.append((1210.0, "relog", False))
        self.assertEqual(lr.left_to_try(history, rungs, 1300.0), [], "all tried lately: the user is told")
        self.assertEqual(lr.left_to_try(history, rungs, 1210.0 + lr.RETRY_WINDOW + 1), ["hub", "relog"],
                         "after the window, from the start again (questing never parks)")


class Worked(unittest.TestCase):
    def test_another_zone_on_its_map(self):
        self.assertTrue(lr.worked((DORM, -22498, 16292), (HUB, 0, 0), 40.0))

    def test_still_off_the_map(self):
        self.assertFalse(lr.worked((DORM, -22498, 16292), (HUB, 0, 0), lr.OFF_MAP + 1))
        self.assertFalse(lr.worked((DORM, -22498, 16292), (DORM, -22498, 16292), 27000.0))

    def test_same_zone_needs_a_real_move(self):
        self.assertFalse(lr.worked((DORM, 0, 0), (DORM, 100, 0), 50.0))
        self.assertTrue(lr.worked((DORM, -9000, 0), (DORM, 30, 4), 10.0))

    def test_unreadable_afterwards(self):
        self.assertFalse(lr.worked((DORM, 0, 0), None, None))
        self.assertFalse(lr.worked((DORM, 0, 0), (None, 0, 0), None))

    def test_logging_out_and_in_worked_when_he_is_back_on_the_map(self):
        # The game puts him back where he logged out: on the map, that is all it can do.
        self.assertTrue(lr.worked((HUB, -3197, 504), (HUB, -3197, 504), 20.0, "relog"))
        self.assertTrue(lr.worked((HUB, -3197, 504), (HUB, -3197, 504), None, "relog"))
        self.assertFalse(lr.worked((DORM, -22498, 16292), (DORM, -22498, 16292), 27800.0, "relog"), "back in the void")
        self.assertFalse(lr.worked((HUB, 0, 0), None, None, "relog"), "not back in the world")

    def test_unknown_map_counts_the_zone_change(self):
        self.assertTrue(lr.worked((DORM, 0, 0), (HUB, 0, 0), None))


class DeadMoves(unittest.TestCase):
    def test_counts_far_moves_that_left_him_in_place(self):
        dead = lr.DeadMoves()
        for t in range(5):
            dead.note((DORM, -22498, 16292), (DORM, -22498, 16292), (30, 4), 100.0 + t * 25)
        self.assertEqual(dead.count, 5)
        self.assertEqual(dead.seconds(200.0), 100.0)

    def test_a_move_that_moved_him_starts_over(self):
        dead = lr.DeadMoves()
        dead.note((HUB, 0, 0), (HUB, 0, 0), (5000, 0), 1.0)
        dead.note((HUB, 0, 0), (HUB, 4000, 0), (5000, 0), 2.0)
        self.assertEqual((dead.count, dead.since), (0, None))
        dead.note((HUB, 0, 0), (HUB, 0, 0), (5000, 0), 3.0)
        dead.note((HUB, 0, 0), (DORM, 0, 0), (5000, 0), 4.0)
        self.assertEqual(dead.count, 0, "a zone change is an effect")

    def test_moved_by_something_else_between_two_teleports_starts_over(self):
        dead = lr.DeadMoves()
        for t in range(3):
            dead.note((DORM, -22498, 16292), (DORM, -22498, 16292), (30, 4), float(t))
        dead.note((HUB, 0, 0), (HUB, 0, 0), (5000, 0), 10.0)   # a door or a walk took him to the hub
        self.assertEqual(dead.count, 1)

    def test_a_move_to_where_he_stands_is_no_sign(self):
        dead = lr.DeadMoves()
        dead.note((HUB, 0, 0), (HUB, 0, 0), (200, 0), 1.0)
        dead.note(None, (HUB, 0, 0), (5000, 0), 2.0)
        self.assertEqual(dead.count, 0)


if __name__ == "__main__":
    unittest.main()
