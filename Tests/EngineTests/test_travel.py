"""Offline tests for Engine/travel.py with a stand-in zone and wizard.

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "Engine"))
import travel  # noqa: E402


class P:
    def __init__(self, x, y, z=0.0):
        self.x, self.y, self.z = x, y, z


class Wizard:
    """Walks in straight lines; a wall between x=WALL-50 and x=WALL+50 stops him at its face."""

    def __init__(self, at, zone="WizardCity/WC_Hub", wall=None, duel_after=None):
        self.at, self.zone, self.wall, self.duel_after = at, zone, wall, duel_after
        self.walks = 0
        self.body = self

    async def position(self):
        return self.at

    async def zone_name(self):
        return self.zone

    async def in_battle(self):
        return self.duel_after is not None and self.walks >= self.duel_after

    async def is_loading(self):
        return False

    async def goto(self, x, y):
        self.walks += 1
        if self.wall is not None and (self.at.x - self.wall) * (x - self.wall) < 0:
            self.at = P(self.wall - 60 if self.at.x < self.wall else self.wall + 60, self.at.y)
            return
        self.at = P(x, y)


def line_graph(count=10, spacing=500):
    vertices = [P(i * spacing, 0) for i in range(count)]
    edges = [(i, i + 1) for i in range(count - 1)]
    return travel.Graph(vertices, edges)


class Modes(unittest.TestCase):
    def tearDown(self):
        travel.current["mode"] = travel.DEFAULT

    def test_switching(self):
        self.assertEqual(travel.mode(), "hops", "short hops are the default (the user prefers teleporting)")
        self.assertTrue(travel.set_mode("walk"))
        self.assertFalse(travel.set_mode("walk"), "already walking")
        self.assertFalse(travel.set_mode("fly"))
        self.assertEqual(travel.mode(), "walk")

    def test_hop_limit(self):
        travel.set_mode("jump")
        self.assertEqual(travel.hop_limit(), travel.FARTHEST_JUMP)
        travel.set_mode("hops")
        self.assertEqual(travel.hop_limit(), travel.HOP_UNITS)
        travel.set_mode("walk")
        self.assertEqual(travel.hop_limit(), travel.HOP_UNITS, "what walking cannot reach is hopped short, never jumped far")

    def test_final_jump_limit(self):
        self.assertEqual(travel.final_jump_limit(travel.FARTHEST_JUMP), travel.FARTHEST_JUMP * 1.2)
        self.assertEqual(travel.final_jump_limit(travel.HOP_UNITS), travel.HOP_UNITS * 2)
        self.assertLess(travel.final_jump_limit(travel.HOP_UNITS), 9900, "never the size that crashed in Triton")


class Routes(unittest.TestCase):
    def test_route_follows_the_links(self):
        graph = line_graph()
        self.assertEqual(graph.route(0, 4), [0, 1, 2, 3, 4])
        self.assertEqual(graph.route(3, 3), [3])

    def test_unconnected_points_have_no_route(self):
        graph = travel.Graph([P(0, 0), P(500, 0), P(5000, 0)], [(0, 1)])
        self.assertIsNone(graph.route(0, 2))


class RouteHops(unittest.TestCase):
    def test_follows_a_winding_street(self):
        # an L-shaped street: east 6,000 then north 6,000; the straight line to the end is not walkable
        pts = [P(x, 0) for x in range(0, 6001, 1000)] + [P(6000, y) for y in range(1000, 6001, 1000)]
        graph = travel.Graph(pts, [(i, i + 1) for i in range(len(pts) - 1)])
        hop = travel.route_hop(graph, P(0, 0), P(6000, 6000), 5000)
        self.assertEqual((hop.x, hop.y), (5000, 0), "the furthest point along the route within 5,000")
        hop = travel.route_hop(graph, P(5000, 0), P(6000, 6000), 5000)
        self.assertEqual((hop.x, hop.y), (6000, 4000))

    def test_nothing_in_reach(self):
        graph = travel.Graph([P(0, 0), P(9000, 0)], [(0, 1)])
        self.assertIsNone(travel.route_hop(graph, P(0, 0), P(9000, 0), 5000))


class Walking(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        travel._graphs.clear()

    def graph(self, zone, graph):
        travel._graphs[zone] = graph

    async def test_walks_the_graph_to_the_target(self):
        wizard = Wizard(P(0, 0))
        self.graph(wizard.zone, line_graph())
        self.assertEqual(await travel.walk(wizard, P(4100, 50)), "arrived")
        self.assertLess(travel.flat(wizard.at, P(4100, 50)), travel.ARRIVED)
        self.assertGreaterEqual(wizard.walks, 8, "point to point, not one straight line")

    async def test_a_wall_stops_the_walk(self):
        wizard = Wizard(P(0, 0), wall=1750)
        self.graph(wizard.zone, line_graph())
        self.assertEqual(await travel.walk(wizard, P(4000, 0)), "blocked")

    async def test_far_off_the_graph_is_not_walked(self):
        wizard = Wizard(P(0, 9000))
        self.graph(wizard.zone, line_graph())
        self.assertEqual(await travel.walk(wizard, P(4000, 0)), "off the graph")
        self.assertEqual(wizard.walks, 0)

    async def test_a_duel_on_the_way_ends_the_walk(self):
        wizard = Wizard(P(0, 0), duel_after=3)
        self.graph(wizard.zone, line_graph())
        self.assertEqual(await travel.walk(wizard, P(4000, 0)), "interrupted")

    async def test_switching_mode_mid_walk_stops_the_walk(self):
        wizard = Wizard(P(0, 0))
        self.graph(wizard.zone, line_graph())
        goto = wizard.goto

        async def switch_after_two(x, y):
            await goto(x, y)
            if wizard.walks == 2:
                travel.set_mode("jump" if travel.mode() != "jump" else "walk")
        wizard.goto = switch_after_two
        try:
            self.assertEqual(await travel.walk(wizard, P(4000, 0)), "mode changed")
            self.assertEqual(wizard.walks, 2)
        finally:
            travel.current["mode"] = travel.DEFAULT

    async def test_a_door_on_the_way_stops_the_walk(self):
        wizard = Wizard(P(0, 0))
        self.graph(wizard.zone, line_graph())
        self.assertEqual(await travel.walk(wizard, P(4000, 0), doors=[(2250, 0, 260)]), "door in the way")
        self.assertLess(wizard.at.x, 2250 - 260)

    async def test_no_graph(self):
        wizard = Wizard(P(0, 0))
        self.graph(wizard.zone, travel.Graph([], []))
        self.assertEqual(await travel.walk(wizard, P(4000, 0)), "off the graph")


if __name__ == "__main__":
    unittest.main()
