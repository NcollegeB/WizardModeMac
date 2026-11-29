"""Healing and potions in the world the wizard is in, with the game's Mark and Recall around the trip.

The user, 2026-11-29: "is there a better way to heal rather than going all the way back to the
dorm, For example if im in krokotopia the dorm is a far way off, maybe make a waypoint every time
before he goes to the dorm". At 03:14Z a potion trip from Krokotopia had gone home to the dorm,
through Ravenwood to the Commons' vendor and recalled back.

`World` below stands in for what the engine reads and presses: zones, where he stands, his mana,
the Recall button, Mark Location and Recall, the vendor's prompt and his shop. It is not a game:
travel between zones is one step, and there are no loading screens.
"""
import asyncio
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import fakes  # noqa: E402
import gear_data  # noqa: E402
import heal_here  # noqa: E402
import trainer_data  # noqa: E402

GAME_DATA = gear_data.find_game_data()

STREET, HUB, SHOP = "Krokotopia/KT_Pyramid/KT_Street", "Krokotopia/KT_Hub", "Krokotopia/Interiors/KT_Shop01"
OTHER_WORLD = "WizardCity/WC_Hub"
VENDOR = {"npc": "KT-HUB-NPC-POTIONS", "name": "Mirage Potion Seller", "zone": HUB, "position": [1200.0, -300.0, 0.0]}
WC_VENDOR = {"npc": "WC-HUB-NPC-POTIONS", "name": "Hilda Brewer", "zone": OTHER_WORLD, "position": [-4398.7, 1016.2, 229.0]}
GRAPH = {STREET: [HUB], HUB: [STREET, SHOP], SHOP: [HUB]}


class Stats:
    def __init__(self, world):
        self.world = world

    async def current_gold(self): return self.world.gold
    async def potion_charge(self): return self.world.charge
    async def potion_max(self): return 2.0
    async def reference_level(self): return 20
    async def current_hitpoints(self): return self.world.health
    async def max_hitpoints(self): return 1000
    async def current_mana(self): return self.world.mana
    async def max_mana(self): return 100


class Label:
    def __init__(self, text): self.text = text
    async def maybe_text(self): return self.text


class Button:
    def __init__(self, world): self.world = world
    async def is_control_grayed(self): return self.world.mark is None


class Position:
    def __init__(self, xyz): self.x, self.y, self.z = xyz


