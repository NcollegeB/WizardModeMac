"""Offline tests for Engine/screen_watch.py. Run: python3 -m unittest discover -s Tests/EngineTests"""
import asyncio
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import screen_watch as sw  # noqa: E402


class FakeWindow:
    def __init__(self, name, text="", children=(), visible=True):
        self._name, self._text, self._children, self._visible = name, text, list(children), visible

    async def name(self):
        return self._name

    async def maybe_text(self):
        return self._text

    async def children(self):
        return self._children

    async def is_visible(self):
        return self._visible


class FakeMouse:
    def __init__(self):
        self.clicked = []

    async def click_window(self, window):
        self.clicked.append(window)


class FakeClient:
    def __init__(self, root):
        self.root_window = root
        self.mouse_handler = FakeMouse()


def run(coro):
    return asyncio.run(coro)


class TextMatching(unittest.TestCase):
    def test_tags_are_ignored_and_ocr_noise_tolerated(self):
        window = "<center>Would you like to endorse Test Spellwizard?</center>"
        self.assertTrue(sw.text_matches("Would you like to endorse Test Spellwlzard?", window))

    def test_unrelated_text_does_not_match(self):
        self.assertFalse(sw.text_matches("Would you like to endorse Test?", "Defeat Skeletal Pirates in Unicorn Way"))

    def test_a_short_common_word_alone_is_not_enough(self):
        self.assertFalse(sw.text_matches("Close", "Close"))
        self.assertTrue(sw.text_matches("Endorse this wizard", "Endorse"))


class Buttons(unittest.TestCase):
    def test_prefers_close_and_never_accepts(self):
        buttons = [("a", "acceptButton", "Accept"), ("d", "declineButton", "Decline")]
        self.assertEqual(sw.pick_close_button(buttons)[0], "d")
        self.assertIsNone(sw.pick_close_button([("a", "leftButton", "Accept"), ("y", "rightButton", "Yes")]))

    def test_ok_only_when_it_is_the_only_button(self):
        self.assertEqual(sw.pick_close_button([("o", "centerButton", "OK")])[0], "o")
        self.assertIsNone(sw.pick_close_button([("o", "leftButton", "OK"), ("y", "rightButton", "Endorse")]))
        self.assertEqual(sw.pick_close_button([("o", "leftButton", "OK"), ("c", "rightButton", "Cancel")])[0], "c")

    def test_the_membership_wall_is_closed_with_no_thanks_only(self):
        buttons = [("p", "btnAccessPass", "Pay for Area With Crowns"), ("u", "btnSubscribe", "Upgrade"),
                   ("m", "btnSubscribe", "Become a Member"), ("c", "btnBuyCrowns", "Buy Crowns"), ("n", "btnNoThanks", "No Thanks")]
        self.assertEqual(sw.pick_close_button(buttons)[0], "n")
        self.assertIsNone(sw.pick_close_button(buttons[:4]), "with no No Thanks, nothing is pressed")
        self.assertIsNone(sw.pick_close_button([("u", "btnSubscribe", "Upgrade")], preferred="Upgrade"))

    def test_unlabelled_close_button_found_by_name(self):
        self.assertEqual(sw.pick_close_button([("e", "btnEndorse", "Endorse"), ("x", "CloseButton", "")])[0], "x")

    def test_screen_label_is_used_when_it_is_safe(self):
        buttons = [("n", "leftButton", "No"), ("l", "rightButton", "Not Now")]
        self.assertEqual(sw.pick_close_button(buttons, preferred="Not Now")[0], "l")
        self.assertEqual(sw.pick_close_button(buttons, preferred="Yes")[0], "l", "an unsafe label falls back to the usual order")


def endorse_ui():
    close = FakeWindow("CloseButton")
    endorse = FakeWindow("EndorseButton", "Endorse")
    panel = FakeWindow("EndorsementWindow", children=[
        FakeWindow("Layout", children=[FakeWindow("txtMessage", "<center>Endorse a wizard you played with!</center>")]),
        endorse, close])
    hud = FakeWindow("WorldView", children=[FakeWindow("chat", "Wizard: hello"), panel])
    return FakeWindow("root", children=[hud]), close, endorse


