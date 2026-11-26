"""Offline tests for Engine/teleport_governor.py, the one rulebook for the wizard's moves.

The rulebook decides from plain facts (choose) and carries a move out through `hands`
(go). Here `hands` is a stand-in street on a clock that only moves when the rulebook waits,
so a minute of moves runs in milliseconds.

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import ast
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import teleport_governor as gov  # noqa: E402
import travel  # noqa: E402

ENGINE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine")
STREET = "World/Street"
ROOM = "World/Interiors/Room"


class P:
    def __init__(self, x, y, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __repr__(self):
        return f"P({self.x:.0f},{self.y:.0f},{self.z:.0f})"


def line_map(length=40000, spacing=500):
    """A straight street along x, with a navigation point every `spacing` units."""
    vertices = [P(x, 0) for x in range(0, length + 1, spacing)]
    return gov.ZoneMap(vertices, travel.Graph(vertices, [(i, i + 1) for i in range(len(vertices) - 1)]))


class World:
    """A stand-in for the game, seen through the rulebook's hands. Teleports land unless the
    next scripted outcome says "refuse" (the walk-key step finds the jump not applied, as
    mac_adapter reports it) or "pull back" (it lands, and the server puts him back)."""

    def __init__(self, at=P(0, 0), zone=STREET, zone_map=None, t=1000.0, ledger=None):
        self.t, self.here, self.zone = t, at, zone
        self.ledger = ledger or gov.Ledger()
        self.map = zone_map or line_map()
        self.loading = self.duel = False
        self.scene, self.scene_at = None, None
        self.loading_ended = 0.0        # when the last loading screen ended (world_state's samples)
        self.doors = []                 # centres of the zone's door volumes
        self.spots = []                 # remembered refusals: (zone, x, y)
        self.outcomes = []              # scripted jump outcomes, in order
        self.walking_works = True
        self.walk_outcome = "arrived"   # what a walk along the graph comes to when it does not work
        self.jumps, self.walks, self.steps, self.lines, self.walked_in = [], [], [], [], []

    # -- the hands ----------------------------------------------------------------------
    def now(self):
        return self.t

    async def sleep(self, seconds):
        self.t += seconds

    def trail(self, kind, **data):
        self.lines.append((round(self.t, 2), kind, data))

    def refused_spot(self, zone, xyz):
        self.spots.append((zone, xyz.x, xyz.y))

    async def read(self, target):
        return gov.Facts(here=P(self.here.x, self.here.y, self.here.z), zone=self.zone, loading=self.loading,
                         duel=self.duel, indoors="/Interiors/" in self.zone, scene=self.scene,
                         scene_quiet=float("inf") if self.scene_at is None else self.t - self.scene_at,
                         refusals_near=gov.count_near(self.spots, self.zone, target),
                         loading_ended=self.loading_ended,
                         door_at_target=any(gov.flat(d, target) <= gov.limit("door_clearance") for d in self.doors))

    async def zone_map(self):
        return self.map

    async def step(self, xyz):
        self.steps.append((self.t, gov.flat(self.here, xyz)))
        if self.walking_works:
            self.t += gov.flat(self.here, xyz) / 500
            self.here = P(xyz.x, xyz.y, xyz.z)
        return self.walking_works

    async def walk(self, xyz, avoid_doors):
        self.walks.append((self.t, gov.flat(self.here, xyz), avoid_doors))
        if self.walking_works:
            self.t += gov.flat(self.here, xyz) / 500
            self.here = P(xyz.x, xyz.y, xyz.z)
            return "arrived"
        return self.walk_outcome

    async def walk_in(self, xyz):
        self.walked_in.append((self.t, gov.flat(self.here, xyz)))
        self.here = P(xyz.x, xyz.y, xyz.z)
        return "in"

    async def ground(self, xyz):
        pass

    async def jump(self, xyz, yaw, kwargs):
        start = self.here
        self.jumps.append((self.t, gov.flat(start, xyz), start, P(xyz.x, xyz.y, xyz.z)))
        outcome = self.outcomes.pop(0) if self.outcomes else "land"
        self.t += 0.3
        if outcome == "refuse":   # as mac_adapter's walk-key step reports it
            self.ledger.refused(xyz, self.t)
            self.refused_spot(self.zone, xyz)
        elif outcome == "land":
            self.here = P(xyz.x, xyz.y, xyz.z)
        # "pull back": he stays where he was

    # -- running moves -----------------------------------------------------------------------
    async def go(self, target, purpose="move", mode="hops"):
        return await gov.go(self, target, purpose=purpose, mode=mode, ledger=self.ledger)

    def kinds(self, *wanted):
        return [kind for _, kind, _ in self.lines if not wanted or kind in wanted]


def settled(w):
    """He has been in this zone for a while and nothing happened lately."""
    w.ledger.see_zone(w.zone, w.t - 100)
    return w


def gaps(jumps):
    return [b[0] - a[0] for a, b in zip(jumps, jumps[1:])]


def most_in_window(times, window):
    return max((sum(1 for u in times if t <= u < t + window) for t in times), default=0)


class Table(unittest.TestCase):
    def test_every_rule_has_a_value_a_unit_and_a_reason(self):
        for name, rule in gov.LIMITS.items():
            self.assertGreater(rule.value, 0, name)
            self.assertTrue(rule.unit, name)
            self.assertGreater(len(rule.why), 30, f"{name}: say what happened that set it")

    def test_overrides_are_for_probes_and_go_back(self):
        gov.set_limit("gap", 1.0)
        self.assertEqual(gov.limit("gap"), 1.0)
        gov.set_limit("gap", None)
        self.assertEqual(gov.limit("gap"), 3.0)
        with self.assertRaises(KeyError):
            gov.limit("no such rule")
        with self.assertRaises(KeyError):
            gov.set_limit("no such rule", 1)

    def test_how_far_each_mode_reaches(self):
        self.assertEqual(gov.reach("jump"), 10000)
        self.assertEqual(gov.reach("hops"), 1500)
        self.assertEqual(gov.reach("walk"), 1500, "what walking cannot reach is hopped short, never jumped far")
        self.assertEqual(gov.final_reach("jump"), 10000, "the 12,000-unit jump that lost the client in Triton is gone")
        self.assertEqual(gov.final_reach("hops"), 3000)
        self.assertLess(gov.final_reach("walk"), 9900, "never the size that crashed in Triton")


class OneRulebook(unittest.TestCase):
    """No other engine file defines a teleport limit: they are all in the rulebook's table."""

    OLD_NAMES = {
        "MAX_TELEPORT_HOP", "FARTHEST_JUMP", "HOP_UNITS", "CHAIN_HOP_UNITS", "WALK_FROM", "_HOP_SETTLE_SECONDS",
        "ZONE_SETTLE_SECONDS", "REFUSED_HOLD_SECONDS", "TELEPORT_GAP_SECONDS", "SNAP_BACK_BLOCK_SECONDS",
        "SHORT_STEP_UNITS", "SHORT_STEP_HEIGHT", "INDOOR_STEP_UNITS", "INDOOR_STEP_HEIGHT", "LAST_STRETCH",
        "ZONE_CHANGE_GAP_SECONDS", "TELEPORT_QUIET_SECONDS", "TELEPORT_WAIT_SECONDS", "REFUSED_NEAR",
        "REFUSALS_BEFORE_WALKING", "SEARCH_JUMP_PAUSE",
    }
    TELEPORT_WORDS = re.compile(r"TELEPORT|HOP|JUMP|ZONE_SETTLE|REFUS|SNAP_?BACK|SNAPPED|STRETCH|LANDING|WALK_FROM|STEP_UNITS|"
                                r"STEP_HEIGHT|COOL|BUDGET|_GAP|DOOR_CLEARANCE|SCENE")
    NOT_LIMITS = {
        "mac_adapter.py: TELEPORT_TAP_SECONDS",   # how the walk-key tap applies a teleport, not when or how far
        "mac_adapter.py: TELEPORT_TAP_ATTEMPTS",
        "mac_adapter.py: after_teleport_pause",   # a switch, off by default; the engine sets it from search_pause
        "lifecycle.py: REFUSAL_PAUSE",            # how long code the lifecycle gate refuses is held, not a teleport limit
        "lifecycle.py: REFUSAL_PAUSE_MAX",
    }

    def assignments(self):
        for name in sorted(os.listdir(ENGINE)):
            if not name.endswith(".py") or name == "teleport_governor.py":
                continue
            with open(os.path.join(ENGINE, name), encoding="utf-8") as f:
                tree = ast.parse(f.read())
            for node in ast.walk(tree):
                if isinstance(node, (ast.Assign, ast.AnnAssign)):
                    targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                    for target in targets:
                        if isinstance(target, ast.Name):
                            yield name, target.id, node.value

    def test_the_old_limits_are_gone(self):
        found = sorted(f"{file}: {name}" for file, name, _ in self.assignments() if name in self.OLD_NAMES)
        self.assertEqual(found, [], "these limits belong in teleport_governor.LIMITS")

    def test_no_teleport_limit_is_a_number_outside_the_rulebook(self):
        def numeric(value):
            if isinstance(value, ast.Constant):
                return isinstance(value.value, (int, float)) and not isinstance(value.value, bool)
            if isinstance(value, ast.UnaryOp):
                return numeric(value.operand)
            if isinstance(value, ast.BinOp):
                return numeric(value.left) and numeric(value.right)
            return False
        found = sorted(f"{file}: {name}" for file, name, value in self.assignments()
                       if self.TELEPORT_WORDS.search(name.upper()) and numeric(value))
        found = [entry for entry in found if entry not in self.NOT_LIMITS]
        self.assertEqual(found, [], "a teleport limit goes in teleport_governor.LIMITS with the incident behind it")

    def test_one_teleport_wrapper_on_the_client_class(self):
        with open(os.path.join(ENGINE, "mac_adapter.py"), encoding="utf-8") as f:
            source = f.read()
        self.assertEqual(re.findall(r"^Client\.teleport = (\w+)", source, re.M), ["_teleport_recorded"])