class World:
    """The game as these trips see it. Mark Location costs 5 mana and needs it; Recall goes to the
    mark (or `recall_to` when set, as a mark the engine did not make)."""

    def __init__(self, engine, zone=STREET, at=(500.0, 500.0, 0.0), mana=60, gold=500, price=50, charge=0.0):
        self.engine, self.zone, self.at = engine, zone, at
        self.mana, self.gold, self.price, self.charge, self.health = mana, gold, price, charge, 1000
        self.mark, self.recall_to, self.cool_down = None, None, 0
        self.shop_open, self.picked, self.prompt_for = False, None, VENDOR
        self.keys, self.travels, self.buys, self.deimos_trips = [], [], 0, 0

    # what the engine reads
    def near_vendor(self):
        vendor = self.prompt_for
        return vendor is not None and self.zone == vendor["zone"] and heal_here.flat(self.at, vendor["position"]) <= 100

    async def is_visible(self, client, path):
        if path == self.engine.npc_range_path:
            return self.near_vendor() and not self.shop_open
        if path == self.engine.potion_shop_base_path:
            return self.shop_open
        return False

    async def window(self, root, path):
        engine = self.engine
        if path == heal_here.RECALL_BUTTON:
            return Button(self)
        if path == heal_here.RECALL_TIMER:
            return Label(f"<center>{self.cool_down}</center>" if self.cool_down else "")
        if path == engine.popup_title_path:
            return Label(self.prompt_for["name"]) if self.near_vendor() else None
        if path == engine.POTION_COST_PATH:
            missing = 2.0 - self.charge
            return Label(str(int((missing if self.picked == "all" else min(1, missing)) * self.price)))
        return None

    async def click(self, client, path, hooks=False):
        engine = self.engine
        if path == engine.potion_fill_all_path:
            self.picked = "all"
        elif path == engine.POTION_FILL_ONE_PATH:
            self.picked = "one"
        elif path == engine.potion_buy_path:
            self.buys += 1
            missing = 2.0 - self.charge
            count = missing if self.picked == "all" else min(1, missing)
            if self.gold >= count * self.price:
                self.gold -= int(count * self.price)
                self.charge += count
        elif path == engine.potion_exit_path:
            self.shop_open, self.picked = False, None
        elif path == engine.potion_usage_path and self.charge >= 1:
            self.charge -= 1
            self.health, self.mana = 1000, 100

    async def send_key(self, key, seconds=0):
        self.keys.append(key.name)
        if key.name == "PAGE_DOWN" and self.mana >= 5:
            self.mana -= 5
            self.mark = (self.zone, self.at)
        elif key.name == "PAGE_UP":
            target = self.recall_to or self.mark
            if target:
                self.zone, self.at = target
        elif key.name == "X" and self.near_vendor():
            self.shop_open = True

    async def zone_name(self): return self.zone
    async def position(self): return Position(self.at)

    async def teleport(self, xyz):
        self.at = (xyz.x, xyz.y, xyz.z)

    async def travel(self, client, target, why):
        self.travels.append(target)
        self.zone, self.at = target, (0.0, 0.0, 0.0)
        return True

    async def deimos_refill(self, client, mark=False, recall=True, original_zone=None):
        self.deimos_trips += 1


class Book:
    def __init__(self, vendors=(VENDOR, WC_VENDOR), paid=()):
        self.vendors, self.paid = list(vendors), set(paid)

    def available(self): return True
    def potion_vendors(self): return list(self.vendors)
    def free_to_play(self, zone): return False if zone in self.paid else True


class Choosing(unittest.TestCase):
    """heal_here.choose_vendor: which vendor, from the game's list."""

    def choose(self, zone=STREET, xyz=(0.0, 0.0, 0.0), hub=HUB, vendors=(VENDOR, WC_VENDOR), closed=lambda z: False,
               unreached=None, now=10_000.0):
        return heal_here.choose_vendor(list(vendors), zone, xyz, hub, GRAPH, closed, unreached or {}, now)

    def test_the_vendor_of_his_world_not_hildas(self):
        self.assertEqual(self.choose()["name"], VENDOR["name"])

    def test_none_in_his_world_means_none(self):
        self.assertIsNone(self.choose(vendors=(WC_VENDOR,)))

    def test_in_his_zone_the_nearest(self):
        far = dict(VENDOR, npc="FAR", position=[9000.0, 9000.0, 0.0])
        self.assertEqual(self.choose(zone=HUB, xyz=(1000.0, -200.0, 0.0), vendors=(far, VENDOR))["npc"], VENDOR["npc"])

    def test_the_hub_before_a_nearer_shop(self):
        shop = dict(VENDOR, npc="SHOP", zone=SHOP)
        self.assertEqual(self.choose(vendors=(shop, VENDOR))["npc"], VENDOR["npc"])

    def test_otherwise_the_nearest_on_the_zone_map(self):
        shop = dict(VENDOR, npc="SHOP", zone=SHOP)
        self.assertEqual(self.choose(hub=None, vendors=(shop,))["npc"], "SHOP")
        self.assertIsNone(self.choose(hub=None, vendors=(shop,), closed=lambda z: z == HUB), "never through a closed zone")

    def test_a_closed_zone_is_left_out(self):
        self.assertIsNone(self.choose(closed=lambda z: z == HUB))

    def test_one_he_could_not_reach_is_passed_over_for_a_while(self):
        unreached = {heal_here.vendor_key(VENDOR): 10_000.0}
        self.assertIsNone(self.choose(unreached=unreached, now=10_000.0 + 60))
        self.assertIsNotNone(self.choose(unreached=unreached, now=10_000.0 + heal_here.VENDOR_UNREACHED_FOR + 1))


