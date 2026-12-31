import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from wayfolio_data import alert, moves
from wayfolio_data.build import Build
from wayfolio_data.common import SourceError
from wayfolio_data.points import checked

NAME = "au/vic/cameras.json"
START = datetime(2027, 1, 4, tzinfo=timezone.utc)


def camera(identifier, latitude=-37.85, **details):
    return {"id": identifier, "latitude": latitude, "longitude": 144.99, "name": f"Road {identifier}", **details}


def move(identifier="A1", latitude=-37.85, **changes):
    """Moves a camera from `latitude` to -37.8."""
    return {
        "id": f"wf-{identifier}", "type": "move", "latitude": -37.8, "longitude": 145.0, "state": "VIC",
        "moves": {"id": identifier, "latitude": latitude, "longitude": 144.99}, **changes,
    }


class MoveTests(unittest.TestCase):
    def test_only_the_position_of_that_camera_changes(self):
        cameras = [camera("A1", cameraType="Fixed Camera", siteType="School zone"), camera("A2")]
        found, [result] = moves.apply(cameras, [move()])
        self.assertEqual(found, [{**cameras[0], "latitude": -37.8, "longitude": 145.0}, cameras[1]])
        self.assertEqual(result["result"], "moved")
        self.assertEqual(result["latitude"], -37.85, "keeps the government's position")
        self.assertIsNone(moves.problem(result))

    def test_the_government_can_shift_it_a_little(self):
        # 0.00008 degrees is about 9 m, and 0.0001 about 11 m.
        for shift, outcome in ((0.00008, "moved"), (0.0001, "changed")):
            _, [result] = moves.apply([camera("A1", -37.85 + shift)], [move()])
            self.assertEqual(result["result"], outcome)

    def test_a_new_government_position_is_used(self):
        cameras = [camera("A1", -37.8496)]
        found, [result] = moves.apply(cameras, [move()])
        self.assertEqual(found, cameras)
        self.assertIn("moved it 45 m", moves.problem(result))

    def test_a_camera_that_is_gone_names_those_nearby(self):
        cameras = [camera("far", -37.86), camera("B9", -37.8503), camera("van", cameraType="MOBILE SPEED CAMERA")]
        found, [result] = moves.apply(cameras, [move()])
        self.assertEqual(found, cameras)
        self.assertEqual([near["id"] for near in result["nearby"]], ["B9"])
        self.assertIn("Road B9 (B9)", moves.problem(result))
        _, [alone] = moves.apply([camera("far", -37.86)], [move()])
        self.assertIn("probably removed", moves.problem(alone))


class PublishedMoveTests(unittest.TestCase):
    def test_moves_are_published_whole(self):
        self.assertEqual(checked({"points": [move()]}), [move()])

    def test_refuses_unusable_moves(self):
        for points in (
            [move(moves=None)],
            [move(moves={"id": "A1"})],
            [move(state="QLD")],
            [move(), move(id="wf-other")],
        ):
            with self.assertRaises(SourceError):
                checked({"points": points})


class BuildMoveTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.first = self.run_job([camera("A1"), camera("A2")], [move()])

    def run_job(self, cameras, points, before=None):
        build = Build(self.root, {NAME: 2}, False, START + timedelta(days=7 if before else 0))
        build.files = dict(before.files) if before else {}

        def job():
            if isinstance(cameras, Exception):
                raise cameras
            return cameras

        build.collect_cameras({NAME: job}, points)
        return build

    def read(self, name):
        return json.loads((self.root / "v1" / name).read_text())

    def test_the_camera_file_has_the_new_position(self):
        self.assertEqual([item["latitude"] for item in self.read(NAME)], [-37.8, -37.85])
        self.assertEqual(self.first.moves_to_check, [])
        self.assertIn("adjusted by Wayfolio", self.first.files[NAME]["source"])

    def test_a_removed_move_goes_back(self):
        self.run_job([camera("A1"), camera("A2")], [], self.first)
        self.assertEqual([item["latitude"] for item in self.read(NAME)], [-37.85, -37.85])
        self.assertEqual(self.read(moves.RESULTS), {"moves": []})

    def test_a_failed_list_keeps_the_last_results(self):
        results = self.read(moves.RESULTS)
        # The second is refused for having too few cameras.
        for cameras in (SourceError("gone"), [camera("other")]):
            build = self.run_job(cameras, [], self.first)
            self.assertEqual(self.read(NAME)[0]["latitude"], -37.8)
            self.assertEqual(self.read(moves.RESULTS), results)
            self.assertEqual(len(build.problems), 1)

    def test_only_current_moves_are_reported(self):
        changed = self.run_job([camera("A1", -37.849), camera("A2")], [move()], self.first)
        self.assertEqual([item["id"] for item in changed.moves_to_check], ["wf-A1"])
        self.assertEqual(changed.problems, [], "not a failure")
        after = self.run_job(SourceError("gone"), [move(latitude=-37.849)], changed)
        self.assertEqual(after.moves_to_check, [], "updated since")


class AlertTests(unittest.TestCase):
    failed = {"file": NAME, "problem": "gone", "kept": None}
    check = {"id": "wf-A1", "problem": "**VIC camera A1:** the government moved it 45 m"}

    def test_moves_are_worded_apart_from_failures(self):
        report = {"total": 30, "stopped": None, "problems": [], "moves": [self.check]}
        title, body = alert.message(report, True, "log")
        self.assertEqual(title, "Data update: 1 camera move needs checking")
        self.assertIn("/#wf-A1)", body)
        title, _ = alert.message({**report, "problems": [self.failed], "moves": [self.check] * 2}, True, "log")
        self.assertEqual(title, "Data update: 1 of 30 files failed, and 2 camera moves need checking")
        self.assertIn("Cloudflare", alert.message(report, False, "log")[0])


if __name__ == "__main__":
    unittest.main()
