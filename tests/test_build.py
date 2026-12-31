import functools
import io
import json
import tempfile
import threading
import unittest
import zipfile
from datetime import datetime, timedelta, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from wayfolio_data import alert, cameras, common, lights
from wayfolio_data.build import OSM_FILES, Build
from wayfolio_data.common import SourceError

NAME = "au/act/traffic_lights.json"
START = datetime(2026, 12, 1, tzinfo=timezone.utc)


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *_):
        pass


def entries(count):
    return [{"id": str(number)} for number in range(count)]


def broken():
    raise SourceError('link returned "410 Gone"')


class BuildTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        first = self.build("live", START)
        first.collect_government({NAME: lambda: entries(100)})
        first.finish()
        server = ThreadingHTTPServer(
            ("127.0.0.1", 0), functools.partial(Quiet, directory=str(self.root / "live"))
        )
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.site = f"http://127.0.0.1:{server.server_port}"

    def build(self, folder, now, accept=False):
        return Build(self.root / folder, {NAME: 100}, accept, now)

    def next_run(self, job, accept=False):
        build = self.build("next", START + timedelta(days=7), accept)
        build.restore(self.site)
        build.collect_government({NAME: job})
        build.finish()
        saved = json.loads((self.root / "next/v1" / NAME).read_text())
        return build, len(saved)

    def test_publishes_new_data(self):
        build, count = self.next_run(lambda: entries(105))
        self.assertEqual((count, build.problems), (105, []))
        self.assertTrue(build.files[NAME]["updated"].startswith("2026-12-08"))

    def test_keeps_the_last_copy_when_a_source_fails(self):
        build, count = self.next_run(broken)
        self.assertEqual(count, 100)
        self.assertIn("410 Gone", build.problems[0]["problem"])
        self.assertTrue(build.files[NAME]["updated"].startswith("2026-12-01"))

    def test_keeps_the_last_copy_when_the_layout_changes(self):
        build, count = self.next_run(lambda: [{"wrong": 1}])
        self.assertEqual((count, len(build.problems)), (100, 1))

    def test_rejects_a_sudden_drop_unless_accepted(self):
        build, count = self.next_run(lambda: entries(20))
        self.assertEqual(count, 100)
        self.assertEqual(build.problems[0]["problem"], "only 20 entries, down from 100")
        build, count = self.next_run(lambda: entries(20), accept=True)
        self.assertEqual((count, build.problems), (20, []))

    def test_never_accepts_an_empty_source(self):
        self.assertEqual(self.next_run(lambda: [], accept=True)[1], 100)

    def test_stops_if_a_published_file_is_damaged(self):
        (self.root / "live/v1" / NAME).write_text("[]")
        with self.assertRaises(SourceError):
            self.build("next", START).restore(self.site)

    def test_openstreetmap_is_due_every_week(self):
        build = self.build("osm", START)
        self.assertTrue(build.osm_is_due())
        build.collect_osm(lambda: {name: (200, entries(200)) for name in OSM_FILES})
        build.now = START + timedelta(days=5)
        self.assertFalse(build.osm_is_due())
        build.now = START + timedelta(days=7, hours=-3)
        self.assertTrue(build.osm_is_due())

    def test_one_openstreetmap_failure_covers_all_its_files(self):
        build = self.build("osm", START)
        build.collect_osm(broken)
        self.assertEqual(len(build.problems), len(OSM_FILES))


