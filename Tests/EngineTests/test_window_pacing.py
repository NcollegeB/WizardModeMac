"""How often the engine looks at the windows over the world, and how often afresh (menu_left_open).

On 2026-11-29 (00:52-00:58Z), stalled on a photo quest he could not do, the engine read every
window afresh at every look: each took 31 s, held the event loop, and the next began a few
seconds later, ten times over.

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import unittest
from unittest import mock

import fakes


class Pacing(fakes.EngineTestCase):
    def setUp(self):
        super().setUp()
        engine = self.engine
        self.clock = [10_000.0]
        self.looks = []   # whether each look started with an empty cache (a fresh read)
        self.look_takes = 0.0

        async def look(_root, cache):
            self.looks.append(not cache)
            self.clock[0] += self.look_takes
            cache["WorldView/menu"] = ("WorldView/menu", {"name": "menu", "children": []},
                                       engine.window_policy.read_tree({"name": "menu", "children": []}, "WorldView/menu"))
            return list(cache.values())

        async def yes(*_a, **_k):
            return True

        async def no(*_a, **_k):
            return False

        async def nothing(*_a, **_k):
            return None

        for target, name, value in ((engine.window_sweep, "look", look), (engine, "is_free", yes),
                                    (engine, "is_visible_by_path", no), (engine, "shop_window_exit", nothing),
                                    (engine, "ensure_window_owners", lambda _c: None),
                                    (engine.time, "time", lambda: self.clock[0])):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        engine.sweep_cache.clear()
        self.addCleanup(engine.sweep_cache.clear)
        self.idle = 0.0
        patcher = mock.patch.object(engine, "idle_seconds", lambda: self.idle)
        patcher.start()
        self.addCleanup(patcher.stop)

    def look_for(self, seconds, step=1.0):
        client = self.client(root_window=object())
        end = self.clock[0] + seconds
        while self.clock[0] < end:
            self.run_async(self.engine.menu_left_open(client))
            self.clock[0] += step

    def test_while_he_makes_progress_a_look_every_15_s_from_the_cache(self):
        self.look_for(60)
        self.assertEqual(len(self.looks), 4)
        self.assertEqual(self.looks[1:], [False, False, False], "nothing is read again while he moves on")

    def test_while_stuck_a_fresh_read_at_most_once_a_minute(self):
        self.idle = 300.0
        self.look_for(180)
        fresh = [is_fresh for is_fresh in self.looks if is_fresh]
        self.assertEqual(len(fresh), 3, "a fresh read every 60 s, not at every look")
        self.assertEqual(len(self.looks), 36, "a look from the cache every 5 s in between")

    def test_before_closing_anything_the_windows_are_read_afresh_at_once(self):
        self.idle = 300.0
        self.look_for(1)
        self.looks.clear()

        async def exit_menus(*_a, **_k):
            return None

        with mock.patch.object(self.engine, "exit_menus", exit_menus):
            self.run_async(self.engine.close_open_windows(self.client(root_window=object())))
        self.assertEqual(self.looks[:1], [True], "the first look is from nothing cached")
        self.assertEqual(self.looks.count(True), 1, "one fresh read: the tutorial step starts from it (2026-11-29)")

    def test_a_slow_look_is_logged(self):
        self.idle = 300.0
        self.look_takes = 8.0
        self.look_for(1)
        slow = self.events("window_sweep_slow")
        self.assertEqual(len(slow), 1)
        self.assertEqual(slow[0]["seconds"], 8.0)
        self.assertTrue(slow[0]["fresh"])
        self.assertEqual(slow[0]["biggest"], [[0, "WorldView/menu"]])


if __name__ == "__main__":
    unittest.main()
