"""Off the map is measured to the zone's paths, not only to its navigation points (mac_adapter).

2026-11-29, Chamber of Fire: the top of the ramp is one path between two navigation points
4,100 units apart, and the boss stands beside it. Walking that path, or standing by the boss,
was more than 900 units from either point, so the off-map rescue sent him to the hub at full
health six times in an hour, each time followed by the climb back up.

Run: python3 -m unittest discover -s Tests/EngineTests
"""
import unittest
from unittest import mock

import fakes
from fakes import XYZ

ZONE = "Krokotopia/KT_Pyramid/KT_Chamber"
EAST, WEST = XYZ(-16790.0, -18001.0, 2506.0), XYZ(-20887.0, -17993.0, 2500.0)
BELOW = XYZ(-14355.0, -17899.0, 2501.0)
POINTS = [BELOW, EAST, WEST]
PATHS = [(0, 1), (1, 2)]       # the climb's last step, and the ramp's top


class OffMap(fakes.EngineTestCase):
    def setUp(self):
        super().setUp()
        adapter = self.mac_adapter
        for name in ("_nav_vertices", "_nav_paths"):
            patcher = mock.patch.object(adapter, name, {ZONE: None})
            patcher.start()
            self.addCleanup(patcher.stop)
        adapter._nav_vertices[ZONE] = list(POINTS)
        adapter._nav_paths[ZONE] = adapter._segments(POINTS, PATHS)
        self.at = XYZ(0.0, 0.0, 0.0)
        body = mock.Mock()
        body.position = mock.AsyncMock(side_effect=lambda: self.at)
        self.wizard = self.client(zone_name=mock.AsyncMock(return_value=ZONE), body=body)

    def off(self, x, y):
        self.at = XYZ(x, y, 2500.0)
        return self.run_async(self.mac_adapter.off_the_map(self.wizard))

    def test_walking_the_ramp_s_top_is_on_the_map(self):
        # 04:59:38: walked as far as (-20807, -17994) when the rescue pressed End; halfway along
        # the path he was 2,050 units from either point.
        for x in (-17500.0, -18839.0, -20000.0):
            self.assertFalse(self.off(x, -17997.0), x)

    def test_standing_by_the_boss_is_on_the_map(self):
        # 04:33:34: the duel began at (-18505, -17445), 1,800 units from the nearest point.
        self.assertFalse(self.off(-18505.0, -17445.0))

    def test_far_from_every_path_is_still_off_the_map(self):
        self.assertTrue(self.off(-18839.0, -22000.0))
        self.assertTrue(self.off(-24000.0, -17997.0), "past the ramp's end")

    def test_the_last_resort_reads_the_same_distance(self):
        self.at = XYZ(-18839.0, -17997.0, 2500.0)
        zone, off = self.run_async(self.mac_adapter.off_map_distance(self.wizard))
        self.assertEqual(zone, ZONE)
        self.assertLess(off, 10)
        self.at = XYZ(-18839.0, -45000.0, 2500.0)
        _zone, off = self.run_async(self.mac_adapter.off_map_distance(self.wizard))
        self.assertGreater(off, self.engine.last_resort.OFF_MAP)

    def test_rooms_are_left_out_as_before(self):
        room = "Krokotopia/Interiors/KT_Room"
        self.mac_adapter._nav_vertices[room] = list(POINTS)
        self.wizard.zone_name = mock.AsyncMock(return_value=room)
        self.assertFalse(self.off(-18839.0, -45000.0))


class Paths(unittest.TestCase):
    def test_bad_edges_are_skipped(self):
        adapter = fakes.load_engine().mac_adapter
        self.assertEqual(adapter._segments(POINTS, [(0, 1), (1, 1), (2, 9), ("x", 0), (1,)]), [(BELOW, EAST)])
        self.assertEqual(adapter._segments(POINTS, None), [])

    def test_distance_to_a_path(self):
        adapter = fakes.load_engine().mac_adapter
        self.assertAlmostEqual(adapter._to_segment(EAST, WEST, XYZ(-18839.0, -17997.0 + 300, 0.0)), 300.0, delta=5)
        self.assertAlmostEqual(adapter._to_segment(EAST, EAST, XYZ(EAST.x + 30, EAST.y + 40, 0.0)), 50.0)
        self.assertAlmostEqual(adapter.off_paths(POINTS, [], XYZ(EAST.x + 30, EAST.y + 40, 0.0)), 50.0)
        self.assertIsNone(adapter.off_paths([], [], XYZ(0.0, 0.0, 0.0)))


class TargetOnThePaths(fakes.EngineTestCase):
    """The rulebook's check that a target is on this zone's map (teleport_governor's off_graph)
    is measured to the paths too: every trip into the Chamber of Fire on 2026-11-29 ended
    "stood still for 45 s", the boss's spot lying 2,000 units from both points of its path."""

    def test_a_target_on_the_ramp_top_is_on_the_map(self):
        adapter = self.mac_adapter
        import teleport_governor
        target = XYZ(-18838.0, -17997.0, 2500.0)   # midway along the ramp's top
        paths = adapter._segments(POINTS, PATHS)
        self.assertGreater(adapter._off_graph(POINTS, target), teleport_governor.limit("off_graph") * 0.8,
                           "by the points alone it looks far from the map")
        self.assertLess(adapter.off_paths(POINTS, paths, target), 50, "on the path it is on the map")


if __name__ == "__main__":
    unittest.main()