class TheLedger(unittest.TestCase):
    def test_the_gap_counts_from_the_end_of_the_last_teleport(self):
        ledger = gov.Ledger()
        ledger.see_zone(STREET, 0)
        ledger.take_slot(100.0, 1000)
        ledger.teleport_ended(100.5)
        self.assertAlmostEqual(ledger.wait_before_teleport(101.0)[0], 2.5)
        ledger.take_slot(110.0, 4000)   # a long hop: one second more
        ledger.teleport_ended(110.0)
        self.assertAlmostEqual(ledger.wait_before_teleport(110.0)[0], 4.0)

    def test_a_new_zone_waits(self):
        ledger = gov.Ledger()
        ledger.see_zone(STREET, 50.0)
        seconds, why = ledger.wait_before_teleport(55.0)
        self.assertAlmostEqual(seconds, 15.0)
        self.assertIn("zone", why)
        ledger.see_zone(STREET, 60.0)
        self.assertAlmostEqual(ledger.wait_before_teleport(60.0)[0], 10.0, msg="the same zone does not restart the clock")

    def test_a_loading_screen_no_teleport_saw_restarts_the_zone_clock(self):
        # He walked into a house and back out between two moves: the same zone to the
        # teleports, a fresh one to the server.
        ledger = gov.Ledger()
        ledger.see_zone(STREET, 0.0)
        self.assertLessEqual(ledger.wait_before_teleport(100.0)[0], 0)
        ledger.see_zone(STREET, 101.5, loading_ended=100.0)
        self.assertAlmostEqual(ledger.wait_before_teleport(101.5)[0], 18.5)
        ledger.see_zone(STREET, 130.0, loading_ended=100.0)
        self.assertLessEqual(ledger.wait_before_teleport(130.0)[0], 0, "the same loading screen counts once")
        ledger.see_zone(ROOM, 140.0, loading_ended=139.0)
        self.assertAlmostEqual(ledger.wait_before_teleport(140.0)[0], 20.0, msg="a zone change counts from when it was seen")

    def test_the_budget(self):
        ledger = gov.Ledger()
        for t in (0, 4, 8, 12, 16, 20):
            ledger.take_slot(float(t), 100)
        self.assertAlmostEqual(ledger.budget_left(24.0), 6.0, msg="the seventh waits until the first leaves the window")
        self.assertEqual(ledger.budget_left(30.0), 0.0)

    def test_refused_and_pulled_back_start_the_cool_down(self):
        ledger = gov.Ledger()
        self.assertLessEqual(ledger.cooling(0.0), 0)
        ledger.refused(P(5000, 0), 100.0)
        self.assertAlmostEqual(ledger.cooling(110.0), 20.0)
        self.assertLessEqual(ledger.cooling(130.0), 0)
        ledger.expect(P(0, 0), P(2000, 0), STREET, 200.0)
        self.assertEqual(ledger.check_jump(P(50, 0), STREET, 203.0), "pulled back")
        self.assertAlmostEqual(ledger.cooling(203.0), 30.0)
        self.assertIsNone(ledger.check_jump(P(50, 0), STREET, 204.0), "judged once")

    def test_judging_the_last_jump(self):
        ledger = gov.Ledger()
        ledger.expect(P(0, 0), P(2000, 0), STREET, 0.0)
        self.assertEqual(ledger.check_jump(P(1950, 10), STREET, 2.0), "landed")
        ledger.expect(P(0, 0), P(2000, 0), STREET, 0.0)
        self.assertEqual(ledger.check_jump(P(900, 0), STREET, 2.0), "moved on")
        ledger.expect(P(0, 0), P(2000, 0), STREET, 0.0)
        self.assertIsNone(ledger.check_jump(P(0, 0), "World/Other", 2.0), "coordinates of another zone say nothing")
        ledger.expect(P(0, 0), P(2000, 0), STREET, 0.0)
        self.assertIsNone(ledger.check_jump(P(0, 0), STREET, 31.0), "too long ago to judge")
        self.assertLessEqual(ledger.cooling(31.0), 0)

    def test_a_target_that_failed_twice_is_left_alone_for_a_while(self):
        ledger = gov.Ledger()
        target = P(5000, 5000)
        ledger.failed(target, 0.0)
        self.assertEqual(ledger.failures_at(target, 1.0), 1)
        ledger.failed(P(5050, 4960), 2.0)   # the same spot, give or take
        self.assertEqual(ledger.failures_at(target, 3.0), 2)
        self.assertEqual(ledger.failures_at(target, 125.0), 0, "two minutes later it is tried again")

    def test_a_client_lost_soon_after_a_teleport_counts_against_it(self):
        ledger = gov.Ledger()
        self.assertIsNone(ledger.client_lost(5.0))
        ledger.take_slot(100.0, 3000)
        ledger.teleport_ended(100.4)
        self.assertAlmostEqual(ledger.client_lost(104.4), 4.0)
        self.assertIsNone(ledger.client_lost(130.0))

    def test_refusals_near(self):
        spots = [(STREET, 100, 100), (STREET, 900, 0), ("World/Other", 0, 0), (STREET, 4000, 0)]
        self.assertEqual(gov.count_near(spots, STREET, P(0, 0)), 2)


