"""Offline tests for Engine/patrols.py (the mobs' patrol paths) and the walk's patrol hooks in
Engine/travel.py.

The user, 2026-11-29: "I thought we were mapping enenmy paths" "and going around them", and
"As long as he isn't walking in paths of monsters which should be a no no".

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import math
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import patrols  # noqa: E402
import travel  # noqa: E402

ZONE = "Krokotopia/KT_Pyramid/KT_PalaceOfFire"


def beat(t, start=(0.0, 1000.0), length=4000.0, speed=200.0):
    """A mob walking back and forth along y=1000 between x=0 and x=4000."""
    walked = (t * speed) % (2 * length)
    x = walked if walked <= length else 2 * length - walked
    return (start[0] + x, start[1], 0.0)


def watched(seconds, every=3.0, mobs=lambda t: [("golem", *beat(t))]):
    tracker = patrols.Patrols()
    t = 0.0
    while t <= seconds:
        tracker.see(ZONE, t, mobs(t), (0.0, 0.0, 0.0))
        t += every
    return tracker, t - every


class PatrolPaths(unittest.TestCase):
    def test_a_beat_becomes_a_path(self):
        tracker, now = watched(60)
        paths = tracker.paths(ZONE, now)
        self.assertEqual(len(paths), 1, "one mob, one path")
        xs = [p[0] for p in paths[0]]
        self.assertLess(min(xs), 300)
        self.assertGreater(max(xs), 3700, "the whole beat, not only where it was last seen")
        danger = tracker.danger(ZONE, now)
        self.assertLess(danger.clearance((2000.0, 1000.0)), 260, "on the beat")
        self.assertAlmostEqual(danger.clearance((2000.0, 4000.0)), 3000.0, delta=5)

    def test_where_it_heads_counts(self):
        tracker = patrols.Patrols()
        for i, t in enumerate((0.0, 3.0)):
            tracker.see(ZONE, t, [("golem", 1000.0 + 600.0 * i, 0.0, 0.0)])
        (x, y, dx, dy), = tracker.heading(ZONE, 3.0)
        self.assertEqual((x, y), (1600.0, 0.0))
        self.assertAlmostEqual(dx, 1.0)
        now_only = tracker.danger(ZONE, 3.0, paths=False)
        self.assertLess(now_only.clearance((1600.0 + patrols.AHEAD, 0.0)), 1, "its way ahead is in line with it")
        self.assertGreater(now_only.clearance((1000.0 - 500.0, 0.0)), 400, "without the paths: not where it was")

    def test_a_mob_that_stands_still_has_no_heading(self):
        tracker = patrols.Patrols()
        for t in (0.0, 3.0, 6.0, 9.0):
            tracker.see(ZONE, t, [("guard", 500.0 + (t % 2) * 10, 500.0, 0.0)])
        self.assertEqual(tracker.heading(ZONE, 9.0), [])
        self.assertEqual(len(tracker.danger(ZONE, 9.0, paths=False, moving=True)), 0)
        self.assertLess(tracker.danger(ZONE, 9.0).clearance((500.0, 500.0)), 20)
        self.assertEqual(len(tracker.paths(ZONE, 9.0)[0]), 1, "standing still is one spot")

    def test_a_walk_stops_counting_as_a_heading(self):
        tracker = patrols.Patrols()
        tracker.see(ZONE, 0.0, [("golem", 0.0, 0.0, 0.0)])
        tracker.see(ZONE, 3.0, [("golem", 600.0, 0.0, 0.0)])
        for t in (6.0, 9.0, 12.0, 15.0):
            tracker.see(ZONE, t, [("golem", 600.0, 0.0, 0.0)])
        self.assertEqual(tracker.heading(ZONE, 15.0), [], "it stopped 12 s ago")

    def test_mobs_near_the_target_are_spared(self):
        tracker, now = watched(60)
        spared = tracker.danger(ZONE, now, spare=(2000.0, 1000.0), spare_radius=1500.0)
        self.assertGreater(spared.clearance((2000.0, 1000.0)), 1400)
        self.assertLess(spared.clearance((0.0, 1000.0)), 260)

    def test_a_mob_gone_is_forgotten(self):
        tracker = patrols.Patrols()
        tracker.see(ZONE, 0.0, [("golem", 0.0, 0.0, 0.0)])
        tracker.see(ZONE, patrols.LOST_SECONDS + 1, [])
        self.assertEqual(tracker.paths(ZONE, patrols.LOST_SECONDS + 1), [])

    def test_old_points_are_dropped(self):
        tracker, now = watched(patrols.KEEP_SECONDS + 120, every=3.0, mobs=lambda t: [("golem", t * 10.0, 0.0, 0.0)])
        oldest = tracker.paths(ZONE, now)[0][0]
        self.assertGreater(oldest[0], 1000.0, "what it walked more than KEEP_SECONDS ago is gone")

    def test_zones_are_apart(self):
        tracker, now = watched(30)
        self.assertEqual(len(tracker.danger("WizardCity/WC_Hub", now)), 0)

    def test_the_last_read_before_a_duel(self):
        tracker = patrols.Patrols()
        tracker.see(ZONE, 10.0, [("golem", 1100.0, 0.0, 0.0)], (0.0, 0.0, 0.0))
        me, nearest, ago = tracker.before_duel(ZONE, 12.0)
        self.assertEqual(me, (0.0, 0.0, 0.0))
        self.assertAlmostEqual(nearest, 1100.0)
        self.assertAlmostEqual(ago, 2.0)
        self.assertIsNone(tracker.before_duel(ZONE, 40.0), "too old to tell")


class WantedFights(unittest.TestCase):
    """The user, 2026-11-29: "he should know when he needs the fight vs an unnecessary one", and
    "i dont want this to be hardcoded": the step's own objective says which mobs are wanted."""

    def test_the_target_comes_from_the_objective(self):
        self.assertEqual(patrols.fight_target("Defeat Flame Guardian in Palace of Fire (0 of 3)"), "Flame Guardian")
        self.assertEqual(patrols.fight_target("Defeat Nirini Warrior in Palace of Fire (2 of 3)"), "Nirini Warrior")
        self.assertEqual(patrols.fight_target("Defeat 3 Rattlebones"), "Rattlebones")
        self.assertEqual(patrols.fight_target("<color;ff0000>Defeat Krokopatra</color>"), "Krokopatra")
        self.assertEqual(patrols.fight_target("Defeat Lord Nightshade (0 of 1)"), "Lord Nightshade")
        self.assertIsNone(patrols.fight_target("Talk To Private Primwell in Palace of Fire"))
        self.assertIsNone(patrols.fight_target(""))
        self.assertIsNone(patrols.fight_target(None))

    def test_a_mob_is_known_by_its_names(self):
        self.assertTrue(patrols.named("Flame Guardian", ["KT_FlameGuardian_01", "Flame Guardian"]))
        self.assertTrue(patrols.named("Flame Guardian", ["KT_Mob_FlameGuardian"]), "the object name alone")
        self.assertTrue(patrols.named("Nirini Warriors", ["Nirini Warrior"]), "a plural wants its singular")
        self.assertFalse(patrols.named("Flame Guardian", ["KT_DesertGolem", "Desert Golem"]))
        self.assertFalse(patrols.named("Flame Guardian", []))

    def test_only_the_wanted_mobs_are_left_out(self):
        tracker = patrols.Patrols()
        names = {"guardian": ["KT_FlameGuardian", "Flame Guardian"], "golem": ["KT_DesertGolem", "Desert Golem"]}
        for t in (0.0, 3.0, 6.0):
            tracker.see(ZONE, t, [("guardian", 1000.0 + 300.0 * t, 0.0, 0.0), ("golem", -5000.0, 300.0 * t, 0.0)],
                        names=names if t == 0.0 else None)
        wanted = lambda those: patrols.named("Flame Guardian", those)  # noqa: E731
        danger = tracker.danger(ZONE, 6.0, wanted=wanted)
        self.assertGreater(danger.clearance((2800.0, 0.0)), 7000, "the guardian, its path and its heading are left out")
        self.assertLess(danger.clearance((-5000.0, 900.0)), 50, "the golem is still avoided")
        everything = tracker.danger(ZONE, 6.0)
        self.assertLess(everything.clearance((2800.0, 0.0)), 50)


