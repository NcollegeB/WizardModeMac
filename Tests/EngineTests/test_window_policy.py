"""Offline tests for Engine/window_policy.py. Run: python3 -m unittest discover -s Tests/EngineTests

Every file in fixtures/windows is one window the game has shown (or the engine has to expect),
with what must happen to it. Each becomes its own test below (FixtureTests.test_<file name>).
"""
import ast
import glob
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ENGINE = os.path.join(HERE, "..", "..", "Engine")
sys.path.insert(0, ENGINE)
import window_policy as wp  # noqa: E402

FIXTURES = os.path.join(HERE, "fixtures", "windows")


def load(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def decide_fixture(fixture):
    context = fixture.get("context") or {}
    window = wp.read_tree(fixture["tree"])
    owners, now = None, 1000.0
    if context.get("owner"):
        owners = wp.Owners()
        owner = context["owner"]
        owners.hold(owner["name"], kinds=owner.get("kinds", wp.OPENED_ON_PURPOSE), now=now)
    return window, wp.decide(window, now=now, first_seen=now - context.get("seconds_up", 0),
                             idle=context.get("idle", 0), owners=owners, popup=context.get("popup", False))


class FixtureTests(unittest.TestCase):
    """One test per fixture file (added below)."""


def _fixture_test(path):
    def test(self):
        fixture = load(path)
        window, decision = decide_fixture(fixture)
        expect = fixture["expect"]
        self.assertEqual(decision.kind, expect["kind"], fixture["name"])
        self.assertEqual(decision.action, expect["action"], fixture["name"])
        self.assertEqual(decision.rule, expect["rule"], fixture["name"])
        if expect["action"] == wp.PRESS:
            self.assertEqual(window.buttons[decision.button][0], expect["button"], fixture["name"])
            name, label = window.buttons[decision.button]
            allow = wp.QUEST_OFFER_MAY_PRESS if decision.rule == "quest_offer" else ()
            self.assertFalse(wp.never_press(name, label, allow=allow), fixture["name"])
    return test


for _path in sorted(glob.glob(os.path.join(FIXTURES, "*.json"))):
    _name = "test_" + os.path.splitext(os.path.basename(_path))[0].replace("-", "_")
    setattr(FixtureTests, _name, _fixture_test(_path))


class Fixtures(unittest.TestCase):
    def test_every_fixture_is_complete(self):
        paths = glob.glob(os.path.join(FIXTURES, "*.json"))
        self.assertGreater(len(paths), 20)
        for path in paths:
            fixture = load(path)
            for key in ("name", "seen", "source", "tree", "expect"):
                self.assertIn(key, fixture, path)
            self.assertIn(fixture["expect"]["action"], (wp.LEAVE, wp.PRESS, wp.WAIT), path)
            if fixture["expect"]["action"] == wp.PRESS:
                self.assertIn("button", fixture["expect"], path)

    def test_no_quest_box_is_closed(self):
        # The live check's bar: a quest box gets Accept or a lone OK, never a close button.
        for path in glob.glob(os.path.join(FIXTURES, "*.json")):
            fixture = load(path)
            window, decision = decide_fixture(fixture)
            if decision.kind == wp.QUEST and decision.action == wp.PRESS:
                self.assertIn(decision.rule, ("quest_offer", "ok_only"), path)


class OneNeverList(unittest.TestCase):
    """No module but window_policy keeps its own list of buttons never to press (its words are
    phrases.py's, the one table of the game's English)."""

    WORDS = {"buy", "sell", "subscribe", "accept", "purchase", "upgrade"}

    def test_no_other_never_list(self):
        offenders = []
        for path in sorted(glob.glob(os.path.join(ENGINE, "*.py"))):
            if os.path.basename(path) in ("window_policy.py", "phrases.py"):
                continue
            with open(path, encoding="utf-8") as f:
                tree = ast.parse(f.read(), path)
            for node in ast.walk(tree):
                if isinstance(node, ast.Assign) and isinstance(node.value, (ast.Tuple, ast.List, ast.Set)):
                    strings = {e.value.lower() for e in node.value.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)}
                    for target in node.targets:
                        if isinstance(target, ast.Name) and "NEVER" in target.id and strings & self.WORDS:
                            offenders.append(f"{os.path.basename(path)}:{node.lineno} {target.id}")
                if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
                    strings = {e.value.lower() for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)}
                    if len(strings & self.WORDS) >= 2:
                        offenders.append(f"{os.path.basename(path)}:{node.lineno} {sorted(strings & self.WORDS)}")
        self.assertEqual(offenders, [], "keep never-press words in window_policy.NEVER_PRESS (phrases.py) only")


