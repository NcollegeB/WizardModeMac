"""Offline tests for the parts of Engine/deck_adapter.py that need no game.

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import deck_adapter  # noqa: E402


class Vectors(unittest.TestCase):
    def test_entries_are_spaced_by_their_size(self):
        # The live spell list on 2026-11-24: six entries of 0x78 bytes.
        self.assertEqual(deck_adapter.entry_addresses(0x3E452850, 0x3E452B20, 0x78),
                         [0x3E452850 + i * 0x78 for i in range(6)])
        # The live deck: fourteen entries of 0x28 bytes up to the used end, not the reserved end.
        self.assertEqual(len(deck_adapter.entry_addresses(0x2ABE15F0, 0x2ABE1820, 0x28)), 14)

    def test_pointers_that_make_no_sense_give_no_entries(self):
        self.assertEqual(deck_adapter.entry_addresses(0, 0, 0x78), [])
        self.assertEqual(deck_adapter.entry_addresses(0, 0x1000, 0x78), [])
        self.assertEqual(deck_adapter.entry_addresses(0x2000, 0x1000, 0x78), [])
        self.assertEqual(deck_adapter.entry_addresses(0x1000, 0x1001, 0x78), [], "not a whole number of entries")
        self.assertEqual(deck_adapter.entry_addresses(0x1000, 0x1000 + 0x78 * 100000, 0x78), [], "far too many")
        self.assertEqual(deck_adapter.entry_addresses(0x1000, 0x1000, 0x78), [], "an empty list")


class Layouts(unittest.IsolatedAsyncioTestCase):
    async def test_the_layout_whose_first_entry_shows_a_spell_is_chosen(self):
        async def newer(layout):
            if layout["shift"] == 0:
                raise MemoryError("nothing readable where the pinned layout expects the list")
            return layout["shift"] == 0x80

        chosen = await deck_adapter.choose_layout(newer)
        self.assertEqual((chosen["shift"], chosen["spell_entry"], chosen["enabled"], chosen["exact_end"]), (0x80, 0x78, 0x70, True))

    async def test_the_pinned_layout_wins_where_it_fits(self):
        async def pinned(layout):
            return True

        self.assertEqual((await deck_adapter.choose_layout(pinned))["shift"], 0)

    async def test_an_unknown_build_gives_no_layout(self):
        async def neither(layout):
            return False

        self.assertIsNone(await deck_adapter.choose_layout(neither))

    def test_nothing_is_detected_until_the_page_has_been_read(self):
        self.assertIsNone(deck_adapter.state["layout"])
        self.assertFalse(deck_adapter.state["installed"], "importing the module patches nothing")


if __name__ == "__main__":
    unittest.main()
