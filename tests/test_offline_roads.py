import gzip
import hashlib
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path

from wayfolio_data.offline_roads import publish, settings, square_name


class OfflineRoadTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tiles, self.out = Path(folder.name, "tiles"), Path(folder.name, "out")

    def add(self, path, data):
        file = self.tiles / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)

    def test_names_squares_by_level_and_number(self):
        self.assertEqual(square_name(Path("t/2/000/763/926.gph"), Path("t")), "2/763926")
        self.assertEqual(square_name(Path("t/0/003/015.gph"), Path("t")), "0/3015")

    def test_publishes_files_the_app_can_check(self):
        self.add("2/000/308/027.gph", b"local")
        self.add("0/001/251.gph", b"highways")
        index = publish(self.tiles, self.out, date(2026, 12, 23))
        self.assertEqual(list(index["files"]), ["0/1251", "2/308027"])
        size, digest = index["files"]["2/308027"]
        data = (self.out / f"roads-2-308027-{digest}.gph.gz").read_bytes()
        self.assertEqual((len(data), hashlib.sha256(data).hexdigest()[:16]), (size, digest))
        self.assertEqual(gzip.decompress(data), b"local")
        self.assertEqual(json.loads((self.out / "roads-index.json").read_text()), index)

    def test_a_change_makes_a_new_build_and_leaves_maps_alone(self):
        self.out.mkdir()
        (self.out / "map-index.json").write_text("{}")
        self.add("2/000/308/027.gph", b"old")
        first = publish(self.tiles, self.out, date(2026, 12, 23))
        self.assertEqual(publish(self.tiles, self.out, date(2026, 12, 24))["build"], first["build"])
        self.add("2/000/308/027.gph", b"new")
        self.assertNotEqual(publish(self.tiles, self.out, date(2026, 12, 24))["build"], first["build"])
        self.assertEqual(len(list(self.out.glob("roads-2-*"))), 1)
        self.assertTrue((self.out / "map-index.json").exists())

    def test_leaves_out_walking_tracks(self):
        mjolnir = settings(Path("work"))["mjolnir"]
        self.assertFalse(mjolnir["include_pedestrian"] or mjolnir["include_bicycle"])


if __name__ == "__main__":
    unittest.main()
