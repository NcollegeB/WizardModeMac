"""Offline tests for Engine/places.py: home, its way out, hubs, the zone to walk through and the
zones to look for wisps in, all found with no place named in the engine.

The world below is made up ("Moonvale"), so nothing here can lean on Wizard City.

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import places  # noqa: E402

GATE, SQUARE, QUAY, MARKET = "Moonvale/MV_Gate", "Moonvale/MV_Square", "Moonvale/MV_Quay", "Moonvale/MV_Market"
LIGHTHOUSE, CRYPT, TOWER = "Moonvale/MV_Streets/MV_Lighthouse", "Moonvale/MV_Streets/MV_Crypt", "Moonvale/MV_Tower"
SHOP, ROOM = "Moonvale/Interiors/MV_Shop", "Moonvale/Interiors/MV_Housing_Room"
HOUSE = "Housing_MV_Cottage/Interior"
OTHER_HUB = "Sunreach/SR_Hub"

# Lines as wizsprinter's traversalData/zoneMap.txt writes them: a tree from the world's Spiral
# door room, each line a link between two zones, indented by depth.
ZONE_MAP = f"""WORLD - Moonvale
ZONEDOOR;{GATE}
\t{GATE};{SQUARE}
\t\t{SQUARE};{SHOP}
\t\t{SQUARE};{MARKET}
\t\t\t{MARKET};{LIGHTHOUSE}
\t\t{SQUARE};{QUAY}
\t\t\t{QUAY};{CRYPT}
\t\t\t\t{CRYPT};{TOWER}
END
WORLD - Sunreach
ZONEDOOR;Sunreach/SR_Door
\tSunreach/SR_Door;{OTHER_HUB}
END
""".splitlines()


def deimos_home_route(zone):
    """Shaped like Deimos's navigate_to_ravenwood: the homes it knows are only in its code."""
    match zone:
        case "Moonvale/Interiors/MV_Housing_Room":
            return 70.15, 9.41
        case "Housing_MV_Cottage/Interior":
            return "spiral door"
    return None


def deimos_world_trip(world):
    """Shaped like Deimos's to_world: a constant list of every world's hub."""
    hubs = ["Moonvale/MV_Square", "Sunreach/SR_Hub"]
    names = ["Moonvale", "Sunreach"]
    return hubs[names.index(world)]


def deimos_potion_trip(zone):
    if zone != "Moonvale/MV_Square":
        return "mark"
    return "</center>"


class Clock:
    def __init__(self):
        self.now = 1_000_000.0

    def __call__(self):
        return self.now


def make(store=None, clock=None):
    return places.Places(store_file=store, home_zones=places.zones_in(deimos_home_route),
                         hubs=places.zones_in(deimos_world_trip), now=clock or Clock())


class DeimosConstants(unittest.TestCase):
    def test_zone_names_come_out_of_deimos_functions(self):
        self.assertEqual(places.zones_in(deimos_home_route), [ROOM, HOUSE])
        self.assertEqual(places.zones_in(deimos_world_trip), [SQUARE, OTHER_HUB])
        self.assertEqual(places.zones_in(deimos_potion_trip), [SQUARE], "markup is not a zone")
        self.assertEqual(places.zones_in(None), [])


class ZoneMap(unittest.TestCase):
    def test_links_go_both_ways_and_stay_in_their_world(self):
        graph = places.zone_graph(ZONE_MAP, "Moonvale")
        self.assertIn(SQUARE, graph[MARKET])
        self.assertIn(MARKET, graph[SQUARE])
        self.assertNotIn(OTHER_HUB, graph)
        self.assertNotIn("WORLD - Moonvale", graph)

    def test_nearest_first_never_through_a_walled_zone(self):
        graph = places.zone_graph(ZONE_MAP, "Moonvale")
        near = places.by_distance(graph, SQUARE)
        self.assertEqual(near[:4], [(GATE, 1), (SHOP, 1), (MARKET, 1), (QUAY, 1)])
        self.assertEqual(dict(near)[TOWER], 3)
        walled = places.by_distance(graph, SQUARE, avoid=lambda z: z == CRYPT)
        self.assertNotIn(CRYPT, dict(walled))
        self.assertNotIn(TOWER, dict(walled), "only reached through the walled zone")
        self.assertEqual(places.by_distance(graph, "Moonvale/Somewhere_Off_The_Map"), [])