class AlertTests(unittest.TestCase):
    problem = {"file": NAME, "problem": 'link returned "410 Gone"', "kept": "2027-01-12T00:00:00+00:00"}

    def test_names_the_source_and_the_copy_in_use(self):
        title, body = alert.message({"total": 30, "stopped": None, "problems": [self.problem]}, True, "log")
        self.assertEqual(title, "Data update: 1 of 30 files failed")
        self.assertIn(
            '**ACT traffic lights:** link returned "410 Gone". Still using the copy from 12 January 2027.', body
        )

    def test_names_the_junctions(self):
        self.assertEqual(alert.label("au/junctions.json"), "Road junctions")
        self.assertEqual(alert.label("au/tunnels.json"), "Road tunnels")
        self.assertEqual(alert.label("au/vic/osm_traffic_lights.json"), "VIC traffic lights from OpenStreetMap")

    def test_is_silent_when_all_is_well(self):
        self.assertIsNone(alert.message({"total": 30, "stopped": None, "problems": []}, True, "log"))

    def test_reports_publishing_and_early_stops(self):
        fine = {"total": 30, "stopped": None, "problems": []}
        self.assertIn("Cloudflare", alert.message(fine, False, "log")[0])
        self.assertIn("stopped early", alert.message({**fine, "stopped": "why"}, False, "log")[0])
        self.assertIn("stopped early", alert.message(None, False, "log")[0])


class ParserTests(unittest.TestCase):
    def test_positions_outside_australia_are_dropped(self):
        self.assertIsNone(common.position("0", "0"))
        self.assertIsNone(common.position("", None))
        self.assertEqual(common.position("-37.8", "144.9"), (-37.8, 144.9))

    def test_vic_lights_allow_commas_in_names(self):
        data = b'SITE_NO,SITE_NAME,TYPE,MUNICIPALITY,LATITUDE,LONGITUDE\n1,"A, B",INT,X,-37.8,144.9\n2,C,POS,X,-37.8,144.9\n'
        self.assertEqual(lights.parse_vic(data), [{"id": "vic-1", "lat": -37.8, "lon": 144.9, "name": "A, B"}])

    def test_lights_sharing_an_id_stay_separate_unless_close(self):
        places = [(-34.9, 138.6), (-34.9001, 138.6), (-35.0, 138.6)]
        found = lights.separate([lights.light("sa-1", place, "") for place in places])
        self.assertEqual([(item["id"], item["lat"]) for item in found], [("sa-1", -34.9), ("sa-1-2", -35.0)])

    def test_sa_lights_skip_the_empty_file(self):
        buffer = io.BytesIO()
        feature = {"properties": {"ts_no": "5", "ts_desc": "Road"}, "geometry": {"coordinates": [138.6, -34.9]}}
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("a_GDA94.geojson", "")
            archive.writestr("a_GDA2020.geojson", json.dumps({"features": [feature]}))
        self.assertEqual(lights.parse_sa(buffer.getvalue())[0]["id"], "sa-5")
        with self.assertRaises(SourceError):
            lights.parse_sa(b"<html>")

    def test_nsw_cameras_have_up_to_three_positions(self):
        data = b"SZ?,SUBURB/TOWN,ROAD/S,Cameras,Lat(1),Long(1),Lat(2),Long(2)\nY,Ryde,Main Rd,2,-33.8,151.1,-33.9,151.2\n"
        found = cameras.parse_nsw(data)
        self.assertEqual([item["id"] for item in found], ["nsw-rydemainrd-1", "nsw-rydemainrd-2"])
        self.assertEqual(found[0]["siteType"], "School zone")

    def test_nsw_fixed_cameras_are_kept_apart_from_red_light_cameras(self):
        data = (
            b"SZ?,SUBURB/TOWN,ROAD/S,Cameras,Lat(1),Long(1),Lat(2),Long(2)\n"
            b"N,Ryde,Main Rd,1,-33.8,151.1,,\nN,,,1,-29.6,153.0,,\n,,,,,,,\n"
        )
        found = cameras.parse_nsw(data, "Fixed Speed Camera", "nsw-fixed")
        self.assertEqual([item["id"] for item in found], ["nsw-fixed-rydemainrd-1", "nsw-fixed-unknownsuburbunknownroad-1"])
        self.assertEqual({item["cameraType"] for item in found}, {"Fixed Speed Camera"})

    def test_unreadable_links_are_dropped(self):
        item = cameras.camera("1", (-37.8, 144.9), "vic", certificateURL="not a link", referenceURL="https://a.au/b")
        self.assertNotIn("certificateURL", item)
        self.assertEqual(item["referenceURL"], "https://a.au/b")
