"""Healing near where he fights: the quickest way back to health, with Mark and Recall around a trip.

The user, 2026-11-29: "maybe make a waypoint every time before he goes to the dorm", then, after
five climbs to "Defeat Nirini Quartermaster" in the Chamber of Fire, each fight followed by the
hub and the walk back up: "can't he just grab some wisps in the same area if they are present
if not go back to the hub or at least mark his spot as well whichever is fastest".

`World` stands in for what the engine reads and presses: the zone, where he stands, health and
mana, the mobs, the Recall button, Mark Location and Recall. Not a game: no loading screens.
"""
import asyncio
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import fakes  # noqa: E402
import heal_here  # noqa: E402

RAMP, HUB = "Krokotopia/KT_Pyramid/KT_Chamber", "Krokotopia/KT_Hub"
OTHER_WORLD = "WizardCity/WC_Hub"
TOP = (-17903.0, -17996.0, 2500.0)


class Rules(unittest.TestCase):
    def test_a_mark_is_made_when_mana_was_spent_or_the_button_came_on(self):
        self.assertTrue(heal_here.marked(60, 55, True, True))
        self.assertTrue(heal_here.marked(None, None, False, True))
        self.assertFalse(heal_here.marked(60, 60, True, True), "an old mark, nothing spent: not a new one")
        self.assertFalse(heal_here.marked(0, 0, False, False))

    def test_when_recall_is_worth_it(self):
        mark = heal_here.waypoint(RAMP, TOP, "health", 1000.0)
        self.assertIsNone(heal_here.worth_recalling(mark, HUB, (0.0, 0.0, 0.0), 1100.0))
        self.assertEqual(heal_here.worth_recalling(mark, RAMP, (TOP[0] + 20, TOP[1], TOP[2]), 1100.0), "already there")
        self.assertEqual(heal_here.worth_recalling(mark, HUB, (0.0, 0.0, 0.0), 1000.0 + heal_here.WAYPOINT_KEEP + 1),
                         "the mark is too old")
        self.assertEqual(heal_here.worth_recalling(mark, OTHER_WORLD, (0.0, 0.0, 0.0), 1100.0), "another world")
        self.assertEqual(heal_here.worth_recalling(None, HUB, (0.0, 0.0, 0.0), 1100.0), "no mark")

    def test_labels(self):
        self.assertEqual(heal_here.cool_down_seconds("<center>12</center>"), 12)
        self.assertEqual(heal_here.cool_down_seconds(""), 0)


class Quickest(unittest.TestCase):
    """heal_here.quickest_heal: 54% of 879 at 04:36Z, no wisps."""

    DEFICIT = 0.70 * 879 - 475

    def test_with_mobs_near_the_hub_with_a_mark(self):
        choice = heal_here.quickest_heal(self.DEFICIT, safe_here=False, can_mark=True)
        self.assertEqual(choice["way"], "mark and hub")
        self.assertEqual(choice["other"], {})

    def test_until_measured_the_street_is_slower_than_the_hub(self):
        self.assertEqual(heal_here.quickest_heal(self.DEFICIT, safe_here=True, can_mark=True)["way"], "mark and hub")

    def test_resting_where_he_stands_once_it_is_known_to_be_as_quick(self):
        choice = heal_here.quickest_heal(self.DEFICIT, safe_here=True, can_mark=True, learned={"rest": 2.8, "field": 2.7})
        self.assertEqual(choice["way"], "rest here")
        self.assertIn("mark and hub", choice["other"])

    def test_without_a_mark_the_walk_back_counts(self):
        learned = {"rest": 2.8, "field": 1.5}
        self.assertEqual(heal_here.quickest_heal(self.DEFICIT, True, can_mark=True, learned=learned)["way"], "mark and hub")
        self.assertEqual(heal_here.quickest_heal(self.DEFICIT, True, can_mark=False, learned=learned)["way"], "rest here")
        self.assertEqual(heal_here.quickest_heal(self.DEFICIT, False, can_mark=False, learned=learned)["way"], "hub")

    def test_mobs_clear(self):
        self.assertTrue(heal_here.mobs_clear(TOP, []))
        self.assertTrue(heal_here.mobs_clear(TOP, [(TOP[0] + heal_here.MOBS_CLEAR + 1, TOP[1], TOP[2])]))
        self.assertFalse(heal_here.mobs_clear(TOP, [(TOP[0] + 500, TOP[1], TOP[2])]))
        self.assertFalse(heal_here.mobs_clear(None, []), "where he stands unknown: not safe")


