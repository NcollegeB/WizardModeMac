"""Offline tests for Engine/idle_policy.py. Run: python3 -m unittest discover -s Tests/EngineTests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import idle_policy as ip  # noqa: E402


class Place(unittest.TestCase):
    def test_screens_win_over_reads(self):
        self.assertEqual(ip.place(True, False, False, False), "character")
        self.assertEqual(ip.place(False, True, False, False), "login")

    def test_unreadable_then_menu_then_world(self):
        self.assertEqual(ip.place(False, False, True, False), "unreadable")
        self.assertEqual(ip.place(False, False, True, True), "menu")
        self.assertEqual(ip.place(False, False, False, True), "world")


class CharacterScreen(unittest.TestCase):
    def test_waits_for_a_login_to_press_play_itself(self):
        self.assertIsNone(ip.next_step("character", ip.CHARACTER_GRACE_SECONDS - 1, 0, 999, True, True))

    def test_presses_play_then_retries(self):
        self.assertEqual(ip.next_step("character", ip.CHARACTER_GRACE_SECONDS, 0, 999, False, False), "press_play")
        self.assertIsNone(ip.next_step("character", 40, 1, ip.PLAY_RETRY_SECONDS - 1, False, False))
        self.assertEqual(ip.next_step("character", 40, 1, ip.PLAY_RETRY_SECONDS, False, False), "press_play")

    def test_then_restarts_the_game_once(self):
        last = ip.PLAY_ATTEMPTS
        self.assertIsNone(ip.next_step("character", 90, last, ip.PLAY_RETRY_SECONDS - 1, True, True))
        self.assertEqual(ip.next_step("character", 90, last, ip.PLAY_RETRY_SECONDS, True, True), "restart_game")
        self.assertIsNone(ip.next_step("character", 200, last + 1, 999, True, True))

    def test_or_tells_the_user_once(self):
        last = ip.PLAY_ATTEMPTS
        self.assertEqual(ip.next_step("character", 90, last, ip.PLAY_RETRY_SECONDS, False, False), "tell_user")
        self.assertIsNone(ip.next_step("character", 200, last + 1, 999, False, False))


class LoginScreen(unittest.TestCase):
    def test_relogin_with_a_saved_login(self):
        self.assertIsNone(ip.next_step("login", ip.LOGIN_GRACE_SECONDS - 1, 0, 999, True, False))
        self.assertEqual(ip.next_step("login", ip.LOGIN_GRACE_SECONDS, 0, 999, True, False), "relogin")
        self.assertIsNone(ip.next_step("login", 300, 1, 999, True, False))

    def test_otherwise_tell_the_user(self):
        self.assertEqual(ip.next_step("login", ip.LOGIN_GRACE_SECONDS, 0, 999, False, False), "tell_user")


class Menu(unittest.TestCase):
    def test_closed_after_the_grace(self):
        self.assertIsNone(ip.next_step("menu", ip.MENU_GRACE_SECONDS - 1, 0, 999, False, False))
        self.assertEqual(ip.next_step("menu", ip.MENU_GRACE_SECONDS, 0, 999, False, False), "close_menus")

    def test_retried_a_few_times_then_left_to_the_stall_check(self):
        self.assertIsNone(ip.next_step("menu", 60, 1, ip.MENU_RETRY_SECONDS - 1, False, False))
        self.assertEqual(ip.next_step("menu", 80, 1, ip.MENU_RETRY_SECONDS, False, False), "close_menus")
        self.assertIsNone(ip.next_step("menu", 300, ip.MENU_ATTEMPTS, 999, False, False))


class Unreadable(unittest.TestCase):
    def test_restart_if_allowed_else_tell(self):
        self.assertIsNone(ip.next_step("unreadable", ip.UNREADABLE_SECONDS - 1, 0, 999, True, True))
        self.assertEqual(ip.next_step("unreadable", ip.UNREADABLE_SECONDS, 0, 999, True, True), "restart_game")
        self.assertEqual(ip.next_step("unreadable", ip.UNREADABLE_SECONDS, 0, 999, True, False), "tell_user")
        self.assertIsNone(ip.next_step("unreadable", 999, 1, 999, True, True))


class World(unittest.TestCase):
    def test_nothing_to_do(self):
        self.assertIsNone(ip.next_step("world", 9999, 0, 999, True, True))


if __name__ == "__main__":
    unittest.main()