class Lookups(unittest.TestCase):
    def test_the_grid_finds_the_nearest_like_a_full_search(self):
        rng = random.Random(7)
        points = [(rng.uniform(-20000, 20000), rng.uniform(-20000, 20000)) for _ in range(400)]
        danger = patrols.Danger(points)
        for _ in range(200):
            xy = (rng.uniform(-20000, 20000), rng.uniform(-20000, 20000))
            full = min(math.hypot(p[0] - xy[0], p[1] - xy[1]) for p in points)
            capped = danger.clearance(xy, 2000.0)
            if full <= 2000.0:
                self.assertAlmostEqual(capped, full, places=6)
            else:
                self.assertGreater(capped, 2000.0)

    def test_a_way_past_a_point(self):
        danger = patrols.Danger([(2000.0, 300.0)])
        self.assertAlmostEqual(danger.way_clearance((0.0, 0.0), (4000.0, 0.0)), 300.0, delta=1)
        self.assertEqual(patrols.Danger([]).clearance((0.0, 0.0)), math.inf)


class P:
    def __init__(self, x, y, z=0.0):
        self.x, self.y, self.z = x, y, z


class Wizard:
    def __init__(self, at, zone=ZONE):
        self.at, self.zone, self.walks = at, zone, 0
        self.body = self

    async def position(self):
        return self.at

    async def zone_name(self):
        return self.zone

    async def in_battle(self):
        return False

    async def is_loading(self):
        return False

    async def goto(self, x, y):
        self.walks += 1
        self.at = P(x, y)


