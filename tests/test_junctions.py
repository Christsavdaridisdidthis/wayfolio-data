import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from wayfolio_data.build import CREDITS, JUNCTIONS, Build
from wayfolio_data.junctions import Junctions, centre_lights, metres

NAME = "au/act/traffic_lights.json"
START = datetime(2026, 12, 1, tzinfo=timezone.utc)
MIDDLE = (-37.8, 145.0)


def place(east, north):
    return MIDDLE[0] + north / 111_320, MIDDLE[1] + east / 87_960


def light(east, north, name="A & B"):
    latitude, longitude = place(east, north)
    return {"id": "1", "lat": latitude, "lon": longitude, "name": name}


def middles(*roads):
    """`roads` are (name, [(point id, east, north)])."""
    junctions = Junctions([MIDDLE])
    for name, line in roads:
        junctions.add(name, [(number, *reversed(place(east, north))) for number, east, north in line])
    return junctions.middles()


def centres(*roads):
    return middles(*roads)["centres"]


class CentreTests(unittest.TestCase):
    def test_a_divided_road_has_one_middle(self):
        found = centres(
            ("A", [(1, -100, 10), (2, 0, 10), (3, 100, 10)]),
            ("A", [(4, 100, -10), (5, 0, -10), (6, -100, -10)]),
            ("B", [(7, 0, 100), (2, 0, 10), (5, 0, -10), (8, 0, -100)]),
        )
        self.assertEqual(len(found), 1)
        self.assertLess(metres(found[0], MIDDLE), 0.5)

    def test_a_road_changing_its_name_is_not_a_junction(self):
        self.assertEqual(centres(("A", [(1, -50, 0), (2, 0, 0)]), ("B", [(2, 0, 0), (3, 50, 0)])), [])

    def test_a_different_name_on_each_side_is_joined(self):
        # North side A, south side C, which meet at a gap in the median.
        found = middles(
            ("A", [(1, -100, 10), (2, 0, 10), (3, 30, 10), (4, 100, 10)]),
            ("C", [(5, -100, -10), (6, 0, -10), (7, 30, -10), (8, 100, -10)]),
            ("A", [(3, 30, 10), (7, 30, -10)]),
            ("B", [(9, 0, 100), (2, 0, 10), (6, 0, -10), (10, 0, -100)]),
        )
        self.assertGreater(len(found["centres"]), 1)
        self.assertEqual(len(found["joined"]), 1)
        self.assertLess(metres(found["joined"][0], MIDDLE), 16)

    def test_side_roads_close_together_stay_separate(self):
        found = middles(
            ("A", [(1, -50, 0), (2, -10, 0), (3, 10, 0), (4, 50, 0)]),
            ("B", [(2, -10, 0), (5, -10, 50)]),
            ("C", [(3, 10, 0), (6, 10, -50)]),
        )
        self.assertEqual((len(found["centres"]), len(found["joined"])), (2, 2))

    def test_a_side_road_makes_a_junction(self):
        found = centres(("A", [(1, -50, 0), (2, 0, 0), (3, 50, 0)]), ("B", [(2, 0, 0), (4, 0, 50)]))
        self.assertEqual(len(found), 1)

    def test_junctions_away_from_lights_are_left_out(self):
        roads = ("A", [(1, 900, 0), (2, 1000, 0), (3, 1100, 0)]), ("B", [(2, 1000, 0), (4, 1000, 50)])
        self.assertEqual(centres(*roads), [])


class LightTests(unittest.TestCase):
    def moved(self, item, *centres, joined=()):
        after = centre_lights([item], {"centres": list(centres), "joined": list(joined)})[0]
        return after["lat"], after["lon"]

    def test_moves_to_the_middle_and_keeps_the_rest(self):
        after = centre_lights([light(12, 5)], {"centres": [MIDDLE], "joined": []})[0]
        self.assertEqual(after, {"id": "1", "lat": MIDDLE[0], "lon": MIDDLE[1], "name": "A & B"})

    def test_stays_when_the_junction_is_far_or_unclear(self):
        for item, others in [
            (light(40, 0), []),
            (light(11, 0), [place(25, 0)]),
            (light(12, 0, "Main Rd Ped Xing"), []),
            (light(12, 0, "SITE 9 MAIN ROAD, PEDESTRIAN TRAFFIC SIGNAL SITE"), []),
        ]:
            self.assertEqual(self.moved(item, MIDDLE, *others), (item["lat"], item["lon"]))

    def test_a_street_named_crossingham_is_not_a_crossing(self):
        self.assertEqual(self.moved(light(5, 0, "Evans Rd & Crossingham St"), MIDDLE), MIDDLE)

    def test_joined_junctions_only_settle_unclear_ones(self):
        sides = [place(0, 10), place(0, -10)]
        self.assertEqual(self.moved(light(0, 0), *sides, joined=[MIDDLE]), MIDDLE)
        self.assertEqual(self.moved(light(0, 9), *sides, joined=[MIDDLE]), sides[0])

    def test_moves_past_a_farther_junction(self):
        self.assertEqual(self.moved(light(5, 0), MIDDLE, place(30, 0)), MIDDLE)


class PublishTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.build = Build(Path(folder.name), {NAME: 1, JUNCTIONS: 1}, False, START)

    def saved(self):
        return json.loads((self.build.out / NAME).read_text())[0]["lat"]

    def test_every_run_moves_the_fresh_data_again(self):
        self.build.accept(JUNCTIONS, 1, {"centres": [MIDDLE], "joined": []})
        for week in range(3):
            self.build.now = START + timedelta(weeks=week)
            self.build.accept_lights({NAME: [light(12, 5)]})
            self.assertEqual(self.saved(), MIDDLE[0])
        self.assertEqual(self.build.problems, [])
        self.assertIn("ODbL", self.build.files[NAME]["licence"])

    def test_without_junctions_the_last_copy_stays(self):
        self.build.accept(NAME, 1, [light(0, 0)])
        self.build.accept_lights({NAME: [light(12, 5)]})
        self.assertAlmostEqual(self.saved(), MIDDLE[0])
        self.assertIn("no list of junctions", self.build.problems[0]["problem"])

    def test_a_failed_source_still_keeps_its_junctions(self):
        self.build.accept(NAME, 1, [light(0, 0)])
        self.assertEqual(len(self.build.light_places({})), 1)

    def test_lights_credit_both_sources(self):
        source, licence, _ = CREDITS[NAME]
        self.assertIn("ACT Government", source)
        self.assertIn("OpenStreetMap", source)
        self.assertIn("CC BY 4.0", licence)
