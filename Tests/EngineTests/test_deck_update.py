"""Offline tests for Engine/deck_update.py with a stand-in for the game.

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import copy
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import deck_chooser as chooser  # noqa: E402
import deck_update  # noqa: E402
from test_deck_chooser import death_wizard  # noqa: E402


class World:
    """A wizard, his spells, and a deck that holds `capacity` cards."""

    def __init__(self, in_deck=None, capacity=7, copies=4):
        self.cards = {card.name: card for card in death_wizard(copies=copies, in_deck=in_deck or {})}
        self.capacity = capacity
        self.free = True
        self.scene = False         # a cinematic, conversation or popup is on (free can still be True between lines)
        self.page = False
        self.mob_near = False
        self.level = 12
        self.school = "Death"
        self.ids = [11, 22, 33]
        self.opens = 0
        self.clicks = 0
        self.open_fails = False
        self.message_box = False   # a box on screen: the game ignores the key that opens the spellbook
        self.stuck = False
        self.duel_after_clicks = None
        self.stale_lists = False   # the page keeps showing old counts until it is reopened
        self.shown = None

    def deck(self):
        return {name: card.current_copies for name, card in self.cards.items() if card.current_copies}

    def size(self):
        return sum(card.current_copies for card in self.cards.values())

    def click(self):
        self.clicks += 1
        if self.duel_after_clicks is not None and self.clicks >= self.duel_after_clicks:
            self.free = False


class FakeGame:
    def __init__(self, world):
        self.world = world
        self.ours = False

    async def is_free(self):
        return self.world.free

    async def idle_in_world(self):
        return await self.is_free() and not self.world.scene

    async def page_open(self):
        return self.world.page

    async def level(self):
        return self.world.level

    async def school(self):
        return self.world.school

    async def spellbook_ids(self):
        return None if self.world.ids is None else list(self.world.ids)

    async def mobs_near(self, distance):
        return self.world.mob_near

    async def open_page(self):
        if self.world.page:
            raise deck_update.Interrupted("the spellbook is already open")
        self.ours = True
        if self.world.message_box:
            raise deck_update.Interrupted("the spellbook did not open while a message box is on screen")
        if self.world.open_fails:
            raise deck_update.DeckError("the deck page could not be read")
        self.world.page = True
        self.world.opens += 1
        self.world.shown = copy.deepcopy(self.world.cards)

    async def close_page(self):
        if not self.ours:
            return True
        if self.world.stuck:
            return False
        self.world.page = False
        self.ours = False
        return True

    async def refresh(self):
        if not await self.close_page():
            raise deck_update.DeckError("the spellbook would not close")
        await self.open_page()

    async def read_cards(self):
        assert self.world.page, "read with the deck page closed"
        source = self.world.shown if self.world.stale_lists else self.world.cards
        return [copy.deepcopy(card) for card in source.values()]

    async def add(self, name, copies):
        assert self.world.page
        card = self.world.cards[name]
        if card.current_copies >= card.max_copies or card.current_copies + copies > card.max_copies:
            raise ValueError("the builder refuses: over the card's limit")
        for _ in range(copies):
            self.world.click()
            if self.world.size() < self.world.capacity:
                card.current_copies += 1

    async def remove_all(self, name, copies):
        assert self.world.page
        card = self.world.cards[name]
        if copies != card.current_copies:
            raise ValueError("the builder refuses: not every copy")
        for _ in range(copies):
            self.world.click()
        card.current_copies = 0


class DeckUpdateCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.events = []
        self.state = {}
        self.saved_constants = {name: getattr(deck_update, name) for name in
                                ("Game", "WATCH_SECONDS", "SETTLE_SECONDS", "POSTPONE_SECONDS", "RETRY_SECONDS", "CLICK_SETTLE_SECONDS")}
        deck_update.Game = FakeGame
        for name in ("WATCH_SECONDS", "SETTLE_SECONDS", "POSTPONE_SECONDS", "RETRY_SECONDS", "CLICK_SETTLE_SECONDS"):
            setattr(deck_update, name, 0.0)
        self.addCleanup(lambda: [setattr(deck_update, name, value) for name, value in self.saved_constants.items()])
        self.stamp = 1000.0

    def emit(self, kind, **data):
        self.events.append((kind, data))

    def kinds(self):
        return [kind for kind, _ in self.events]

    def last(self, kind):
        return next(data for found, data in reversed(self.events) if found == kind)

    def write_settings(self, **values):
        path = os.path.join(self.folder.name, deck_update.SETTINGS_FILE)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(values, f)
        self.stamp += 10  # a new modification time, whatever the clock's resolution
        os.utime(path, (self.stamp, self.stamp))

    def read(self, name):
        with open(os.path.join(self.folder.name, name), encoding="utf-8") as f:
            return json.load(f)

    def start(self, **values):
        if values:
            self.write_settings(**values)
        deck_update.configure(self.emit, self.state, self.folder.name)

    async def settle(self, world, steps=4):
        results = []
        for _ in range(steps):
            results.append(await deck_update.step(world))
        return results


class Triggers(DeckUpdateCase):
    async def test_off_by_default_and_nothing_is_opened(self):
        self.start()
        world = World()
        self.assertEqual(await self.settle(world), [False] * 4)
        self.assertEqual(world.opens, 0)
        self.assertEqual(self.read(deck_update.STATUS_FILE)["state"], "off")

    async def test_first_look_is_a_dry_run_that_changes_nothing(self):
        self.start(auto=True)
        world = World(in_deck={"Dark Sprite": 4, "Ghoul": 3})
        before = world.deck()
        self.assertEqual(await self.settle(world), [True, False, False, False])
        self.assertEqual((world.opens, world.clicks, world.page), (1, 0, False))
        self.assertEqual(world.deck(), before)
        plan = self.last("deck_plan")
        self.assertTrue(plan["dryRun"])
        self.assertEqual(plan["reason"], "first look at this deck")
        self.assertEqual(plan["school"], "Death")
        self.assertEqual(plan["deck"], {"Banshee": 3, "Ghoul": 1, "Deathblade": 1, "Death Trap": 1, "Pixie": 1})
        self.assertNotIn("deck_applied", self.kinds())
        status = self.read(deck_update.STATUS_FILE)
        self.assertEqual(status["state"], "watching")
        self.assertTrue(status["message"].startswith("Dry run. Deck for 7 cards"))
        self.assertEqual(status["lastRun"]["deck"], plan["deck"])
        self.assertFalse(status["lastRun"]["applied"])

    async def test_a_new_spell_queues_a_rebuild_after_two_matching_readings(self):
        self.start(auto=True)
        world = World()
        await self.settle(world)
        world.ids = [11, 22, 33, 44]
        self.assertFalse(await deck_update.step(world), "one reading is not enough")
        self.assertEqual(world.opens, 1)
        self.assertTrue(await deck_update.step(world))
        self.assertEqual(world.opens, 2)
        self.assertEqual(self.last("deck_plan")["reason"], "the spellbook changed")
        self.assertEqual(await self.settle(world), [False] * 4, "and then it is quiet again")

    async def test_where_memory_cannot_be_read_a_level_change_is_the_trigger(self):
        self.start(auto=True)
        world = World()
        world.ids = None
        await self.settle(world)
        self.assertEqual(world.opens, 1)
        world.level = 13
        await self.settle(world)
        self.assertEqual(world.opens, 2)
        self.assertEqual(self.last("deck_plan")["reason"], "reached level 13")

    async def test_request_rebuild_is_only_a_flag_and_runs_when_the_wizard_is_free(self):
        self.start(auto=True)
        world = World()
        await self.settle(world)
        world.free = False
        deck_update.request_rebuild("spell learned: Banshee")
        self.assertEqual(world.opens, 1)
        self.assertEqual(await self.settle(world), [False] * 4)
        self.assertEqual(self.read(deck_update.STATUS_FILE)["state"], "waiting")
        world.free, world.mob_near = True, True
        self.assertEqual(await self.settle(world), [False] * 4)
        world.mob_near = False
        self.assertTrue(await deck_update.step(world))
        self.assertEqual(self.last("deck_plan")["reason"], "spell learned: Banshee")

    async def test_a_rebuild_waits_out_a_cinematic_even_between_its_lines(self):
        # 2026-11-25: free (no dialogue box) in a gap of Bartleby's scene; the page must stay shut.
        self.start(auto=True)
        world = World()
        await self.settle(world)
        world.scene = True
        deck_update.request_rebuild("the spellbook changed")
        self.assertEqual(await self.settle(world), [False] * 4)
        self.assertEqual(world.opens, 1)
        self.assertEqual(self.read(deck_update.STATUS_FILE)["state"], "waiting")
        world.scene = False
        self.assertTrue(await deck_update.step(world))
        self.assertEqual(world.opens, 2)

    async def test_a_request_is_dropped_while_the_feature_is_off(self):
        self.start()
        world = World()
        deck_update.request_rebuild("spell learned: Banshee")
        self.assertEqual(await self.settle(world), [False] * 4)
        self.assertEqual(world.opens, 0)

    async def test_an_open_spellbook_is_left_alone(self):
        self.start(auto=True)
        world = World()
        world.page = True  # the person is looking at it
        self.assertEqual(await self.settle(world), [False] * 4)
        self.assertTrue(world.page)
        self.assertEqual(world.opens, 0)

    async def test_update_now_runs_once_even_with_auto_off(self):
        self.start(auto=False, updateNow=5)
        world = World()
        self.assertEqual(await self.settle(world), [False] * 4, "a request from before this start is not replayed")
        self.write_settings(auto=False, updateNow=6)
        self.assertEqual(await self.settle(world), [True, False, False, False])
        self.assertEqual(self.last("deck_plan")["reason"], "asked for in the app")
        self.assertEqual(self.read(deck_update.STATUS_FILE)["state"], "off")

    async def test_changing_a_setting_rebuilds(self):
        self.start(auto=True)
        world = World()
        await self.settle(world)
        self.write_settings(auto=True, keep=["Dark Sprite"])
        await self.settle(world)
        self.assertEqual(world.opens, 2)
        self.assertEqual(self.last("deck_plan")["reason"], "deck settings changed")

    async def test_state_survives_an_engine_restart(self):
        self.start(auto=True)
        world = World()
        await self.settle(world)
        deck_update.configure(self.emit, self.state, self.folder.name)
        self.assertEqual(await self.settle(world), [False] * 4)
        self.assertEqual(world.opens, 1)
        self.assertIn("lastRun", self.read(deck_update.STATUS_FILE), "the app still shows the last result")

    async def test_memory_list_that_keeps_changing_for_nothing_is_no_longer_trusted(self):
        self.start(auto=True)
        world = World()
        await self.settle(world)
        for round_number in range(2):
            world.ids = [100 + round_number]
            await self.settle(world)
        self.assertEqual(world.opens, 3)
        self.assertIn("deck_watch_unreliable", self.kinds())
        world.ids = [999]
        await self.settle(world)
        self.assertEqual(world.opens, 3)

    def test_settings_with_junk_values_fall_back_to_safe_ones(self):
        self.start(auto=1, dryRun=0, keep="Ghoul", school="death", deckSize=900, updateNow=None)
        self.assertEqual(deck_update.settings, {"auto": True, "dryRun": False, "keep": [], "school": "Death", "deckSize": 0})
        self.write_settings(keep=[" Ghoul ", "", 3], deckSize=True)
        deck_update._read_settings()
        self.assertEqual(deck_update.settings, {"auto": False, "dryRun": True, "keep": ["Ghoul", "3"], "school": "", "deckSize": 0})


class Applying(DeckUpdateCase):
    async def test_a_full_deck_is_changed_to_the_plan_and_read_back(self):
        self.start(auto=True, dryRun=False)
        world = World(in_deck={"Dark Sprite": 4, "Ghoul": 2, "Death Shield": 1}, capacity=7)
        self.assertTrue(await deck_update.step(world))
        self.assertEqual(world.deck(), {"Banshee": 3, "Ghoul": 1, "Deathblade": 1, "Death Trap": 1, "Pixie": 1})
        self.assertFalse(world.page)
        applied = self.last("deck_applied")
        self.assertTrue(applied["matches"])
        self.assertEqual(applied["mismatches"], [])
        self.assertEqual(applied["before"], {"Dark Sprite": 4, "Ghoul": 2, "Death Shield": 1})
        self.assertIn("Banshee 0 to 3", applied["summary"])
        status = self.read(deck_update.STATUS_FILE)
        self.assertTrue(status["lastRun"]["applied"])
        self.assertTrue(status["lastRun"]["matches"])
        self.assertEqual(await self.settle(world), [False] * 4)
        self.assertNotIn("incomplete", self.read(deck_update.STATE_FILE))

    async def test_a_deck_with_room_is_filled_until_a_card_does_not_arrive(self):
        self.start(auto=True, dryRun=False)
        world = World(in_deck={"Dark Sprite": 4}, capacity=10)
        await deck_update.step(world)
        self.assertEqual(world.size(), 10)
        self.assertEqual(world.deck(), dict(chooser.plan_deck(death_wizard(), "Death", 10).target))
        self.assertTrue(self.last("deck_applied")["matches"])
        self.assertEqual(len(self.last("deck_applied")["filled"]), 6)

    async def test_an_empty_deck_is_built_from_nothing(self):
        self.start(auto=True, dryRun=False)
        world = World(capacity=20)
        await deck_update.step(world)
        self.assertEqual(world.deck(), dict(chooser.plan_deck(death_wizard(), "Death", 20).target))

    async def test_a_given_deck_size_is_used_without_probing(self):
        self.start(auto=True, dryRun=False, deckSize=9)
        world = World(in_deck={"Dark Sprite": 2}, capacity=30)
        await deck_update.step(world)
        self.assertEqual(world.size(), 9)
        self.assertEqual(self.last("deck_applied")["filled"], [])

    async def test_kept_cards_are_never_removed(self):
        self.start(auto=True, dryRun=False, keep=["Death Shield"])
        world = World(in_deck={"Dark Sprite": 5, "Death Shield": 2}, capacity=7, copies=5)
        await deck_update.step(world)
        self.assertEqual(world.cards["Death Shield"].current_copies, 2)
        self.assertEqual(world.size(), 7)
        self.assertTrue(self.last("deck_applied")["matches"])

    async def test_a_deck_that_already_matches_is_not_clicked(self):
        target = dict(chooser.plan_deck(death_wizard(), "Death", 7).target)
        self.start(auto=True, dryRun=False, deckSize=7)
        world = World(in_deck=target, capacity=7)
        await deck_update.step(world)
        self.assertEqual(world.clicks, 0)
        self.assertEqual(self.last("deck_applied")["summary"], "Deck left as it was")

    async def test_counts_that_only_update_when_the_page_reopens_still_work(self):
        self.start(auto=True, dryRun=False, deckSize=7)
        world = World(in_deck={"Dark Sprite": 4, "Ghoul": 3}, capacity=7)
        world.stale_lists = True
        await deck_update.step(world)
        self.assertEqual(world.deck(), {"Banshee": 3, "Ghoul": 1, "Deathblade": 1, "Death Trap": 1, "Pixie": 1})
        self.assertTrue(self.last("deck_applied")["matches"])

    async def test_a_duel_in_the_middle_postpones_and_the_next_try_finishes(self):
        self.start(auto=True, dryRun=False)
        world = World(in_deck={"Dark Sprite": 4, "Ghoul": 3}, capacity=7)
        world.duel_after_clicks = 5
        self.assertTrue(await deck_update.step(world))
        self.assertFalse(world.page, "the page is closed before the duel is fought")
        self.assertIn("deck_update_postponed", self.kinds())
        self.assertNotIn("deck_applied", self.kinds())
        self.assertTrue(self.read(deck_update.STATE_FILE)["incomplete"])
        self.assertEqual(await self.settle(world), [False] * 4, "nothing while the duel lasts")
        world.free, world.duel_after_clicks = True, None
        await self.settle(world)
        self.assertEqual(world.deck(), {"Banshee": 3, "Ghoul": 1, "Deathblade": 1, "Death Trap": 1, "Pixie": 1})
        self.assertTrue(self.last("deck_applied")["matches"])

    async def test_an_interrupted_update_is_finished_after_a_restart(self):
        self.start(auto=True, dryRun=False)
        world = World(in_deck={"Dark Sprite": 4, "Ghoul": 3}, capacity=7)
        world.duel_after_clicks = 5
        await deck_update.step(world)
        deck_update.configure(self.emit, self.state, self.folder.name)
        world.free, world.duel_after_clicks = True, None
        await self.settle(world)
        self.assertEqual(self.last("deck_update_start")["reason"], "the last deck update was interrupted")
        self.assertEqual(world.size(), 7)
        self.assertTrue(self.last("deck_applied")["matches"])

    async def test_what_could_not_be_done_is_reported(self):
        self.start(auto=True, dryRun=False, deckSize=12)
        world = World(in_deck={"Dark Sprite": 4}, capacity=6)  # the person said 12, the deck holds 6
        await deck_update.step(world)
        applied = self.last("deck_applied")
        self.assertFalse(applied["matches"])
        self.assertTrue(applied["mismatches"])
        self.assertIn("Not as planned", applied["summary"])
        self.assertFalse(self.read(deck_update.STATUS_FILE)["lastRun"]["matches"])


class Failures(DeckUpdateCase):
    async def test_side_task_is_set_only_while_the_page_is_in_use(self):
        self.start(auto=True)
        world = World()
        seen = []
        original = FakeGame.read_cards

        async def spying(game):
            seen.append(self.state.get("side_task"))
            return await original(game)

        FakeGame.read_cards = spying
        self.addCleanup(setattr, FakeGame, "read_cards", original)
        await deck_update.step(world)
        self.assertEqual(seen, ["deck update"])
        self.assertIsNone(self.state["side_task"])

    async def test_a_message_box_in_the_way_is_waited_out_and_never_counts_as_a_failure(self):
        self.start(auto=True)
        world = World()
        world.message_box = True
        await self.settle(world, steps=12)
        self.assertEqual(self.kinds().count("deck_update_postponed"), 12)
        self.assertNotIn("deck_update_failed", self.kinds())
        status = self.read(deck_update.STATUS_FILE)
        self.assertEqual(status["state"], "waiting")
        self.assertIn("message box", status["message"])
        self.assertFalse(world.page)
        world.message_box = False
        self.assertTrue(await deck_update.step(world))
        self.assertIn("deck_plan", self.kinds())
        self.assertEqual(deck_update._run["postponed"], 0)

    async def test_each_postponement_in_a_row_waits_longer_up_to_a_limit(self):
        self.start(auto=True)
        world = World()
        world.message_box = True
        deck_update.POSTPONE_SECONDS, waits = 15.0, []
        for _ in range(7):
            deck_update._run["not_before"] = 0.0
            await deck_update.step(world)
            waits.append(self.last("deck_update_postponed")["retryIn"])
        self.assertEqual(waits, [15.0, 30.0, 60.0, 120.0, 240.0, 300.0, 300.0])

    async def test_a_page_that_cannot_be_read_is_retried_then_paused(self):
        self.start(auto=True)
        world = World()
        world.open_fails = True
        await self.settle(world, steps=8)
        self.assertEqual(self.kinds().count("deck_update_failed"), 3)
        status = self.read(deck_update.STATUS_FILE)
        self.assertEqual(status["state"], "failed")
        self.assertIn("paused", status["message"])
        world.open_fails = False
        self.assertEqual(await self.settle(world), [False] * 4, "paused until someone asks")
        self.write_settings(auto=True, updateNow=1)
        await self.settle(world)
        self.assertIn("deck_plan", self.kinds())

    async def test_a_spellbook_that_will_not_close_pauses_at_once(self):
        self.start(auto=True)
        world = World()
        world.stuck = True
        self.assertTrue(await deck_update.step(world))
        self.assertIn("deck_page_stuck", self.kinds())
        self.assertEqual(await self.settle(world), [False] * 4)
        self.assertEqual(world.opens, 1)
        self.assertIn("would not close", self.read(deck_update.STATUS_FILE)["message"])
        self.assertIsNone(self.state["side_task"])

    async def test_step_never_raises(self):
        self.start(auto=True)
        world = World()

        async def broken(game):
            raise RuntimeError("memory read failed")

        original = FakeGame.is_free
        FakeGame.is_free = broken
        self.addCleanup(setattr, FakeGame, "is_free", original)
        self.assertEqual(await self.settle(world), [False] * 4)
        self.assertIn("deck_update_failed", self.kinds())

    async def test_an_unknown_school_is_an_error_not_a_guess(self):
        self.start(auto=True)
        world = World()
        world.school = ""
        for card in world.cards.values():
            card.school = ""
        await deck_update.step(world)
        self.assertIn("which school", self.last("deck_update_failed")["error"])
        self.assertFalse(world.page)

    async def test_the_school_setting_wins_and_a_missing_one_is_guessed_from_the_attacks(self):
        self.start(auto=True)
        world = World()
        world.school = ""
        await deck_update.step(world)
        self.assertEqual(self.last("deck_plan")["school"], "Death")
        self.write_settings(auto=True, school="Fire")
        await self.settle(world)
        self.assertEqual(self.last("deck_plan")["school"], "Fire")

    async def test_busy_means_hold_questing(self):
        self.start(auto=True)
        deck_update._run["busy"] = True
        self.assertTrue(await deck_update.step(World()))

    async def test_unconfigured_module_does_nothing(self):
        deck_update._engine["run_dir"] = None
        self.assertFalse(await deck_update.step(World()))
        deck_update.request_rebuild("harmless before the engine has configured it")

    async def test_a_rebuild_waits_while_another_side_task_has_a_window_open(self):
        self.start(auto=True, dryRun=False)
        world = World(in_deck={"Dark Sprite": 4})
        self.state["side_task"] = "auto equip"
        self.assertEqual(await self.settle(world), [False] * 4)
        self.assertEqual(world.opens, 0)
        self.state["side_task"] = None
        self.assertTrue(await deck_update.step(world))


class CopyForAutoEquip(DeckUpdateCase):
    """copy_into_worn_deck: after auto equip puts another deck on, his old deck's cards go into it."""

    async def test_the_worn_deck_ends_up_holding_exactly_the_given_cards(self):
        self.start()  # deck updates off: the copy does not depend on them
        world = World(in_deck={"Fire Cat": 2, "Banshee": 1}, capacity=20)
        outcome = await deck_update.copy_into_worn_deck(world, {"Ghoul": 3, "Banshee": 3, "Pixie": 2, "Death Trap": 2})
        self.assertEqual(world.deck(), {"Ghoul": 3, "Banshee": 3, "Pixie": 2, "Death Trap": 2})
        self.assertTrue(outcome["matches"])
        self.assertEqual(outcome["filled"], [], "nothing past the given cards, though the deck has room")
        self.assertFalse(world.page, "the page is closed again")
        self.assertFalse(deck_update._run["busy"])
        self.assertEqual(self.last("deck_copied")["target"], {"Ghoul": 3, "Banshee": 3, "Pixie": 2, "Death Trap": 2})

    async def test_a_card_is_copied_only_as_often_as_the_deck_allows(self):
        self.start()
        world = World(capacity=20, copies=2)
        outcome = await deck_update.copy_into_worn_deck(world, {"Ghoul": 3, "Pixie": 2})
        self.assertEqual(world.deck(), {"Ghoul": 2, "Pixie": 2})
        self.assertTrue(outcome["matches"])

    async def test_cards_the_page_does_not_list_are_reported(self):
        self.start()
        world = World(capacity=20)
        outcome = await deck_update.copy_into_worn_deck(world, {"Ghoul": 1, "Vampire": 2})
        self.assertEqual(outcome["notListed"], ["Vampire"])
        self.assertEqual(world.deck(), {"Ghoul": 1})

    async def test_never_while_a_rebuild_runs(self):
        self.start()
        deck_update._run["busy"] = True
        with self.assertRaises(deck_update.Interrupted):
            await deck_update.copy_into_worn_deck(World(), {"Ghoul": 1})

    async def test_a_duel_in_the_middle_is_an_interruption_and_the_page_closes(self):
        self.start()
        world = World(capacity=20)
        world.duel_after_clicks = 2
        with self.assertRaises(deck_update.Interrupted):
            await deck_update.copy_into_worn_deck(world, {"Ghoul": 3, "Banshee": 3})
        self.assertFalse(world.page)
        self.assertFalse(deck_update._run["busy"])


if __name__ == "__main__":
    unittest.main()