def facts(here=P(0, 0), **kwargs):
    return gov.Facts(here=here, zone=kwargs.pop("zone", STREET), **kwargs)


class Choosing(unittest.TestCase):
    def setUp(self):
        self.ledger = gov.Ledger()
        self.ledger.see_zone(STREET, 0.0)
        self.now = 1000.0

    def choose(self, target, purpose="move", mode="hops", attempt=None, **kwargs):
        zone = kwargs.get("zone", STREET)
        self.ledger.see_zone(zone, self.ledger.zone_since if self.ledger.zone == zone else 0.0)
        return gov.choose(facts(**kwargs), target, purpose, mode, self.ledger, self.now, attempt or gov.Attempt(zone=zone))

    def test_a_short_level_move_is_walked_in_every_mode(self):
        for mode in travel.MODES:
            self.assertEqual(self.choose(P(281, 0), mode=mode).kind, gov.STEP)
        self.assertEqual(self.choose(P(0, 0, 400)).kind, gov.JUMP, "a lift out of the ground is a teleport")
        self.assertEqual(self.choose(P(200, 0), purpose="door").kind, gov.WALK_IN, "a door is walked into, not stepped at")

    def test_inside_a_building_moves_are_walked(self):
        self.assertEqual(self.choose(P(777, 0), zone=ROOM, indoors=True).kind, gov.STEP)
        self.assertEqual(self.choose(P(777, 0, 450), zone=ROOM, indoors=True).kind, gov.JUMP, "another floor")
        self.assertEqual(self.choose(P(1400, 0), zone=ROOM, indoors=True, mode="jump").kind, gov.STEP)

    def test_a_straight_walk_that_did_not_get_there_is_teleported(self):
        attempt = gov.Attempt(zone=STREET, step=False)
        self.assertEqual(self.choose(P(281, 0), attempt=attempt).kind, gov.JUMP)

    def test_walk_mode(self):
        self.assertEqual(self.choose(P(5000, 0), mode="walk").kind, gov.WALK)
        self.assertEqual(self.choose(P(0, 0, 400), mode="walk").kind, gov.JUMP, "a lift")
        self.assertEqual(self.choose(P(5000, 0), mode="walk", zone=ROOM, indoors=True).kind, gov.MAP, "rooms are not walked by graph")
        self.assertEqual(self.choose(P(5000, 0), mode="walk", walking=True).kind, gov.MAP, "another walk is on")
        done = gov.Attempt(zone=STREET, walk="arrived", walk_reason="walk mode")
        self.assertEqual(self.choose(P(5000, 0), mode="walk", attempt=done).kind, gov.DONE)
        blocked = gov.Attempt(zone=STREET, walk="blocked", walk_reason="walk mode", zone_map=line_map())
        step = self.choose(P(5000, 0), mode="walk", attempt=blocked)
        self.assertEqual(step.kind, gov.HOP, "what walking cannot reach goes in short hops")
        self.assertLessEqual(gov.flat(P(0, 0), step.point), 1500)

    def test_a_duel_or_a_loading_screen(self):
        self.assertEqual(self.choose(P(5000, 0), duel=True).kind, gov.SKIP)
        attempt = gov.Attempt(zone=STREET)
        self.assertEqual(self.choose(P(5000, 0), loading=True, attempt=attempt).kind, gov.WAIT)
        self.now += 31
        self.assertEqual(self.choose(P(5000, 0), loading=True, attempt=attempt).kind, gov.SKIP)

    def test_another_zone_mid_move_ends_it(self):
        attempt = gov.Attempt(zone="World/Before")
        self.assertEqual(self.choose(P(5000, 0), attempt=attempt).kind, gov.DONE)

    def test_scenes(self):
        step = self.choose(P(1000, 0), scene="dialogue")
        self.assertEqual(step.kind, gov.WAIT)
        step = self.choose(P(1000, 0), scene_quiet=2.0)
        self.assertEqual((step.kind, step.seconds), (gov.WAIT, 3.0))
        self.assertEqual(self.choose(P(1000, 0), scene_quiet=5.0).kind, gov.JUMP)
        attempt = gov.Attempt(zone=STREET)
        self.choose(P(1000, 0), scene="cinematic", attempt=attempt)
        self.now += 21
        self.assertEqual(self.choose(P(1000, 0), scene="cinematic", attempt=attempt).kind, gov.SKIP)

    def test_jump_mode(self):
        self.assertEqual(self.choose(P(9000, 0), mode="jump").kind, gov.JUMP)
        attempt = gov.Attempt(zone=STREET)
        self.assertEqual(self.choose(P(25000, 0), mode="jump", attempt=attempt).kind, gov.MAP)
        attempt.zone_map = line_map()
        step = self.choose(P(25000, 0), mode="jump", attempt=attempt)
        self.assertEqual(step.kind, gov.HOP)
        self.assertLessEqual(gov.flat(P(0, 0), step.point), 1500, "a chain hops short, in every mode")

    def test_one_long_jump_a_minute(self):
        self.ledger.take_slot(self.now - 20, 8000)
        self.ledger.teleport_ended(self.now - 20)
        attempt = gov.Attempt(zone=STREET)
        self.assertEqual(self.choose(P(8000, 0), mode="jump", attempt=attempt).kind, gov.MAP)
        attempt.zone_map = line_map()
        step = self.choose(P(8000, 0), mode="jump", attempt=attempt)
        self.assertEqual(step.kind, gov.HOP, "a long jump 20 s ago: this one hops")
        self.assertLessEqual(gov.flat(P(0, 0), step.point), 1500)
        self.assertEqual(self.choose(P(1400, 0), mode="jump").kind, gov.JUMP, "a short jump may go")
        nowhere = gov.Attempt(zone=STREET, zone_map=gov.ZoneMap())
        self.assertEqual(self.choose(P(2900, 0), mode="jump", attempt=nowhere).kind, gov.JUMP, "as in Short hops mode")
        nowhere = gov.Attempt(zone=STREET, zone_map=gov.ZoneMap())
        step = self.choose(P(8000, 0), mode="jump", attempt=nowhere)
        self.assertEqual((step.kind, step.reason), (gov.WAIT, "a long jump was made only now"), "no way to hop: wait")
        self.assertAlmostEqual(step.seconds, 40)
        self.now += 41
        self.assertEqual(self.choose(P(8000, 0), mode="jump").kind, gov.JUMP, "a minute later the long jump goes")

    def test_too_far(self):
        nowhere = gov.Attempt(zone=STREET, zone_map=gov.ZoneMap())
        self.assertEqual(self.choose(P(11000, 0), mode="jump", attempt=nowhere).kind, gov.TOO_FAR)
        nowhere = gov.Attempt(zone=STREET, zone_map=gov.ZoneMap())
        self.assertEqual(self.choose(P(2900, 0), attempt=nowhere).kind, gov.JUMP)
        nowhere = gov.Attempt(zone=STREET, zone_map=gov.ZoneMap())
        self.assertEqual(self.choose(P(3100, 0), attempt=nowhere).kind, gov.TOO_FAR)

    def test_a_target_refused_twice_is_blocked(self):
        self.ledger.failed(P(5000, 0), self.now - 5)
        self.ledger.failed(P(5000, 0), self.now - 1)
        self.assertEqual(self.choose(P(5000, 0)).kind, gov.BLOCKED)
        self.assertEqual(self.choose(P(5000, 0), purpose="door").kind, gov.BLOCKED)
        self.assertEqual(self.choose(P(200, 0)).kind, gov.STEP, "a short walk is still fine")

    def test_near_places_the_game_refused(self):
        step = self.choose(P(5000, 0), refusals_near=2)
        self.assertEqual((step.kind, step.avoid_doors), (gov.WALK, True))
        self.assertEqual(self.choose(P(5000, 0), refusals_near=1).kind, gov.MAP, "one refusal is not a pattern")
        self.assertEqual(self.choose(P(500, 0), refusals_near=2).kind, gov.JUMP, "too short to walk around")
        walked = gov.Attempt(zone=STREET, walk="blocked")
        self.assertEqual(self.choose(P(5000, 0), refusals_near=2, attempt=walked).kind, gov.DONE, "never jump there")
        door = gov.Attempt(zone=STREET, walk="door in the way", zone_map=line_map())
        self.assertEqual(self.choose(P(5000, 0), refusals_near=2, attempt=door).kind, gov.HOP, "walking would change zones")

    def test_the_cool_down(self):
        self.ledger.refused(P(9000, 0), self.now - 4)
        step = self.choose(P(5000, 0), mode="jump")
        self.assertEqual((step.kind, step.avoid_doors), (gov.WALK, True))
        self.assertEqual(self.choose(P(200, 0)).kind, gov.STEP, "short steps are walked anyway")
        waits = self.choose(P(0, 0, 400))
        self.assertEqual((waits.kind, round(waits.seconds)), (gov.WAIT, 26), "a lift cannot be walked: it waits")
        self.assertEqual(self.choose(P(3000, 0), zone=ROOM, indoors=True).kind, gov.WAIT, "no graph walks indoors")
        failed = gov.Attempt(zone=STREET, walk="off the graph")
        self.assertEqual(self.choose(P(5000, 0), attempt=failed).kind, gov.WAIT)
        arrived = gov.Attempt(zone=STREET, walk="arrived")
        self.assertEqual(self.choose(P(5000, 0), attempt=arrived).kind, gov.DONE)
        self.now += 27
        self.assertEqual(self.choose(P(0, 0, 400)).kind, gov.JUMP, "over")

    def test_the_door_approach(self):
        attempt = gov.Attempt(zone=STREET)
        self.assertEqual(self.choose(P(5000, 0), purpose="door", attempt=attempt).kind, gov.MAP)
        attempt.zone_map = line_map()
        step = self.choose(P(5000, 0), purpose="door", attempt=attempt)
        self.assertEqual(step.kind, gov.LAND)
        self.assertTrue(250 <= gov.flat(step.point, P(5000, 0)) <= 900, "lands on a walkable point short of the door")
        attempt.landed = "landed"
        self.assertEqual(self.choose(P(5000, 0), purpose="door", attempt=attempt).kind, gov.WALK_IN)
        attempt.landed = "missed"
        self.assertEqual(self.choose(P(5000, 0), purpose="door", attempt=attempt).kind, gov.DONE)
        self.assertEqual(self.choose(P(600, 0), purpose="door").kind, gov.WALK_IN, "close enough to walk in")
        self.assertEqual(self.choose(P(5000, 0), purpose="door", mode="walk").kind, gov.MAP, "walk mode does not walk doors")

    def test_landing_point_without_navigation_points(self):
        point = gov.landing_point(P(0, 0), P(5000, 0, 7), gov.ZoneMap())
        self.assertEqual((point.x, point.y, point.z), (4550, 0, 7))

    def test_the_wait_before_a_teleport(self):
        self.ledger.take_slot(self.now - 1, 1000)
        step = self.choose(P(5000, 0))
        self.assertEqual((step.kind, step.seconds), (gov.WAIT, 2.0))


