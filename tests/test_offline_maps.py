import gzip
import json
import sqlite3
import struct
import tempfile
import unittest
from datetime import date
from pathlib import Path

from wayfolio_data.common import SourceError
from wayfolio_data.offline_maps import build, square, squares, trim, within
from wayfolio_data.tiles import TileFile, tile_id


def number(value):
    out = b""
    while value > 127:
        out, value = out + bytes([value & 127 | 128]), value >> 7
    return out + bytes([value])


def layer(name, body=b""):
    data = b"\x0a" + number(len(name)) + name + body
    return b"\x1a" + number(len(data)) + data


ROADS, SEA = gzip.compress(layer(b"roads", b"\x28\x01") + layer(b"pois")), gzip.compress(layer(b"water"))


def directory(entries):
    ids = [entry[0] for entry in entries]
    steps = [now - before for before, now in zip([0] + ids, ids)]
    columns = [steps, [e[1] for e in entries], [e[2] for e in entries], [e[3] + 1 for e in entries]]
    return gzip.compress(number(len(entries)) + b"".join(number(v) for column in columns for v in column))


class TileFileTests(unittest.TestCase):
    def test_ids_match_the_format(self):
        self.assertEqual([tile_id(1, x, y) for x, y in [(0, 0), (0, 1), (1, 1), (1, 0)]], [1, 2, 3, 4])
        self.assertEqual(tile_id(2, 0, 0), 5)
        self.assertEqual(len({tile_id(4, x, y) for x in range(16) for y in range(16)}), 256)

    def test_reads_squares_through_a_leaf(self):
        leaf = directory([(1, 2, 3, 0), (4, 1, 2, 3)])
        root = directory([(0, 0, len(leaf), 0)])
        leaves, tiles = 127 + len(root), 127 + len(root) + len(leaf)
        header = b"PMTiles\x03" + struct.pack("<8Q", 127, len(root), 0, 0, leaves, len(leaf), tiles, 5)
        header = header.ljust(96, b"\0") + b"\x01\x02\x02\x01"
        data = header.ljust(127, b"\0") + root + leaf + b"aaabb"
        source = TileFile(lambda start, length: data[start : start + length])
        self.assertEqual(
            source.get([(1, x, y) for x in (0, 1) for y in (0, 1)]),
            {(1, 0, 0): b"aaa", (1, 0, 1): b"aaa", (1, 1, 0): b"bb"},
        )


class OfflineMapTests(unittest.TestCase):
    def test_leaves_out_unused_layers(self):
        data, has_roads = trim(ROADS)
        self.assertTrue(has_roads)
        self.assertEqual(gzip.decompress(data), layer(b"roads", b"\x28\x01"))
        self.assertFalse(trim(SEA)[1])
        with self.assertRaises(SourceError):
            trim(gzip.compress(b"\x08\x01"))

    def test_covers_australia_only(self):
        found = squares(10, (112.9, -43.8, 153.7, -9.9))
        for name, place, expected in [
            ("Melbourne", (144.96, -37.81), True),
            ("Hobart", (147.33, -42.88), True),
            ("Darwin", (130.84, -12.46), True),
            ("Thursday Island", (142.22, -10.58), True),
            ("Kupang", (123.6, -10.17), False),
        ]:
            self.assertEqual((10, *square(10, *place)) in found, expected, name)

    def test_one_file_a_square_named_by_contents(self):
        land = (10, *square(10, 144.96, -37.81))

        def get(keys):
            return {key: ROADS if key[0] < 10 or key in within(land, 14) else SEA for key in keys}

        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            (folder / "map-10-1-1-old.sqlite").write_text("old")
            box = (144.6, -38.0, 145.2, -37.7)
            index = build(get, folder, box, date(2026, 12, 22))
            name = "/".join(map(str, land))
            # Sea has no file.
            self.assertEqual([key for key in index["files"] if key.startswith("10/")], [name])
            self.assertEqual(json.loads((folder / "map-index.json").read_text()), index)
            size, digest = index["files"][name]
            path = folder / f"map-{name.replace('/', '-')}-{digest}.sqlite"
            self.assertEqual(path.stat().st_size, size)
            self.assertEqual(len(list(folder.iterdir())), len(index["files"]) + 1)
            with sqlite3.connect(path) as database:
                (count,) = database.execute("select count(*) from tiles").fetchone()
            self.assertEqual(count, 1 + 4 + 16 + 64 + 256)
            self.assertEqual(build(get, folder, box, date(2026, 12, 22)), index)


if __name__ == "__main__":
    unittest.main()
