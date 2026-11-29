"""The potion trip checks the wizard's gold against the price of a potion, run for real offline.

The user, 2026-11-28: "can it not just check to see if gold > price of potions". On 2026-11-27 he
went to the vendor with 13 gold and pressed Buy until the trip's two minutes ran out, and the next
morning went again with 39. The price is read from the vendor's window (costNumber), kept for his
level, and held against his gold before the trip and before every Buy.

`Vendor` below stands in for what the engine reads and presses at the potion shop: the gold, the
bottle, the window's Fill One / Fill All / Buy / Exit and the price it shows, and Recall. It is
not a game: no travel, no NPC range, no loading screens.
"""
import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fakes  # noqa: E402

QUEST_ZONE = "World/Street"   # where the trip starts and the mark is
VENDOR_ZONE = "World/Hub"


class Stats:
    def __init__(self, vendor):
        self.vendor = vendor

    async def current_gold(self):
        return self.vendor.gold

    async def potion_charge(self):
        return self.vendor.charge

    async def potion_max(self):
        return self.vendor.maximum

    async def reference_level(self):
        return self.vendor.level

    async def current_hitpoints(self):
        return self.vendor.health

    async def max_hitpoints(self):
        return 1000

    async def current_mana(self):
        return self.vendor.mana

    async def max_mana(self):
        return 100


class CostLabel:
    def __init__(self, vendor):
        self.vendor = vendor

    async def maybe_text(self):
        cost = self.vendor.cost()
        return "" if cost is None or not self.vendor.price_shown else f"<center>{cost:,}</center>"


class Vendor:
    """The shop as the engine sees it. A Buy the gold cannot pay for brings nothing, as in the game."""

    def __init__(self, engine, gold, price, charge=0.0, maximum=2.0, level=12, price_shown=True):
        self.engine = engine
        self.gold, self.price, self.charge, self.maximum, self.level = gold, price, charge, maximum, level
        self.price_shown = price_shown
        self.health, self.mana = 1000, 100
        self.zone, self.open, self.picked = QUEST_ZONE, False, None
        self.trips, self.buys, self.drinks, self.recalls = 0, 0, 0, 0

    def missing(self):
        return self.maximum - self.charge

    def cost(self):
        if self.picked == "all":
            return int(self.missing() * self.price)
        if self.picked == "one":
            return int(min(1, self.missing()) * self.price)
        return None

    async def is_visible(self, client, path):
        return self.open if path == self.engine.potion_shop_base_path else False

    async def click(self, client, path, hooks=False):
        engine = self.engine
        if path == engine.potion_fill_all_path:
            self.picked = "all"
        elif path == engine.POTION_FILL_ONE_PATH:
            self.picked = "one"
        elif path == engine.potion_buy_path:
            self.buys += 1
            cost = self.cost()
            if cost is not None and self.gold >= cost:
                self.gold -= cost
                self.charge += self.missing() if self.picked == "all" else min(1, self.missing())
        elif path == engine.potion_exit_path:
            self.open, self.picked = False, None
        elif path == engine.potion_usage_path and self.charge >= 1:
            self.drinks += 1
            self.charge -= 1
            self.health, self.mana = 1000, 100

    async def window(self, root, path):
        return CostLabel(self) if path == self.engine.POTION_COST_PATH else None

    async def send_key(self, key, seconds=0):
        if key.name == "X" and self.zone == VENDOR_ZONE:
            self.open = True
        elif key.name == "PAGE_UP" and self.zone != QUEST_ZONE:
            self.recalls += 1
            self.zone = QUEST_ZONE

    async def zone_name(self):
        return self.zone

    async def wait_for_zone_change(self, client, name=None, **kwargs):
        if self.zone == name:
            raise RuntimeError("no loading screen")

    async def deimos_refill(self, client, mark=False, recall=True, original_zone=None):
        """Deimos's refill_potions, after its walk: at the vendor, then its buy_potions, which the
        engine replaces with bounded_buy_potions. Called on this engine module directly: in the
        whole suite, test_engine_import runs another copy of the engine (runpy), and that copy's
        replacement is the one left in the shared stand-in for Deimos's utils."""
        self.trips += 1
        self.zone = VENDOR_ZONE
        await self.engine.bounded_buy_potions(client, recall, original_zone=original_zone)