class Popups(unittest.TestCase):
    def test_finds_the_panel_that_shows_the_text_and_presses_close(self):
        root, close, _ = endorse_ui()
        client, events = FakeClient(root), []
        report = {"popup": {"id": "p1", "kind": "endorse", "text": "Endorse a wizard you played with!"}}
        pressed = run(sw.handle_popup(client, report, sw.Watch(), lambda kind, **d: events.append(kind), lambda t: None, now=100))
        self.assertEqual(client.mouse_handler.clicked, [close])
        self.assertEqual(pressed, "CloseButton")
        self.assertIn("screen_popup_closed", events)

    def test_hidden_panels_are_skipped(self):
        root, _, _ = endorse_ui()
        root._children[0]._children[1]._visible = False
        self.assertIsNone(run(sw.find_popup(root, "Endorse a wizard you played with!")))

    def test_does_not_climb_into_the_hud(self):
        buttons = [FakeWindow(f"btn{i}Button", f"Thing {i}") for i in range(20)]
        text = FakeWindow("label", "Endorse a wizard you played with!")
        root = FakeWindow("root", children=[FakeWindow("WorldView", children=[FakeWindow("box", children=[text])] + buttons)])
        self.assertIsNone(run(sw.find_popup(root, "Endorse a wizard you played with!")))

    def test_retries_then_gives_up_and_tells_the_user(self):
        client, notes = FakeClient(FakeWindow("root")), []
        watch = sw.Watch()
        report = {"popup": {"id": "p2", "kind": "friend", "text": "Someone wants to be your friend"}}
        for t in (0, 1, 5, 10, 15, 20):
            run(sw.handle_popup(client, report, watch, lambda kind, **d: None, notes.append, now=t))
        self.assertEqual(watch.popup_attempts, sw.POPUP_ATTEMPTS)
        self.assertEqual(len(notes), 1)

    def test_disconnect_box_notifies_then_closes_after_lingering(self):
        ok = FakeWindow("okButton", "OK")
        box = FakeWindow("MessageBoxModalWindow", children=[FakeWindow("txt", "You have been disconnected"), ok])
        client, events, notes = FakeClient(FakeWindow("root", children=[box])), [], []
        report = {"popup": {"id": "p3", "kind": "disconnected", "text": "You have been disconnected"}}
        watch = sw.Watch()
        run(sw.handle_popup(client, report, watch, lambda kind, **d: events.append(kind), notes.append, now=1))
        self.assertEqual(client.mouse_handler.clicked, [], "generic boxes wait in case the engine owns them")
        self.assertEqual(events, ["screen_popup_seen"])
        self.assertEqual(len(notes), 1)
        run(sw.handle_popup(client, report, watch, lambda kind, **d: events.append(kind), notes.append, now=1 + sw.LINGER_SECONDS))
        self.assertEqual(client.mouse_handler.clicked, [ok])
        self.assertEqual(events, ["screen_popup_seen", "screen_popup_closed"])
        self.assertEqual(len(notes), 1)

    def test_reported_box_is_closed_with_ok_and_the_user_told(self):
        ok = FakeWindow("okButton", "OK")
        box = FakeWindow("MessageBoxModalWindow", children=[FakeWindow("txt", "YOU HAVE BEEN REPORTED!"), ok])
        client, notes = FakeClient(FakeWindow("root", children=[box])), []
        report = {"popup": {"id": "r", "kind": "reported", "text": "YOU HAVE BEEN REPORTED!", "button": "OK"}}
        watch = sw.Watch()
        for t in (1, 10, 20):
            run(sw.handle_popup(client, report, watch, lambda kind, **d: None, notes.append, now=t))
        self.assertEqual(client.mouse_handler.clicked, [ok])
        self.assertEqual(len(notes), 1)
        self.assertIn("reported", notes[0])

    def test_friend_request_is_not_a_quest_box(self):
        no = FakeWindow("noButton", "No")
        box = FakeWindow("MessageBoxModalWindow", children=[FakeWindow("txt", "New friend request from Lily Stormcaller"),
                                                            FakeWindow("yesButton", "Yes"), no])
        client = FakeClient(FakeWindow("root", children=[box]))
        report = {"popup": {"id": "f", "kind": "friend", "text": "New friend request from Lily Stormcaller"}}
        run(sw.handle_popup(client, report, sw.Watch(), lambda kind, **d: None, lambda t: None, now=0))
        self.assertEqual(client.mouse_handler.clicked, [no])

    def test_the_same_box_is_closed_again_on_every_new_sighting(self):
        close = FakeWindow("closeButton", "Close")
        box = FakeWindow("EndorsePanel", children=[FakeWindow("txt", "Endorse a wizard you played with!"), close])
        client = FakeClient(FakeWindow("root", children=[box]))
        report = {"popup": {"id": "e", "kind": "endorse", "text": "Endorse a wizard you played with!"}}
        watch, t = sw.Watch(), 0
        for _ in range(sw.POPUP_ATTEMPTS + 2):  # one press per Team Up, the box gone in between
            run(sw.handle_popup(client, report, watch, lambda kind, **d: None, lambda n: None, now=t))
            run(sw.handle_popup(client, {"popup": None}, watch, lambda kind, **d: None, lambda n: None, now=t + 1))
            t += 60
        self.assertEqual(len(client.mouse_handler.clicked), sw.POPUP_ATTEMPTS + 2)

    def test_a_quest_box_with_only_ok_gets_its_ok(self):
        # The user, 2026-11-26: a box whose only button is OK gets OK, even about a quest.
        ok = FakeWindow("okButton", "OK")
        box = FakeWindow("MessageBoxModalWindow", children=[FakeWindow("txt", "New Quest: Colossal Trouble"), ok])
        client = FakeClient(FakeWindow("root", children=[box]))
        report = {"popup": {"id": "q", "kind": "modal", "text": "New Quest: Colossal Trouble"}}
        watch = sw.Watch()
        for t in (0, 20):
            run(sw.handle_popup(client, report, watch, lambda kind, **d: None, lambda t: None, now=t))
        self.assertEqual(client.mouse_handler.clicked, [ok])

    def test_a_quest_offer_gets_accept(self):
        # The user, 2026-11-26: "it should just hit accept", "accept every quest it can".
        accept, decline = FakeWindow("btnAccept", "Accept"), FakeWindow("btnDecline", "Decline")
        box = FakeWindow("MessageBoxModalWindow", children=[
            FakeWindow("txt", "Would you like to take the quest Colossal Trouble?"), accept, decline])
        client, events = FakeClient(FakeWindow("root", children=[box])), []
        report = {"popup": {"id": "o", "kind": "modal", "text": "Would you like to take the quest Colossal Trouble?"}}
        watch = sw.Watch()
        for t in (0, 20):
            run(sw.handle_popup(client, report, watch, lambda kind, **d: events.append(d.get("rule")), lambda t: None, now=t))
        self.assertEqual(client.mouse_handler.clicked, [accept])
        self.assertIn("quest_offer", events)

    def test_other_quest_boxes_are_left_alone(self):
        abandon, keep = FakeWindow("leftButton", "Abandon"), FakeWindow("rightButton", "Keep")
        box = FakeWindow("MessageBoxModalWindow", children=[FakeWindow("txt", "Abandon the quest Colossal Trouble?"),
                                                            abandon, keep])
        client = FakeClient(FakeWindow("root", children=[box]))
        report = {"popup": {"id": "a", "kind": "modal", "text": "Abandon the quest Colossal Trouble?"}}
        watch = sw.Watch()
        for t in (0, 20, 40):
            run(sw.handle_popup(client, report, watch, lambda kind, **d: None, lambda t: None, now=t))
        self.assertEqual(client.mouse_handler.clicked, [])

    def test_a_quest_box_that_wants_crowns_is_never_accepted(self):
        accept, cancel = FakeWindow("btnAccept", "Accept"), FakeWindow("btnCancel", "Cancel")
        text = "Unlock this quest for 250 Crowns?"
        box = FakeWindow("MessageBoxModalWindow", children=[FakeWindow("txt", text), accept, cancel])
        client = FakeClient(FakeWindow("root", children=[box]))
        report = {"popup": {"id": "c", "kind": "modal", "text": text}}
        watch = sw.Watch()
        for t in (0, 20):
            run(sw.handle_popup(client, report, watch, lambda kind, **d: None, lambda t: None, now=t))
        self.assertNotIn(accept, client.mouse_handler.clicked)

    def test_team_up_windows_are_left_alone(self):
        cancel = FakeWindow("cancelButton", "Cancel")
        box = FakeWindow("TeamUpWindow", children=[FakeWindow("txt", "Team Up: waiting for wizards 2/4"), cancel])
        client = FakeClient(FakeWindow("root", children=[box]))
        report = {"popup": {"id": "t", "kind": "modal", "text": "Team Up: waiting for wizards 2/4"}}
        watch = sw.Watch()
        for t in (0, 20, 40):
            run(sw.handle_popup(client, report, watch, lambda kind, **d: None, lambda t: None, now=t))
        self.assertEqual(client.mouse_handler.clicked, [])

    def test_modal_never_gets_yes(self):
        yes, no = FakeWindow("yesButton", "Yes"), FakeWindow("noButton", "No")
        box = FakeWindow("MessageBoxModalWindow", children=[FakeWindow("txt", "Are you sure?"), yes, no])
        client = FakeClient(FakeWindow("root", children=[box]))
        report = {"popup": {"id": "m", "kind": "modal", "text": "Are you sure?"}}
        run(sw.handle_popup(client, report, sw.Watch(), lambda kind, **d: None, lambda t: None, now=100))
        run(sw.handle_popup(client, report, sw.Watch(), lambda kind, **d: None, lambda t: None, now=100))
        watch = sw.Watch()
        for t in (0, sw.LINGER_SECONDS):
            run(sw.handle_popup(client, report, watch, lambda kind, **d: None, lambda t: None, now=t))
        self.assertEqual(client.mouse_handler.clicked, [no])