class Home(unittest.TestCase):
    def test_before_the_game_shows_it_home_is_the_one_deimos_knows_in_a_world(self):
        known = make()
        self.assertEqual(known.home(), ROOM, "the house Deimos knows lies in no world with a hub")
        self.assertTrue(known.is_home(ROOM))
        self.assertTrue(known.is_home(HOUSE), "any home Deimos knows is left by its door")
        self.assertFalse(known.is_home(SQUARE))
        self.assertTrue(known.home_in("Moonvale"))
        self.assertIsNone(known.arrival())

    def test_the_home_teleport_teaches_home_and_where_it_puts_him(self):
        known = make()
        self.assertTrue(known.learn_home(ROOM, (29.56, 4.14, 0.0)))
        self.assertEqual(known.arrival(), (29.56, 4.14, 0.0))
        self.assertFalse(known.learn_home(ROOM, (29.56, 4.14, 0.0)), "nothing new")

    def test_a_wizard_with_a_house_rests_in_the_hub_not_at_home(self):
        known = make()
        known.learn_home(HOUSE, (10.0, 20.0, 0.0))
        self.assertEqual(known.home(), HOUSE)
        self.assertFalse(known.home_in("Moonvale"), "the home teleport would take him out of the world")
        self.assertTrue(known.is_home(HOUSE))

    def test_where_home_leads_and_the_zone_to_walk_through(self):
        known, graph = make(), places.zone_graph(ZONE_MAP, "Moonvale")
        self.assertFalse(known.is_pass_through(GATE, graph))
        known.learn_home(ROOM, (1.0, 2.0, 0.0))
        known.learn_home_exit(ROOM, GATE)
        self.assertEqual(known.leads_to(), GATE)
        self.assertTrue(known.is_pass_through(GATE, graph), "home's door leads here and the hub is next door")
        self.assertFalse(known.is_pass_through(SQUARE, graph), "the hub itself is for resting")
        self.assertFalse(known.is_pass_through(QUAY, graph))
        self.assertTrue(make().is_pass_through(GATE, graph, leads_to=GATE), "from the door data alone")
        self.assertFalse(make().is_pass_through(LIGHTHOUSE, graph, leads_to=LIGHTHOUSE), "no hub next to it")

    def test_a_new_home_forgets_the_old_one_s_way_out(self):
        known = make()
        known.learn_home(ROOM, (1.0, 2.0, 0.0))
        known.learn_home_exit(ROOM, GATE)
        known.learn_home(HOUSE, (5.0, 5.0, 0.0))
        self.assertIsNone(known.leads_to())
        self.assertEqual(known.arrival(), (5.0, 5.0, 0.0))


class Hubs(unittest.TestCase):
    def test_deimos_hubs_and_learned_ones_are_for_resting(self):
        known = make()
        self.assertTrue(known.is_rest(SQUARE))
        self.assertFalse(known.is_rest(MARKET))
        known.learn_hub("Moonvale", MARKET)
        self.assertTrue(known.is_rest(MARKET))
        self.assertEqual(known.hub_of("Moonvale"), MARKET, "where the game's Go To Hub key lands wins")
        self.assertEqual(known.hub_of("Sunreach"), OTHER_HUB)
        known.learn_hub("Sunreach", MARKET)
        self.assertEqual(known.hub_of("Sunreach"), OTHER_HUB, "a hub is in its own world")


class Wisps(unittest.TestCase):
    def setUp(self):
        self.clock = Clock()
        self.known = make(clock=self.clock)
        self.graph = places.zone_graph(ZONE_MAP, "Moonvale")

    def zones(self, **kw):
        return self.known.wisp_zones(self.graph, SQUARE, "mana", **kw)

    def test_nearest_first_with_no_names(self):
        self.assertEqual(self.zones(), [GATE, SHOP, MARKET, QUAY])

    def test_zones_with_wisps_seen_count_a_step_nearer(self):
        self.known.note_wisps(LIGHTHOUSE, mana=3)
        self.assertEqual(self.zones()[0], LIGHTHOUSE)
        self.known.note_wisps(CRYPT, health=2)
        self.assertNotEqual(self.zones()[1], CRYPT, "health wisps do not make a mana zone")

    def test_a_zone_without_any_is_left_out_for_a_while(self):
        self.known.note_wisps(GATE, mana=0, health=0)
        self.known.note_wisps(SHOP, mana=0)
        self.assertEqual(self.zones(), [MARKET, QUAY, LIGHTHOUSE, CRYPT])
        self.clock.now += places.EMPTY_FOR + 1
        self.assertEqual(self.zones()[:2], [GATE, SHOP], "looked at again later")

    def test_unreached_and_walled_zones_are_skipped(self):
        self.known.note_unreached(GATE)
        self.assertNotIn(GATE, self.zones(most=10))
        self.assertNotIn(QUAY, self.zones(most=10, avoid=lambda z: z == QUAY))
        self.assertNotIn(TOWER, self.zones(most=10, avoid=lambda z: z == CRYPT), "never through a walled zone")
        self.clock.now += places.UNREACHED_FOR + 1
        self.assertIn(GATE, self.zones(most=10))
        self.known.note_unreached(GATE)
        self.known.note_wisps(GATE, mana=2)
        self.assertEqual(self.zones()[0], GATE, "reached at last, with wisps")

    def test_most(self):
        self.assertEqual(len(self.zones(most=2)), 2)