class PotionPrice(fakes.EngineTestCase):
    def setUp(self):
        super().setUp()
        self.engine.POTION_PRICE.write(None)
        self.engine.POTION_MEMORY.write(None)
        self.addCleanup(self.engine.POTION_PRICE.write, None)
        self.addCleanup(self.engine.POTION_MEMORY.write, None)
        real_sleep = asyncio.sleep

        async def no_wait(seconds, *args, **kwargs):
            await real_sleep(0)
        patcher = mock.patch("asyncio.sleep", no_wait)
        patcher.start()
        self.addCleanup(patcher.stop)

    def vendor(self, **kwargs):
        vendor = Vendor(self.engine, **kwargs)
        engine = self.engine
        # Deimos's trip to the Commons' vendor: no vendor of this world from the installed game's
        # files (on the Mac they are there, and these tests read them; test_heal_here has those trips).
        for name, value in (("is_visible_by_path", vendor.is_visible), ("click_window_by_path", vendor.click),
                            ("get_window_from_path", vendor.window), ("_refill_potions", vendor.deimos_refill),
                            ("exit_menus", mock.AsyncMock()), ("local_vendor", mock.AsyncMock(return_value=None))):
            patcher = mock.patch.object(engine, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.object(engine.deimos_utils, "safe_wait_for_zone_change", vendor.wait_for_zone_change,
                                    create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.wizard = self.client(stats=Stats(vendor), send_key=vendor.send_key, zone_name=vendor.zone_name,
                                  is_loading=mock.AsyncMock(return_value=False), root_window=object())
        return vendor

    def refill(self):
        self.run_async(self.engine.bounded_refill_potions(self.wizard, mark=True))

    def known(self, level=12):
        return self.engine.known_potion_price(level)

    # -- before the trip

    def test_no_trip_when_his_gold_is_below_the_price_seen(self):
        vendor = self.vendor(gold=39, price=45)
        self.engine.learn_potion_price(12, 45, "shop")
        self.refill()
        self.refill()   # the next questing pass: still short, no trip and no second line in the log
        self.assertEqual(vendor.trips, 0)
        skipped = self.events("potion_buy_skipped")
        self.assertEqual([(e["gold"], e["price"], e["where"]) for e in skipped], [(39, 45, "before the trip")])
        self.assertFalse(self.events("potion_trip"))
        self.assertEqual(self.engine.state.get("potions_retry_at", 0), 0, "no wait: the gold check is the gate")

    def test_he_goes_as_soon_as_his_gold_reaches_the_price(self):
        vendor = self.vendor(gold=39, price=45, maximum=1.0)
        self.engine.learn_potion_price(12, 45, "shop")
        self.refill()
        vendor.gold = 45
        self.refill()
        self.assertEqual(vendor.trips, 1)
        self.assertEqual((vendor.charge, vendor.gold), (1.0, 0))
        self.assertEqual(len(self.events("potion_trip_done")), 1)

    def test_short_again_later_is_logged_again(self):
        vendor = self.vendor(gold=10, price=45, maximum=1.0)
        self.engine.learn_potion_price(12, 45, "shop")
        self.refill()
        vendor.gold = 100
        self.refill()                 # bought one
        vendor.charge, vendor.gold = 0.0, 20
        self.refill()
        self.assertEqual([e["gold"] for e in self.events("potion_buy_skipped")], [10, 20])

    def test_a_price_seen_at_a_lower_level_still_counts(self):
        vendor = self.vendor(gold=39, price=60, level=14)
        self.engine.learn_potion_price(12, 45, "shop")
        self.refill()
        self.assertEqual(vendor.trips, 0)

    def test_a_price_seen_at_a_higher_level_is_not_used(self):
        self.engine.learn_potion_price(20, 500, "shop")
        self.assertIsNone(self.known(12))
        self.assertEqual(self.known(20), 500)

    def test_the_old_gold_guess_is_not_used_once_the_price_is_known(self):
        vendor = self.vendor(gold=60, price=45, maximum=1.0)
        self.engine.POTION_MEMORY.write({"gold": 39})   # the old rule would wait for 139 gold
        self.engine.learn_potion_price(12, 45, "shop")
        self.refill()
        self.assertEqual(vendor.trips, 1)
        self.assertEqual(vendor.charge, 1.0)

    # -- at the vendor

    def test_at_the_vendor_without_the_gold_for_one_he_buys_nothing_and_goes_back(self):
        vendor = self.vendor(gold=39, price=45)   # no price known yet: the first visit reads it
        self.refill()
        self.assertEqual(vendor.trips, 1)
        self.assertEqual(vendor.buys, 0, "Buy is never pressed without the gold")
        self.assertEqual((vendor.gold, vendor.charge, vendor.drinks), (39, 0.0, 0))
        self.assertFalse(vendor.open, "the shop is closed again")
        self.assertEqual(vendor.zone, QUEST_ZONE, "recalled to the mark")
        self.assertEqual(self.known(), 45)
        skipped = self.events("potion_buy_skipped")
        self.assertEqual([(e["gold"], e["price"], e["where"], e["bought"]) for e in skipped],
                         [(39, 45, "at the vendor", 0)])
        self.assertFalse(self.events("potion_trip_gave_up"))
        self.assertEqual([(e["level"], e["price"]) for e in self.events("potion_price_seen")], [(12, 45)])
        # The next questing pass: no second trip, and nothing more in the log.
        self.refill()
        self.assertEqual(vendor.trips, 1)
        self.assertEqual(len(self.events("potion_buy_skipped")), 1)

    def test_he_buys_what_he_can_pay_for_and_stops(self):
        # 2026-11-27 18:04: the bottle filled, one drunk at the vendor, then Buy pressed with 13
        # gold until the trip's limit. Now one he could not buy back is not drunk there.
        vendor = self.vendor(gold=113, price=50)
        self.refill()
        self.assertEqual((vendor.charge, vendor.gold, vendor.drinks), (2.0, 13, 0))
        self.assertEqual(vendor.buys, 1)
        self.assertEqual(vendor.zone, QUEST_ZONE)
        self.assertEqual(self.known(), 50, "two potions for 100 gold")
        self.assertEqual(len(self.events("potion_trip_done")), 1)
        self.assertFalse(self.events("potion_trip_gave_up"))

    def test_one_he_cannot_buy_back_is_drunk_when_he_needs_it(self):
        vendor = self.vendor(gold=113, price=50)
        vendor.mana = 20   # the mana run sends him to the vendor when no wisps are left
        self.refill()
        self.assertEqual((vendor.charge, vendor.gold, vendor.drinks, vendor.buys), (1.0, 13, 1, 1))
        self.assertEqual(vendor.mana, 100)

    def test_one_potion_when_he_cannot_pay_for_all(self):
        vendor = self.vendor(gold=60, price=50)
        self.refill()
        self.assertEqual((vendor.charge, vendor.gold), (1.0, 10))
        self.assertEqual(vendor.drinks, 0, "the one potion he could pay for is kept")
        self.assertEqual(vendor.buys, 1)
        self.assertEqual(self.known(), 50)

    def test_with_the_gold_he_fills_the_bottle_drinks_one_and_fills_it_again(self):
        vendor = self.vendor(gold=500, price=50)
        self.refill()
        self.assertEqual((vendor.charge, vendor.gold, vendor.drinks, vendor.buys), (2.0, 350, 1, 2))
        self.assertFalse(self.events("potion_buy_skipped"))
        self.assertEqual(self.known(), 50, "the refill after the drink shows one potion's price")

    def test_with_no_price_on_the_window_one_buy_that_brings_nothing_ends_the_trip(self):
        vendor = self.vendor(gold=39, price=45, price_shown=False)
        self.refill()
        self.assertEqual(vendor.buys, 1, "Buy is pressed once, not until the trip's limit")
        gave_up = self.events("potion_trip_gave_up")
        self.assertEqual([e["failure"] for e in gave_up], ["PotionsNotBought"])
        self.assertGreater(self.engine.state["potions_retry_at"], 0)

    def test_with_no_price_on_the_window_what_he_paid_is_the_price(self):
        vendor = self.vendor(gold=500, price=50, price_shown=False)
        self.refill()
        self.assertEqual(vendor.charge, 2.0)
        self.assertEqual(self.known(), 50)
        self.assertEqual({e["source"] for e in self.events("potion_price_seen")}, {"spent"})


    def test_a_failure_at_the_vendor_ends_the_trip_as_one_that_gave_up(self):
        vendor = self.vendor(gold=500, price=50)

        async def unreadable(*args, **kwargs):
            raise RuntimeError("window gone")
        with mock.patch.object(self.engine, "get_window_from_path", unreadable):
            self.refill()
        self.assertEqual(vendor.buys, 0)
        gave_up = self.events("potion_trip_gave_up")
        self.assertEqual([e["failure"] for e in gave_up], ["PotionsNotBought"])
        self.assertIn("window gone", gave_up[0]["error"])


    def test_the_engine_replaces_deimoss_buy_step(self):
        with open(fakes.ENGINE_FILE, encoding="utf-8") as f:
            source = f.read()
        self.assertIn("deimos_utils.buy_potions = bounded_buy_potions", source)
        self.assertIn("deimos_utils.refill_potions = bounded_refill_potions", source)


class ShownAmount(unittest.TestCase):
    def test_amounts(self):
        engine = fakes.load_engine()
        self.assertEqual(engine.shown_amount("<center>1,250</center>"), 1250)
        self.assertEqual(engine.shown_amount("45"), 45)
        self.assertIsNone(engine.shown_amount(""))
        self.assertIsNone(engine.shown_amount(None))


if __name__ == "__main__":
    unittest.main()