class Moving(unittest.IsolatedAsyncioTestCase):
    async def test_a_chain_of_hops_keeps_its_gap_and_budget(self):
        w = settled(World())
        self.assertEqual(await w.go(P(15000, 0)), "jumped")
        self.assertEqual((w.here.x, w.here.y), (15000, 0))
        lengths = [length for _, length, _, _ in w.jumps]
        self.assertTrue(all(length <= 1500 for length in lengths[:-1]), lengths)
        self.assertGreaterEqual(min(gaps(w.jumps)), 3.0)
        self.assertLessEqual(most_in_window([t for t, *_ in w.jumps], 30), 6)
        self.assertIn("teleport_held", w.kinds())

    async def test_after_a_refused_jump_he_walks(self):
        w = settled(World())
        w.outcomes = ["refuse"]
        self.assertEqual(await w.go(P(9000, 0), mode="jump"), "refused", "not reported as made")
        self.assertNotIn("teleport_done", w.kinds())
        self.assertEqual(len(w.jumps), 1)
        w.t += 4
        self.assertEqual(await w.go(P(9000, 0), mode="jump"), "walked")
        self.assertEqual(len(w.jumps), 1, "no teleport inside the cool-down")
        self.assertEqual(len(w.walks), 1)

    async def test_a_pulled_back_jump_is_seen_at_the_next_move(self):
        w = settled(World())
        w.outcomes = ["pull back"]
        await w.go(P(8000, 0), mode="jump")
        w.t += 3
        w.walking_works = False
        w.walk_outcome = "off the graph"
        started = w.t
        await w.go(P(8000, 0), mode="jump")
        self.assertIn("teleport_snapped_back", w.kinds())
        self.assertEqual(w.spots, [(STREET, 8000, 0)], "the place is remembered between runs")
        self.assertGreater(len(w.jumps), 1)
        self.assertGreaterEqual(w.jumps[1][0] - started, 26.5, "the next teleport waited out the cool-down")
        self.assertTrue(all(length <= 1500 for _, length, *_ in w.jumps[1:]),
                        "and went in short hops: the first jump was a long one under a minute ago")

    async def test_a_refused_hop_ends_the_chain(self):
        w = settled(World())
        w.outcomes = ["land", "refuse"]
        w.walking_works = False
        w.walk_outcome = "blocked"
        await w.go(P(15000, 0))
        refused_at = w.jumps[1][0]
        later = [t for t, *_ in w.jumps[2:]]
        self.assertTrue(all(t - refused_at >= 30 for t in later), "nothing inside the cool-down")

    async def test_a_hop_that_did_not_land_is_remembered_at_the_hop_and_the_goal(self):
        # Draft PR 38's rule: the next try walks. The chain ends too far from the goal, and
        # that is remembered too, so the goal counts twice.
        for outcome in ("pull back", "refuse"):
            w = settled(World())
            w.outcomes = ["land", outcome]
            w.walking_works, w.walk_outcome = False, "blocked"
            self.assertEqual(await w.go(P(15000, 0)), "too far", outcome)
            hop = w.jumps[1][3]
            self.assertIn("hop_refused", w.kinds(), outcome)
            self.assertEqual(gov.count_near(w.spots, STREET, hop), 1, outcome)
            self.assertEqual(gov.count_near(w.spots, STREET, P(15000, 0)), 2, outcome)
            w.t += 60   # long after the cool-down
            self.assertEqual(await w.go(P(15000, 0)), "done", outcome)
            self.assertEqual(len(w.jumps), 2, f"{outcome}: the next try walks")
            self.assertEqual(len(w.walks), 2, "one walk in the cool-down, one for the next try")

    async def test_too_far_is_remembered(self):
        w = settled(World(zone_map=gov.ZoneMap()))
        self.assertEqual(await w.go(P(5000, 0)), "too far")
        self.assertEqual(w.spots, [(STREET, 5000, 0)])
        self.assertEqual(w.jumps, [])

    async def test_a_move_onto_a_door_lands_short_and_walks_in(self):
        for mode in ("jump", "hops"):
            w = settled(World())
            w.doors = [P(6100, 50)]
            self.assertEqual(await w.go(P(6000, 0), mode=mode), "walked in", mode)
            self.assertIn("teleport_to_door", w.kinds())
            self.assertTrue(all(gov.flat(end, P(6100, 50)) > gov.limit("door_clearance") for *_, end in w.jumps),
                            f"{mode}: no jump lands in the door")
            self.assertEqual(len(w.walked_in), 1)
        # Walk mode walks there as before; a move near no door is an ordinary move.
        w = settled(World())
        w.doors = [P(6100, 50)]
        self.assertEqual(await w.go(P(6000, 0), mode="walk"), "walked")
        w = settled(World())
        w.doors = [P(6100, 900)]
        self.assertEqual(await w.go(P(6000, 0), mode="jump"), "jumped")

    async def test_a_door_is_landed_short_of_and_walked_into(self):
        for mode, jumps in (("jump", 1), ("hops", 3)):
            w = settled(World())
            self.assertEqual(await w.go(P(5000, 0), purpose="door", mode=mode), "walked in")
            self.assertEqual(len(w.jumps), jumps, mode)
            landing = w.jumps[-1][3]
            self.assertTrue(250 <= gov.flat(landing, P(5000, 0)) <= 900, "the last jump lands short of the door")
            self.assertEqual((w.here.x, w.here.y), (5000, 0))

    async def test_a_door_whose_landing_is_pulled_back_twice_is_left_alone(self):
        w = settled(World())
        w.outcomes = ["pull back"]
        w.walking_works = False
        w.walk_outcome = "off the graph"
        started = w.t
        self.assertEqual(await w.go(P(5000, 0), purpose="door", mode="jump"), "done")
        self.assertIn("walk_in_skipped", w.kinds())
        self.assertLess(w.t - started, 5, "a missed landing ends the move at once")
        self.assertGreater(w.ledger.cooling(w.t), 0)
        w.ledger.failed(P(5000, 0), w.t)
        self.assertEqual(await w.go(P(5000, 0), purpose="door", mode="jump"), "blocked")

    async def test_unreadable(self):
        w = World()

        async def nothing(_target):
            return None
        w.read = nothing
        self.assertEqual(await w.go(P(5000, 0)), "skipped")
        self.assertEqual(w.jumps, [])

    async def test_waits_have_an_end(self):
        w = settled(World())
        w.scene = "dialogue"
        self.assertEqual(await w.go(P(5000, 0)), "skipped")
        self.assertEqual(w.jumps, [])
        self.assertLessEqual(w.t - 1000, 21)

    async def test_the_travel_mode_is_read_at_every_step(self):
        w = settled(World())
        travel.set_mode("jump")
        try:
            await gov.go(w, P(9000, 0), ledger=w.ledger)
        finally:
            travel.set_mode(travel.DEFAULT)
        self.assertEqual(len(w.jumps), 1, "one jump in jump mode")


