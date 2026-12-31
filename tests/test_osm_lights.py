import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from wayfolio_data import osm_lights
from wayfolio_data.build import CREDITS, JUNCTIONS, MORE_LIGHTS, Build

NAME = "au/vic/traffic_lights.json"
MIDDLE = (-37.8, 145.0)


def place(east, north=0):
    return MIDDLE[0] + north / 111_320, MIDDLE[1] + east / 87_960


def government(east, name="HIGH/STATION"):
    latitude, longitude = place(east)
    return {"id": "vic-1", "lat": latitude, "lon": longitude, "name": name}


def candidate(*easts, roads=("Main Road",), number=1):
    return {"id": f"osm-{number}", "roads": list(roads), "points": [list(place(east)) for east in easts]}


class SignalTests(unittest.TestCase):
    def test_signals_and_signalled_crossings_count(self):
        for tags in (
            {"highway": "traffic_signals"},
            {"highway": "crossing", "crossing": "traffic_signals"},
            {"highway": "crossing", "crossing:signals": "yes"},
        ):
            self.assertTrue(osm_lights.is_signal(tags))
        for tags in (
            {"highway": "crossing", "crossing": "marked"},
            {"highway": "traffic_signals", "traffic_signals": "ramp_meter"},
            {"highway": "traffic_signals", "traffic_signals": "emergency"},
        ):
            self.assertFalse(osm_lights.is_signal(tags))

    def test_marks_at_one_junction_are_one_set(self):
        found = osm_lights.collect(
            {5: place(0), 3: place(30), 4: place(60), 6: place(300), 7: place(10)},
            {5: {"A"}, 3: {"B"}, 4: {"A"}, 6: set()},  # 7 is on a footpath.
        )
        self.assertEqual([(item["id"], item["roads"], len(item["points"])) for item in found],
                         [("osm-3", ["A", "B"], 3), ("osm-6", [], 1)])


class MissingTests(unittest.TestCase):
    def ids(self, listed, *candidates):
        return [item["id"] for item in osm_lights.missing(listed, list(candidates), "vic")]

    def test_only_gaps_are_filled(self):
        self.assertEqual(self.ids([government(0)], candidate(70)), [])
        self.assertEqual(self.ids([government(0)], candidate(80)), ["vic-osm-1"])
        # One mark close by is enough.
        self.assertEqual(self.ids([government(0)], candidate(120, 90, 60)), [])

    def test_the_same_streets_are_the_same_light_farther_off(self):
        streets = ("High Street", "Station Road")
        self.assertEqual(self.ids([government(0)], candidate(140, roads=streets)), [])
        self.assertEqual(self.ids([government(0)], candidate(160, roads=streets)), ["vic-osm-1"])
        self.assertEqual(self.ids([government(0)], candidate(140, roads=("High Street", "Mill Road"))), ["vic-osm-1"])

    def test_a_stray_mark_beside_a_junction_is_left_out(self):
        stray, whole = candidate(60, number=1), candidate(0, 10, number=2)
        self.assertEqual(self.ids([], stray, whole), ["vic-osm-2"])

    def test_goes_in_the_middle_with_its_streets(self):
        found = osm_lights.missing([], [candidate(0, 40, roads=("A St", "B St"))], "vic")[0]
        self.assertEqual(found["name"], "A St & B St")
        self.assertAlmostEqual(found["lon"], place(20)[1], places=5)


class PublishTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.build = Build(Path(folder.name), {}, False, datetime(2027, 1, 1, tzinfo=timezone.utc))
        self.build.accept(JUNCTIONS, 1, {"centres": [place(510), place(1010)], "joined": []})

    def lights(self):
        self.build.accept_lights({NAME: [government(0)]})
        return json.loads((self.build.out / NAME).read_text())

    def test_extra_lights_join_the_government_ones(self):
        self.build.accept(MORE_LIGHTS[NAME], 3, [
            candidate(5, number=1), candidate(500, roads=("A St", "B St"), number=2), candidate(1000, number=3),
        ])
        found = self.lights()
        self.assertEqual([item["id"] for item in found], ["vic-1", "vic-osm-2", "vic-osm-3"])
        # A junction's lights go to its middle. A crossing stays put.
        self.assertAlmostEqual(found[1]["lon"], place(510)[1], places=5)
        self.assertAlmostEqual(found[2]["lon"], place(1000)[1], places=5)
        self.assertIn("some lights", CREDITS[NAME][0])

    def test_without_openstreetmap_the_government_ones_stay(self):
        self.assertEqual([item["id"] for item in self.lights()], ["vic-1"])
