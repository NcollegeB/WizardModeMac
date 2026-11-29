"""Offline tests for Engine/teleport_governor.py, the one rulebook for the wizard's moves.

The rulebook decides from plain facts (choose) and carries a move out through `hands`
(go). Here `hands` is a stand-in street on a clock that only moves when the rulebook waits,
so a minute of moves runs in milliseconds.

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import ast
import math
import os
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import patrols  # noqa: E402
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
        self.duel_ended = None          # when the last duel ended (world_state's samples)
        self.loading_ended = 0.0        # when the last loading screen ended (world_state's samples)
        self.doors = []                 # centres of the zone's door volumes
        self.spots = []                 # remembered refusals: (zone, x, y)
        self.landed = []                # remembered landings: (zone, x, y)
        self.outcomes = []              # scripted jump outcomes, in order
        self.walking_works = True
        self.walk_outcome = "arrived"   # what a walk along the graph comes to when it does not work
        self.jumps, self.walks, self.steps, self.lines, self.walked_in = [], [], [], [], []
        self.avoided = []               # what each walk was asked to keep clear of (None: nothing)
        self.refuse_patrol_walks = True   # as mac_adapter: a straight walk through a patrol path is not made

    # -- the hands ----------------------------------------------------------------------
    def now(self):
        return self.t

    async def sleep(self, seconds):
        self.t += seconds

    def trail(self, kind, **data):
        self.lines.append((round(self.t, 2), kind, data))

    def refused_spot(self, zone, xyz):
        self.spots.append((zone, xyz.x, xyz.y))

    def landed_spot(self, zone, xyz):
        self.landed.append((zone, xyz.x, xyz.y))

    async def read(self, target):
        return gov.Facts(here=P(self.here.x, self.here.y, self.here.z), zone=self.zone, loading=self.loading,
                         duel=self.duel, indoors="/Interiors/" in self.zone, scene=self.scene,
                         scene_quiet=float("inf") if self.scene_at is None else self.t - self.scene_at,
                         duel_quiet=float("inf") if self.duel_ended is None else self.t - self.duel_ended,
                         refusals_near=gov.count_near(self.spots, self.zone, target),
                         refused_spots=tuple((x, y) for z, x, y in self.spots if z == self.zone
                                             and math.hypot(x - target.x, y - target.y)
                                             < gov.limit("refused_near") + gov.limit("refused_last_steps")),
                         loading_ended=self.loading_ended,
                         door_at_target=any(gov.flat(d, target) <= gov.limit("door_clearance") for d in self.doors),
                         target_off_graph=min((gov.flat(v, target) for v in self.map.vertices), default=0.0))

    async def zone_map(self):
        return self.map

    async def step(self, xyz):
        self.steps.append((self.t, gov.flat(self.here, xyz)))
        if self.walking_works:
            self.t += gov.flat(self.here, xyz) / 500
            self.here = P(xyz.x, xyz.y, xyz.z)
        return self.walking_works

    async def walk(self, xyz, avoid_doors, avoid=None):
        self.walks.append((self.t, gov.flat(self.here, xyz), avoid_doors))
        self.avoided.append(avoid)
        if avoid is not None and self.refuse_patrol_walks:
            room = gov.crosses_patrols(self.here, [P(xyz.x, xyz.y, xyz.z)], avoid)
            if room is not None:
                return "patrol in the way"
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


def long_jumps_spaced(jumps):
    """Every teleport over hop_reach comes at least long_jump_every after a long jump."""
    longs = [t for t, length, *_ in jumps if length > gov.limit("long_jump")]
    return all(t - u >= gov.limit("long_jump_every") for t, length, *_ in jumps if length > gov.limit("hop_reach")
               for u in longs if u < t)


def other_walks(w):
    """The walks of w that were not the last steps after a jump landed short of its target
    (teleport_governor._final_jump): those are how every jump ends now, never a walk instead."""
    last_steps = {t for t, kind, _ in w.lines if kind == "short_walked"}
    return [walk for walk in w.walks if round(walk[0], 2) not in last_steps]


def most_travelled(jumps, window):
    """The most units teleported in any `window` seconds."""
    return max((sum(length for u, length, *_ in jumps if t <= u < t + window) for t, *_ in jumps), default=0)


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
    def test_the_travel_budget(self):
        ledger = gov.Ledger()
        ledger.take_slot(100.0, 9000)
        ledger.take_slot(110.0, 2000, hop=True)
        self.assertEqual(ledger.travel_room(111.0), 1000)
        self.assertEqual(ledger.travel_wait(111.0, 900), 0.0)
        self.assertAlmostEqual(ledger.travel_wait(111.0, 1500), 49.0, msg="until the 9,000 jump is a minute old")
        self.assertAlmostEqual(ledger.travel_wait(111.0, 11000), 59.0, msg="until both are")
        self.assertEqual(ledger.travel_room(171.0), 12000)

    def test_the_gap_counts_from_the_end_of_the_last_teleport(self):
        gov.set_limit("budget", 0)   # the gap alone; the budget has a test of its own
        self.addCleanup(gov.set_limit, "budget", None)
        ledger = gov.Ledger()
        ledger.see_zone(STREET, 0)
        ledger.take_slot(100.0, 1000)
        ledger.teleport_ended(100.5)
        self.assertAlmostEqual(ledger.wait_before_teleport(101.0)[0], 2.5)
        ledger.take_slot(110.0, 4000)   # a long jump: 15 s
        ledger.teleport_ended(110.0)
        self.assertAlmostEqual(ledger.wait_before_teleport(110.0)[0], 15.0)
        ledger.take_slot(130.0, 1400, hop=True)   # a hop of a chain: 6 s
        ledger.teleport_ended(130.0)
        self.assertAlmostEqual(ledger.wait_before_teleport(130.0)[0], 6.0)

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
        # Two teleports in 30 s; the third waits until the first is 30 s old (or is walked).
        ledger = gov.Ledger()
        ledger.take_slot(0.0, 100)
        self.assertEqual(ledger.budget_left(3.0), 0.0)
        ledger.take_slot(6.0, 100)
        self.assertAlmostEqual(ledger.budget_left(12.0), 18.0, msg="the third waits until the first leaves the window")
        self.assertEqual(ledger.budget_left(30.0), 0.0)
        self.assertEqual(gov.limit("budget"), 2)

    def test_refused_and_pulled_back_start_the_cool_down(self):
        ledger = gov.Ledger()
        self.assertLessEqual(ledger.cooling(0.0), 0)
        ledger.refused(P(5000, 0), 100.0)
        self.assertAlmostEqual(ledger.cooling(110.0), 20.0)
        self.assertLessEqual(ledger.cooling(130.0), 0)
        ledger.expect(P(0, 0), P(2000, 0), STREET, 200.0)
        self.assertEqual(ledger.check_jump(P(50, 0), STREET, 203.0), "pulled back")
        self.assertAlmostEqual(ledger.cooling(203.0), 27.0, msg="30 s from the jump (made at 200), not from 203")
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


def bare(zone=STREET):
    """A move in a zone whose map has no points: a jump is not made short of its target."""
    return gov.Attempt(zone=zone, zone_map=gov.ZoneMap())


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
        self.assertEqual(self.choose(P(1000, 0), scene_quiet=5.0, attempt=bare()).kind, gov.JUMP)
        attempt = gov.Attempt(zone=STREET)
        self.choose(P(1000, 0), scene="cinematic", attempt=attempt)
        self.now += 21
        self.assertEqual(self.choose(P(1000, 0), scene="cinematic", attempt=attempt).kind, gov.SKIP)

    def test_teleport_mode_waits_out_every_hold(self):
        # 2026-11-28: walking instead of waiting took him past mobs into fights a jump would
        # have skipped. Teleport mode waits and jumps; Short hops mode walks a long hold.
        def held(mode):
            return self.choose(P(8000, 0), mode=mode, attempt=gov.Attempt(zone=STREET, zone_map=line_map())).kind
        self.ledger.zone_since = self.now - 1                       # a zone entered just now
        self.assertEqual((held("jump"), held("hops")), (gov.WAIT, gov.WALK))
        self.ledger.zone_since = 0.0
        self.ledger.take_slot(self.now - 10, 100)                   # two teleports in 30 s
        self.ledger.take_slot(self.now - 4, 100)
        self.assertEqual((held("jump"), held("hops")), (gov.WAIT, gov.WALK))
        self.ledger = gov.Ledger()
        self.ledger.see_zone(STREET, 0.0)
        self.ledger.take_slot(self.now - 30, 11500)                 # the long-jump minute, the travel budget
        self.assertEqual(held("jump"), gov.WAIT)
        self.now += 31
        self.assertEqual(held("jump"), gov.LAND, "the jump goes, short of the target (never past it)")

    def test_the_end_of_a_duel(self):
        step = self.choose(P(4164, 0), mode="jump", duel_quiet=0.0)
        self.assertEqual((step.kind, step.reason, step.seconds), (gov.WAIT, "a duel ended only now", 5.0))
        self.assertEqual(self.choose(P(4164, 0), mode="jump", duel_quiet=5.0, attempt=bare()).kind, gov.JUMP)
        self.assertEqual(self.choose(P(200, 0), mode="jump", duel_quiet=0.0).kind, gov.STEP, "a short step is walked")

    def test_jump_mode(self):
        self.assertEqual(self.choose(P(9000, 0), mode="jump").kind, gov.MAP, "the map, to land short of it")
        self.assertEqual(self.choose(P(9000, 0), mode="jump", attempt=bare()).kind, gov.JUMP, "no point short of it")
        attempt = gov.Attempt(zone=STREET)
        self.assertEqual(self.choose(P(25000, 0), mode="jump", attempt=attempt).kind, gov.MAP)
        attempt.zone_map = line_map()
        step = self.choose(P(25000, 0), mode="jump", attempt=attempt)
        self.assertEqual(step.kind, gov.HOP, "beyond one jump: the farthest point of the route in reach")
        self.assertEqual(gov.flat(P(0, 0), step.point), gov.limit("jump_reach"))
        nowhere = gov.Attempt(zone=STREET, zone_map=gov.ZoneMap())
        self.assertEqual(self.choose(P(25000, 0), mode="jump", attempt=nowhere).kind, gov.WALK, "no point in reach: walked")
        step = self.choose(P(8000, 0), mode="jump", zone=STREET, walking=True, attempt=bare())
        self.assertEqual(step.kind, gov.JUMP, "within reach Teleport mode never walks")

    def test_one_long_jump_a_minute(self):
        self.ledger.take_slot(self.now - 20, 8000)
        self.ledger.teleport_ended(self.now - 20)
        step = self.choose(P(8000, 0), mode="jump")
        self.assertEqual((step.kind, step.reason), (gov.WAIT, "a long jump was made only now"),
                         "a long jump 20 s ago: the one jump waits its minute, no chain and no walk")
        self.assertAlmostEqual(step.seconds, 40)
        step = self.choose(P(8000, 0), mode="hops", attempt=gov.Attempt(zone=STREET, zone_map=line_map()))
        self.assertEqual(step.kind, gov.HOP, "Short hops mode hops")
        self.assertLessEqual(gov.flat(P(0, 0), step.point), 1500)
        self.assertEqual(self.choose(P(1400, 0), mode="jump", attempt=bare()).kind, gov.JUMP, "a short jump may go")
        step = self.choose(P(2900, 0), mode="jump")
        self.assertEqual((step.kind, step.reason), (gov.WAIT, "a long jump was made only now"),
                         "longer than a hop: it waits (21:20Z, a 2,985 jump 4 s after a long one)")
        nowhere = gov.Attempt(zone=STREET, zone_map=gov.ZoneMap())
        self.assertEqual(self.choose(P(2900, 0), mode="hops", attempt=nowhere).kind, gov.WALK,
                         "Short hops mode, no way to hop and too far for a short jump: walked")
        self.now += 41
        self.assertEqual(self.choose(P(8000, 0), mode="jump", attempt=bare()).kind, gov.JUMP, "a minute later the long jump goes")

    def test_too_far(self):
        nowhere = gov.Attempt(zone=STREET, zone_map=gov.ZoneMap())
        self.assertEqual(self.choose(P(11000, 0), mode="jump", attempt=nowhere).kind, gov.WALK, "walked first")
        self.assertEqual(self.choose(P(11000, 0), mode="jump", attempt=nowhere).kind, gov.WALK)
        nowhere.walk = "no way there"
        self.assertEqual(self.choose(P(11000, 0), mode="jump", attempt=nowhere).kind, gov.TOO_FAR)
        nowhere = gov.Attempt(zone=STREET, zone_map=gov.ZoneMap())
        self.assertEqual(self.choose(P(2900, 0), attempt=nowhere).kind, gov.JUMP)
        nowhere = gov.Attempt(zone=STREET, zone_map=gov.ZoneMap(), walk="blocked")
        self.assertEqual(self.choose(P(3100, 0), attempt=nowhere).kind, gov.TOO_FAR)
        indoors = gov.Attempt(zone=ROOM, zone_map=gov.ZoneMap())
        self.assertEqual(self.choose(P(3100, 0), zone=ROOM, attempt=indoors, indoors=True).kind, gov.TOO_FAR,
                         "indoors nothing is walked along a graph")
        over = gov.Attempt(zone=STREET, zone_map=gov.ZoneMap())
        self.assertEqual(self.choose(P(3100, 0), purpose="hop over", attempt=over).kind, gov.TOO_FAR,
                         "a hop over is a teleport or nothing")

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

    def test_nothing_moves_him_right_after_a_refusal(self):
        self.ledger.refused(P(9000, 0), self.now - 2)
        for target, kwargs in ((P(5000, 0), {}), (P(200, 0), {}), (P(1000, 0), {"zone": ROOM, "indoors": True})):
            step = self.choose(target, **kwargs)
            self.assertEqual((step.kind, round(step.seconds)), (gov.WAIT, 8), target)
            self.assertTrue(step.reason.startswith("settling"), step.reason)
        landed = gov.Attempt(zone=STREET, landed="missed")
        self.assertEqual(self.choose(P(5000, 0), purpose="door", attempt=landed).kind, gov.DONE, "ending a move is not a move")

    def test_old_refusals_never_turn_an_indoor_move_into_a_walk(self):
        # 2026-11-27 08:11-10:22Z: twelve refusals at the dorm's door; every try to leave walked,
        # the walk could not start ("off the graph"), and he stayed home for two hours.
        tried = gov.Attempt(zone=ROOM, step=False)   # the straight walk to the door's front did not get there
        step = self.choose(P(900, 0), zone=ROOM, indoors=True, refusals_near=12, attempt=tried)
        self.assertEqual(step.kind, gov.JUMP)
        step = self.choose(P(900, 0), zone=ROOM, indoors=True, refusals_near=12)
        self.assertEqual(step.kind, gov.STEP, "a short move indoors is still walked straight first")
        # No walk along a graph indoors, in any mode, cooling or not: "off the graph" there means teleport.
        for mode in travel.MODES:
            for cooling in (False, True):
                ledger = gov.Ledger()
                ledger.see_zone(ROOM, self.now - 100)
                if cooling:
                    ledger.refused(None, self.now - 15)
                for distance in (900, 2500, 9000):
                    attempt = gov.Attempt(zone=ROOM, step=False, zone_map=gov.ZoneMap())
                    step = gov.choose(facts(zone=ROOM, indoors=True, refusals_near=12), P(distance, 0), "move", mode,
                                      ledger, self.now, attempt)
                    self.assertNotEqual(step.kind, gov.WALK, (mode, cooling, distance, step))

    def test_the_cool_down(self):
        self.ledger.refused(P(9000, 0), self.now - 11)
        step = self.choose(P(5000, 0), mode="hops")
        self.assertEqual((step.kind, step.avoid_doors), (gov.WALK, True))
        # Teleport mode waits it out, then jumps (the user, 2026-11-28: no walking unless necessary).
        step = self.choose(P(5000, 0), mode="jump")
        self.assertEqual((step.kind, round(step.seconds)), (gov.WAIT, 19))
        self.assertEqual(self.choose(P(200, 0)).kind, gov.STEP, "short steps are walked anyway")
        waits = self.choose(P(0, 0, 400))
        self.assertEqual((waits.kind, round(waits.seconds)), (gov.WAIT, 19), "a lift cannot be walked: it waits")
        self.assertEqual(self.choose(P(3000, 0), zone=ROOM, indoors=True).kind, gov.WAIT, "no graph walks indoors")
        failed = gov.Attempt(zone=STREET, walk="off the graph")
        self.assertEqual(self.choose(P(5000, 0), attempt=failed).kind, gov.WAIT)
        arrived = gov.Attempt(zone=STREET, walk="arrived")
        self.assertEqual(self.choose(P(5000, 0), attempt=arrived).kind, gov.DONE)
        self.now += 20
        self.assertEqual(self.choose(P(0, 0, 400)).kind, gov.JUMP, "over")

    def test_teleport_mode_jumps_beside_refused_places(self):
        # 2026-11-28 19:31Z: walking around them went 11,600 units through Triton Avenue and
        # into a duel 7 s later. Teleport mode jumps beside them and walks the last steps.
        def jump_mode(target, spots, purpose="move"):
            return self.choose(target, purpose=purpose, mode="jump", refusals_near=len(spots), refused_spots=spots,
                               attempt=gov.Attempt(zone=STREET, zone_map=line_map()))
        spots = ((5000.0, 400.0), (5300.0, -300.0))
        step = jump_mode(P(5000, 0), spots)
        self.assertEqual(step.kind, gov.LAND)
        self.assertTrue(gov.clear_of(step.point, spots))
        self.assertLessEqual(gov.flat(step.point, P(5000, 0)), gov.limit("refused_last_steps"))
        step = jump_mode(P(5000, 0), ((3800.0, 0.0), (6200.0, 0.0)))
        self.assertEqual((step.kind, step.reason), (gov.LAND, gov.SHORT), "a target clear of them: the jump, short of it")
        everywhere = tuple((float(x), 0.0) for x in range(3000, 7001, 500))
        self.assertEqual(jump_mode(P(5000, 0), everywhere).kind, gov.JUMP,
                         "no clear point near: the jump, by the rules, and no landing on a refused place")
        # A door's landing keeps clear of them, on his side of the door (otherwise it would be the
        # point at 4,500; the one at 5,500 is past the door, where the game put him back on
        # 2026-11-28), farther back if it must be.
        near_door = ((4500.0, 0.0), (4600.0, 100.0))
        step = self.choose(P(5000, 0), purpose="door", mode="jump", refusals_near=2, refused_spots=near_door,
                           attempt=gov.Attempt(zone=STREET, zone_map=line_map(spacing=100)))
        self.assertEqual(step.kind, gov.LAND)
        self.assertTrue(gov.clear_of(step.point, near_door))
        self.assertLess(step.point.x, 5000, "on his side of the door")
        self.assertLessEqual(gov.flat(step.point, P(5000, 0)), gov.limit("refused_last_steps"))
        # Short hops mode still walks around them.
        self.assertEqual(self.choose(P(5000, 0), mode="hops", refusals_near=2, refused_spots=spots).kind, gov.WALK)

    def test_the_landing_before_a_door_is_on_his_side_of_it(self):
        # 2026-11-28 21:17-21:35Z, the Commons: the walkable point nearest 450 units from the
        # Cyclops Lane door lay 536 units past it, behind the gate, and 15 jumps there were put back.
        here, door = P(-84, 1412), P(1387, -3637)
        past, before = P(1438, -4173), P(1200, -3050)   # 538 past the door; 616 before it
        street = [here, P(400, -300), P(900, -2000), before, door, past]
        zone_map = gov.ZoneMap(street, travel.Graph(street, [(i, i + 1) for i in range(len(street) - 1)]))
        self.assertLess(abs(gov.flat(past, door) - 450), abs(gov.flat(before, door) - 450), "the old pick")
        self.assertEqual(gov.landing_point(here, door, zone_map), before)
        no_route = gov.ZoneMap(street, None)
        self.assertEqual(gov.landing_point(here, door, no_route), before, "without a route: by the side he comes from")

    def test_a_landing_he_has_made_before_comes_first(self):
        street = [P(x, 0) for x in range(0, 5001, 100)]
        zone_map = gov.ZoneMap(street, travel.Graph(street, [(i, i + 1) for i in range(len(street) - 1)]))
        self.assertIn(gov.landing_point(P(0, 0), P(5000, 0), zone_map).x, (4500, 4600), "about 450 short of it")
        zone_map.landed = [(4250.0, 20.0)]
        self.assertEqual(gov.landing_point(P(0, 0), P(5000, 0), zone_map).x, 4300, "the tried point beats the nearer one")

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
        self.assertEqual(await w.go(P(9000, 0)), "walked")
        self.assertEqual((w.here.x, w.here.y), (9000, 0))
        lengths = [length for _, length, _, _ in w.jumps]
        self.assertEqual(len(lengths), 2, "two hops, then the budget holds the third and the rest is walked")
        self.assertTrue(all(length <= 1500 for length in lengths), lengths)
        self.assertGreaterEqual(min(gaps(w.jumps)), 6.0, "hops of a chain 6 s apart (20:32Z: lost at the 6th, 3.3 s apart)")
        self.assertIn("2 teleports in 30 s", [d.get("reason") for _, kind, d in w.lines if kind == "hops_walked"])
        # Where walking cannot go, the chain waits for the budget: never three teleports in 30 s.
        w = settled(World())
        w.walking_works, w.walk_outcome = False, "blocked"
        self.assertEqual(await w.go(P(9000, 0)), "jumped")
        self.assertEqual((w.here.x, w.here.y), (9000, 0))
        self.assertLessEqual(most_in_window([t for t, *_ in w.jumps], 30), 2)
        self.assertIn("teleport_held", w.kinds())
        # Two teleports somewhere else just now: this move is walked.
        w = settled(World())
        w.ledger.take_slot(w.t, 100)
        w.ledger.take_slot(w.t + 3, 100)
        w.t += 6.5
        self.assertEqual(await w.go(P(3000, 0)), "walked")
        self.assertEqual(w.jumps, [])

    async def test_what_the_travel_budget_holds_is_walked(self):
        w = settled(World())
        w.ledger.take_slot(w.t - 20, 11000)   # a long jump 20 s ago: 1,000 units of room left
        self.assertEqual(await w.go(P(5000, 0)), "walked")
        self.assertEqual((w.here.x, w.here.y), (5000, 0))
        self.assertEqual(w.jumps, [])
        self.assertIn(gov.TRAVELLED, [d.get("reason") for _, kind, d in w.lines if kind == "hops_walked"])
        w = settled(World(at=P(0, 0), zone=ROOM))
        started = w.t
        w.ledger.take_slot(started - 20, 11000)
        self.assertEqual(await w.go(P(1600, 0, 300)), "jumped", "indoors it waits instead")
        self.assertGreaterEqual(w.jumps[0][0], started + 39, "until the 11,000 jump is a minute old")
        self.assertEqual(other_walks(w), [])

    async def test_after_a_refused_jump_he_walks(self):
        w = settled(World())
        w.outcomes = ["refuse"]
        self.assertEqual(await w.go(P(9000, 0), mode="jump"), "refused", "not reported as made")
        self.assertNotIn("teleport_done", w.kinds())
        self.assertEqual(len(w.jumps), 1)
        w.t += 4
        self.assertEqual(await w.go(P(9000, 0), mode="hops"), "walked")
        self.assertEqual(len(w.jumps), 1, "no teleport inside the cool-down")
        self.assertEqual(len(w.walks), 1)

    async def test_after_a_refused_jump_teleport_mode_waits_then_jumps(self):
        # The user, 2026-11-28: no walking in Teleport mode unless it is necessary.
        w = settled(World())
        w.outcomes = ["refuse"]
        self.assertEqual(await w.go(P(9000, 0), mode="jump"), "refused")
        refused_at = w.t
        w.t += 4
        self.assertEqual(await w.go(P(9000, 0), mode="jump"), "jumped")
        self.assertEqual(other_walks(w), [])
        self.assertGreaterEqual(w.jumps[1][0] - refused_at, gov.limit("cool_down"), "after the cool-down")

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
        self.assertEqual(w.spots, [(STREET, 7500, 0)], "the place it landed short at is remembered between runs")
        self.assertGreater(len(w.jumps), 1)
        self.assertGreaterEqual(w.jumps[1][0] - started, 26.5, "the next teleport waited out the cool-down")
        self.assertTrue(all(length <= 1500 for t, length, *_ in w.jumps[1:] if t - w.jumps[0][0] < 60),
                        "and went in short hops while the first jump, a long one, was under a minute ago")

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
        w.walking_works, w.walk_outcome = False, "no way there"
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
        # Short hops: two hops, then the budget holds the third and the landing is walked.
        for mode, jumps in (("jump", 1), ("hops", 2)):
            w = settled(World())
            self.assertEqual(await w.go(P(5000, 0), purpose="door", mode=mode), "walked in")
            self.assertEqual(len(w.jumps), jumps, mode)
            self.assertTrue(all(gov.flat(end, P(5000, 0)) >= 250 for *_, end in w.jumps), "no jump lands on the door")
            self.assertTrue(250 <= w.walked_in[0][1] <= 900, "he walks in from short of the door")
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
        self.assertEqual(await w.go(P(19800, 0), mode="jump"), "jumped")
        self.assertEqual((w.here.x, w.here.y), (19800, 0))
        lengths = [round(length) for _, length, _, _ in w.jumps]
        self.assertEqual(len(lengths), 2, "the farthest point of the route in reach, then the rest")
        self.assertGreaterEqual(gaps(w.jumps)[0], gov.limit("long_jump_every"), "a minute apart, not 3 s")
        self.assertEqual(other_walks(w), [])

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
        spots = [(STREET, 12000, 300), (STREET, 12600, -200)]

        def clear(jumps):
            return all(math.hypot(end.x - x, end.y - y) >= gov.limit("refused_clear") for *_, end in jumps for _, x, y in spots)
        w = settled(World())
        w.spots = list(spots)
        await w.go(P(12500, 0), mode="hops")
        self.assertEqual(w.jumps, [], "Short hops mode walks there instead")
        self.assertEqual(len(w.walks), 1)
        # Teleport mode jumps beside them and walks only the last steps (the user, 2026-11-28:
        # walking around them took him 11,600 units through Triton Avenue, into a duel).
        w = settled(World())
        w.spots = list(spots)
        self.assertEqual(await w.go(P(12500, 0), mode="jump"), "walked")
        self.assertTrue(w.jumps and clear(w.jumps), "never onto the refused places")
        self.assertEqual(len(w.walks), 1)
        self.assertLessEqual(w.walks[0][1], gov.limit("refused_last_steps"), "only the last steps")
        self.assertIn("teleport_beside", w.kinds())
        # And with walking impossible, no jump goes onto them either.
        w = settled(World())
        w.spots = list(spots)
        w.walking_works, w.walk_outcome = False, "no way there"
        self.assertEqual(await w.go(P(12500, 0), mode="jump"), "done")
        self.assertTrue(clear(w.jumps))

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
        # Never the same jump again: after each pull-back the cool-down, then one half as long
        # (pulled_back_reach), down to hop_reach; one of that length pulled back too, and he walks.
        lengths = [round(length) for _, length, *_ in w.jumps]
        self.assertEqual(lengths, [10000, 5000, 2500, 1500])
        self.assertGreaterEqual(min(gaps(w.jumps)), gov.limit("cool_down"))
        self.assertIn("teleport_avoided", w.kinds(), "walking is tried once even a short jump was pulled back")
        self.assertIn("hop_refused", w.kinds())
        self.assertGreaterEqual(gov.count_near(w.spots, STREET, P(16000, 0)), 1, "the goal is remembered")
        self.assertGreaterEqual(w.kinds().count("teleport_blocked"), 2, "and the points on the way are not tried again")
        self.assertEqual(len({(round(b.x), round(b.y)) for *_, b in w.jumps}), len(w.jumps), "no point jumped to twice")

    async def test_1100_a_jump_just_after_walking_out_of_a_house(self):
        # He walked out of a house onto the street; 1.5 s after the loading screen ended a
        # 6,951-unit jump was made, undone, and the client was lost.
        # a) the rulebook saw the house (the walks inside it were its moves)
        w = settled(World(zone=ROOM, zone_map=line_map(length=3000)))
        await w.go(P(468, 0))
        w.zone, w.map, w.here = STREET, line_map(length=20000), P(0, 0)
        w.loading_ended = w.t + 2
        w.t += 3.5
        jumps_inside = len(w.jumps)
        self.assertEqual(await w.go(P(6951, 0), mode="jump"), "jumped")
        self.assertEqual(len(w.jumps), jumps_inside + 1)
        self.assertGreaterEqual(w.jumps[-1][0] - w.loading_ended, gov.limit("zone_settle"), "waited, not walked")
        self.assertEqual(other_walks(w), [])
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
        self.assertEqual(lengths[0], 8000, "short of the target, at the last route point before it")
        self.assertTrue(all(length <= 1500 for t, length, *_ in w.jumps[1:] if t - w.jumps[0][0] < 60), lengths)
        self.assertLessEqual(most_travelled(w.jumps, 60), gov.limit("travel_budget"), lengths)

    async def test_1818_chains_of_long_hops(self):
        # Three moves in 70 s across one street: hops of 4,826 and 4,779 and a 6,750 jump; a
        # 3,619 hop and an 8,484 jump; then hops of 4,501, 4,849 and 4,992, and the client was lost.
        w = settled(World(zone_map=line_map(length=60000)))
        for goal in (16202, 16202 + 12078, 16202 + 12078 + 19260):
            await w.go(P(goal, 0), mode="jump")
            w.t += 3
        lengths = [length for _, length, *_ in w.jumps]
        longs = [t for t, length, *_ in w.jumps if length > gov.limit("long_jump")]
        self.assertLessEqual(most_in_window(longs, 70), 2, lengths)
        self.assertTrue(all(b - a >= gov.limit("long_jump_every") for a, b in zip(longs, longs[1:])), longs)
        self.assertTrue(long_jumps_spaced(w.jumps), "in a long jump's minute nothing longer than a hop goes")
        self.assertEqual(other_walks(w), [])


def dead_end_map():
    """Triton Avenue at 20:59Z and 21:01Z, as far as the trail shows it: from where he stood
    the walking route goes north round a block and then east, and a point to the south-east
    looks 590 units nearer the goal but leads nowhere (its only way on is back)."""
    start_side, dead_end = P(-18240, -5143, 0), P(-17760, -6103, 30)
    street = [P(-18240 + 480 * k, -3700, 0) for k in range(0, 52)]
    goal_side = [P(street[-1].x, -3700 - 480 * k, 0) for k in range(1, 9)]
    vertices = [start_side, dead_end] + street + goal_side
    links = [(0, 1), (0, 2)] + [(i, i + 1) for i in range(2, len(vertices) - 1)]
    return gov.ZoneMap(vertices, travel.Graph(vertices, links))


class SecondSoakOfPR41(unittest.IsolatedAsyncioTestCase):
    """The clients lost in the second Teleport-mode soak of PR #41 (2026-11-26 19:34-21:20Z,
    7 lost), rebuilt from its action trail (streets are stand-ins). Two came with no teleport in
    the 25 s before them: 20:29Z (a jump held 5 s after a popup closed, as the rules say; the
    last teleport was 66 s earlier) and 21:20Z (in a duel, 28 s after the two jumps below)."""

    async def test_2059_2101_hops_back_and_forth(self):
        # Hops to (-17760,-6103) and back to (-18240,-5143), 'left' 23,399 then 23,963, eight
        # times in 26 s at 20:59Z and thirteen times in 63 s at 21:01Z; the client was lost in both.
        w = settled(World(at=P(-18268, -5168, 0), zone_map=dead_end_map()))
        goal = P(5580, -7760, 45)
        for mode in ("jump", "hops"):
            w = settled(World(at=P(-18268, -5168, 0), zone_map=dead_end_map()))
            w.walking_works, w.walk_outcome = False, "blocked"
            await w.go(goal, mode=mode)
            ends = [end for *_, end in w.jumps]
            self.assertTrue(all(gov.flat(a, b) > gov.limit("hop_revisit") for i, a in enumerate(ends) for b in ends[i + 1:]),
                            f"{mode}: no place is jumped to twice")
            self.assertFalse(any(gov.flat(end, P(-17760, -6103)) < 100 for end in ends), f"{mode}: never into the dead end")
            self.assertLess(gov.flat(w.here, goal), gov.flat(P(-18268, -5168), goal) - 6000, f"{mode}: and it gets on")
            self.assertLessEqual(most_in_window([t for t, *_ in w.jumps], 30), 2, mode)
        self.assertGreaterEqual(min(gaps(w.jumps)), gov.limit("hop_gap"))

    async def test_a_chain_that_gets_nowhere_stops_and_walks(self):
        # Even with no route to follow, the nearer-looking point is not taken again and again.
        stuck = dead_end_map()
        stuck.graph = None
        w = settled(World(at=P(-18268, -5168, 0), zone_map=stuck))
        await w.go(P(5580, -7760, 45), mode="hops")
        self.assertLessEqual(len(w.jumps), 2, w.jumps)
        self.assertIn("hops_walked", w.kinds())
        self.assertEqual(len(w.walks), 1)

    async def test_2032_a_chain_of_short_hops_3_s_apart(self):
        # 13,225 units after a popup: hops of 1,481, 956, 1,090, 1,430, 956 and 1,491, 3.25 s apart;
        # the client was lost at the sixth.
        w = settled(World(zone_map=line_map(length=20000, spacing=480)))
        self.assertEqual(await w.go(P(13225, 0), mode="jump"), "jumped")
        self.assertEqual(len(w.jumps), 2, "Teleport mode: two jumps a minute apart, no chain")
        self.assertGreaterEqual(gaps(w.jumps)[0], gov.limit("long_jump_every"))
        self.assertEqual(other_walks(w), [])
        # Short hops mode: two hops, then the budget holds the third and the rest is walked.
        w = settled(World(zone_map=line_map(length=20000, spacing=480)))
        self.assertEqual(await w.go(P(13225, 0), mode="hops"), "walked")
        self.assertEqual(len(w.jumps), 2)
        self.assertGreaterEqual(gaps(w.jumps)[0], gov.limit("hop_gap"))

    async def test_2023_a_door_trip_soon_after_a_long_jump(self):
        # Old Town: 805, then 3,815 4 s later, 399 3 s after that, and 10 s later a trip to a door
        # 4,938 away began with a 1,348 hop toward its landing; the client was lost at the hop.
        w = settled(World(zone_map=line_map(length=12000, spacing=480)))
        await w.go(P(805, 0), mode="jump")
        w.t += 2.4
        await w.go(P(805 + 3815, 0), mode="jump")
        long_at = w.jumps[-1][0]
        w.t += 2.9
        self.assertEqual(await w.go(P(805 + 3815 + 399, 0), mode="jump"), "jumped")
        self.assertGreaterEqual(w.jumps[-1][0] - long_at, gov.limit("gap") + gov.limit("long_jump_extra"),
                                "the next teleport waits 15 s after a long jump")
        self.assertGreaterEqual(w.jumps[-1][0] - w.jumps[0][0], gov.limit("budget_window"), "and a third waits 30 s")
        w.t += 10
        door = P(805 + 3815 + 399 + 4938, 0)
        w.doors = [door]
        self.assertEqual(await w.go(door, mode="jump"), "walked in")
        after = [(t, length) for t, length, *_ in w.jumps if t > long_at]
        self.assertEqual(len(after), 2, "the 399, then one landing jump: no hop toward it")
        self.assertGreaterEqual(after[-1][0] - long_at, gov.limit("long_jump_every"), "the landing waits the long jump's minute")
        self.assertLessEqual(most_in_window([t for t, *_ in w.jumps], 30), 2)
        self.assertEqual(other_walks(w), [])

    async def test_2120_two_long_jumps_indoors(self):
        # Inside a tower: 4,176, then 2,985 3 s later (held 1.4 s for the gap); refused 9 s later,
        # a duel, and the client was lost.
        w = settled(World(at=P(18, -1022, 2), zone=ROOM, zone_map=gov.ZoneMap()))
        await w.go(P(-3837, 581, 2), mode="jump")
        w.t += 2.5
        await w.go(P(-872, 320, 2), mode="jump")
        self.assertEqual(len(w.jumps), 2)
        self.assertGreaterEqual(w.jumps[1][0] - w.jumps[0][0], gov.limit("long_jump_every"),
                                "a second jump over 1,500 waits out the long-jump minute")


class OneHourSoakOfPR41(unittest.IsolatedAsyncioTestCase):
    """The one client lost in the 1-hour Teleport soak of PR #41 on 83b10c0 (2026-11-27
    07:01-08:01Z), rebuilt from its action trail (the street is a stand-in)."""

    async def test_0708_a_long_jump_at_the_end_of_a_chain(self):
        # Cyclops Lane: 11,112 units as two hops and a 9,230 jump (landed); a dialogue; then 15,988
        # units as nine hops 6.2 s apart and, once the long-jump minute was over, a 9,476 jump:
        # refused, 21,600 units in 60 s. A walk began 2.6 s later, did not move him, and the
        # client was lost 2 s after that.
        w = settled(World(zone_map=line_map(length=40000, spacing=480)))
        await w.go(P(11112, 0), mode="jump")
        self.assertEqual(w.here.x, 11112)
        w.t += 5
        await w.go(P(11112 + 15988, 0), mode="jump")
        self.assertEqual(w.here.x, 11112 + 15988)
        self.assertLessEqual(most_travelled(w.jumps, gov.limit("travel_window")), gov.limit("travel_budget"))
        self.assertLessEqual(most_in_window([t for t, *_ in w.jumps], 30), 2)
        self.assertTrue(long_jumps_spaced(w.jumps), [round(length) for _, length, *_ in w.jumps])
        self.assertLessEqual(len(w.jumps), 4, "no chain of hops")
        self.assertEqual(other_walks(w), [])

    async def test_0708_nothing_moves_him_after_the_refusal(self):
        w = settled(World(at=P(10000, 0)))   # the street runs from 0 to 40,000: both targets are on it
        w.outcomes = ["refuse"]
        self.assertEqual(await w.go(P(19000, 0), mode="jump"), "refused")
        refused_at = w.t
        w.t += 2.6
        await w.go(P(19000 - 16818, 0), mode="jump")
        moves = [t for t, *_ in w.walks + w.steps + w.jumps if t > refused_at]
        self.assertTrue(moves, "it moves him in the end")
        self.assertGreaterEqual(min(moves) - refused_at, gov.limit("refusal_settle"))
        self.assertTrue(any("a jump was refused" in d.get("reason", "") for _, kind, d in w.lines if kind == "teleport_held"))


class FifthSoakOfPR41(unittest.IsolatedAsyncioTestCase):
    """The five clients lost in the 1-hour Teleport soak of 8e22c98 (2026-11-27 10:37-11:37Z),
    after which the rulebook was taken back off main (#59). Rebuilt from its action trail
    (streets are stand-ins). Three were lost at the 3rd to 5th hop of chains 6.2 s apart, two
    right after a single jump the game refused. Teleport mode waits and jumps; it does not
    walk instead (the user, 2026-11-28: walking took him into fights)."""

    async def test_1046_a_chain_in_a_zone_just_entered(self):
        # A 5,619-unit landing in the Shopping District, a door, and in Olde Town, 20 s after
        # its loading screen, a landing 8,034 away made as hops of 1,402, 1,410, 1,385 and
        # 1,471 (the long-jump minute was on): lost at the fourth.
        w = settled(World(zone_map=line_map(length=20000, spacing=480)))
        await w.go(P(5619, 0), mode="jump")
        long_at = w.jumps[0][0]
        w.zone, w.here, w.loading_ended = "World/Old Town", P(0, 0), w.t + 4
        w.t += 5
        door = P(8348, 0)
        w.doors = [door]
        self.assertEqual(await w.go(door, mode="jump"), "walked in")
        self.assertEqual(len(w.jumps), 2, "one landing jump, no hops")
        self.assertGreaterEqual(w.jumps[1][0] - w.loading_ended, gov.limit("zone_settle"))
        self.assertGreaterEqual(w.jumps[1][0] - long_at, gov.limit("long_jump_every"), "after the long jump's minute")
        self.assertEqual(other_walks(w), [], "waited, not walked")

    async def test_1101_a_chain_after_a_popup(self):
        # Cyclops Lane: after the goal popup, 14,014 units as hops of 1,260, 1,003 and 1,069
        # 6.2 s apart; lost at the third.
        w = settled(World(zone_map=line_map(length=20000, spacing=480)))
        w.scene_at = w.t - 1
        started = w.t
        self.assertEqual(await w.go(P(14014, 0), mode="jump"), "jumped")
        self.assertEqual(len(w.jumps), 2, "two jumps a minute apart, no chain")
        self.assertGreaterEqual(w.jumps[0][0] - started, gov.limit("scene_quiet") - 1)
        self.assertGreaterEqual(gaps(w.jumps)[0], gov.limit("long_jump_every"))
        # Short hops mode, where walking does not get there: never a third hop in 30 s.
        w = settled(World(zone_map=line_map(length=20000, spacing=480)))
        w.walking_works, w.walk_outcome = False, "blocked"
        await w.go(P(14014, 0), mode="hops")
        self.assertLessEqual(most_in_window([t for t, *_ in w.jumps], 30), 2)

    async def test_1104_the_first_jump_after_four_loading_screens(self):
        # Out of the dorm, home, Ravenwood, and into the Commons in 90 s; 20 s after the last
        # loading screen a 4,772-unit landing short of the next door was refused, and the client
        # was lost 5 s later. The landing still waits the zone's 20 s and goes as one jump: the
        # budget and the end of chains are what changed.
        w = settled(World(zone_map=line_map(length=20000, spacing=480)))
        w.loading_ended = w.t
        w.ledger.see_zone(w.zone, w.t, w.loading_ended)
        door = P(4772 + 450, 0)
        w.doors = [door]
        self.assertEqual(await w.go(door, mode="jump"), "walked in")
        self.assertEqual(len(w.jumps), 1)
        self.assertGreaterEqual(w.jumps[0][0] - w.loading_ended, gov.limit("zone_settle"))
        self.assertGreaterEqual(w.walked_in[0][0] - w.loading_ended, gov.limit("zone_settle"))

    async def test_1123_a_jump_the_moment_a_duel_ended(self):
        # Cyclops Lane: a 4,164-unit jump in the same millisecond a duel ended, refused, and
        # the client was lost 5 s later.
        w = settled(World(zone_map=line_map(length=20000, spacing=480)))
        w.duel_ended = w.t
        self.assertEqual(await w.go(P(4164, 0), mode="jump"), "jumped")
        self.assertGreaterEqual(w.jumps[0][0] - w.duel_ended, gov.limit("duel_quiet"))
        self.assertIn("a duel ended only now", [d.get("reason") for _, kind, d in w.lines if kind == "teleport_held"])

    async def test_1135_a_chain_begun_the_moment_a_duel_ended(self):
        # 12,236 units as hops of 1,227, 1,017, 1,306, 1,312 and 1,313, the first in the
        # millisecond the duel ended; lost at the fifth.
        w = settled(World(zone_map=line_map(length=20000, spacing=480)))
        w.duel_ended = w.t
        self.assertEqual(await w.go(P(12236, 0), mode="jump"), "jumped")
        self.assertEqual(len(w.jumps), 2, "two jumps a minute apart, no chain")
        self.assertGreaterEqual(w.jumps[0][0] - w.duel_ended, gov.limit("duel_quiet"))
        w = settled(World(zone_map=line_map(length=20000, spacing=480)))
        w.duel_ended = w.t
        await w.go(P(12236, 0), mode="hops")
        self.assertGreaterEqual(w.jumps[0][0] - w.duel_ended, gov.limit("duel_quiet"))
        self.assertLessEqual(len(w.jumps), 2, "two hops, then walked")


def room_map():
    """A room about 1,200 units across, as the dorm's navigation points are."""
    vertices = [P(x, y) for x in range(-600, 601, 300) for y in range(-600, 601, 300)]
    return gov.ZoneMap(vertices, None)


class PointsOfAnotherZone(unittest.IsolatedAsyncioTestCase):
    """2026-11-28 20:26Z: a door took him out of Unicorn Way mid-search, the search went on with
    Unicorn Way's points in the dorm, and seven jumps of 4,000 to 9,500 units took him 27,000
    units out into the void (off_graph)."""

    async def test_a_target_off_the_zones_map_is_not_jumped_to(self):
        for mode in ("jump", "hops", "walk"):
            w = settled(World(zone=ROOM, zone_map=room_map()))
            started = w.t
            self.assertEqual(await w.go(P(-9027, 2852), mode=mode), "skipped", mode)
            self.assertEqual((w.jumps, w.walks, w.steps), ([], [], []), mode)
            reasons = [d["reason"] for _, kind, d in w.lines if kind == "teleport_skipped"]
            self.assertEqual(reasons, ["the target is not on this zone's map"], mode)
            self.assertGreaterEqual(w.t - started, gov.limit("blocked_pause"), "a caller asking again does not spin")

    async def test_a_target_beside_the_route_still_goes(self):
        w = settled(World())
        self.assertEqual(await w.go(P(6000, 2000), mode="jump"), "jumped")
        self.assertEqual(len(w.jumps), 1)

    async def test_a_zone_with_no_known_map_judges_nothing(self):
        w = settled(World(zone_map=gov.ZoneMap([], None)))
        self.assertEqual(await w.go(P(3000, 9000), mode="jump"), "jumped")

    def test_the_last_ways_out_use_the_same_distance(self):
        import last_resort
        self.assertEqual(last_resort.OFF_MAP, gov.limit("off_graph"))


class LedgerAcrossZones(unittest.IsolatedAsyncioTestCase):
    def test_targets_that_failed_are_forgotten_in_another_zone(self):
        ledger = gov.Ledger()
        ledger.see_zone(STREET, 0.0)
        ledger.failed(P(100, 0), 1.0)
        ledger.failed(P(100, 0), 2.0)
        self.assertEqual(ledger.failures_at(P(100, 0), 3.0), 2)
        ledger.see_zone(None, 4.0)
        self.assertEqual(ledger.failures_at(P(100, 0), 5.0), 2, "a loading screen is not another zone")
        ledger.see_zone(STREET, 6.0)
        self.assertEqual(ledger.failures_at(P(100, 0), 7.0), 2, "back in the same zone")
        ledger.see_zone(ROOM, 8.0)
        self.assertEqual(ledger.failures_at(P(100, 0), 9.0), 0, "the same spot in another zone is another place")

    async def test_after_a_way_out_the_next_jump_waits_and_goes_alone(self):
        w = settled(World())
        w.ledger.failed(P(3000, 0), w.t)
        w.ledger.failed(P(3000, 0), w.t)
        w.ledger.after_way_out(w.t)
        started = w.t
        self.assertEqual(await w.go(P(3000, 0), mode="jump"), "jumped", "the targets that failed before are forgotten")
        self.assertGreaterEqual(w.jumps[0][0] - started, gov.limit("cool_down") - 1.0, "it waits out the cool-down")
        self.assertEqual(other_walks(w), [], "Teleport mode waits, it does not walk")


class PulledBackAcrossTheCommons(unittest.IsolatedAsyncioTestCase):
    """2026-11-28 21:15-21:36Z (Teleport test of c2275e9): every long jump across the Commons
    toward Cyclops Lane was pulled back, the same jump was made again after each cool-down, and
    he made no progress for 20 minutes."""

    async def test_after_a_pull_back_the_next_jump_there_is_shorter(self):
        w = settled(World())
        w.outcomes = ["pull back"]
        await w.go(P(9000, 0), mode="jump")
        await w.go(P(9000, 0), mode="jump")
        self.assertEqual([round(length) for _, length, *_ in w.jumps], [8500, 4000],
                         "short of the target, then half as far, at the route point in that reach")
        self.assertEqual(w.here.x, 4000, "the shorter one landed: he is on his way")
        self.assertIn("teleport_reach_cut", w.kinds())
        self.assertEqual(other_walks(w), [], "a jump that can still be shorter is not walked")

    async def test_the_cut_is_for_that_zone_and_for_a_while(self):
        ledger = gov.Ledger()
        ledger.see_zone(STREET, 0.0)
        ledger.pulled_back(P(9000, 0), 10.0, length=9000.0, zone=STREET)
        self.assertEqual(ledger.jump_reach_in(STREET, 20.0), 4500)
        self.assertEqual(ledger.jump_reach_in(ROOM, 20.0), gov.limit("jump_reach"), "other zones keep the full reach")
        self.assertEqual(ledger.jump_reach_in(STREET, 10.0 + gov.limit("reach_cut_seconds")), gov.limit("jump_reach"))
        ledger.pulled_back(P(4500, 0), 30.0, length=4500.0, zone=STREET)
        ledger.pulled_back(P(2250, 0), 40.0, length=2250.0, zone=STREET)
        self.assertEqual(ledger.jump_reach_in(STREET, 50.0), gov.limit("hop_reach"), "never shorter than a hop")
        self.assertFalse(ledger.walk_needed(STREET, 50.0))
        ledger.pulled_back(P(1500, 0), 60.0, length=1500.0, zone=STREET)
        self.assertTrue(ledger.walk_needed(STREET, 70.0), "even a hop was pulled back: walking is necessary")

    async def test_every_pull_back_is_written_down_in_full_and_landings_are_remembered(self):
        w = settled(World())
        w.outcomes = ["pull back", "land"]
        await w.go(P(9000, 0), mode="jump")
        w.t += 3
        await w.go(P(9000, 0), mode="jump")
        records = [d for _, kind, d in w.lines if kind == "teleport_pullback"]
        self.assertEqual(len(records), 1)
        self.assertEqual((records[0]["start"], records[0]["aimed"], records[0]["length"], records[0]["back_at"]),
                         ("(0,0,0)", "(8500,0,0)", 8500, "(0,0,0)"))
        self.assertGreater(records[0]["zone_age"], 0)
        self.assertGreater(records[0]["seconds_after"], 0)
        self.assertEqual(w.landed[:1], [(STREET, 4000.0, 0.0)], "the hop that landed")

    async def test_the_hold_after_a_pull_back_counts_from_the_jump(self):
        """The user, 2026-11-29: "can it be 10-30 seconds instead". A pull-back is noticed at the
        next move; counted from then, he stood still up to 45 s in the Sunken City tower."""
        ledger = gov.Ledger()
        ledger.see_zone(STREET, 0.0)
        ledger.expect(P(0, 0), P(9000, 0), STREET, 100.0)
        self.assertEqual(ledger.check_jump(P(0, 0), STREET, 115.0), "pulled back")   # noticed 15 s on
        self.assertLessEqual(ledger.cooling(115.0), 15.0, "30 s from the jump, not from when it was noticed")
        self.assertGreater(ledger.cooling(115.0), 0)
        ledger = gov.Ledger()
        ledger.see_zone(STREET, 0.0)
        ledger.expect(P(0, 0), P(9000, 0), STREET, 100.0)
        ledger.check_jump(P(0, 0), STREET, 128.0)   # noticed late: the cool-down still waits a little
        self.assertAlmostEqual(ledger.cooling(128.0), gov.limit("refusal_settle"))
        ledger = gov.Ledger()
        ledger.see_zone(STREET, 0.0)
        ledger.expect(P(0, 0), P(9000, 0), STREET, 100.0)
        ledger.check_jump(P(0, 0), STREET, 101.0)   # noticed at once: 10 s settle, 30 s in all
        self.assertAlmostEqual(ledger.settle_left(101.0), gov.limit("refusal_settle") - 1.0)
        self.assertAlmostEqual(ledger.cooling(101.0), gov.limit("cool_down") - 1.0)

    async def test_teleport_mode_walks_once_even_a_hop_is_pulled_back(self):
        w = settled(World())
        w.ledger.pulled_back(P(1500, 0), w.t, length=1500.0, zone=STREET)
        self.assertEqual(await w.go(P(6000, 0), mode="jump"), "walked")
        self.assertEqual(w.jumps, [])


class NeverPastTheTarget(unittest.IsolatedAsyncioTestCase):
    """The user, 2026-11-28: "it should never overshoot" "if anything undershoot and walk is a
    better idea" "but overshooting is a no no" "in most cases". Every jump that ends a move lands
    short of its target, on his side, and he walks the rest."""

    async def test_a_jump_lands_short_and_he_walks_the_rest(self):
        w = settled(World(zone_map=line_map(length=20000, spacing=100)))
        self.assertEqual(await w.go(P(9000, 0), mode="jump"), "jumped")
        self.assertEqual(len(w.jumps), 1)
        landed_at = w.jumps[0][3]
        self.assertEqual(landed_at.x, 9000 - gov.limit("short_stop"), "short of it, on his side")
        self.assertEqual([round(length) for _, length, _ in w.walks], [gov.limit("short_stop")], "the rest walked")
        self.assertEqual(w.here.x, 9000)
        self.assertEqual(w.kinds("teleport_short", "short_walked"), ["teleport_short", "short_walked"])
        self.assertEqual(w.landed, [(STREET, landed_at.x, 0.0)], "a landing remembered")

    async def test_never_past_it(self):
        # The point nearest short_stop away lies past the target: not that one, nor any past it.
        points = [P(0, 0), P(4000, 0), P(8200, 0), P(9300, 0), P(12000, 0)]
        w = settled(World(zone_map=gov.ZoneMap(points, travel.Graph(points, [(i, i + 1) for i in range(4)]))))
        await w.go(P(9000, 0), mode="jump")
        self.assertEqual(w.jumps[0][3].x, 9000, "no point short of it fits: onto the target itself, never past")
        self.assertEqual(other_walks(w), [])

    async def test_a_landing_made_before_comes_first(self):
        street = line_map(length=20000, spacing=100)
        street.landed = [(8450.0, 0.0)]
        w = settled(World(zone_map=street))
        await w.go(P(9000, 0), mode="jump")
        landed_at = w.jumps[0][3].x
        self.assertLessEqual(abs(landed_at - 8450), gov.limit("landed_near"), "beside where he landed before")
        self.assertLess(landed_at, 9000 - gov.limit("short_stop"), "rather than the untried point nearer the target")

    async def test_short_hops_mode_too(self):
        w = settled(World(zone_map=line_map(length=20000, spacing=100)))
        self.assertEqual(await w.go(P(1200, 0), mode="hops"), "jumped")
        self.assertEqual(w.jumps[0][3].x, 1200 - gov.limit("short_stop"))
        self.assertEqual(w.here.x, 1200)

    async def test_a_near_target_a_room_or_a_ledge_is_jumped_onto(self):
        w = settled(World(zone_map=line_map(length=20000, spacing=100)))
        await w.go(P(800, 0), mode="jump")
        self.assertEqual(w.jumps[-1][3].x, 800, "nearer than short_from: onto it")
        w = settled(World(zone_map=line_map(length=20000, spacing=100)))
        self.assertTrue(await arrive(w, P(9000, 0, 800)))
        # A long jump onto another level is not made (level_change, 2026-11-29): he jumps to the
        # route point on his own level under it, then the short lift onto the ledge.
        self.assertEqual([(j[3].x, j[3].z) for j in w.jumps], [(9000, 0), (9000, 800)], "his level first, then onto it")
        self.assertEqual(w.walks, [])

    async def test_a_refused_landing_is_a_refused_jump(self):
        w = settled(World(zone_map=line_map(length=20000, spacing=100)))
        w.outcomes = ["refuse"]
        self.assertEqual(await w.go(P(9000, 0), mode="jump"), "refused")
        self.assertEqual(w.walks, [], "nothing walked from where the jump was refused")
        self.assertIn("short_skipped", w.kinds())

    def test_hops_without_a_route_prefer_landings_too(self):
        points = [P(x, y) for x in range(0, 6001, 500) for y in (0, 400)]
        street = gov.ZoneMap(points, None, [(5000.0, 400.0)])
        hop = gov.plan_hop(P(0, 0), P(20000, 0), street, 5100)
        self.assertEqual((hop.x, hop.y), (5000, 400), "a point he has landed on, beside the planned one")
        street.landed = []
        hop = gov.plan_hop(P(0, 0), P(20000, 0), street, 5100)
        self.assertEqual((hop.x, hop.y), (5000, 0))


async def arrive(w, target, mode="jump", most=10):
    """Moves to target the way questing makes them: one go() after another (Teleport mode makes
    one jump per move), until he is there or `most` moves were made."""
    for _ in range(most):
        await w.go(target, mode=mode)
        if gov.flat(w.here, target) < 50 and abs(w.here.z - target.z) < 50:
            return True
    return False


def two_floor_map():
    """A street at z -610 along y from -15,000 to -22,000, whose route climbs to a floor at z 0
    over its last stretch (Krokotopia's Chamber of Fire, 2026-11-29)."""
    vertices = [P(-7400, -15000 - i * 500, -610) for i in range(11)]            # -15,000 .. -20,000, low floor
    vertices += [P(-7400, -20000 - i * 500, -610 + i * 152.5) for i in range(1, 5)]  # a stair up to z 0
    vertices += [P(-6500, -22000, 0)]
    return gov.ZoneMap(vertices, travel.Graph(vertices, [(i, i + 1) for i in range(len(vertices) - 1)]))


class EveryLandingChecked(unittest.IsolatedAsyncioTestCase):
    """2026-11-29 03:22-03:23Z, Chamber of Fire: a 6,307-unit jump climbing 613 units was pulled
    back, then a hop climbing 609 "landed", the client logged "CAMERA BUG: CAMERA DISTANCE IS
    HUGE" and was lost. No teleport longer than level_near lands more than level_change above or
    below him now; the farthest route point on his level is used, and the climb is walked."""

    def test_the_route_point_on_his_level(self):
        zone_map = two_floor_map()
        hop = gov.same_level_hop(P(-7400, -15000, -610), P(-6500, -22000, 0), zone_map, 10000)
        self.assertIsNotNone(hop)
        self.assertLessEqual(abs(hop.z + 610), gov.limit("level_change"))
        self.assertGreater(-hop.y, 19000, "as far along as his level goes")

    async def test_a_jump_onto_the_upper_floor_goes_to_his_level_then_walks(self):
        w = settled(World(at=P(-7400, -15000, -610), zone_map=two_floor_map()))
        self.assertTrue(await arrive(w, P(-6500, -22000, 0)))
        for _, length, start, point in w.jumps:
            self.assertFalse(length > gov.limit("level_near") and abs(point.z - start.z) > gov.limit("level_change"),
                             f"a long teleport onto another level: {start} -> {point}")
        self.assertTrue(w.walks, "the climb is walked")

    async def test_short_hops_mode_never_hops_onto_another_floor(self):
        w = settled(World(at=P(-7400, -15000, -610), zone_map=two_floor_map()))
        await w.go(P(-6500, -22000, 0), mode="hops")
        here = P(-7400, -15000, -610)
        for _, _, _, point in w.jumps:
            self.assertFalse(gov.flat(here, point) > gov.limit("level_near") and abs(point.z - here.z) > gov.limit("level_change"))
            here = point

    def test_the_last_stretch_is_walked_not_hopped(self):
        ledger = gov.Ledger()
        ledger.see_zone(STREET, 0.0)
        attempt = gov.Attempt(zone=STREET, zone_map=line_map())
        step = gov.choose(facts(), P(3000, 0), "move", "hops", ledger, 1000.0, attempt)
        self.assertEqual((step.kind, step.reason), (gov.WALK, "the last stretch is walked, not hopped"))
        done = gov.Attempt(zone=STREET, zone_map=line_map(), walk="arrived")
        self.assertEqual(gov.choose(facts(), P(3000, 0), "move", "hops", ledger, 1000.0, done).kind, gov.DONE)
        far = gov.choose(facts(), P(8000, 0), "move", "hops", ledger, 1000.0, gov.Attempt(zone=STREET, zone_map=line_map()))
        self.assertEqual(far.kind, gov.HOP, "farther out, hops as before")


def low_climb_high_map():
    """40,000 units of street: z 0 to x 12,000, a climb to z 2,500 over 2,000 units, then the
    upper street to x 40,000 (the 2026-11-29 03:50-03:58Z trip in Krokotopia, simplified)."""
    vertices = [P(x, 0, 0) for x in range(0, 12001, 500)]
    vertices += [P(12000 + i * 250, 0, i * 312.5) for i in range(1, 9)]
    vertices += [P(x, 0, 2500) for x in range(14500, 40001, 500)]
    return gov.ZoneMap(vertices, travel.Graph(vertices, [(i, i + 1) for i in range(len(vertices) - 1)]))


class ClimbsOnTheWay(unittest.IsolatedAsyncioTestCase):
    async def test_teleport_mode_makes_one_jump_per_move(self):
        # 2026-11-29 04:18Z: five same-level hops 6 s apart in Teleport mode.
        w = settled(World(zone_map=low_climb_high_map()))
        await arrive(w, P(30000, 0, 2500))
        long_ones = [t for t, length, _, _ in w.jumps if length > gov.limit("long_jump")]
        for before, after in zip(long_ones, long_ones[1:]):
            self.assertGreaterEqual(after - before, gov.limit("long_jump_every") - 1, "long jumps a long-jump minute apart, not a chain")
        times = [t for t, _, _, _ in w.jumps]
        for i in range(len(times) - 2):
            self.assertGreater(times[i + 2] - times[i], gov.limit("budget_window") - 1, "at most two teleports in 30 s")

    """2026-11-29 03:50-03:58Z: hops of 1,100 units climbing 700 each, a 15,659-unit hop chosen
    by the level check, and a change of level 20,000 units away walked the whole way."""

    async def test_no_hop_climbs_and_none_is_longer_than_a_jump(self):
        w = settled(World(zone_map=low_climb_high_map()))
        await arrive(w, P(30000, 0, 2500))
        for _, length, start, point in w.jumps:
            self.assertLessEqual(length, gov.limit("jump_reach") + 1, f"too long: {start} -> {point}")
            if length > gov.limit("level_near"):
                self.assertLessEqual(abs(point.z - start.z), gov.limit("level_change"), f"climbed: {start} -> {point}")

    async def test_only_the_climb_is_walked(self):
        w = settled(World(zone_map=low_climb_high_map()))
        self.assertTrue(await arrive(w, P(30000, 0, 2500)))
        self.assertTrue(w.walks, "the climb is walked")
        self.assertLessEqual(w.walks[0][1], gov.limit("climb_walk"), "only the climb, not the 18,000 units to the target")
        self.assertEqual((w.here.x, w.here.z), (30000, 2500), "and the move went on to the target")


class BlockedClimb(unittest.IsolatedAsyncioTestCase):
    """2026-11-29 04:55Z, the Chamber of Fire's ramp: each climb walk stopped 160-190 units short,
    counted as arrived, and he went back and forth between two points."""

    async def test_a_climb_that_stops_short_is_blocked_and_jumped_once(self):
        w = settled(World(zone_map=low_climb_high_map(), at=P(12000, 0, 0)))
        real_walk = w.walk

        async def short_walk(xyz, avoid_doors):
            w.walks.append((w.t, gov.flat(w.here, xyz), avoid_doors))
            span = gov.flat(w.here, xyz)
            part = max(0.0, (span - 180) / span) if span else 0.0
            w.here = P(w.here.x + (xyz.x - w.here.x) * part, w.here.y, w.here.z + (xyz.z - w.here.z) * part * 0.5)
            w.t += span / 500
            return "arrived"   # what the walker reported on the ramp

        w.walk = short_walk
        await w.go(P(30000, 0, 2500), mode="jump")
        self.assertLessEqual(len(w.walks), 1, "no back and forth: one walk, then it is blocked")
        self.assertTrue(any(kind == "climb_blocked" for _, kind, _ in w.lines))
        if w.jumps:
            _, length, start, point = w.jumps[-1]
            self.assertLessEqual(length, gov.limit("climb_jump") + 1)
            self.assertLessEqual(abs(point.z - start.z), gov.limit("climb_jump_rise") + 1)
        w.walk = real_walk


class GentleRamp(unittest.IsolatedAsyncioTestCase):
    """2026-11-29 05:14Z: up the Chamber of Fire's ramp, the level check made jumps of about 500
    units every 8 to 22 s. A ramp that climbs a little at every point is walked."""

    async def test_a_ramp_is_walked_not_jumped_in_short_steps(self):
        vertices = [P(i * 500, 0, i * 120) for i in range(41)]   # 20,000 units rising 4,800
        zone_map = gov.ZoneMap(vertices, travel.Graph(vertices, [(i, i + 1) for i in range(len(vertices) - 1)]))
        w = settled(World(zone_map=zone_map))
        await arrive(w, P(20000, 0, 4800))
        short = [length for _, length, _, _ in w.jumps if 300 < length < gov.limit("level_near")]
        self.assertEqual(short, [], "no short jumps up the ramp")
        self.assertTrue(w.walks)


class WalkWhileHolding(unittest.IsolatedAsyncioTestCase):
    """2026-11-29: the long-jump holds (30-45 s) were most of the travel time. While one runs he
    walks the route on his level, only where no mob stands within mob_clear of the way. On by
    default since the user's yes that night ("sure ... yeah I like that idea")."""

    async def test_on_by_default_and_can_be_turned_off(self):
        self.assertEqual(gov.limit("hold_walk_from"), 10.0)
        self.assertEqual(gov.limit("mob_clear"), 2000.0, "the user's pick: \"keep it to be 2000\"")
        gov.set_limit("hold_walk_from", 1e9)
        self.addCleanup(gov.set_limit, "hold_walk_from", 10.0)
        w = self.world([])
        await arrive(w, P(30000, 0))
        self.assertFalse(any(kind == "walked_while_holding" for _, kind, _ in w.lines))

    def world(self, mobs):
        w = settled(World())
        w.mob_spots = mobs

        async def mobs_now():
            return list(w.mob_spots)

        w.mobs = mobs_now
        return w

    async def test_a_clear_route_is_walked_while_the_long_jump_minute_runs(self):
        w = self.world([])
        await arrive(w, P(30000, 0))
        self.assertTrue(any(kind == "walked_while_holding" for _, kind, _ in w.lines), "walked during a hold")

    async def test_not_past_mobs(self):
        w = self.world([(x, 300.0, 0.0) for x in range(2000, 30001, 2000)])   # mobs all along the street
        await arrive(w, P(30000, 0))
        self.assertFalse(any(kind == "walked_while_holding" for _, kind, _ in w.lines), "mobs near the way: he waits")

    def test_the_walk_point(self):
        zone_map = line_map()
        point = gov.hold_walk_point(P(0, 0), P(30000, 0), zone_map, 40.0, [])
        self.assertIsNotNone(point)
        self.assertLessEqual(point.x, 40.0 * gov.limit("hold_walk_speed") + 1)
        self.assertIsNone(gov.hold_walk_point(P(0, 0), P(30000, 0), zone_map, 5.0, []), "a short hold is waited")
        self.assertIsNone(gov.hold_walk_point(P(0, 0), P(30000, 0), zone_map, 40.0, [(100.0, 100.0, 0.0)]), "a mob beside him")


class LandingsOffMobs(unittest.IsolatedAsyncioTestCase):
    """The user, 2026-11-29: avoid the mobs. A hop's spot with a mob beside it is moved to the
    nearest walkable point clear of every mob."""

    def test_the_spot_moves_off_a_mob(self):
        zone_map = line_map(length=20000, spacing=250)
        here, point, target = P(0, 0), P(5000, 0), P(15000, 0)
        move = gov.limit("hop_mob_move")
        moved = gov.clear_landing(here, point, target, zone_map, [(5000.0, 200.0, 0.0)], lambda v: True, move)
        self.assertGreater(math.hypot(moved.x - 5000, moved.y - 200), gov.limit("landing_mob_clear"))
        self.assertLessEqual(gov.flat(moved, point), move)
        self.assertIs(gov.clear_landing(here, point, target, zone_map, [], lambda v: True), point, "no mobs: as planned")

    async def test_a_hop_lands_clear_of_mobs(self):
        w = settled(World(zone_map=line_map(length=40000, spacing=250)))
        w.mob_spots = [(10000.0, 100.0, 0.0)]

        async def mobs_now():
            return list(w.mob_spots)

        w.mobs = mobs_now
        await w.go(P(30000, 0), mode="jump")
        for _, _, _, point in w.jumps:
            if gov.flat(point, P(30000, 0)) > 100:   # not the jump onto the target itself
                self.assertGreater(math.hypot(point.x - 10000, point.y - 100), gov.limit("landing_mob_clear"))


def patrolled(w, mobs):
    """w with mobs whose spots `mobs(t)` gives as [(key, x, y, z)], read through hands.mobs and
    hands.danger as mac_adapter reads them: each read goes into a patrols.Patrols."""
    tracker = patrols.Patrols()

    async def read():
        seen = mobs(w.t)
        tracker.see(w.zone, w.t, seen, (w.here.x, w.here.y, w.here.z))
        return [(x, y, z) for _key, x, y, z in seen]

    def danger(zone, target, paths=True, moving=False):
        return tracker.danger(zone, w.t, spare=(target.x, target.y), spare_radius=gov.limit("target_mob_room"),
                              paths=paths, moving=moving)

    w.mobs, w.danger, w.tracker = read, danger, tracker
    return w


async def watch_for(w, seconds, every=3.0):
    """The mobs read every few seconds for a while before the move, as earlier moves read them."""
    end = w.t + seconds
    while w.t < end:
        await w.mobs()
        w.t += every


def ladder_map():
    """Two streets 6,000 apart (y=0 and y=6,000) from x=0 to x=20,000, joined at both ends."""
    low = [P(x, 0) for x in range(0, 20001, 500)]
    high = [P(x, 6000) for x in range(0, 20001, 500)]
    left = [P(0, y) for y in range(500, 6000, 500)]
    right = [P(20000, y) for y in range(500, 6000, 500)]
    vertices = low + high + left + right
    index = {(v.x, v.y): i for i, v in enumerate(vertices)}
    edges = []
    for street in (low, high):
        edges += [(index[(a.x, a.y)], index[(b.x, b.y)]) for a, b in zip(street, street[1:])]
    for x, side in ((0, left), (20000, right)):
        column = [P(x, 0)] + side + [P(x, 6000)]
        edges += [(index[(a.x, a.y)], index[(b.x, b.y)]) for a, b in zip(column, column[1:])]
    return gov.ZoneMap(vertices, travel.Graph(vertices, edges))


def crossing(x, low=-3000.0, high=3000.0, speed=200.0, key="golem"):
    """A mob walking back and forth across the street along x=`x`, from y=low to y=high."""
    span = high - low

    def mobs(t):
        walked = (t * speed) % (2 * span)
        y = low + (walked if walked <= span else 2 * span - walked)
        return [(key, x, y, 0.0)]
    return mobs


class NeverThroughAPatrolPath(unittest.IsolatedAsyncioTestCase):
    """The user, 2026-11-29: "As long as he isn't walking in paths of monsters which should be a no
    no unless he needs the monster for a quest or something" "just avoid those at all costs"."""

    def test_a_way_through_a_path_is_found_out(self):
        beat = patrols.Danger([(5000.0, y) for y in range(-3000, 3001, 250)])
        way = [P(x, 0) for x in range(500, 10001, 500)]
        self.assertIsNotNone(gov.crosses_patrols(P(0, 0), way, beat))
        self.assertIsNone(gov.crosses_patrols(P(0, 0), way[:4], beat), "the way stops 3,000 short of it")
        beside_him = patrols.Danger([(200.0, 300.0)])
        self.assertIsNone(gov.crosses_patrols(P(0, 0), [P(400, 0)], beside_him), "leaving where he stands")
        self.assertIsNotNone(gov.crosses_patrols(P(0, 0), [P(400, 0), P(2000, 0)], beside_him))

    def test_a_hold_walk_goes_around_a_patrol(self):
        zone_map = ladder_map()
        beat = patrols.Danger([(x, 0.0) for x in range(8000, 12001, 250)])   # a beat on the low street
        point = gov.hold_walk_point(P(0, 0), P(20000, 0), zone_map, 40.0, beat)
        self.assertIsNotNone(point)
        self.assertEqual(point.y, 6000, "along the high street, around the beat")
        self.assertGreater(beat.clearance((point.x, point.y)), gov.limit("mob_clear"))

    def test_a_hold_walk_stops_short_of_a_patrol_it_cannot_go_around(self):
        zone_map = line_map()
        beat = patrols.Danger([(6000.0, y) for y in range(-3000, 3001, 250)])   # across the only street
        point = gov.hold_walk_point(P(0, 0), P(30000, 0), zone_map, 40.0, beat)
        self.assertIsNotNone(point)
        self.assertLessEqual(point.x, 6000 - gov.limit("mob_clear"), "stops clear of it, never through")

    async def test_the_last_stretch_is_not_walked_through_a_path(self):
        w = patrolled(settled(World()), crossing(2000.0))
        await watch_for(w, 45)
        target = P(3200, 0)
        await arrive(w, target, mode="hops")
        self.assertTrue(w.walks, "a walk was asked for...")
        self.assertTrue(all(a is not None for a in w.avoided), "...asked to keep clear of the patrol...")
        self.assertTrue(w.jumps, "...and refused: the move went on by jumps")
        self.assertLess(gov.flat(w.here, target), 50, "and got there")


class LandingsOffPatrolPaths(unittest.IsolatedAsyncioTestCase):
    """The user, 2026-11-29: "and then after jumping make sure hes not in line with the parth"."""

    async def test_a_hop_does_not_land_on_a_patrol_path(self):
        w = patrolled(settled(World(zone_map=line_map(length=40000, spacing=250))), crossing(9500.0))
        await watch_for(w, 60)
        w.ledger = gov.Ledger()
        settled(w)
        await w.go(P(30000, 0), mode="jump")
        hops = [point for _, _, _, point in w.jumps if gov.flat(point, P(30000, 0)) > gov.limit("target_mob_room")]
        self.assertTrue(hops)
        for point in hops:
            self.assertGreater(abs(point.x - 9500.0), gov.limit("landing_mob_clear") - 1, "clear of the beat")
        self.assertIn("landing_off_mobs", w.kinds())

    async def test_not_in_line_with_where_a_mob_heads(self):
        def heading_east(t):
            return [("golem", 4000.0 + 150.0 * t, 1500.0, 0.0)]   # walks east along y=1,500
        tracker = patrols.Patrols()
        for t in (0.0, 3.0, 6.0):
            tracker.see("Z", t, heading_east(t))
        ahead = tracker.danger("Z", 6.0, paths=False)
        x_now = 4000.0 + 150.0 * 6
        self.assertLess(ahead.clearance((x_now + 1400.0, 1500.0)), 200, "the way it heads is in its line")
        zone_map = line_map(length=40000, spacing=250)
        planned = P(x_now + 1200.0, 0)
        point, how, room_now, _paths = gov.landing_off_mobs(P(0, 0), planned, P(30000, 0), zone_map, ahead,
                                                            lambda v: True, gov.limit("hop_mob_move"), ahead)
        self.assertEqual(how, "moved")
        self.assertGreater(room_now, gov.limit("landing_mob_clear"))

    async def test_a_landing_waits_for_a_walking_mob_to_move_off(self):
        def walking_north(t):   # across the street at x=8,700, where every landing within reach is
            return [("golem", 8700.0, -2200.0 + 200.0 * (t - start), 0.0)]
        w = settled(World(zone_map=line_map(length=40000, spacing=250)))
        start = w.t
        patrolled(w, walking_north)
        await w.mobs()
        w.t += 3.0
        await w.go(P(30000, 0), mode="jump")
        self.assertIn("landing_waits_for_mobs", w.kinds(), "every landing had the mob on it or ahead of it")
        hop_at, _length, _start, point = w.jumps[0]
        mob = (8700.0, -2200.0 + 200.0 * (hop_at - start))
        self.assertGreater(math.hypot(point.x - mob[0], point.y - mob[1]), gov.limit("landing_mob_clear"),
                           "it jumped once the mob had moved off")
        waited = [data for _, kind, data in w.lines if kind == "landing_off_mobs"][0]["waited"]
        self.assertGreater(waited, 0)
        self.assertLessEqual(waited, gov.limit("patrol_wait_most"))


class NotInDungeonsOrFights(unittest.IsolatedAsyncioTestCase):
    """In a dungeon its guards are fought, and a "Defeat" step wants a fight: no mob is avoided
    (mac_adapter.avoiding_mobs)."""

    async def test_no_mob_is_avoided(self):
        w = patrolled(settled(World(zone_map=line_map(length=40000, spacing=250))), crossing(9500.0))
        await watch_for(w, 60)
        reads = []
        real = w.mobs

        async def counted():
            reads.append(w.t)
            return await real()
        w.mobs = counted
        w.avoiding = lambda zone: False
        await w.go(P(30000, 0), mode="jump")
        self.assertEqual(reads, [], "the mobs are not even read")
        self.assertNotIn("landing_off_mobs", w.kinds())
        self.assertTrue(all(a is None for a in w.avoided))


if __name__ == "__main__":
    unittest.main()
