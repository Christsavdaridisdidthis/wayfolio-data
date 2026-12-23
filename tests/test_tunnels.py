import unittest

from wayfolio_data.tunnels import is_tunnel, tunnels


def way(*nodes):
    """Points 60 m apart heading north, by number."""
    return [(node, 145.0, round(-37.8 + node * 60 / 111_320, 7)) for node in nodes]


class TunnelTests(unittest.TestCase):
    def test_joins_ways_whichever_direction_they_were_drawn(self):
        found = tunnels({1: way(0, 1), 2: way(2, 1), 3: way(2, 3)})
        self.assertEqual(len(found), 1)
        self.assertEqual(len(found[0]), 8)

    def test_stays_apart_at_ramps(self):
        ramp = [(2, *way(2)[0][1:]), (9, 145.002, -37.799)]
        self.assertEqual(len(tunnels({1: way(0, 1, 2), 2: way(2, 3, 4), 3: ramp})), 3)

    def test_leaves_out_short_underpasses(self):
        self.assertEqual(tunnels({1: way(0, 1)}), [])

    def test_a_loop_is_kept_once(self):
        loop = way(0, 1, 2) + [(8, 145.001, -37.799)]
        self.assertEqual(len(tunnels({1: loop, 2: [loop[-1], loop[0]]})), 1)

    def test_only_main_roads_count(self):
        self.assertTrue(is_tunnel({"highway": "motorway_link", "tunnel": "yes"}))
        self.assertFalse(is_tunnel({"highway": "service", "tunnel": "yes"}))
        self.assertFalse(is_tunnel({"highway": "primary", "tunnel": "building_passage"}))
        self.assertFalse(is_tunnel({"highway": "primary"}))


if __name__ == "__main__":
    unittest.main()