class Never(unittest.TestCase):
    def test_money_membership_and_leaving_are_never_pressed(self):
        for name, label in (("btnSell", "Sell"), ("btnSellAll", ""), ("btnBuy", "Buy"), ("btnBuyCrowns", "Close"),
                            ("btnSubscribe", ""), ("Button", "Subscribe"), ("btnUpgrade", "Upgrade"),
                            ("btnAccessPass", "Pay for Area With Crowns"), ("btnRentAccessPass", ""),
                            ("rightButton", "Become a Member"), ("leftButton", "Unlock"), ("btnQuit", "Quit"),
                            ("btnPlay", "Play"), ("teleportButton", ""), ("btnDelete", ""), ("Button", "Log Out")):
            self.assertTrue(wp.never_press(name, label), (name, label))

    def test_agreeing_is_never_pressed(self):
        for name, label in (("btnAccept", "Accept"), ("leftButton", "Yes"), ("btnConfirm", "Exit"),
                            ("Button", "Join Group"), ("Button", "Add Friend"), ("EndorseButton", "Endorse")):
            self.assertTrue(wp.never_press(name, label), (name, label))

    def test_only_a_quest_offer_may_lift_accept_and_nothing_else(self):
        self.assertFalse(wp.never_press("btnAccept", "Accept", allow=wp.QUEST_OFFER_MAY_PRESS))
        self.assertTrue(wp.never_press("btnBuy", "Buy", allow=("buy",)), "only words of QUEST_OFFER_MAY_PRESS lift")
        self.assertTrue(wp.never_press("btnAccept", "Buy", allow=wp.QUEST_OFFER_MAY_PRESS))

    def test_closing_words_are_not_forbidden(self):
        for name, label in (("btnNoThanks", "No Thanks"), ("CloseButton", ""), ("rightButton", "No"),
                            ("centerButton", "Reconnect"), ("rightButton", "OK"), ("exit", ""), ("LogoButton", ""),
                            ("DisplayButton", ""), ("btnGoodbye", "Not Now")):
            self.assertFalse(wp.never_press(name, label), (name, label))


class Buttons(unittest.TestCase):
    def test_lone_ok_only(self):
        self.assertEqual(wp.pick_button([("rightButton", "OK")]), 0)
        self.assertEqual(wp.pick_button([("btnOk", "")]), 0)
        self.assertIsNone(wp.pick_button([("leftButton", "OK"), ("rightButton", "Sell")]))
        self.assertEqual(wp.pick_button([("leftButton", "OK"), ("rightButton", "Cancel")]), 1)

    def test_name_then_label_then_unlabelled_name_word(self):
        self.assertEqual(wp.pick_button([("Button", "Done"), ("Close_Button", "")]), 1)
        self.assertEqual(wp.pick_button([("leftButton", "No"), ("rightButton", "Not Now")]), 1)
        self.assertEqual(wp.pick_button([("btnEndorse", "Endorse"), ("noButton", "")]), 1)
        self.assertIsNone(wp.pick_button([("btnNotify", "")]), "a word, not a part: Notify is not No")

    def test_the_screens_label_when_it_is_safe(self):
        buttons = [("leftButton", "No"), ("rightButton", "Not Now")]
        self.assertEqual(wp.pick_button(buttons, preferred="No"), 0)
        self.assertEqual(wp.pick_button(buttons, preferred="Yes"), 1)

    def test_a_quest_offers_accept(self):
        self.assertEqual(wp.accept_button([("btnDecline", "Decline"), ("btnAccept", "Accept")]), 1)
        self.assertEqual(wp.accept_button([("btnAcceptQuest", "")]), 0)
        self.assertIsNone(wp.accept_button([("btnAccept", "Accept and buy")]))