class Rules(unittest.TestCase):
    def test_a_mark_is_made_when_mana_was_spent_or_the_button_came_on(self):
        self.assertTrue(heal_here.marked(60, 55, True, True))
        self.assertTrue(heal_here.marked(None, None, False, True))
        self.assertFalse(heal_here.marked(60, 60, True, True), "an old mark, nothing spent: not a new one")
        self.assertFalse(heal_here.marked(0, 0, False, False))

    def test_when_recall_is_worth_it(self):
        mark = heal_here.waypoint(STREET, (500.0, 500.0, 0.0), "health", 1000.0)
        self.assertIsNone(heal_here.worth_recalling(mark, HUB, (0.0, 0.0, 0.0), 1100.0))
        self.assertEqual(heal_here.worth_recalling(mark, STREET, (520.0, 480.0, 0.0), 1100.0), "already there")
        self.assertEqual(heal_here.worth_recalling(mark, HUB, (0.0, 0.0, 0.0), 1000.0 + heal_here.WAYPOINT_KEEP + 1),
                         "the mark is too old")
        self.assertEqual(heal_here.worth_recalling(mark, OTHER_WORLD, (0.0, 0.0, 0.0), 1100.0), "another world")
        self.assertEqual(heal_here.worth_recalling(None, HUB, (0.0, 0.0, 0.0), 1100.0), "no mark")

    def test_labels(self):
        self.assertEqual(heal_here.cool_down_seconds("<center>12</center>"), 12)
        self.assertEqual(heal_here.cool_down_seconds(""), 0)
        self.assertTrue(heal_here.names_vendor("<center>Mirage Potion Seller</center>", VENDOR))
        self.assertFalse(heal_here.names_vendor("Sergeant Major", VENDOR))