class HowFar(unittest.TestCase):
    """The user, 2026-11-29: "is there any other way to maybe make it so he doesnt heal to full
    every time" "maybe just like if he is above 60% he keeps questing"."""

    def test_he_heals_from_60_to_70_percent(self):
        self.assertEqual((heal_here.HEAL_FROM, heal_here.heal_target(None), heal_here.heal_target([])), (0.60, 0.70, 0.70))

    def test_further_where_the_zone_s_duels_cost_more(self):
        self.assertEqual(heal_here.heal_target([0.463]), 0.70, "the Nirini duel (879 to 472) is covered at 70%")
        self.assertEqual(heal_here.heal_target([0.2, 0.72, 0.3]), 0.82)
        self.assertEqual(heal_here.heal_target([0.99]), 0.95, "never past 95%")
        self.assertEqual(heal_here.heal_target([0.9, 0.2, 0.2, 0.2]), 0.70, "the last three only")

    def test_what_a_duel_cost(self):
        learned, share = heal_here.fight_cost_step({}, RAMP, 879, 472, 879)
        self.assertEqual((share, learned), (0.463, {RAMP: [0.463]}))
        learned, share = heal_here.fight_cost_step(learned, RAMP, 600, 1, 879)
        self.assertEqual(share, round(600 / 879, 3), "a lost duel cost at least all he went in with")
        learned, share = heal_here.fight_cost_step(learned, RAMP, 500, 650, 879)
        self.assertEqual(share, 0.0, "a duel he healed in cost nothing")
        learned, _ = heal_here.fight_cost_step(learned, RAMP, 879, 800, 879)
        self.assertEqual(len(learned[RAMP]), heal_here.FIGHTS_KEPT)
        self.assertEqual(heal_here.fight_cost_step(learned, None, 879, 800, 879), (learned, None))

    def test_the_zones_kept_are_the_latest(self):
        learned = {}
        for n in range(heal_here.ZONES_KEPT + 5):
            learned, _ = heal_here.fight_cost_step(learned, f"Z{n}", 500, 400, 879)
        learned, _ = heal_here.fight_cost_step(learned, "Z10", 500, 400, 879)
        self.assertEqual(len(learned), heal_here.ZONES_KEPT)
        self.assertNotIn("Z0", learned)
        self.assertEqual(list(learned)[-1], "Z10")


class Rates(unittest.TestCase):
    """heal_here.regen_step: how fast health comes back, learned wherever he is."""

    def walk(self, steps, zone=HUB, where="rest", learned=None, maximum=879):
        sample, changed_any = None, False
        for seconds, health in steps:
            sample, learned, changed = heal_here.regen_step(sample, zone, where, health, maximum, 1000.0 + seconds, learned or {})
            changed_any = changed_any or changed
        return learned, changed_any

    def test_a_steady_gain_is_learned(self):
        learned, changed = self.walk([(0, 565), (10, 593), (20, 621)])
        self.assertTrue(changed)
        self.assertAlmostEqual(learned["rest"], 2.8, places=1)

    def test_a_wisp_or_a_potion_is_not_regeneration(self):
        learned, changed = self.walk([(0, 400), (16, 879 - 1)])
        self.assertFalse(changed)
        self.assertEqual(learned, {})

    def test_a_fall_or_another_zone_starts_over(self):
        sample, learned, _ = heal_here.regen_step(None, HUB, "rest", 500, 879, 0.0, {})
        sample, learned, changed = heal_here.regen_step(sample, RAMP, "field", 540, 879, 20.0, learned)
        self.assertFalse(changed)
        self.assertEqual(sample["zone"], RAMP)
        sample, learned, changed = heal_here.regen_step(sample, RAMP, "field", 300, 879, 40.0, learned)
        self.assertFalse(changed)
        self.assertEqual(sample["hp"], 300)

    def test_full_health_keeps_no_sample(self):
        sample, _learned, _ = heal_here.regen_step(None, HUB, "rest", 879, 879, 0.0, {})
        self.assertIsNone(sample)

    def test_the_field_rate_is_its_own(self):
        learned, _ = self.walk([(0, 500), (20, 540)], zone=RAMP, where="field", learned={"rest": 2.8})
        self.assertEqual(learned["rest"], 2.8)
        self.assertAlmostEqual(learned["field"], 2.0, places=1)