class Kinds(unittest.TestCase):
    def kind(self, name="", texts=(), buttons=()):
        return wp.classify(wp.Window(name=name, texts=tuple(texts), buttons=tuple(buttons)))

    def test_friend_request_is_no_quest(self):
        self.assertEqual(self.kind(texts=["New friend request from a wizard"]), wp.SOCIAL)

    def test_a_player_naming_a_quest_is_still_a_player(self):
        self.assertEqual(self.kind(texts=["A wizard invites you to join their group for the quest Colossal Trouble"]),
                         wp.SOCIAL)
        window = wp.Window(texts=("A wizard invites you to join their group for the quest Colossal Trouble",),
                           buttons=(("btnAccept", "Accept"), ("btnDecline", "Decline")))
        self.assertEqual(wp.decide(window, now=0).button, 1, "declined, never accepted")

    def test_a_duel_quest_is_a_quest_and_a_challenge_is_social(self):
        self.assertEqual(self.kind(texts=["New quest: Duel the Rattlebones"]), wp.QUEST)
        self.assertEqual(self.kind(texts=["A wizard challenges you to a duel"]), wp.SOCIAL)

    def test_the_endorse_panel_after_a_team_up_is_social(self):
        self.assertEqual(self.kind(texts=["Endorse the wizards of your Team Up!"]), wp.SOCIAL)
        self.assertEqual(self.kind(texts=["Would you like to join a Team Up?"]), wp.TEAM_UP)

    def test_wall_words_win_over_quest_words(self):
        text = "To play in Colossus Boulevard for this quest you will need to either Pay by Zone OR upgrade to a Membership!"
        self.assertEqual(self.kind(texts=[text]), wp.WALL)

    def test_screen_and_dialogue(self):
        for name in ("windowHUD", "ChatWindow", "DuelWindow", "QuestHelperHud"):
            self.assertEqual(self.kind(name), wp.SCREEN, name)
        for name in ("wndDialogMain", "NPCServicesWin"):
            self.assertEqual(self.kind(name), wp.DIALOGUE, name)

    def test_menus_and_boxes(self):
        self.assertEqual(self.kind("shopGUI"), wp.SHOP)
        self.assertEqual(self.kind("DeckConfiguration"), wp.SHOP)
        self.assertEqual(self.kind("MessageBoxModalWindow", ["Are you sure?"], [("leftButton", "Yes"), ("rightButton", "No")]),
                         wp.BOX)
        self.assertEqual(self.kind("SomethingNew", ["Hello"], [("btnClose", "")]), wp.UNKNOWN)

    def test_a_window_with_nothing_shown_is_part_of_the_screen(self):
        # 2026-11-26: two layers the client builds itself were recorded as unknown on every run.
        self.assertEqual(wp.classify(wp.read_tree({"name": "SomeLayer"})), wp.SCREEN)
        self.assertEqual(wp.classify(wp.read_tree({"name": "SomeLayer", "children": [{"name": "a", "visible": False}]})),
                         wp.SCREEN)
        # Something to read or to press, and it is a window again.
        self.assertEqual(wp.classify(wp.read_tree({"name": "SomeLayer", "children": [{"name": "art"}]})), wp.UNKNOWN)
        self.assertEqual(wp.classify(wp.read_tree({"name": "SomeLayer", "text": "Hello"})), wp.UNKNOWN)
        # A message box keeps its own rule while its inside is hidden.
        self.assertEqual(wp.classify(wp.read_tree({"name": "MessageBoxModalWindow"})), wp.BOX)

    def test_a_window_known_only_by_name_is_not_taken_for_a_layer(self):
        # The sweep skips the screen's windows by name before reading them (window_sweep._quick_skip):
        # a name alone says nothing about what is inside.
        self.assertEqual(self.kind("SomethingNew"), wp.UNKNOWN)
        self.assertFalse(wp.Window(name="SomethingNew").empty)


class Decisions(unittest.TestCase):
    def test_a_quest_box_asking_for_crowns_is_left(self):
        window = wp.Window(texts=("Unlock this quest for 250 Crowns?",), buttons=(("btnAccept", "Accept"), ("btnCancel", "Cancel")))
        decision = wp.decide(window, now=0)
        self.assertEqual((decision.action, decision.rule), (wp.LEAVE, "quest_box"))

    def test_an_unknown_pop_up_lingers_like_a_box(self):
        window = wp.Window(name="NewPanel", texts=("Something",), buttons=(("btnClose", ""),))
        self.assertEqual(wp.decide(window, now=10, first_seen=5, idle=0, popup=True).action, wp.WAIT)
        self.assertEqual(wp.decide(window, now=30, first_seen=5, idle=0, popup=True).action, wp.PRESS)
        self.assertEqual(wp.decide(window, now=30, first_seen=5, idle=0).action, wp.WAIT, "found by the sweep: idle first")

    def test_wait_says_when_to_look_again(self):
        window = wp.Window(name="shopGUI", buttons=(("exit", ""),))
        decision = wp.decide(window, now=100, idle=10)
        self.assertEqual(decision.until, 100 + wp.SWEEP_IDLE_SECONDS - 10)

    def test_no_rule_is_only_the_window_nobody_answers(self):
        self.assertTrue(wp.no_rule(wp.Decision(wp.LEAVE, wp.UNKNOWN, wp.NO_SAFE_BUTTON)))
        self.assertFalse(wp.no_rule(wp.Decision(wp.LEAVE, wp.QUEST, "quest_box")))
        self.assertFalse(wp.no_rule(wp.Decision(wp.LEAVE, wp.SHOP, "owned", owner="spell training")))


