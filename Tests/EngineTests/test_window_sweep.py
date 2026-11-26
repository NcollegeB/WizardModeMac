"""Offline tests for Engine/window_sweep.py.

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import asyncio
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import window_sweep as ws  # noqa: E402


class Buttons(unittest.TestCase):
    def test_close_buttons_by_name(self):
        for name in ("Close_Button", "ExitButton", "btnExit", "cancelButton", "btnNoThanks", "exit", "btnFriendListClose"):
            self.assertEqual(ws.choose_button([(name, "")]), 0, name)

    def test_close_buttons_by_label(self):
        self.assertEqual(ws.choose_button([("Button1", "Sell"), ("Button2", "Cancel")]), 1)
        self.assertEqual(ws.choose_button([("btnA", "No Thanks")]), 0)
        self.assertEqual(ws.choose_button([("btnA", "X")]), 0)

    def test_never_buys_sells_or_accepts(self):
        for name, label in (("btnSell", "Sell"), ("btnSellAll", ""), ("btnBuy", "Buy"), ("btnAccept", "Accept"),
                            ("btnBuyCrowns", "Close"), ("btnConfirm", "Exit"), ("btnUpgrade", "Upgrade"),
                            ("Button", "Yes"), ("btnPlay", "Play"), ("btnQuit", "Quit")):
            self.assertIsNone(ws.choose_button([(name, label)]), (name, label))

    def test_ok_only_when_it_is_the_only_button(self):
        self.assertEqual(ws.choose_button([("btnOk", "OK")]), 0)
        self.assertIsNone(ws.choose_button([("btnOk", "OK"), ("btnSell", "Sell")]))
        self.assertEqual(ws.choose_button([("btnOk", "OK"), ("btnCancel", "")]), 1)

    def test_name_beats_label(self):
        self.assertEqual(ws.choose_button([("Button", "Done"), ("Close_Button", "")]), 1)

    def test_nothing_close_like(self):
        self.assertIsNone(ws.choose_button([("Button1", "Equipment"), ("Button2", "Spells")]))


class Skips(unittest.TestCase):
    def test_quest_boxes_stay(self):
        self.assertTrue(ws.skip_window("NewQuestWindow", []))
        self.assertTrue(ws.skip_window("", ["New Quest!", "Collect 3 cogs"]))
        self.assertTrue(ws.skip_window("QuestHelperHud", []))

    def test_owned_windows_stay(self):
        for name in ("windowHUD", "wndDialogMain", "NPCServicesWin", "TeamUpWindow", "PayToPlay", "DuelWindow"):
            self.assertTrue(ws.skip_window(name, []), name)
        self.assertTrue(ws.skip_window("", ["Pay by Zone OR upgrade to a Membership!"]))

    def test_shops_and_menus_go(self):
        self.assertFalse(ws.skip_window("shopGUI", ["Sell", "Buy", "Gold: 120"]))
        self.assertFalse(ws.skip_window("DeckConfiguration", ["Settings"]))
        self.assertFalse(ws.skip_window("", ["Are you sure?"]))


class Tracking(unittest.TestCase):
    def test_durations_and_forgetting(self):
        t = ws.Tracker()
        self.assertEqual(t.seen({"a"}, now=100), {"a": 0})
        self.assertEqual(t.seen({"a", "b"}, now=130), {"a": 30, "b": 0})
        self.assertEqual(t.seen({"b"}, now=140), {"b": 10})
        self.assertEqual(t.seen({"a"}, now=150), {"a": 0})

    def test_three_presses_then_left_alone_for_an_hour(self):
        t = ws.Tracker()
        t.seen({"a"}, now=0)
        for n in range(ws.ATTEMPTS_PER_WINDOW):
            self.assertTrue(t.may_press("a", now=n))
            last = t.press("a", now=n)
        self.assertTrue(last)
        self.assertFalse(t.may_press("a", now=100))
        t.seen(set(), now=200)  # it closed after all, then opened again
        t.seen({"a"}, now=300)
        self.assertFalse(t.may_press("a", now=300))
        self.assertTrue(t.may_press("a", now=ws.GIVE_UP_SECONDS + 10))


class FakeWindow:
    def __init__(self, name, children=(), text="", visible=True):
        self._name, self._children, self._text, self._visible = name, list(children), text, visible

    async def name(self):
        return self._name

    async def is_visible(self):
        return self._visible

    async def children(self):
        return self._children

    async def maybe_text(self):
        return self._text


class Scan(unittest.TestCase):
    def test_finds_the_sell_page_and_its_exit(self):
        sell = FakeWindow("shopGUI", [FakeWindow("sellWindow", [FakeWindow("btnSell", text="Sell"),
                                                                FakeWindow("exit", text="")])])
        hud = FakeWindow("windowHUD", [FakeWindow("btnClose")])
        quest = FakeWindow("", [FakeWindow("txt", text="New Quest!"), FakeWindow("btnClose")])
        hidden = FakeWindow("Hidden", [FakeWindow("btnClose")], visible=False)
        root = FakeWindow("root", [FakeWindow("WorldView", [sell, hud, quest, hidden]),
                                   FakeWindow("MessageBoxModalWindow", [FakeWindow("btnOk", text="OK")])])
        found = asyncio.run(ws.open_windows(root))
        self.assertEqual([f["key"] for f in found], ["WorldView/shopGUI", "MessageBoxModalWindow"])
        self.assertEqual(found[0]["button"][1], "exit")
        self.assertEqual(found[1]["button"][1], "btnOk")


if __name__ == "__main__":
    unittest.main()