class TonightsDrops(unittest.IsolatedAsyncioTestCase):
    """Client drops of 2026-11-26, rebuilt from the incident notes and the action trail (the
    zones are stand-ins): the plan's five, and the two that draft PR 38 answered (10:56, 11:00).
    In each, the teleport that came just before the drop is not made."""

    async def test_0743_two_long_hops_three_seconds_apart(self):
        # Leaving Firecat Alley in Teleport mode: two ~9,900-unit hops 3 s apart.
        w = settled(World(zone_map=line_map(length=20000)))
        await w.go(P(19800, 0), mode="jump")
        lengths = [round(length) for _, length, _, _ in w.jumps]
        self.assertLessEqual(max(lengths[:-1]), 5000, lengths)
        self.assertFalse(any(length > 5000 and gap < 4 for length, gap in zip(lengths, gaps(w.jumps))))

    async def test_0757_seven_short_teleports_chasing_a_mob(self):
        # Unicorn Way: a teleport every 3-5 s of 12 to 281 units, seven in 30 s; the eighth
        # was refused and the client was lost 4 s later.
        w = settled(World())
        for i, (length, pause) in enumerate([(12, 3), (281, 4), (150, 5), (90, 3), (200, 4), (60, 3), (240, 5), (180, 0)]):
            w.t += pause
            await w.go(P(w.here.x + length, 0))
        self.assertEqual(w.jumps, [], "every one of them is walked")
        # Even moves too long to walk straight stop at the budget: no seventh in 30 s.
        w = settled(World())
        for _ in range(8):
            w.t += 0.5
            await w.go(P(w.here.x + 400, 0))
        self.assertLessEqual(most_in_window([t for t, *_ in w.jumps], 30), 6)

    async def test_0803_a_known_refused_spot(self):
        # Triton Avenue's far west: refused there twice before; the jump was refused 4 s
        # before the client was lost.
        w = settled(World())
        w.spots = [(STREET, 12000, 300), (STREET, 12600, -200)]
        await w.go(P(12500, 0), mode="jump")
        self.assertEqual(w.jumps, [], "walked there instead")
        self.assertEqual(len(w.walks), 1)
        # And with walking impossible, the jump is not made either.
        w = settled(World())
        w.spots = [(STREET, 12000, 300), (STREET, 12600, -200)]
        w.walking_works, w.walk_outcome = False, "no way there"
        self.assertEqual(await w.go(P(12500, 0), mode="jump"), "done")
        self.assertEqual(w.jumps, [])

    async def test_0945_a_jump_two_seconds_after_a_dialogue(self):
        # After Harold Argleston's dialogue and the goal popup, a jump 2 s later was refused.
        w = settled(World())
        w.scene_at = w.t - 2.0   # the engine's samples saw the dialogue end 2 s ago
        await w.go(P(4000, 0), mode="jump")
        self.assertEqual(len(w.jumps), 1)
        self.assertGreaterEqual(w.jumps[0][0] - w.scene_at, 5.0)

    async def test_0947_pulled_back_then_refused_indoors(self):
        # The Library: a 777-unit jump landed, was pulled back to the door, the next was
        # refused and the client was lost.
        w = settled(World(zone=ROOM, zone_map=line_map(length=3000)))
        await w.go(P(777, 0))
        self.assertEqual(w.jumps, [], "inside a building the 777 units are walked")
        # Had a longer jump been pulled back, the next move would wait out the cool-down.
        w = settled(World(zone=ROOM, zone_map=line_map(length=3000)))
        w.outcomes = ["pull back"]
        await w.go(P(2000, 0), mode="jump")
        w.t += 2
        await w.go(P(2000, 0), mode="jump")
        self.assertEqual(len(w.jumps), 2)
        self.assertGreaterEqual(w.jumps[1][0] - w.jumps[0][0], 30)

    async def test_1056_the_same_hop_refused_again_and_again(self):
        # Unicorn Way: a 4,799-unit hop toward a goal 16,000 units off did not move him; it was
        # asked for five times in 25 s, each goal a few hundred units from the last, and the
        # client was lost. Walking there does not work in this rebuild.
        w = settled(World(zone_map=line_map(length=20000)))
        w.outcomes = ["pull back"] * 6
        w.walking_works, w.walk_outcome = False, "no way there"
        for goal in (16104, 15814, 15529, 16104, 16054):
            await w.go(P(goal, 0), mode="jump")
            w.t += 1
        self.assertEqual(len(w.jumps), 1, "one hop, then the goal is left to walking")
        self.assertIn("hop_refused", w.kinds())
        self.assertGreaterEqual(gov.count_near(w.spots, STREET, P(16000, 0)), 2, "the goal is remembered")

    async def test_1100_a_jump_just_after_walking_out_of_a_house(self):
        # He walked out of a house onto the street; 1.5 s after the loading screen ended a
        # 6,951-unit jump was made, undone, and the client was lost.
        # a) the rulebook saw the house (the walks inside it were its moves)
        w = settled(World(zone=ROOM, zone_map=line_map(length=3000)))
        await w.go(P(468, 0))
        w.zone, w.map, w.here = STREET, line_map(length=20000), P(0, 0)
        w.loading_ended = w.t + 2
        w.t += 3.5
        await w.go(P(6951, 0), mode="jump")
        self.assertEqual(len(w.jumps), 1)
        self.assertGreaterEqual(w.jumps[0][0] - w.loading_ended, gov.limit("zone_settle"))
        # b) it did not: he was on this street before and walked in and out without a move
        w = settled(World(zone_map=line_map(length=20000)))
        w.loading_ended = w.t + 10
        w.t += 11.5
        await w.go(P(6951, 0), mode="jump")
        self.assertEqual(len(w.jumps), 1)
        self.assertGreaterEqual(w.jumps[0][0] - w.loading_ended, gov.limit("zone_settle"))