class Label:
    def __init__(self, text): self.text = text
    async def maybe_text(self): return self.text


class Button:
    def __init__(self, world): self.world = world
    async def is_control_grayed(self): return self.world.mark is None or self.world.grey_for_a_moment


class Position:
    def __init__(self, xyz): self.x, self.y, self.z = xyz

    def distance(self, other):
        return ((self.x - other.x) ** 2 + (self.y - other.y) ** 2 + (self.z - other.z) ** 2) ** 0.5


class Mob:
    def __init__(self, xyz): self.xyz = xyz
    async def location(self): return Position(self.xyz)


class Stats:
    def __init__(self, world): self.world = world
    async def current_hitpoints(self): return self.world.health
    async def max_hitpoints(self): return 879
    async def current_mana(self): return self.world.mana
    async def max_mana(self): return 109
    async def potion_charge(self): return self.world.potions


class World:
    """Mark Location costs 5 mana and needs it; Recall goes to the mark (or `recall_to`)."""

    def __init__(self, zone=RAMP, at=TOP, mana=100, health=475):
        self.zone, self.at, self.mana, self.health = zone, at, mana, health
        self.mark, self.recall_to, self.cool_down = None, None, 0
        self.keys, self.mobs, self.safety_trips = [], [], 0
        self.potions = 0.0
        self.grey_for_a_moment = False   # the Recall button just after a new mark...
        self.grey_after_mark = False     # ...when this is set

    async def window(self, root, path):
        if path == heal_here.RECALL_BUTTON:
            return Button(self)
        if path == heal_here.RECALL_TIMER:
            return Label(f"<center>{self.cool_down}</center>" if self.cool_down else "")
        return None

    async def send_key(self, key, seconds=0):
        self.keys.append(key.name)
        if key.name == "PAGE_DOWN" and self.mana >= 5:
            self.mana -= 5
            self.mark = (self.zone, self.at)
            self.grey_for_a_moment = self.grey_after_mark
        elif key.name == "PAGE_UP":
            target = self.recall_to or self.mark
            if target:
                self.zone, self.at = target

    async def zone_name(self): return self.zone
    async def position(self): return Position(self.at)

    async def safety(self, client, health, from_the_hub_too=False):
        self.safety_trips += 1
        self.zone, self.at = HUB, (0.0, 0.0, 0.0)

    async def get_mobs(self):
        return [Mob(xyz) for xyz in self.mobs]