class Reconnect(unittest.TestCase):
    def test_zone_not_found_box_gets_reconnect_not_quit(self):
        reconnect = FakeWindow("centerButton", "Reconnect")
        quit_ = FakeWindow("rightButton", "Quit")
        box = FakeWindow("MessageBoxModalWindow", children=[
            FakeWindow("txt", "Unable to find your zone on server (connect too long?)"), reconnect, quit_])
        client = FakeClient(FakeWindow("root", children=[box]))
        report = {"popup": {"id": "z", "kind": "reconnect", "text": "Unable to find your zone on server (connect too long?)"}}
        run(sw.handle_popup(client, report, sw.Watch(), lambda kind, **d: None, lambda t: None, now=1))
        self.assertEqual(client.mouse_handler.clicked, [reconnect])


class Freeze(unittest.TestCase):
    def test_still_screen_with_engine_progress_is_not_a_freeze(self):
        watch = sw.Watch()
        self.assertEqual(watch.freeze_verdict({"frozenSeconds": 90}, 5, True), "static_but_moving")
        self.assertIsNone(watch.freeze_verdict({"frozenSeconds": 200}, 5, True))

    def test_notice_then_restart_only_when_allowed(self):
        watch = sw.Watch()
        self.assertIsNone(watch.freeze_verdict({"frozenSeconds": 30}, 30, True))
        self.assertEqual(watch.freeze_verdict({"frozenSeconds": 70}, 70, True), "notice")
        self.assertIsNone(watch.freeze_verdict({"frozenSeconds": 120}, 120, True))
        self.assertEqual(watch.freeze_verdict({"frozenSeconds": 190}, 190, True), "restart")
        self.assertIsNone(watch.freeze_verdict({"frozenSeconds": 400}, 400, True))
        other = sw.Watch()
        other.freeze_verdict({"frozenSeconds": 70}, 70, False)
        self.assertIsNone(other.freeze_verdict({"frozenSeconds": 400}, 400, False))

    def test_a_moving_screen_resets_the_episode(self):
        watch = sw.Watch()
        watch.freeze_verdict({"frozenSeconds": 70}, 70, False)
        watch.freeze_verdict({"frozenSeconds": 0}, 0, False)
        self.assertEqual(watch.freeze_verdict({"frozenSeconds": 70}, 70, False), "notice")


class Report(unittest.TestCase):
    def test_stale_or_broken_reports_are_ignored(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "watchdog.json")
            self.assertIsNone(sw.read_report(path))
            with open(path, "w") as f:
                json.dump({"updated": 1000, "frozenSeconds": 5}, f)
            self.assertEqual(sw.read_report(path, now=1005)["frozenSeconds"], 5)
            self.assertIsNone(sw.read_report(path, now=1100))
            with open(path, "w") as f:
                f.write("{half")
            self.assertIsNone(sw.read_report(path, now=1001))


class CrashBox(unittest.TestCase):
    def test_only_the_games_crash_box(self):
        self.assertTrue(sw.is_crash_box("Program Error", ["The program WizardGraphicalClient.exe has encountered a serious problem"]))
        self.assertFalse(sw.is_crash_box("Program Error", ["The program notepad.exe has encountered a serious problem"]))
        self.assertFalse(sw.is_crash_box("Wizard101", ["WizardGraphicalClient.exe"]))


if __name__ == "__main__":
    unittest.main()