def ladder():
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
    return travel.Graph(vertices, edges)


class WalksAroundPatrols(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        travel._graphs.clear()

    def test_the_route_goes_around_a_patrol(self):
        graph = ladder()
        start, goal = graph.nearest(P(0, 0)), graph.nearest(P(20000, 0))
        straight = graph.route(start, goal)
        self.assertTrue(all(graph.v[i].y == 0 for i in straight), "without mobs: the short way")
        danger = patrols.Danger([(x, 0.0) for x in range(8000, 12001, 250)])   # a beat on the low street
        clear_by = 2000.0

        def extra(a, b):
            near = min(danger.clearance((b.x, b.y), clear_by), danger.clearance(((a.x + b.x) / 2, (a.y + b.y) / 2), clear_by))
            return 4.0 * max(0.0, clear_by - near)
        around = graph.route(start, goal, extra)
        self.assertTrue(any(graph.v[i].y == 6000 for i in around), "the high street, around the beat")
        self.assertGreater(min(danger.clearance((graph.v[i].x, graph.v[i].y)) for i in around), clear_by)

    async def test_a_way_through_a_patrol_path_is_not_walked(self):
        wizard = Wizard(P(0, 0))
        travel._graphs[ZONE] = ladder()
        seen = []

        def check(here, points):
            seen.append(len(points))
            return "a mob's patrol path"
        self.assertEqual(await travel.walk(wizard, P(4000, 0), check=check), "patrol in the way")
        self.assertEqual(wizard.walks, 0, "not a step")
        self.assertEqual(len(seen), 1, "asked once, about the whole route")

    async def test_the_walk_waits_for_a_patrol_to_pass(self):
        wizard = Wizard(P(0, 0))
        travel._graphs[ZONE] = ladder()
        asked = []

        async def look(here, point):
            asked.append((here.x, point.x))
            return 0.01 if len(asked) <= 3 else 0.0   # a patrol on the way for the first three looks
        self.assertEqual(await travel.walk(wizard, P(2000, 0), look=look), "arrived")
        self.assertEqual(asked[:4], [(0, 500)] * 4, "it waited before the first stretch, then walked")


if __name__ == "__main__":
    unittest.main()