class Trips(fakes.EngineTestCase):
    def setUp(self):
        super().setUp()
        engine = self.engine
        real_sleep = asyncio.sleep

        async def no_wait(seconds, *args, **kwargs):
            await real_sleep(0)
        self.patch(asyncio, "sleep", no_wait)
        self.world = World()
        sprinter = mock.Mock()
        sprinter.get_mobs = self.world.get_mobs
        sprinter.get_health_wisps = mock.AsyncMock(return_value=[])
        sprinter.get_mana_wisps = mock.AsyncMock(return_value=[])
        sprinter.find_safe_entities_from = mock.AsyncMock(return_value=[])
        for name, value in (("get_window_from_path", self.world.window), ("go_to_safety", self.world.safety),
                            ("SprintyClient", lambda client: sprinter), ("is_free", mock.AsyncMock(return_value=True)),
                            ("home_leads_to", mock.AsyncMock(return_value=None)), ("zone_map", lambda zone: {})):
            self.patch(engine, name, value)
        self.patch(engine.PLACES, "rest_zones", lambda: {HUB})
        for store in (engine.HEAL_RATES, engine.FIGHT_COSTS):
            store.write({})
            self.addCleanup(store.write, {})
        engine.state["waypoint"] = None
        engine.recovery.update(active=False, rest_here=None, left_the_street=False, dorm_tried=0.0, regen_sample=None,
                               potion_tried=False, hub_zone=None, last_hp=0, last_mp=0, last_gain=0.0)
        self.flags = dict(engine.flags)
        engine.flags.update(healthGuard=True, potions=False)
        self.addCleanup(engine.flags.update, self.flags)
        body = mock.Mock()
        body.position = self.world.position
        self.wizard = self.client(stats=Stats(self.world), send_key=self.world.send_key, zone_name=self.world.zone_name,
                                  is_loading=mock.AsyncMock(return_value=False), in_battle=self.in_battle,
                                  root_window=object(), body=body)
        self.dueling = False

    async def in_battle(self):
        return self.dueling

    def patch(self, target, name, value):
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def guard(self):
        return self.run_async(self.engine.health_guard(self.wizard))

    # -- the trip and the way back

    def test_a_heal_trip_marks_the_spot_and_recalls_once_he_is_well(self):
        self.run_async(self.engine.heal_trip(self.wizard, 300))
        self.assertEqual(self.world.zone, HUB)
        self.assertEqual(self.engine.state["waypoint"]["zone"], RAMP)
        self.run_async(self.engine.back_from_healing(self.wizard))
        self.assertEqual((self.world.zone, self.world.at), (RAMP, TOP))
        self.assertEqual(self.events("waypoint_marked")[0]["why"], "health")
        self.assertEqual(len(self.events("waypoint_recalled")), 1)
        self.assertIsNone(self.engine.state["waypoint"])

    def test_leaving_to_heal_he_does_not_wait_for_the_recall_cool_down(self):
        self.world.cool_down = 30
        self.run_async(self.engine.heal_trip(self.wizard, 300))
        self.assertEqual(self.world.zone, HUB, "gone to safety at once")
        self.assertNotIn("PAGE_DOWN", self.world.keys)
        self.assertEqual(self.events("waypoint_not_marked")[0]["reason"], "the Recall cool-down is running")

    def test_without_mana_for_the_mark_there_is_no_recall(self):
        # A Recall then would go to an older mark, anywhere.
        self.world.mana = 2
        self.world.recall_to = (OTHER_WORLD, (0.0, 0.0, 0.0))
        self.run_async(self.engine.heal_trip(self.wizard, 300))
        self.run_async(self.engine.back_from_healing(self.wizard))
        self.assertNotIn("PAGE_UP", self.world.keys)
        self.assertEqual(self.world.zone, HUB)

    def test_no_mark_where_the_trip_would_not_move_him(self):
        self.world.zone = HUB
        self.run_async(self.engine.heal_trip(self.wizard, 300))
        self.assertNotIn("PAGE_DOWN", self.world.keys)

    def test_a_recall_that_lands_elsewhere_is_reported(self):
        self.run_async(self.engine.heal_trip(self.wizard, 300))
        self.world.recall_to = ("Krokotopia/KT_Pyramid/KT_Hall", (0.0, 0.0, 0.0))
        self.run_async(self.engine.back_from_healing(self.wizard))
        failed = self.events("waypoint_recall_failed")
        self.assertEqual([(e["zone"], e["wanted"]) for e in failed], [("Krokotopia/KT_Pyramid/KT_Hall", RAMP)])
        self.assertEqual(self.world.keys.count("PAGE_UP"), 1, "not pressed again once it took him elsewhere")

    # -- the health guard's choice

    def test_mobs_near_and_no_wisps_mark_hub_and_recall(self):
        self.world.mobs = [(TOP[0] + 600, TOP[1], TOP[2])]
        self.assertTrue(self.guard())
        self.assertEqual(self.events("heal_choice")[0]["way"], "mark and hub")
        self.assertEqual(self.world.zone, HUB)
        self.assertIn("PAGE_DOWN", self.world.keys)
        self.world.health = 879
        self.assertFalse(self.guard(), "well again: questing goes on")
        self.assertEqual((self.world.zone, self.world.at), (RAMP, TOP), "recalled to the ramp's top")

    def test_no_mob_near_and_resting_as_quick_he_rests_where_he_stands(self):
        self.engine.HEAL_RATES.write({"rest": 2.8, "field": 2.8})
        self.assertTrue(self.guard())
        self.assertEqual(self.events("heal_choice")[0]["way"], "rest here")
        self.assertEqual((self.world.zone, self.world.safety_trips), (RAMP, 0))
        self.assertNotIn("PAGE_DOWN", self.world.keys)
        self.world.health = 879
        self.assertFalse(self.guard())
        self.assertTrue(self.events("health_recovery_done")[0]["rested_here"])

    def test_a_mob_coming_near_while_he_rests_sends_him_off_marked(self):
        self.engine.HEAL_RATES.write({"rest": 2.8, "field": 2.8})
        self.guard()
        self.world.mobs = [(TOP[0] + 300, TOP[1], TOP[2])]
        self.world.health = 520
        self.engine.recovery["rest_here"]["checked"] = time.time() - self.engine.REST_HERE_LOOK_EVERY - 1
        self.assertTrue(self.guard())
        self.assertEqual(self.events("heal_rest_here_left")[0]["reason"], "a mob came near")
        self.assertEqual(self.world.zone, HUB)
        self.assertEqual(self.engine.state["waypoint"]["zone"], RAMP)

    # -- potions out of a duel

    def drink(self):
        async def use_potion(client):
            self.world.potions -= 1
            self.world.health, self.world.mana = 879, 109
        return mock.patch.object(self.engine.deimos_utils, "use_potion", use_potion)

    def test_the_last_potion_is_kept_for_a_duel(self):
        # 2026-11-29 05:13:50: drunk at 280 health beside the boss, then none for the boss.
        self.engine.flags["potions"] = True
        self.world.potions, self.world.health = 1.0, 280
        self.world.mobs = [(TOP[0] + 600, TOP[1], TOP[2])]
        with self.drink():
            self.assertTrue(self.guard())
        self.assertEqual(self.world.potions, 1.0)
        self.assertEqual(self.events("potion_kept")[0]["reason"], "the last one is kept for a duel")
        self.assertEqual(self.events("heal_choice")[0]["way"], "mark and hub")

    def test_a_spare_potion_is_drunk(self):
        self.engine.flags["potions"] = True
        self.world.potions, self.world.health = 2.0, 280
        with self.drink():
            self.assertTrue(self.guard())
        self.assertEqual(self.events("potion_drunk")[0]["potions_left"], 1.0)
        self.assertEqual(self.world.safety_trips, 0)

    def test_the_last_potion_goes_on_mana_resting_does_not_bring_back(self):
        self.engine.flags["potions"] = True
        self.world.potions, self.world.health, self.world.mana = 1.0, 800, 20
        with self.drink():
            self.assertTrue(self.guard())
        self.assertEqual(self.events("potion_drunk")[0]["mana"], 109)

    # -- how far he heals

    def test_above_60_percent_questing_goes_on(self):
        self.world.health = 540   # 61%
        self.assertFalse(self.guard())
        self.assertEqual(self.events("health_recovery_start"), [])

    def test_he_goes_on_at_70_percent_not_95(self):
        self.world.mobs = [(TOP[0] + 600, TOP[1], TOP[2])]
        self.guard()
        self.assertEqual(self.events("health_recovery_start")[0]["until"], round(0.70 * 879))
        self.world.health = 610
        self.assertTrue(self.guard(), "69%: still resting in the hub")
        self.world.health = 616
        self.assertFalse(self.guard())
        self.assertEqual((self.world.zone, self.world.at), (RAMP, TOP), "recalled at 70%")

    # -- mana in a heal for health

    def test_a_heal_for_health_does_not_wait_for_the_mana_the_mark_cost(self):
        # 2026-11-29 06:01: 90 of 111 mana, the Mark took 10, and he sat in the hub until 80%.
        self.world.mana = 81
        self.world.mobs = [(TOP[0] + 600, TOP[1], TOP[2])]
        self.guard()
        self.assertEqual(self.world.mana, 76)   # 70% of 109
        self.world.health = 616
        self.assertFalse(self.guard(), "70% health, mana well above the 30% line")
        self.assertEqual(self.world.zone, RAMP)

    def test_with_mana_below_the_line_he_waits_for_80_percent(self):
        self.world.mana = 30   # 28%
        self.world.health = 400
        self.guard()
        self.world.health, self.world.mana = 700, 80
        self.assertTrue(self.guard(), "73% mana: not yet")
        self.world.mana = 88
        self.assertFalse(self.guard())

    def test_mana_falling_below_the_line_during_a_heal_counts(self):
        self.world.mobs = [(TOP[0] + 600, TOP[1], TOP[2])]
        self.guard()
        self.world.mana = 20
        self.world.health = 700
        self.assertTrue(self.guard())
        self.world.mana = 88
        self.assertFalse(self.guard())

    def test_one_mark_press_when_the_mana_went(self):
        # 06:07:56 and 06:07:58: pressed twice, 20 mana, because the button looked grey.
        self.world.mark = (RAMP, (0.0, 0.0, 0.0))   # an older mark: the button was on
        self.world.grey_after_mark = True
        self.assertTrue(self.run_async(self.engine.set_waypoint(self.wizard, "health", wait=False)))
        self.assertEqual(self.world.keys.count("PAGE_DOWN"), 1)
        self.assertEqual(self.world.mana, 95)

    def test_the_zone_clock_is_kept_by_the_watchdog(self):
        with open(fakes.ENGINE_FILE, encoding="utf-8") as f:
            source = f.read()
        watchdog = source[source.index("async def watchdog"):]
        watchdog = watchdog[:watchdog.index("\nasync def ")]
        self.assertIn("teleport_governor.LEDGER.see_zone(now[\"zone\"], time.time(), world_state.loading_ended_at())", watchdog)

    def test_where_duels_cost_more_he_heals_further(self):
        self.engine.note_fight_cost(RAMP, 879, 246, 879)   # 72% of his health in one duel
        self.assertEqual(self.events("fight_cost")[0]["heal_to"], 0.82)
        self.world.mobs = [(TOP[0] + 600, TOP[1], TOP[2])]
        self.guard()
        self.world.health = 700
        self.assertTrue(self.guard(), "80%: not enough for the ramp's duels")
        self.world.health = 721
        self.assertFalse(self.guard())

    def test_a_duel_s_cost_is_learned_in_the_combat_loop(self):
        with open(fakes.ENGINE_FILE, encoding="utf-8") as f:
            source = f.read()
        loop = source[source.index("async def combat_loop"):source.index("async def dialogue_loop")]
        self.assertIn('note_fight_cost(before["zone"], before["health"], after,', loop)

    def test_health_is_learned_out_of_duels_only(self):
        # Above the guard's line, out on the ramp: questing goes on, and the rates are learned.
        self.world.health = 650
        self.assertFalse(self.guard())
        self.world.health, self.dueling = 710, True     # a heal spell in a duel, 20 s on
        self.engine.recovery["regen_sample"]["at"] -= 20
        self.guard()
        self.dueling = False
        self.guard()
        self.assertEqual(self.engine.HEAL_RATES.read({}), {}, "measured from after the duel")
        self.engine.recovery["regen_sample"]["at"] -= 20
        self.world.health = 750
        self.guard()
        self.assertAlmostEqual(self.engine.HEAL_RATES.read({})["field"], 2.0, places=1)

    def test_the_guard_leaves_only_by_heal_trip(self):
        with open(fakes.ENGINE_FILE, encoding="utf-8") as f:
            source = f.read()
        guard = source[source.index("async def health_guard"):source.index("REST_HERE_LOOK_EVERY = ")]
        self.assertFalse("await go_to_safety(" in guard, "the guard leaves by heal_trip, which marks first")
        self.assertEqual(guard.count("await back_from_healing(client)"), 2)


if __name__ == "__main__":
    unittest.main()