class Trips(fakes.EngineTestCase):
    def setUp(self):
        super().setUp()
        engine = self.engine
        for handle in (engine.POTION_PRICE, engine.POTION_MEMORY):
            handle.write(None)
            self.addCleanup(handle.write, None)
        real_sleep = asyncio.sleep

        async def no_wait(seconds, *args, **kwargs):
            await real_sleep(0)
        self.patch(asyncio, "sleep", no_wait)
        self.world = World(engine)
        self.book = Book()
        self.patch(engine.spell_training, "_book", lambda: self.book)
        for name, value in (("is_visible_by_path", self.world.is_visible), ("click_window_by_path", self.world.click),
                            ("get_window_from_path", self.world.window), ("_refill_potions", self.world.deimos_refill),
                            ("travel_in_world", self.world.travel), ("zone_map", lambda zone: GRAPH),
                            ("exit_menus", mock.AsyncMock()), ("POTION_HUB", OTHER_WORLD), ("walled_zones", lambda: [])):
            self.patch(engine, name, value)
        body = mock.Mock()
        body.position = self.world.position
        self.wizard = self.client(stats=Stats(self.world), send_key=self.world.send_key, zone_name=self.world.zone_name,
                                  is_loading=mock.AsyncMock(return_value=False), root_window=object(), body=body,
                                  teleport=self.world.teleport, get_base_entities_with_name=mock.AsyncMock(return_value=[]),
                                  is_in_npc_range=mock.AsyncMock(return_value=False))

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def refill(self):
        self.run_async(self.engine.bounded_refill_potions(self.wizard, mark=True))

    # -- potions in this world

    def test_in_krokotopia_he_buys_from_krokotopias_vendor_and_recalls_to_the_mark(self):
        self.refill()
        world = self.world
        self.assertEqual(world.deimos_trips, 0, "not Deimos's trip home to the Commons")
        self.assertEqual(world.travels, [HUB])
        self.assertEqual(world.charge, 2.0)
        self.assertEqual((world.zone, world.at), (STREET, (500.0, 500.0, 0.0)), "back at the mark")
        self.assertEqual([k for k in world.keys if k in ("PAGE_DOWN", "PAGE_UP")], ["PAGE_DOWN", "PAGE_UP"])
        self.assertEqual(self.events("potion_trip")[0]["vendor"], VENDOR["name"])
        self.assertEqual(len(self.events("potion_vendor_reached")), 1)
        self.assertEqual([e["zone"] for e in self.events("waypoint_recalled")], [STREET])
        self.assertEqual(len(self.events("potion_trip_done")), 1)

    def test_without_the_mana_to_mark_he_does_not_recall(self):
        # A Recall then would go to an older mark, anywhere.
        self.world.mana = 2
        self.world.recall_to = (OTHER_WORLD, (0.0, 0.0, 0.0))
        self.refill()
        self.assertEqual(self.world.charge, 2.0)
        self.assertNotIn("PAGE_UP", self.world.keys)
        self.assertEqual(self.world.zone, HUB, "he stays by the vendor; questing takes him on")
        self.assertEqual(len(self.events("waypoint_not_marked")), 1)

    def test_a_vendor_who_never_shows_his_prompt_is_passed_over(self):
        self.world.prompt_for = None
        self.refill()
        self.assertEqual(self.world.buys, 0)
        self.assertEqual(self.world.zone, STREET, "recalled to the mark")
        self.assertEqual(len(self.events("potion_vendor_unreached")), 1)
        # This world has no other: the next trip is Deimos's own.
        self.engine.state["potions_retry_at"] = 0
        self.refill()
        self.assertEqual(self.world.deimos_trips, 1)

    def test_another_npcs_prompt_is_not_the_vendor(self):
        self.world.prompt_for = dict(VENDOR, name="Sergeant Major")
        self.refill()
        self.assertEqual(self.world.buys, 0)
        self.assertEqual(self.events("potion_vendor_missed")[0]["prompt"], "Sergeant Major")

    def test_a_paid_zone_without_a_membership_is_left_out(self):
        self.book.paid = {HUB}
        self.engine.flags["member"] = False
        self.refill()
        self.assertEqual(self.world.deimos_trips, 1)
        self.engine.state["potions_retry_at"] = 0
        self.engine.flags["member"] = True
        self.refill()
        self.assertEqual(self.world.travels, [HUB], "with a membership it is on the way")

    def test_in_the_commons_world_deimoss_trip_is_kept(self):
        self.world.zone = "WizardCity/WC_Street"
        self.refill()
        self.assertEqual(self.world.deimos_trips, 1)
        self.assertEqual(self.world.travels, [])

    def test_a_recall_that_lands_elsewhere_is_reported(self):
        self.world.recall_to = (SHOP, (0.0, 0.0, 0.0))
        self.refill()
        failed = self.events("waypoint_recall_failed")
        self.assertEqual([(e["zone"], e["wanted"]) for e in failed], [(SHOP, STREET)])
        self.assertEqual(self.world.keys.count("PAGE_UP"), 1, "not pressed again once it took him elsewhere")

    def test_he_waits_out_the_recall_cool_down(self):
        world = self.world
        reads = []

        async def window(root, path):
            if path == heal_here.RECALL_TIMER:
                reads.append(1)
                return Label("<center>3</center>" if len(reads) < 3 else "")
            return await World.window(world, root, path)
        self.patch(self.engine, "get_window_from_path", window)
        self.refill()
        self.assertEqual(world.zone, STREET)
        self.assertGreaterEqual(len(reads), 3)

    # -- healing

    def heal_trip(self):
        async def safety(client, health, from_the_hub_too=False):
            self.world.zone, self.world.at = HUB, (0.0, 0.0, 0.0)
        self.patch(self.engine, "go_to_safety", safety)
        self.run_async(self.engine.heal_trip(self.wizard, 300))

    def test_a_heal_trip_marks_the_spot_and_recalls_once_he_is_well(self):
        self.heal_trip()
        self.assertEqual(self.world.zone, HUB)
        self.assertEqual(self.engine.state["waypoint"]["zone"], STREET)
        self.patch(self.engine, "is_free", mock.AsyncMock(return_value=True))
        self.run_async(self.engine.back_from_healing(self.wizard))
        self.assertEqual((self.world.zone, self.world.at), (STREET, (500.0, 500.0, 0.0)))
        self.assertEqual(self.events("waypoint_marked")[0]["why"], "health")
        self.assertIsNone(self.engine.state["waypoint"])

    def test_leaving_to_heal_he_does_not_wait_for_the_recall_cool_down(self):
        self.world.cool_down = 30
        self.heal_trip()
        self.assertEqual(self.world.zone, HUB, "gone to safety at once")
        self.assertNotIn("PAGE_DOWN", self.world.keys)
        self.assertEqual(self.events("waypoint_not_marked")[0]["reason"], "the Recall cool-down is running")

    def test_a_potion_trip_after_a_heal_trip_keeps_the_first_mark(self):
        self.heal_trip()                      # marked in the street, now in the hub
        self.world.at = (5000.0, 5000.0, 0.0)
        self.refill()                         # the mana run's potion trip from the hub
        self.assertEqual(self.world.keys.count("PAGE_DOWN"), 1, "the street's mark is kept")
        self.assertEqual((self.world.zone, self.world.at), (STREET, (500.0, 500.0, 0.0)))

    def test_no_mark_where_the_trip_would_not_move_him(self):
        self.world.zone = HUB
        self.patch(self.engine.PLACES, "rest_zones", lambda: {HUB})
        self.heal_trip()
        self.assertNotIn("PAGE_DOWN", self.world.keys)

    def test_no_mark_mid_dungeon(self):
        self.patch(self.engine, "mid_dungeon", lambda zone: True)
        self.heal_trip()
        self.assertNotIn("PAGE_DOWN", self.world.keys)

    def test_the_health_guard_marks_before_leaving_and_recalls_when_done(self):
        with open(fakes.ENGINE_FILE, encoding="utf-8") as f:
            source = f.read()
        guard = source[source.index("async def health_guard"):source.index("MANA_RUN_RETRY_SECONDS = ")]
        self.assertNotIn("await go_to_safety(", guard, "the guard leaves by heal_trip, which marks first")
        self.assertEqual(guard.count("await heal_trip(client, health)"), 2)
        self.assertEqual(guard.count("await back_from_healing(client)"), 2)


@unittest.skipUnless(GAME_DATA, "the game's files are not here")
class InstalledGame(unittest.TestCase):
    """The vendors as read from the installed game's files."""

    def test_hilda_stands_where_deimoss_trip_goes(self):
        book = trainer_data.TrainerBook(GAME_DATA)
        try:
            vendors = book.potion_vendors()
        finally:
            book.close()
        commons = [v for v in vendors if v["zone"] == "WizardCity/WC_Hub"]
        # Deimos's navigate_to_potions teleports to (-4398.7, 1016.2) in the Commons.
        self.assertTrue(any(heal_here.flat(v["position"], (-4398.7, 1016.2)) < 300 for v in commons), commons)
        # On the installed game of 2026-11-29 she was the only one: Krokotopia's 21 shopkeepers
        # carry ShoppingBehavior or TreasureShopBehavior, not the potion shop. A world with none
        # gets Deimos's trip to her, with Mark and Recall around it.
        for vendor in vendors:
            self.assertTrue(vendor["npc"] and vendor["zone"] and len(vendor["position"]) == 3, vendor)


if __name__ == "__main__":
    unittest.main()
