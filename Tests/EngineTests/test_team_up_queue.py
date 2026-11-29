"""Leaving the Team Up queue, and how long he waits in it (the user, 2026-11-29).

Live, 2026-11-29: he queued at the Sunken City door, gave up after 5 minutes, and went in
alone still queued: the old search for the queue's Cancel looked only at the root's own
children, and the queue's panel (TeamUpMainWindow) sits under WorldView. The team formed and
was about to pull him out of the tower when the user pressed Cancel by hand. The user: "in the
future make sure he cancels the teamup if he goes in", and "make it so he waits in team up for
like 7 minutes", since many dungeons and side quests are too hard solo.

Window names are the game's (Tools/Probes, 2026-11-29): TeamUpWindow.gui defines
TeamUpMainWindow and CloseTeamUpButton; CancelTeamUpButton, containerForTeamUp, btnTeamUp and
txtTeamUp are built at run time; the confirm box is the game's MessageBoxModalWindow with
"Team Up! Are you sure you want to cancel Team Up?", centerButton "Yes" and rightButton "No".

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fakes  # noqa: E402


class Window:
    def __init__(self, name, children=(), text="", visible=True):
        self._name, self._children, self._text, self.visible = name, list(children), text, visible

    async def name(self):
        return self._name

    async def is_visible(self):
        return self.visible

    async def children(self):
        return list(self._children)

    async def maybe_text(self):
        return self._text

    async def get_windows_with_name(self, name):
        found, pending = [], list(self._children)
        while pending:
            window = pending.pop()
            if window._name == name:
                found.append(window)
            pending.extend(window._children)
        return found


class Game:
    """The queue's panel under WorldView, and the game's "Are you sure?" box after Cancel.
    `cancel_works=False`: Cancel does nothing. `asks=False`: Cancel leaves with no box."""

    def __init__(self, cancel_works=True, asks=True, box_text="Team Up! Are you sure you want to cancel Team Up?"):
        self.cancel_works, self.asks, self.pressed = cancel_works, asks, []
        self.cancel = Window("CancelTeamUpButton")
        self.close = Window("CloseTeamUpButton", text="Close")
        self.panel = Window("TeamUpMainWindow", [Window("containerForTeamUp", [
            Window("txtTeamUp", text="Team Up: Sunken City 1/4"), Window("btnTeamUp"), self.cancel, self.close])])
        self.yes = Window("centerButton", text="Yes")
        self.no = Window("rightButton", text="No")
        self.box = Window("MessageBoxModalWindow", [Window("messageText", text=box_text), self.yes, self.no],
                          visible=False)
        self.chat = Window("WizardChatBox", [Window("TeamUpContainer", [Window("TeamUpFilterButton")])])
        self.root = Window("root", [Window("WorldView", [Window("windowHUD"), self.chat, self.panel]), self.box])

    async def click(self, window, *args, **kwargs):
        self.pressed.append(await window.name())
        if window is self.close:
            self.panel.visible = False   # only hidden: the queue would look gone
        elif window is self.cancel and self.cancel_works:
            if self.asks:
                self.box.visible = True
            else:
                self.panel.visible = False
        elif window is self.yes:
            self.box.visible = False
            self.panel.visible = False
        elif window is self.no:
            self.box.visible = False


class Queue(fakes.EngineTestCase):
    def setUp(self):
        super().setUp()
        engine = self.engine
        for name, value in (("TEAM_UP_LEAVE_SETTLE", 0), ("TEAM_UP_BOX_WAIT", 0), ("TEAM_UP_SOLO_CHECK_AFTER", 0)):
            patcher = mock.patch.object(engine, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        saved = {k: (set(v) if isinstance(v, set) else v) for k, v in engine.team_up.items()}
        self.addCleanup(lambda: (engine.team_up.clear(), engine.team_up.update(saved)))
        self.zone = "WizardCity/WC_Streets/WC_Sunken_City"

    def client_for(self, game):
        client = self.client(root_window=game.root)
        client.mouse_handler = mock.Mock(click_window=mock.AsyncMock(side_effect=game.click))
        client.zone_name = mock.AsyncMock(side_effect=lambda: self.zone)
        client.is_loading = mock.AsyncMock(return_value=False)
        client.stats = mock.Mock(current_hitpoints=mock.AsyncMock(return_value=500))
        return client

    def test_cancel_is_found_under_world_view_and_never_close(self):
        game = Game()
        found = self.run_async(self.engine.team_up_leave_button(self.client_for(game)))
        self.assertEqual(found[1], "CancelTeamUpButton")

    def test_leaving_presses_cancel_then_yes_and_checks_the_queue_is_gone(self):
        game = Game()
        outcome = self.run_async(self.engine.leave_team_up_queue(self.client_for(game), why="no team formed"))
        self.assertTrue(outcome["left"])
        self.assertEqual(game.pressed, ["CancelTeamUpButton", "centerButton"])
        self.assertEqual(outcome["confirmed"], "Yes")
        left = self.events("team_up_queue_left")
        self.assertEqual((len(left), left[0]["why"], left[0]["button"]), (1, "no team formed", "CancelTeamUpButton"))
        self.assertFalse(self.engine.team_up["queue_open"])

    def test_without_the_box_the_queue_gone_is_enough(self):
        game = Game(asks=False)
        self.assertTrue(self.run_async(self.engine.leave_team_up_queue(self.client_for(game)))["left"])
        self.assertEqual(game.pressed, ["CancelTeamUpButton"])

    def test_yes_is_pressed_only_on_the_cancel_team_up_question(self):
        game = Game(box_text="Are you sure you want to sell this item?")
        outcome = self.run_async(self.engine.leave_team_up_queue(self.client_for(game)))
        self.assertNotIn("centerButton", game.pressed)
        self.assertFalse(outcome["left"])

    def test_a_cancel_that_does_not_take_is_tried_three_times_and_reported(self):
        game = Game(cancel_works=False)
        outcome = self.run_async(self.engine.leave_team_up_queue(self.client_for(game), why="he went in on his own"))
        self.assertFalse(outcome["left"])
        self.assertEqual(game.pressed, ["CancelTeamUpButton"] * self.engine.TEAM_UP_LEAVE_TRIES)
        self.assertEqual(len(self.events("team_up_queue_not_left")), 1)
        self.assertIn("Team Up queue", self.engine.state["notice"]["text"])
        self.assertTrue(self.engine.team_up["queue_open"], "still open: the guard tries again")

    def test_no_queue_nothing_pressed(self):
        game = Game()
        game.panel.visible = False
        outcome = self.run_async(self.engine.leave_team_up_queue(self.client_for(game)))
        self.assertTrue(outcome["left"])
        self.assertEqual(game.pressed, [])

    def test_a_queue_still_open_after_he_went_in_is_left(self):
        engine, game = self.engine, Game()
        client = self.client_for(game)
        engine.team_up.update(queue_open=True, queue_zone="WizardCity/WC_Streets/WC_Sunken_City", waiting=False,
                              joining=False, starting=False)
        with mock.patch.object(engine, "questing_running", lambda: True):
            self.run_async(engine.team_up_queue_guard(client))
            self.assertEqual(game.pressed, [], "still at the door where he queued")
            self.zone = "WizardCity/WC_Streets/WC_Sunken_City/WC_Sunken_City_T2"
            self.run_async(engine.team_up_queue_guard(client))
        self.assertEqual(game.pressed, ["CancelTeamUpButton", "centerButton"])
        self.assertEqual(self.events("team_up_queue_left")[0]["why"], "he went in while still queued")

    def test_the_queue_ending_by_itself_needs_nothing(self):
        engine, game = self.engine, Game()
        game.panel.visible = False
        engine.team_up.update(queue_open=True, queue_zone="elsewhere", waiting=False, joining=False, starting=False)
        with mock.patch.object(engine, "questing_running", lambda: True):
            self.run_async(engine.team_up_queue_guard(self.client_for(game)))
        self.assertFalse(engine.team_up["queue_open"])
        self.assertEqual(game.pressed, [])


class Waiting(Queue):
    DOOR = "WizardCity/WC_Streets/WC_Sunken_City"

    def run_wait(self, game, on_x=None, seconds=0.05):
        engine = self.engine
        client = self.client_for(game)
        sent = []

        async def send_key(key, seconds=0.1):
            sent.append((key, list(game.pressed)))
            if on_x:
                on_x()
        engine.team_up.update(waiting=True, queue_open=True, queue_zone=self.DOOR, sigil=None)
        with mock.patch.object(engine, "team_up_wait_seconds", lambda: seconds), \
                mock.patch.object(engine, "questing_running", lambda: True), \
                mock.patch.object(engine, "team_up_enabled", lambda: True), \
                mock.patch.object(engine, "is_free", mock.AsyncMock(return_value=True)), \
                mock.patch.object(engine, "join_team_fight", mock.AsyncMock()) as join:
            self.run_async(engine.team_up_wait(client, self.DOOR, send_key), timeout=30)
        return sent, join

    def test_no_team_the_queue_is_left_and_checked_before_he_goes_in(self):
        game = Game()
        sent, join = self.run_wait(game)
        self.assertEqual(len(sent), 1, "X once, to go in alone")
        self.assertEqual(sent[0][1], ["CancelTeamUpButton", "centerButton"], "the queue was left before the X")
        gave_up = self.events("team_up_gave_up")[0]
        self.assertTrue(gave_up["left"])
        join.assert_not_called()

    def test_in_on_his_own_while_queued_the_queue_is_left_at_once(self):
        game = Game()
        self.zone = "WizardCity/WC_Streets/WC_Sunken_City/WC_Sunken_City_T2"   # he went in during the wait
        sent, join = self.run_wait(game, seconds=60)
        self.assertEqual(sent, [], "no X: he is in already")
        self.assertEqual(game.pressed, ["CancelTeamUpButton", "centerButton"])
        self.assertEqual(len(self.events("team_up_entered_alone")), 1)
        join.assert_not_called()

    def test_a_team_that_loaded_him_in_is_joined(self):
        game = Game()
        game.panel.visible = False   # a team's teleport ends the queue
        self.zone = "WizardCity/WC_Streets/WC_Sunken_City/WC_Sunken_City_T2"
        sent, join = self.run_wait(game, seconds=60)
        self.assertEqual(game.pressed, [])
        join.assert_called_once()
        self.assertEqual(len(self.events("team_up_joined")), 1)


class WaitSetting(fakes.EngineTestCase):
    def test_seven_minutes_unless_the_user_says_otherwise(self):
        engine = self.engine
        self.assertEqual(engine.settings["teamUpWaitMinutes"], "7", "as the app writes it, so the status sends it back")
        self.assertEqual(engine.team_up_wait_seconds(), 420.0)
        self.assertEqual(engine.team_up_wait_words(), "7 minutes")
        self.assertIsNone(engine.wait_minutes("1000"), "no longer than half an hour")
        self.assertIsNone(engine.wait_minutes(True))
        self.assertEqual(engine.wait_minutes(10), "10")

    def test_the_control_file_sets_it(self):
        import json
        import tempfile
        engine = self.engine
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump({"teamUpWaitMinutes": "10"}, f)
        self.addCleanup(os.remove, f.name)
        with mock.patch.object(engine.args, "control", f.name):
            engine.state.pop("control_stamp", None)
            engine.read_control(self.client())
        self.addCleanup(engine.settings.update, teamUpWaitMinutes="7")
        self.assertEqual(engine.settings["teamUpWaitMinutes"], "10")
        self.assertEqual(self.events("team_up_wait_minutes")[0]["minutes"], 10.0)


if __name__ == "__main__":
    unittest.main()
