"""Inside a dungeon or a small room he fights the enemies in the way, and after a defeat he
rejoins or recovers (the user, 2026-11-29).

Live, 2026-11-29 (member run, Sunken City with a Team Up group): through the tower's door
(WizardCity/WC_Streets/Interiors/WC_Sunken_City_T2) he waited out the new zone's 20 s, jumped
1,822 units at the quest arrow past the wraiths, the game pulled him back, and the wraiths'
duel started at the door 2.5 s later. After it, at 249 of 851 health, the health guard took him
home to the dorm, out of the dungeon. The user: "he tries to teleport and skip the enemies even
though you can't"; "it was just a building he entered"; "the room is small"; "if he gets defeated
he rejoins or he walks to the life fountain or something"; "idk if this is something he can
always find".

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import contextlib
import os
import struct
import sys
import tempfile
import time
import unittest
import zlib
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "Engine"))
sys.path.insert(0, HERE)
import dungeon  # noqa: E402
import fakes  # noqa: E402

STREET = "WizardCity/WC_Streets/WC_Triton"
DUNGEON = "WizardCity/WC_Streets/WC_Sunken_City"
TOWER = "WizardCity/WC_Streets/Interiors/WC_Sunken_City_T2"
DORM = "WizardCity/Interiors/WC_Housing_Dorm_Interior"
SPIRAL = "Krokotopia/KT_WorldTeleporter"
# The tower as the run saw it: in at the door, the arrow across the room, the wraiths on the way.
DOOR, ARROW, WRAITHS = (7.0, -918.0, 2.0), (288.0, 882.0, 2.0), (-38.0, -551.0, 2.0)


def nav_file(points):
    """A zone.nav as the game writes it (Deimos's parse_nav_data): count, highest index, a short,
    then x, y, z and the index per vertex, then the edges."""
    data = struct.pack("<hhh", len(points), len(points), 0)
    for index, (x, y, z) in enumerate(points):
        data += struct.pack("<fffh", x, y, z, index)
    return data + struct.pack("<i", 0)


def wad_bytes(files):
    names = list(files)
    offset = 5 + 8 + 1 + sum(21 + len(name) + 1 for name in names)
    table, body = b"", b""
    for name in names:
        packed = zlib.compress(files[name])
        table += struct.pack("<IIIBII", offset + len(body), len(files[name]), len(packed), 1, 0,
                             len(name) + 1) + name.encode() + b"\0"
        body += packed
    return b"KIWAD" + struct.pack("<II", 2, len(names)) + b"\0" + table + body


class ZoneSize(unittest.TestCase):
    def test_the_walking_map_gives_the_span(self):
        points = [(0, 0, 0), (1800, 100, 0), (900, -1700, 5)]
        self.assertEqual(dungeon.nav_points(nav_file(points)), [(0.0, 0.0, 0.0), (1800.0, 100.0, 0.0), (900.0, -1700.0, 5.0)])
        self.assertEqual(dungeon.span_of(dungeon.nav_points(nav_file(points))), 1800.0)
        self.assertIsNone(dungeon.span_of([]))

    def test_read_from_the_zone_archive(self):
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, "Root.wad"), "wb") as f:
                f.write(wad_bytes({"x.txt": b"x"}))
            with open(os.path.join(folder, TOWER.replace("/", "-") + ".wad"), "wb") as f:
                f.write(wad_bytes({"zone.nav": nav_file([(0, 0, 0), (2000, 3000, 0)])}))
            dungeon._spans.clear()
            self.addCleanup(dungeon._spans.clear)
            self.assertEqual(dungeon.zone_span(TOWER, folder), 3000.0)
            self.assertIsNone(dungeon.zone_span("WizardCity/Nowhere", folder), "no archive: not known")

    def test_what_counts_as_inside(self):
        self.assertEqual(dungeon.enclosed_here(TOWER, 3000.0), "small room")
        self.assertEqual(dungeon.enclosed_here(TOWER, None), "building", "the name, when the map cannot be read")
        self.assertEqual(dungeon.enclosed_here(TOWER, 9000.0), "building")
        self.assertIsNone(dungeon.enclosed_here(TOWER, 40000.0), "named a building, but as big as a street")
        self.assertIsNone(dungeon.enclosed_here(STREET, 30000.0))
        self.assertEqual(dungeon.enclosed_here("WizardCity/WC_Cave", 2500.0), "small room", "a room with no building name")
        self.assertEqual(dungeon.enclosed_here(DUNGEON, 30000.0, team_instance=True), "team instance")

    def test_the_spiral_door_room_and_rooms_with_no_enemies_are_not_inside(self):
        # Live, 2026-11-29: Krokotopia's Spiral door room, 4,845 units across, was taken for a room.
        self.assertIsNone(dungeon.enclosed_here(SPIRAL, 4845.0, passage=True))
        self.assertIsNone(dungeon.enclosed_here(TOWER, 3000.0, mobs=0), "nothing to fight through")
        self.assertEqual(dungeon.enclosed_here(TOWER, 3000.0, mobs=2), "small room")
        self.assertEqual(dungeon.enclosed_here(TOWER, 3000.0, mobs=None), "small room", "not counted: by its size")
        self.assertIsNone(dungeon.inside_why(SPIRAL, 4845.0, dungeon.Inside(), passage=True))


class InsideTheDungeon(unittest.TestCase):
    """No sigil needed: the user went through a building's door ("it was just a building he
    entered"). The dungeon is held through its inner doors until he is back out."""

    def test_the_team_dungeon_holds_through_the_towers_door(self):
        inside = dungeon.Inside()
        self.assertIsNone(inside.moved(STREET, None, None))
        kind, data = inside.enter(DUNGEON, "team up", outside=STREET)
        self.assertEqual((kind, data["outside"]), ("dungeon_entered", STREET))
        kind, data = inside.moved(TOWER, DUNGEON, "building")
        self.assertEqual(kind, "dungeon_inner_zone")
        self.assertTrue(inside.holds(TOWER) and inside.holds(DUNGEON))
        self.assertEqual(dungeon.inside_why("WizardCity/WC_Streets/WC_Sunken_City_Deep", 30000.0, inside), None)
        kind, _ = inside.moved("WizardCity/WC_Streets/WC_Sunken_City_Deep", TOWER, None)
        self.assertEqual(kind, "dungeon_inner_zone", "a big zone past an inner door is still the dungeon")
        self.assertEqual(dungeon.inside_why("WizardCity/WC_Streets/WC_Sunken_City_Deep", 30000.0, inside), "dungeon")

    def test_back_outside_ends_it(self):
        inside = dungeon.Inside()
        inside.moved(STREET, None, None)
        inside.moved(TOWER, STREET, "building")
        kind, data = inside.moved(STREET, TOWER, None)
        self.assertEqual((kind, data["how"]), ("dungeon_left", "back outside"))
        self.assertFalse(inside.active)

    def test_home_or_another_world_ends_it(self):
        for zone, home, how in ((DORM, True, "home"), ("Krokotopia/KT_Hub", False, "another world")):
            inside = dungeon.Inside()
            inside.enter(DUNGEON, "dungeon warning", outside=STREET)
            kind, data = inside.moved(zone, DUNGEON, "building" if home else None, home=home)
            self.assertEqual((kind, data["how"]), ("dungeon_left", how))
            self.assertFalse(inside.active, zone)

    def test_a_zone_he_was_in_outside_ends_it(self):
        inside = dungeon.Inside()
        inside.moved("WizardCity/WC_Hub", None, None)
        inside.moved(STREET, "WizardCity/WC_Hub", None)
        inside.moved(TOWER, STREET, "building")
        kind, _ = inside.moved("WizardCity/WC_Hub", TOWER, None)   # a defeat sent him to the Commons
        self.assertEqual(kind, "dungeon_left")

    def test_started_inside_an_open_zone_ends_it(self):
        inside = dungeon.Inside()
        inside.moved(TOWER, None, "building")
        self.assertTrue(inside.holds(TOWER))
        kind, _ = inside.moved(STREET, TOWER, None)
        self.assertEqual(kind, "dungeon_left", "no zone was known outside: an open one is outside")

    def test_out_into_another_building_starts_over(self):
        inside = dungeon.Inside()
        inside.moved(STREET, None, None)
        inside.moved(TOWER, STREET, "building")
        inside.moved(STREET, TOWER, None)
        kind, data = inside.moved("WizardCity/Interiors/WC_Shop", STREET, "building")
        self.assertEqual((kind, data["outside"]), ("dungeon_entered", STREET))


class WhichEnemies(unittest.TestCase):
    def test_near_the_goal_or_on_the_way(self):
        mobs = [("wraiths", WRAITHS), ("by the book", (300.0, 700.0, 2.0)), ("far corner", (-1800.0, 900.0, 2.0)),
                ("upstairs", (100.0, 0.0, 900.0))]
        found = dungeon.guards(DOOR, ARROW, mobs)
        self.assertEqual([key for key, _ in found], ["wraiths", "by the book"], "nearest first; the corner and the floor above are not in the way")

    def test_without_a_goal_the_enemies_near_him(self):
        found = dungeon.guards(DOOR, None, [("near", (300.0, -800.0, 2.0)), ("far", (300.0, 900.0, 2.0))])
        self.assertEqual([key for key, _ in found], ["near"])

    def test_ones_that_started_no_fight_are_left_out(self):
        self.assertEqual(dungeon.guards(DOOR, ARROW, [("wraiths", WRAITHS)], skip={"wraiths"}), [])

    def test_a_jump_lands_short_and_never_past(self):
        landing = dungeon.landing_short((0.0, 0.0, 0.0), (5000.0, 0.0, 10.0))
        self.assertEqual(landing, (5000.0 - dungeon.teleport_governor.limit("guard_stop_short"), 0.0, 10.0))
        self.assertIsNone(dungeon.landing_short((0.0, 0.0, 0.0), (300.0, 0.0, 0.0)), "that near he walks")

    def test_walking_inside_a_jump_only_alone_and_far(self):
        self.assertEqual(dungeon.how_to_reach(DOOR, WRAITHS), "walk")
        self.assertEqual(dungeon.how_to_reach((0.0, 0.0, 0.0), (6000.0, 0.0, 0.0)), "jump")
        self.assertEqual(dungeon.how_to_reach((0.0, 0.0, 0.0), (6000.0, 0.0, 0.0), teammates=True), "walk",
                         "with a team he walks: they see him")

    def test_fights_per_step_and_misses_per_enemy(self):
        tally = dungeon.GuardTally()
        for _ in range(dungeon.FIGHTS_PER_STEP):
            self.assertTrue(tally.may_fight("collect book"))
            tally.fought("collect book")
        self.assertFalse(tally.may_fight("collect book"))
        self.assertTrue(tally.may_fight("another step"))
        self.assertFalse(tally.may_fight("x", most=0))
        tally.missed("s", "k")
        self.assertEqual(tally.skip("s"), set())
        tally.missed("s", "k")
        self.assertEqual(tally.skip("s"), {"k"})
        self.assertTrue(tally.tell_once("s"))
        self.assertFalse(tally.tell_once("s"))


class AfterADefeat(unittest.TestCase):
    def test_rejoin_when_the_team_still_fights_in_the_dungeon(self):
        plan = dungeon.after_defeat(True, True, True, 600, 851, 0)
        self.assertEqual((plan["do"], plan["potion_first"]), ("rejoin", False))
        plan = dungeon.after_defeat(True, True, True, 100, 851, 2)
        self.assertEqual((plan["do"], plan["potion_first"]), ("rejoin", True), "very low: a potion first")

    def test_recover_otherwise(self):
        for still_inside, teamed, going, why in ((False, True, True, "the dungeon sent him out"),
                                                 (True, False, True, "no team with him"),
                                                 (True, True, False, "the team's fight is over")):
            plan = dungeon.after_defeat(still_inside, teamed, going, 100, 851, 1)
            self.assertEqual((plan["do"], plan["why"]), ("recover", why))

    def test_resting_needs_no_enemy_near(self):
        self.assertTrue(dungeon.rest_here(DOOR, [("far", ARROW)]))
        self.assertFalse(dungeon.rest_here(DOOR, [("wraiths", WRAITHS)]))

    def test_a_fountain_counts_only_when_he_got_something(self):
        self.assertTrue(dungeon.fountain_healed((250, 50), (851, 50), 851, 107))
        self.assertTrue(dungeon.fountain_healed((851, 20), (851, 107), 851, 107))
        self.assertFalse(dungeon.fountain_healed((250, 50), (255, 50), 851, 107), "the slow regain of standing still")
        self.assertTrue(dungeon.fountain_named(["WC_Fountain_Health", ""]))
        self.assertFalse(dungeon.fountain_named(["WC_Bookcase"]))


class Room:
    """A room of the game for the engine: where he is, the live enemies, the quest arrow. A duel
    starts when he comes within `circle` of an enemy that `engages`."""

    def __init__(self, zone=TOWER, at=DOOR, mobs=(), arrow=ARROW, circle=250.0, engages=True):
        self.zone, self.at, self.mobs, self.arrow = zone, at, dict(mobs), arrow
        self.circle, self.engages, self.battle = circle, engages, False
        self.walked, self.jumped, self.keys = [], [], []

    def place(self, x, y, z=None):
        self.at = (x, y, self.at[2] if z is None else z)
        if self.engages and any(dungeon.flat(self.at, spot) <= self.circle for spot in self.mobs.values()):
            self.battle = True


class RoomCase(fakes.EngineTestCase):
    def setUp(self):
        super().setUp()
        engine = self.engine
        self.room = Room()
        real_sleep = engine.asyncio.sleep

        async def quick(seconds, *a, **kw):
            await real_sleep(0)

        async def zone_size(zone):
            return {TOWER: 3000.0, STREET: 30000.0, DUNGEON: 30000.0, SPIRAL: 4845.0}.get(zone)

        async def live_mobs(client):
            return [(dungeon.mob_key(spot), spot, name) for name, spot in self.room.mobs.items()]

        async def names(client, entity):
            return [entity]

        async def free(client):
            return not self.room.battle

        async def walker(client):
            return None
        for patcher in (mock.patch.object(engine.asyncio, "sleep", quick),
                        mock.patch.object(engine, "zone_size", zone_size),
                        mock.patch.object(engine, "live_mobs", live_mobs),
                        mock.patch.object(engine, "entity_names", names),
                        mock.patch.object(engine, "is_free", free),
                        mock.patch.object(engine, "zone_walker", walker),
                        mock.patch.object(engine, "INSIDE", dungeon.Inside()),
                        mock.patch.object(engine, "GUARDS", dungeon.GuardTally()),
                        mock.patch.dict(engine.team_up, {"instance": None, "joining": False}),
                        mock.patch.dict(engine.state, {"way_clear": None, "after_defeat": None})):
            patcher.start()
            self.addCleanup(patcher.stop)

    def game(self):
        room = self.room
        client = self.client()

        async def zone_name():
            return room.zone

        async def no():
            return False

        async def in_battle():
            return room.battle

        async def position():
            return fakes.XYZ(*room.at)

        async def goto(x, y):
            room.walked.append((round(x), round(y)))
            room.place(x, y)

        async def teleport(_client, xyz, *a, **kw):
            room.jumped.append((round(xyz.x), round(xyz.y)))
            room.place(xyz.x, xyz.y, xyz.z)

        async def send_key(key, seconds=0.1):
            room.keys.append(key)

        async def arrow():
            return fakes.XYZ(*room.arrow) if room.arrow else fakes.XYZ(0, 0, 0)
        client.zone_name, client.is_loading, client.in_battle, client.goto, client.send_key = zone_name, no, in_battle, goto, send_key
        client.body = mock.Mock(position=position)
        client.quest_position = mock.Mock(position=arrow)
        client.stats = mock.Mock(current_hitpoints=mock.AsyncMock(return_value=851), max_hitpoints=mock.AsyncMock(return_value=851),
                                 current_mana=mock.AsyncMock(return_value=107), max_mana=mock.AsyncMock(return_value=107),
                                 potion_charge=mock.AsyncMock(return_value=0))
        patcher = mock.patch.object(type(client), "teleport", teleport, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        return client


class InTheRoom(RoomCase):
    def test_inside_the_enemy_on_the_way_is_fought_not_jumped_past(self):
        self.room.mobs = {"Wailing Wraith": WRAITHS, "Far Corner Wraith": (-1800.0, 900.0, 2.0)}
        client = self.game()
        went = self.run_async(self.engine.clear_the_way(client, "Find Magic Item Within the Tower in Sunken City"))
        self.assertTrue(went)
        self.assertTrue(self.room.battle, "the duel started: checked, not assumed")
        self.assertEqual(self.room.jumped, [], "no jump at the arrow past them")
        self.assertEqual(self.room.walked[0], (-38, -551), "walked straight up to the wraiths")
        first = self.events("guard_first")[0]
        self.assertEqual((first["why"], first["mob"], first["how"], first["left"]), ("small room", "Wailing Wraith", "walk", 1))
        self.assertEqual(len(self.events("guard_fight")), 1)

    def test_with_the_way_clear_deimos_takes_the_step(self):
        self.room.mobs = {"Far Corner Wraith": (-1800.0, 900.0, 2.0)}
        client = self.game()
        self.assertFalse(self.run_async(self.engine.clear_the_way(client, "Find Magic Item")))
        self.assertEqual((self.room.walked, self.room.jumped), ([], []))

    def test_on_a_street_nothing_changes(self):
        self.room.zone = STREET
        self.room.mobs = {"Wailing Wraith": WRAITHS}
        client = self.game()
        self.assertFalse(self.run_async(self.engine.clear_the_way(client, "Collect Book in Triton Avenue")))
        self.assertEqual(self.room.walked, [])
        self.assertEqual(self.events("guard_first"), [])

    def test_an_enemy_that_starts_no_fight_is_left_after_two_tries(self):
        self.room.mobs = {"Wraith Behind Glass": WRAITHS}
        self.room.engages = False
        client = self.game()
        engine = self.engine
        for _ in range(dungeon.ENGAGE_TRIES):
            self.assertTrue(self.run_async(engine.clear_the_way(client, "Find Magic Item")))
            engine.state["way_clear"] = None
        self.assertEqual(len(self.events("guard_not_engaged")), dungeon.ENGAGE_TRIES)
        self.assertFalse(self.run_async(engine.clear_the_way(client, "Find Magic Item")), "then Deimos's step goes on")

    def test_a_step_has_only_so_many_fights(self):
        self.room.mobs = {"Wailing Wraith": WRAITHS}
        client = self.game()
        engine = self.engine
        for _ in range(dungeon.FIGHTS_PER_STEP):
            engine.GUARDS.fought("find magic item")
        self.assertFalse(self.run_async(engine.clear_the_way(client, "Find Magic Item")))
        self.assertEqual(len(self.events("guards_left_alone")), 1)

    def test_far_alone_he_jumps_short_of_the_enemy(self):
        self.room.zone = DUNGEON
        self.room.at, self.room.arrow = (0.0, 0.0, 0.0), (9000.0, 0.0, 0.0)
        self.room.mobs = {"Wailing Wraith": (6000.0, 0.0, 0.0)}
        self.engine.INSIDE.enter(DUNGEON, "dungeon warning", outside=STREET)
        client = self.game()
        self.assertTrue(self.run_async(self.engine.clear_the_way(client, "Defeat Howling Wraith")))
        self.assertEqual(self.room.jumped, [(6000 - round(self.engine.teleport_governor.limit("guard_stop_short")), 0)],
                         "landed short of it, never past it")
        self.assertTrue(self.room.battle)

    def test_with_the_team_he_walks_even_far_and_past_the_towers_door(self):
        engine = self.engine
        engine.team_up["instance"] = DUNGEON
        engine.note_dungeon(engine.INSIDE.enter(DUNGEON, "team up", outside=STREET))
        engine.note_dungeon(engine.INSIDE.moved(TOWER, DUNGEON, "building"))
        self.room.at, self.room.arrow = (0.0, 0.0, 2.0), (9000.0, 0.0, 2.0)
        self.room.mobs = {"Wailing Wraith": (6000.0, 0.0, 2.0)}
        self.assertTrue(engine.team_instance(TOWER), "the team's dungeon, past its inner door")
        client = self.game()
        self.assertTrue(self.run_async(engine.clear_the_way(client, "Find Magic Item")))
        self.assertEqual(self.room.jumped, [])
        self.assertEqual(self.events("guard_first")[0]["how"], "walk")

    def test_the_team_fight_is_joined_at_the_enemy_never_at_the_arrow(self):
        """The run's join walked twice and jumped onto the arrow on its third try."""
        engine = self.engine
        self.room.mobs = {"Wailing Wraith": WRAITHS}
        self.room.circle = 50.0   # their circle only takes him in once he steps into it
        client = self.game()
        with mock.patch.object(engine, "questing_running", lambda: True):
            joined = self.run_async(engine.join_team_fight(client, True))
        self.assertTrue(joined)
        self.assertNotIn((288, 882), self.room.jumped + self.room.walked, "never the arrow past them")
        self.assertEqual(self.events("team_up_go_to_fight")[0]["via"], "enemy in the way")


class DefeatInTheRoom(RoomCase):
    def pending(self, **kw):
        note = {"at": self.engine.time.time(), "zone": TOWER, "spot": WRAITHS, "inside": "small room", "teamed": True}
        note.update(kw)
        self.engine.state["after_defeat"] = note

    def vitals(self, health=120, mana=50, potions=0):
        stats = mock.Mock(current_hitpoints=mock.AsyncMock(return_value=health), max_hitpoints=mock.AsyncMock(return_value=851),
                          current_mana=mock.AsyncMock(return_value=mana), max_mana=mock.AsyncMock(return_value=107),
                          potion_charge=mock.AsyncMock(return_value=potions))
        return stats

    def test_rejoins_the_teams_fight_still_going(self):
        engine = self.engine
        self.room.at = DOOR
        self.room.mobs = {"Wailing Wraith": WRAITHS}
        self.pending()
        client = self.game()
        client.stats = self.vitals(health=600)
        with mock.patch.object(engine, "join_team_fight", mock.AsyncMock(return_value=True)) as join:
            self.assertTrue(self.run_async(engine.after_defeat_step(client)))
        join.assert_awaited_once()
        plan = self.events("defeat_plan")[0]
        self.assertEqual((plan["do"], plan["fight_going"], plan["still_inside"]), ("rejoin", True, True))
        self.assertEqual(len(self.events("defeat_rejoined")), 1)
        self.assertIsNone(engine.state.get("after_defeat"), "acted on once")

    def test_sent_out_he_recovers_first(self):
        engine = self.engine
        self.room.zone = "WizardCity/WC_Hub"
        self.pending()
        client = self.game()
        client.stats = self.vitals()
        with mock.patch.object(engine, "join_team_fight", mock.AsyncMock()) as join, \
                mock.patch.dict(engine.recovery, {"after_defeat": False}):
            self.assertFalse(self.run_async(engine.after_defeat_step(client)))
            self.assertTrue(engine.recovery["after_defeat"], "the health guard runs, inside a team's instance too")
        join.assert_not_called()
        self.assertEqual(self.events("defeat_plan")[0]["why"], "the dungeon sent him out")

    def test_resting_inside_instead_of_leaving_the_dungeon(self):
        """After the tower's long duel (249 of 851) the guard took him to the dorm."""
        engine = self.engine
        self.room.mobs = {"Far Corner Wraith": (-1800.0, 900.0, 2.0)}
        client = self.game()
        client.stats = self.vitals(health=249, mana=58)
        with mock.patch.object(engine, "go_to_safety", mock.AsyncMock()) as safety, \
                mock.patch.object(engine, "use_fountain", mock.AsyncMock(return_value=False)), \
                mock.patch.dict(engine.flags, {"healthGuard": True, "potions": True}), \
                mock.patch.dict(engine.recovery, {"active": False}):
            self.assertTrue(self.run_async(engine.health_guard(client)))
        safety.assert_not_called()
        self.assertEqual(self.events("health_rest_inside")[0]["why"], "small room")

    def test_with_an_enemy_beside_him_he_does_not_rest_there(self):
        engine = self.engine
        self.room.mobs = {"Wailing Wraith": WRAITHS}
        client = self.game()
        client.stats = self.vitals(health=249, mana=58)

        async def no_wisps(*a, **kw):
            return []
        with mock.patch.object(engine, "go_to_safety", mock.AsyncMock()) as safety, \
                mock.patch.object(engine, "use_fountain", mock.AsyncMock(return_value=False)), \
                mock.patch.object(engine, "safe_wisps", no_wisps), \
                mock.patch.object(engine, "SprintyClient", mock.Mock()), \
                mock.patch.object(engine, "zone_map", lambda zone: {}), \
                mock.patch.object(engine, "home_leads_to", mock.AsyncMock(return_value=None)), \
                mock.patch.object(engine.PLACES, "is_pass_through", lambda *a: False), \
                mock.patch.object(engine.PLACES, "is_rest", lambda *a: False), \
                mock.patch.dict(engine.flags, {"healthGuard": True, "potions": True}), \
                mock.patch.dict(engine.recovery, {"active": False}):
            self.room.at = (-38.0, -700.0, 2.0)
            self.assertTrue(self.run_async(engine.health_guard(client)))
        self.assertEqual(len(self.events("health_rest_inside_refused")), 1)
        safety.assert_awaited_once()

    def fountain_room(self, gives):
        engine, room = self.engine, self.room
        room.mobs = {}
        health = {"hp": 249}

        class Fountain:
            async def object_template(self):
                return mock.Mock(object_name=mock.AsyncMock(return_value="WC_Fountain_Health"))

            async def location(self):
                return fakes.XYZ(400.0, -900.0, 2.0)
        client = self.game()

        async def entities():
            return [Fountain()]

        async def send_key(key, seconds=0.1):
            room.keys.append(key)
            if gives:
                health["hp"] = 851
        client.get_base_entity_list, client.send_key = entities, send_key
        client.stats = mock.Mock(current_hitpoints=mock.AsyncMock(side_effect=lambda: health["hp"]),
                                 max_hitpoints=mock.AsyncMock(return_value=851),
                                 current_mana=mock.AsyncMock(return_value=58), max_mana=mock.AsyncMock(return_value=107))
        known = {}

        async def names(_client, entity):
            return ["WC_Fountain_Health"]

        async def prompt(_client):
            return True
        for patcher in (mock.patch.object(engine, "FOUNTAINS", mock.Mock(read=lambda default=None: known,
                                                                          write=lambda value: known.update(value))),
                        mock.patch.object(engine, "entity_names", names),
                        mock.patch.object(engine, "pickup_prompt", prompt)):
            patcher.start()
            self.addCleanup(patcher.stop)
        return client, known

    def test_a_fountain_that_heals_is_used_and_kept(self):
        client, known = self.fountain_room(gives=True)
        self.assertTrue(self.run_async(self.engine.use_fountain(client)))
        self.assertEqual(self.room.walked[0], (400, -900), "walked up to it, inside")
        self.assertEqual([v["heals"] for v in known.values()], [True])
        self.assertEqual(self.events("fountain_used")[0]["healed"], True)

    def test_one_that_gives_nothing_is_not_tried_again(self):
        client, known = self.fountain_room(gives=False)
        self.assertFalse(self.run_async(self.engine.use_fountain(client)))
        self.assertEqual([v["heals"] for v in known.values()], [False])
        walked = list(self.room.walked)
        self.assertFalse(self.run_async(self.engine.use_fountain(client)))
        self.assertEqual(self.room.walked, walked, "not gone to again: the guard goes on with the other ways")


class GuardedItem(RoomCase):
    """The book by the bookcase: inside, its guards are fought before the pickup; anywhere, no
    prompt beside it with enemies near means the room is not cleared yet."""

    def collect(self, prompt):
        engine, room = self.engine, self.room

        class Book:
            async def location(self):
                return fakes.XYZ(*ARROW)
        client = self.game()

        async def entities():
            return [Book()]

        async def names(_client, entity):
            return ["SC_MagicBook", "Magic Item"]

        async def there(_client, wanted, where):
            return where

        async def objective(_client):
            return "Find Magic Item Within the Tower in Sunken City"

        async def shows(_client):
            return prompt
        client.get_base_entity_list = entities
        quester = mock.Mock(get_collect_quest_object_name=mock.AsyncMock(return_value="Magic Item"))
        with mock.patch.object(engine, "entity_names", names), mock.patch.object(engine, "item_still_there", there), \
                mock.patch.object(engine, "read_objective", objective), mock.patch.object(engine, "pickup_prompt", shows), \
                mock.patch.object(engine, "COLLECTIBLES", mock.Mock(read=lambda default=None: {}, write=lambda value: None)), \
                mock.patch.dict(engine.state, {"collect_tally": {"key": None, "failed": 0, "empty": 0},
                                               "collect_given_up": None, "doctor_task": None, "pet_windows_logged": None}):
            with self.assertRaises(engine.GuardsFirst):
                self.run_async(engine.collect_by_name(quester, client, engine.SearchTally()))
        return room

    def test_inside_the_guards_go_first(self):
        self.room.mobs = {"Wailing Wraith": (300.0, 700.0, 2.0)}
        room = self.collect(prompt=True)
        self.assertEqual(room.jumped, [], "no jump to the book")
        self.assertNotIn(self.engine.Keycode.X, room.keys, "no pickup with them standing there")
        self.assertTrue(room.battle)
        self.assertEqual(self.events("collectible_tried"), [], "not a failed pickup")

    def test_no_prompt_beside_it_with_enemies_near_is_fought_on_a_street_too(self):
        self.room.zone = STREET
        self.room.at = (288.0, 870.0, 2.0)   # beside the book already
        self.room.mobs = {"Wailing Wraith": (600.0, 1200.0, 2.0)}
        self.room.circle = 400.0
        self.collect(prompt=False)
        guarded = self.events("collectible_guarded")
        self.assertEqual((len(guarded), guarded[0]["inside"]), (1, None))
        self.assertEqual(self.events("collectible_no_prompt_beside"), [], "not counted as refused")


class WatchingTheZones(RoomCase):
    """dungeon_watch_loop: a step from a street into a room starts a dungeon only with enemies in it."""

    def watch(self, steps):
        """Run the watch through `steps`, [(zone, mobs, seconds there)], and return the events."""
        engine, room, client = self.engine, self.room, self.game()

        async def scenario():
            task = engine.asyncio.ensure_future(engine.dungeon_watch_loop(client))
            for zone, mobs, seconds in steps:
                room.zone, room.mobs = zone, dict(mobs)
                end = time.time() + seconds
                while time.time() < end:
                    await engine.asyncio.sleep(0)
            task.cancel()
            with contextlib.suppress(BaseException):
                await task

        with mock.patch.object(self.engine, "ROOM_LOOK_SECONDS", 0.2):
            self.run_async(scenario())
        return [e["kind"] for e in self.events() if e["kind"].startswith("dungeon_")]

    def test_the_spiral_door_room_is_not_a_dungeon(self):
        self.engine.state["spiral_rooms"] = {SPIRAL}
        self.assertEqual(self.watch([(STREET, {}, 0.05), (SPIRAL, {}, 0.4), (STREET, {}, 0.05)]), [])
        self.assertFalse(self.engine.INSIDE.active)

    def test_a_room_with_no_enemies_is_not_a_dungeon(self):
        self.assertEqual(self.watch([(STREET, {}, 0.05), (TOWER, {}, 0.4)]), [])
        self.assertFalse(self.engine.INSIDE.active)

    def test_enemies_that_show_a_moment_after_the_load_start_it(self):
        kinds = self.watch([(STREET, {}, 0.05), (TOWER, {}, 0.05), (TOWER, {"Wailing Wraith": WRAITHS}, 0.1)])
        self.assertEqual(kinds, ["dungeon_entered"])
        self.assertTrue(self.engine.INSIDE.holds(TOWER))


class StayingInTheDungeon(RoomCase):
    """The user, 2026-11-29: "do not leave mid dungeon" "never" "unless he dies"."""

    def setUp(self):
        super().setUp()
        self.client_ = self.game()
        self.engine.INSIDE.enter(TOWER, "team up", outside=STREET)

    def test_the_dorm_and_the_hub_are_not_used_mid_dungeon(self):
        engine = self.engine
        with mock.patch.object(engine, "click_window_by_path", mock.AsyncMock()) as click:
            self.run_async(engine.go_to_dorm(self.client_, 300))
            self.run_async(engine.go_to_hub(self.client_, 300))
        click.assert_not_awaited()
        self.assertEqual(self.room.keys, [], "no Go To Hub key")
        self.assertEqual(sorted(e["what"] for e in self.events("dungeon_stay")), ["health_go_to_dorm", "hub"])

    def test_after_a_defeat_he_may_leave(self):
        engine = self.engine
        engine.recovery["after_defeat"] = True
        self.addCleanup(engine.recovery.update, after_defeat=False)
        with mock.patch.object(engine, "click_window_by_path", mock.AsyncMock()) as click:
            self.run_async(engine.go_to_dorm(self.client_, 300))
        click.assert_awaited()

    def test_out_of_the_dungeon_nothing_is_kept(self):
        self.room.zone = STREET
        self.assertFalse(self.run_async(self.engine.kept_in_dungeon(self.client_, "hub")))

    def test_no_world_trip_potion_trip_or_relog(self):
        engine = self.engine
        with mock.patch.object(engine, "hold_questing") as hold, \
                mock.patch.object(engine, "_refill_potions", mock.AsyncMock()) as refill, \
                mock.patch.object(engine, "_last_resort_rung", mock.AsyncMock()) as rung:
            self.run_async(engine.world_trip(self.client_, "Krokotopia"))
            self.run_async(engine.bounded_refill_potions(self.client_))
            self.assertFalse(self.run_async(engine.take_last_resort(self.client_, "off the map")))
        hold.assert_not_called()
        refill.assert_not_awaited()
        rung.assert_not_awaited()
        self.assertIn("inside a dungeon", engine.state["notice"]["text"])

    def test_the_go_home_keys_are_held_back_whoever_presses_them(self):
        engine, Keycode = self.engine, sys.modules["wizwalker"].Keycode
        client = self.client()   # the real key wrapper (mac_adapter), as Deimos's questing presses keys
        client.zone_name = mock.AsyncMock(return_value=TOWER)
        client.is_loading = mock.AsyncMock(return_value=False)
        self.run_async(client.send_key(Keycode.END, 0.1))
        self.run_async(client.send_key(Keycode.HOME, 0.1))
        self.run_async(client.send_key(Keycode.W, 0.1))
        sent = [call.args[1].name for call in fakes.calls("Client.send_key")]
        self.assertEqual(sent, ["W"])


    def deimos_box(self):
        """Deimos's press after its quest step's teleport, with the leave-a-dungeon box up."""
        engine = self.engine
        yes, no = object(), object()
        box = ("If you leave a Dungeon you will lose all your progress in the Dungeon.", [(yes, "Yes"), (no, "No")])
        self.client_.mouse_handler = mock.Mock(click_window=mock.AsyncMock())
        original = mock.AsyncMock()
        quester = mock.Mock(client=self.client_)
        with mock.patch.object(engine, "read_message_box", mock.AsyncMock(return_value=box)), \
                mock.patch.object(engine, "_handle_questing_zone_change", original):
            self.run_async(engine.guarded_questing_zone_change(quester))
        return original, self.client_.mouse_handler.click_window, no

    def test_deimos_leave_early_press_gets_no_mid_dungeon(self):
        original, click, no = self.deimos_box()
        original.assert_not_awaited()
        click.assert_awaited_once_with(no)
        self.assertEqual([e["pressed"] for e in self.events("dungeon_exit_declined")], ["No"])

    def test_after_a_defeat_deimos_may_leave(self):
        self.engine.recovery["after_defeat"] = True
        self.addCleanup(self.engine.recovery.update, after_defeat=False)
        original, click, _no = self.deimos_box()
        original.assert_awaited_once()
        click.assert_not_awaited()


class ResumeAfterADefeat(RoomCase):
    def test_sent_out_he_goes_back_in_with_resume_instance(self):
        engine, room = self.engine, self.room
        client = self.game()
        room.zone = STREET
        engine.state["resume_dungeon"] = {"zone": TOWER, "at": time.time(), "tries": 0}
        self.addCleanup(engine.state.pop, "resume_dungeon", None)

        async def click(_client, path, *a):
            if path == engine.RESUME_INSTANCE:
                room.zone = TOWER
        with mock.patch.object(engine, "is_visible_by_path", mock.AsyncMock(return_value=True)), \
                mock.patch.object(engine, "click_window_by_path", click), \
                mock.patch.object(engine, "recovery", dict(engine.recovery, active=False, after_defeat=False)):
            self.assertTrue(self.run_async(engine.resume_dungeon(client)))
        self.assertEqual([e["now"] for e in self.events("defeat_resumed")], [TOWER])
        self.assertTrue(engine.INSIDE.holds(TOWER))
        self.assertNotIn("resume_dungeon", engine.state)

    def test_not_before_his_health_is_back(self):
        engine = self.engine
        client = self.game()
        self.room.zone = STREET
        engine.state["resume_dungeon"] = {"zone": TOWER, "at": time.time(), "tries": 0}
        self.addCleanup(engine.state.pop, "resume_dungeon", None)
        with mock.patch.object(engine, "click_window_by_path", mock.AsyncMock()) as click, \
                mock.patch.object(engine, "recovery", dict(engine.recovery, active=True)):
            self.assertFalse(self.run_async(engine.resume_dungeon(client)))
        click.assert_not_awaited()


class UnreadTargets(RoomCase):
    """Live, 2026-11-29 (Krokotopia's hub): a wisp already taken read as (0,0,0), the jump to it
    went for the Spiral door room's entrance beside the origin, and he walked into that room."""

    def test_a_gone_wisp_is_skipped(self):
        engine, client = self.engine, self.game()

        class Wisp:
            def __init__(self, at):
                self.at = at

            async def location(self):
                return fakes.XYZ(*self.at)
        taken = self.run_async(engine.take_wisps(client, [Wisp((-3672.0, 4674.0, 1.0)), Wisp((0.0, 0.0, 0.0)),
                                                          Wisp((-3879.0, 5319.0, 1.0))]))
        self.assertEqual(taken, 2)
        self.assertEqual(self.room.jumped, [(-3672, 4674), (-3879, 5319)])

    def test_the_rulebook_never_jumps_to_the_origin(self):
        import teleport_governor
        self.assertTrue(teleport_governor.unread(fakes.XYZ(0.0, -0.0, 0.0)))
        self.assertFalse(teleport_governor.unread(fakes.XYZ(24.0, -93.0, -59.0)), "the Spiral room's door is a real spot")


class DungeonBox(RoomCase):
    def test_the_leave_a_dungeon_warning_marks_where_he_is(self):
        client = self.game()
        self.room.zone = DUNGEON
        self.run_async(self.engine.note_dungeon_box(client, ["If you leave a Dungeon you will lose all your progress"]))
        self.assertTrue(self.engine.INSIDE.holds(DUNGEON))
        self.assertEqual(self.events("dungeon_entered")[0]["why"], "dungeon warning")


if __name__ == "__main__":
    unittest.main()
