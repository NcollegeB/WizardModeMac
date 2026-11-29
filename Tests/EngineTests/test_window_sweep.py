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


class Reading(unittest.TestCase):
    def test_a_snapshot_is_a_fixture_tree(self):
        box = FakeWindow("MessageBoxModalWindow", [FakeWindow("messageBoxBG", [
            FakeWindow("CaptionText", text="<center>There are no available quests in this world.</center>"),
            FakeWindow("leftButton", text="Yes", visible=False), FakeWindow("rightButton", text="OK")])])
        tree = asyncio.run(ws.snapshot(box))
        window = ws.policy.read_tree(tree, "MessageBoxModalWindow")
        self.assertEqual(window.texts, ("There are no available quests in this world.",))
        self.assertEqual(window.buttons, (("rightButton", "OK"),))
        self.assertEqual(ws.policy.decide(window, now=0).rule, "ok_only")

    def test_a_label_that_reads_as_stray_symbols_counts_as_none(self):
        # wizwalker's maybe_text follows a pointer that a short label does not use.
        button = FakeWindow("rightButton", text="\u4e2d\x01")
        self.assertEqual(asyncio.run(ws.read_text(button)), "")
        self.assertEqual(asyncio.run(ws.read_text(FakeWindow("CaptionText", text="Caf\u00e9 open"))), "Caf\u00e9 open")

    def test_a_look_reads_each_window_once_until_the_cache_is_cleared(self):
        reads = []

        class Counting(FakeWindow):
            async def children(self):
                reads.append(self._name)
                return self._children

        shop = Counting("shopGUI", [FakeWindow("exit")])
        root = FakeWindow("root", [FakeWindow("WorldView", [shop])])
        cache = {}
        asyncio.run(ws.look(root, cache))
        asyncio.run(ws.look(root, cache))
        self.assertEqual(reads.count("shopGUI"), 1)
        cache.clear()
        found = asyncio.run(ws.look(root, cache))
        self.assertEqual(reads.count("shopGUI"), 2)
        self.assertEqual([key for key, _tree, _window in found], ["WorldView/shopGUI"])

    def test_a_look_lets_the_other_loops_run(self):
        # 2026-11-29 00:52-00:58Z: a fresh look at every window held the engine for 31 s at a
        # time, and combat, dialogue and the stall watch waited for it.
        many = [FakeWindow(f"menu{i}", [FakeWindow(f"txt{j}", text="words") for j in range(30)]) for i in range(5)]
        root = FakeWindow("root", [FakeWindow("WorldView", many)])
        ticks = []

        async def other_loop():
            while True:
                ticks.append(1)
                await asyncio.sleep(0)

        async def both():
            beside = asyncio.ensure_future(other_loop())
            found = await ws.look(root, {})
            beside.cancel()
            return found

        found = asyncio.run(both())
        self.assertEqual(len(found), 5)
        self.assertGreaterEqual(len(ticks), 5 * 30 // ws.YIELD_EVERY, "the other loop ran while the windows were read")

    def test_tree_size_counts_what_was_read(self):
        tree = asyncio.run(ws.snapshot(FakeWindow("menu", [FakeWindow("a", [FakeWindow("b")]), FakeWindow("c")])))
        self.assertEqual(ws.tree_size(tree), 3)

    def test_open_windows_names_the_kind(self):
        root = FakeWindow("root", [FakeWindow("WorldView", [FakeWindow("shopGUI", [FakeWindow("exit")])])])
        self.assertEqual(asyncio.run(ws.open_windows(root))[0]["kind"], "shop")


if __name__ == "__main__":
    unittest.main()