class SoakOfPR41(unittest.IsolatedAsyncioTestCase):
    """The clients lost in the Teleport-mode soak of PR #41 (2026-11-26 16:04-19:23Z), rebuilt
    from its action trail (zones are stand-ins). The sixth loss (19:22Z) came after the client
    had been unreadable for 51 minutes, with no teleport near it."""

    async def test_1726_1742_jumps_onto_doors_one_zone_after_another(self):
        # Questing aimed at the next zone's door each time: 8,367 onto a door, 20 s in the next
        # zone, 8,524 onto its door, ... one zone every 24 s; a jump at a door was refused
        # (17:42:40Z) and the client was lost 4.5 s later.
        w = settled(World(zone_map=line_map(length=10000)))
        for zone, length in (("World/A", 6367), ("World/B", 8348), ("World/C", 391), ("World/D", 8524)):
            w.zone, w.here, w.doors = zone, P(0, 0), [P(length, 0)]
            w.loading_ended = w.t
            await w.go(P(length, 0), mode="jump")
            self.assertEqual(len(w.walked_in), len(w.kinds("teleport_to_door")), f"{zone}: walked into the door")
            self.assertLessEqual(w.walked_in[-1][1], gov.limit("door_stop_short") + gov.limit("door_jump_margin"), zone)
            w.t += 3.5
        self.assertTrue(all(gov.flat(end, P(door, 0)) > gov.limit("door_clearance")
                            for *_, end in w.jumps for door in (6367, 8348, 391, 8524)), "no jump lands in a door")
        longs = [t for t, length, *_ in w.jumps if length > gov.limit("long_jump")]
        self.assertTrue(all(b - a >= gov.limit("long_jump_every") for a, b in zip(longs, longs[1:])), longs)

    async def test_1808_a_hop_and_a_jump_soon_after_a_long_jump(self):
        # 8,582 jump; 17 s later an 11,813 move: a 4,950 hop, then a 6,889 jump 5 s later was
        # refused, and the client was lost 4.4 s after it.
        w = settled(World(zone_map=line_map(length=20000)))
        await w.go(P(8582, 0), mode="jump")
        w.t += 17
        await w.go(P(8582 + 11813, 0), mode="jump")
        lengths = [round(length) for _, length, *_ in w.jumps]
        self.assertEqual(lengths[0], 8582)
        self.assertTrue(all(length <= 1500 for length in lengths[1:]), lengths)

    async def test_1818_chains_of_long_hops(self):
        # Three moves in 70 s across one street: hops of 4,826 and 4,779 and a 6,750 jump; a
        # 3,619 hop and an 8,484 jump; then hops of 4,501, 4,849 and 4,992, and the client was lost.
        w = settled(World(zone_map=line_map(length=60000)))
        for goal in (16202, 16202 + 12078, 16202 + 12078 + 19260):
            await w.go(P(goal, 0), mode="jump")
            w.t += 3
        lengths = [length for _, length, *_ in w.jumps]
        longs = [t for t, length, *_ in w.jumps if length > gov.limit("long_jump")]
        self.assertLessEqual(len(longs), 2, lengths)
        self.assertTrue(all(b - a >= gov.limit("long_jump_every") for a, b in zip(longs, longs[1:])), longs)
        self.assertTrue(all(length <= 1500 for t, length, *_ in w.jumps if t not in longs), "every other one hops short")


if __name__ == "__main__":
    unittest.main()