class TheWayOut(unittest.TestCase):
    ARRIVAL = (30.0, 4.0, 0.0)

    def test_a_door_seen_wins_then_a_named_one_then_the_navigator(self):
        named = {"from": ROOM, "to": GATE, "spot": [70.0, 9.0, 0.0], "volume": "TeleportVol (Gate Exit)", "source": "named"}
        seen = dict(named, volume="Door", spot=[60.0, 0.0, 0.0], source="seen")
        gate = dict(named, source="navigator", volume="")
        self.assertEqual(places.exit_door(ROOM, [gate, named, seen], {}, self.ARRIVAL), seen)
        self.assertEqual(places.exit_door(ROOM, [gate, named], {}, self.ARRIVAL), named)
        self.assertEqual(places.exit_door(ROOM, [gate], {}, self.ARRIVAL), gate)
        other = dict(seen, **{"from": SQUARE})
        self.assertIsNone(places.exit_door(ROOM, [other], {}, None), "a door out of another zone is not this one's")

    def test_with_no_known_door_the_zone_file_door_nearest_the_arrival(self):
        doorish = {"TeleportVol_Exit": (72.0, 9.0, 0.0), "TeleportVol_Closet": (-300.0, 5.0, 0.0)}
        door = places.exit_door(ROOM, [], doorish, self.ARRIVAL)
        self.assertEqual((door["volume"], door["spot"], door["to"], door["source"]),
                         ("TeleportVol_Exit", [72.0, 9.0, 0.0], None, "zone file"))

    def test_several_doors_and_nothing_to_tell_them_apart(self):
        doorish = {"A": (72.0, 9.0, 0.0), "B": (-300.0, 5.0, 0.0)}
        self.assertIsNone(places.exit_door(ROOM, [], doorish, None))
        self.assertEqual(places.exit_door(ROOM, [], {"A": (72.0, 9.0, 0.0)}, None)["volume"], "A")
        self.assertIsNone(places.exit_door(ROOM, [], {}, self.ARRIVAL))


class Store(unittest.TestCase):
    def test_kept_across_restarts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "places.json")
            known = make(path)
            known.learn_home(ROOM, (29.56, 4.14, 0.0))
            known.learn_home_exit(ROOM, GATE)
            known.learn_hub("Moonvale", MARKET)
            known.note_wisps(LIGHTHOUSE, mana=2, health=1)
            again = make(path)
            self.assertEqual((again.home(), again.arrival(), again.leads_to()), (ROOM, (29.56, 4.14, 0.0), GATE))
            self.assertEqual(again.hub_of("Moonvale"), MARKET)
            self.assertEqual(again.wisp_zones(places.zone_graph(ZONE_MAP, "Moonvale"), SQUARE)[0], LIGHTHOUSE)
            self.assertFalse(os.path.exists(path + ".tmp"))

    def test_a_broken_or_old_file_starts_afresh(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "places.json")
            for body in ("{not json", json.dumps([1, 2]), json.dumps({"version": 99, "home": {"zone": HOUSE}}),
                         json.dumps({"version": places.VERSION, "home": "nonsense", "wisps": []})):
                with open(path, "w", encoding="utf-8") as f:
                    f.write(body)
                known = make(path)
                self.assertEqual(known.home(), ROOM)
                known.note_wisps(GATE, mana=1)   # and it can be written again


if __name__ == "__main__":
    unittest.main()