class OwnersTests(unittest.TestCase):
    def test_a_hold_covers_its_kinds_until_released(self):
        owners = wp.Owners()
        owners.hold("quest book", seconds=60, now=0)
        self.assertEqual(owners.owner(wp.INFO, now=10), "quest book")
        self.assertIsNone(owners.owner(wp.SOCIAL, now=10), "invitations are never a feature's own window")
        owners.release("quest book")
        self.assertIsNone(owners.owner(wp.INFO, now=11))

    def test_a_hold_past_its_time_is_let_go_and_reported_once(self):
        owners = wp.Owners()
        owners.hold("deck update", seconds=60, now=0)
        self.assertIsNone(owners.owner(wp.SHOP, now=61))
        self.assertEqual(owners.take_overdue(), [("deck update", 61)])
        self.assertEqual(owners.take_overdue(), [])

    def test_holding_releases_even_on_error(self):
        owners = wp.Owners()
        with self.assertRaises(RuntimeError):
            with owners.holding("quest book"):
                self.assertEqual(owners.owner(wp.INFO), "quest book")
                raise RuntimeError
        self.assertIsNone(owners.owner(wp.INFO))

    def test_a_followed_state_names_its_owner_and_times_out(self):
        state = {"side_task": None}
        owners = wp.Owners()
        owners.follow("side task", lambda: state["side_task"], seconds=600)
        self.assertIsNone(owners.owner(wp.SHOP, now=0))
        state["side_task"] = "spell training"
        self.assertEqual(owners.owner(wp.SHOP, now=1), "spell training")
        self.assertEqual(owners.active(now=1), ["side task"])
        self.assertIsNone(owners.owner(wp.SHOP, now=700))
        self.assertEqual(owners.take_overdue(), [("side task", 699)])
        self.assertIsNone(owners.owner(wp.SHOP, now=710), "spent until the state turns off")
        state["side_task"] = None
        owners.owner(wp.SHOP, now=720)
        state["side_task"] = "deck update"
        self.assertEqual(owners.owner(wp.SHOP, now=730), "deck update")

    def test_a_check_that_fails_holds_nothing(self):
        owners = wp.Owners()
        owners.follow("broken", lambda: 1 / 0)
        self.assertIsNone(owners.owner(wp.SHOP))

    def test_the_player_holds_only_menus(self):
        owners = wp.Owners()
        owners.follow("the player", lambda: True, kinds=(wp.SHOP, wp.REWARD, wp.BOX, wp.UNKNOWN))
        self.assertEqual(owners.owner(wp.SHOP), "the player")
        self.assertIsNone(owners.owner(wp.INFO))


class Records(unittest.TestCase):
    def test_a_window_no_rule_answers_is_recorded_once_after_a_minute(self):
        tracker, decision = wp.Tracker(), wp.Decision(wp.LEAVE, wp.UNKNOWN, wp.NO_SAFE_BUTTON)
        tracker.seen({"w"}, now=0)
        self.assertFalse(tracker.record_due("w", decision, now=30))
        tracker.seen({"w"}, now=61)
        self.assertTrue(tracker.record_due("w", decision, now=61))
        self.assertFalse(tracker.record_due("w", decision, now=120))

    def test_a_window_with_a_rule_is_not_recorded(self):
        tracker = wp.Tracker()
        tracker.seen({"q"}, now=0)
        self.assertFalse(tracker.record_due("q", wp.Decision(wp.LEAVE, wp.QUEST, "quest_box"), now=100))

    def test_the_record_is_a_fixture_without_live_handles(self):
        tree = {"name": "X", "_handle": object(), "children": [{"name": "btnPlay", "text": "<b>Play</b>", "_handle": 1}]}
        window = wp.read_tree(tree, "WorldView/X")
        record = wp.record(window, tree, wp.decide(window, now=0), 75)
        text = json.dumps(record)
        self.assertNotIn("_handle", text)
        self.assertEqual(record["tree"]["children"][0]["text"], "Play")
        self.assertEqual(record["seconds"], 75)


class Trees(unittest.TestCase):
    def test_hidden_windows_and_button_containers(self):
        tree = {"name": "AccessPassOffer", "children": [
            {"name": "exitButtons", "children": [{"name": "btnNoThanks"}, {"name": "btnHidden", "visible": False}]},
            {"name": "TextArea", "children": [{"name": "zoneText", "text": "<center>Premium Zone"}]}]}
        window = wp.read_tree(tree)
        self.assertEqual(window.buttons, (("btnNoThanks", ""),))
        self.assertEqual(window.texts, ("Premium Zone",))
        self.assertIn("exitButtons", window.names)


if __name__ == "__main__":
    unittest.main()
