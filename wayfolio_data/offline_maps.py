"""Splits a map of Australia into small files that the app downloads by area.

    python -m wayfolio_data.offline_maps --out maps/public/v1

Squares are numbered as web maps do. Each file holds one square of zoom level 10,
about 30 km wide, with everything inside it down to level 14. "Wide" files hold one
square of level 6 with levels 6 to 9, for when the map is zoomed out.

Released apps read v1, so a change of format needs a new folder.
"""

from __future__ import annotations

import argparse
import functools
import gzip
import hashlib
import json
import math
import multiprocessing
import sqlite3
import sys
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

from .common import SourceError
from .tiles import TileFile, fetch_range, varint

SOURCE = "https://build.protomaps.com/{:%Y%m%d}.pmtiles"
CREDIT = "© OpenStreetMap contributors, ODbL 1.0. Map squares by Protomaps, with some layers left out."

DETAIL, WIDE = (10, 14), (6, 9)
# West, south, east, north.
AUSTRALIA = (112.9, -43.8, 153.7, -9.9)
# Parts of Indonesia and Papua New Guinea inside that.
NEIGHBOURS = [(112.9, -11.0, 128.0, -9.9), (146.0, -12.0, 153.7, -9.9)]
# Not drawn by the app.
UNUSED = {b"buildings", b"pois", b"boundaries"}
# Far below the real count, about 4,000. Fewer means something went wrong.
FEWEST_FILES = 2_500
# Cloudflare's limits are 20,000 files of 25 MiB.
MOST_FILES, LARGEST_FILE = 19_000, 25 * 1024 * 1024
GROUP = 48


def square(z: int, longitude: float, latitude: float) -> tuple[int, int]:
    side = 1 << z
    y = (1 - math.asinh(math.tan(math.radians(latitude))) / math.pi) / 2
    return int((longitude + 180) / 360 * side), int(y * side)


def centre(z: int, x: int, y: int) -> tuple[float, float]:
    side = 1 << z
    latitude = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 0.5) / side))))
    return (x + 0.5) / side * 360 - 180, latitude


def squares(z: int, box) -> list[tuple[int, int, int]]:
    west, south, east, north = box
    (left, top), (right, bottom) = square(z, west, north), square(z, east, south)
    found = [(z, x, y) for x in range(left, right + 1) for y in range(top, bottom + 1)]
    return [key for key in found if not any(inside(centre(*key), other) for other in NEIGHBOURS)]


def inside(place, box) -> bool:
    west, south, east, north = box
    return west <= place[0] <= east and south <= place[1] <= north


def within(key, last: int) -> list[tuple[int, int, int]]:
    """A square and everything inside it, down to a level."""
    z, x, y = key
    return [
        (level, (x << level - z) + across, (y << level - z) + down)
        for level in range(z, last + 1)
        for across in range(1 << level - z)
        for down in range(1 << level - z)
    ]


@functools.lru_cache(maxsize=4096)
def trim(packed: bytes) -> tuple[bytes, bool]:
    """Leaves out unused layers. Also returns whether there are any roads."""
    data, at, kept, has_roads = gzip.decompress(packed), 0, [], False
    while at < len(data):
        start = at
        tag, at = varint(data, at)
        if tag != 26:
            raise SourceError("a map square isn't in the expected format")
        length, at = varint(data, at)
        # The name comes first in each layer.
        if data[at] != 10:
            raise SourceError("a map layer isn't in the expected format")
        size, name_at = varint(data, at + 1)
        name = data[name_at : name_at + size]
        at += length
        if name not in UNUSED:
            kept.append(data[start:at])
            has_roads = has_roads or name == b"roads"
    return gzip.compress(b"".join(kept), 9, mtime=0), has_roads


def write(folder: Path, key, tiles: dict) -> tuple[str, list] | None:
    """Saves one file, unless it has no roads. Returns its index entry."""
    trimmed = {place: trim(data) for place, data in sorted(tiles.items())}
    if not any(has_roads for _, has_roads in trimmed.values()):
        return None
    name = "-".join(map(str, key))
    path = folder / f"{name}.tmp"
    path.unlink(missing_ok=True)
    database = sqlite3.connect(path)
    database.execute(
        "create table tiles(z integer, x integer, y integer, data blob, primary key(z, x, y)) without rowid"
    )
    database.executemany("insert into tiles values(?, ?, ?, ?)", [(*place, data) for place, (data, _) in trimmed.items()])
    database.commit()
    database.execute("vacuum")
    database.close()
    data = path.read_bytes()
    if len(data) > LARGEST_FILE:
        raise SourceError(f"map square {name} is too big to publish")
    # The name changes with the contents, so phones can tell what's new.
    digest = hashlib.sha256(data).hexdigest()[:16]
    path.rename(folder / f"map-{name}-{digest}.sqlite")
    return "/".join(map(str, key)), [len(data), digest]


def build(get, folder: Path, box=AUSTRALIA, day: date | None = None, log=lambda _: None) -> dict:
    """`get(keys)` returns the squares that exist."""
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("map-*"):
        old.unlink()
    files = {}
    # A fresh start for each process, as copying one with threads can lock up.
    fresh = multiprocessing.get_context("spawn")
    with ThreadPoolExecutor(8) as readers, ProcessPoolExecutor(mp_context=fresh) as writers:
        for first, last in (WIDE, DETAIL):
            wanted = squares(first, box)
            # In groups, to keep memory use level.
            for start in range(0, len(wanted), GROUP):
                group = wanted[start : start + GROUP]
                jobs = [
                    writers.submit(write, folder, key, tiles)
                    for key, tiles in zip(group, readers.map(lambda key: get(within(key, last)), group))
                    if tiles
                ]
                files.update(entry for job in jobs if (entry := job.result()))
                if start // GROUP % 10 == 0:
                    log(f"level {first}: {start + len(group)} of {len(wanted)}, {len(files)} files")
    index = {"date": (day or date.today()).isoformat(), "credit": CREDIT, "files": dict(sorted(files.items()))}
    (folder / "map-index.json").write_text(json.dumps(index, separators=(",", ":"), ensure_ascii=False))
    return index


def newest(today: date | None = None) -> tuple[date, TileFile]:
    """The latest daily map. They're kept for a week."""
    problem = None
    for age in range(1, 7):
        day = (today or date.today()) - timedelta(days=age)
        url = SOURCE.format(day)
        try:
            return day, TileFile(lambda start, length: fetch_range(url, start, length))
        except SourceError as error:
            problem = error
    raise SourceError(f"no recent map to download ({problem})")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=Path("maps/public/v1"))
    parser.add_argument("--box", help="west,south,east,north, to try a small area")
    options = parser.parse_args()
    box = tuple(map(float, options.box.split(","))) if options.box else AUSTRALIA
    day, source = newest()
    index = build(source.get, options.out, box, day, lambda line: print(line, flush=True))
    count, size = len(index["files"]), sum(entry[0] for entry in index["files"].values())
    print(f"{count} files, {size / 1e6:.0f} MB, map of {day}")
    if not options.box and not FEWEST_FILES <= count <= MOST_FILES:
        sys.exit(f"Expected {FEWEST_FILES} to {MOST_FILES} files, so not publishing")


if __name__ == "__main__":
    main()
