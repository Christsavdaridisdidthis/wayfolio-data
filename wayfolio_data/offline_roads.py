"""Makes the road files that the app works out offline routes with.

    python -m wayfolio_data.offline_roads --out maps/public/v1

Valhalla turns an OpenStreetMap extract into squares at three levels: 0 holds
highways in squares of 4 degrees, 1 main roads in squares of 1 degree, and 2 all
other roads in squares of 0.25 degrees. Phones keep levels 0 and 1 for the whole
country, and level 2 only for the areas they've downloaded.

Squares refer to each other by position, so ones from different builds don't work
together. The index names its build, and phones replace all of theirs at once.

Released apps read v1, so a change of format needs a new folder.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ProcessPoolExecutor
from datetime import date
from pathlib import Path

from .common import SourceError

CREDIT = "© OpenStreetMap contributors, ODbL 1.0. Road squares made with Valhalla."

# Fewer means something went wrong.
FEWEST_FILES = 2_500
# With the map files, Cloudflare's limit is 20,000 files, each up to 25 MiB.
MOST_FILES, LARGEST_FILE = 13_000, 25 * 1024 * 1024


def tool(name: str) -> str:
    """One of Valhalla's programs, which come with the pyvalhalla package."""
    path = shutil.which(name, path=os.environ.get("VALHALLA_BIN")) or shutil.which(name)
    if not path:
        raise SourceError(f"{name} isn't installed")
    return path


def settings(folder: Path) -> dict:
    return {
        "mjolnir": {
            "tile_dir": str(folder / "tiles"),
            # Says which side of the road each country drives on.
            "admin": str(folder / "admins.sqlite"),
            "hierarchy": True,
            "shortcuts": True,
            "include_driving": True,
            # Walking and cycling tracks would only make the files bigger.
            "include_pedestrian": False,
            "include_bicycle": False,
            # The way in to a farm or campground.
            "include_driveways": True,
            "data_processing": {"use_admin_db": True},
        }
    }


def make_squares(extract: Path, folder: Path) -> Path:
    config = folder / "valhalla.json"
    config.write_text(json.dumps(settings(folder)))
    for name in ("valhalla_build_admins", "valhalla_build_tiles"):
        result = subprocess.run(
            [tool(name), "--config", str(config), str(extract)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        )
        if result.returncode:
            raise SourceError(f"{name} failed: {result.stdout.decode(errors='replace')[-2000:]}")
    return folder / "tiles"


def square_name(path: Path, tiles: Path) -> str:
    """2/000/763/926.gph is square 763926 of level 2, named 2/763926."""
    level, *digits = path.relative_to(tiles).with_suffix("").parts
    return f"{level}/{int(''.join(digits))}"


def pack(path: Path, name: str, out: Path) -> tuple[str, list]:
    data = gzip.compress(path.read_bytes(), 9, mtime=0)
    if len(data) > LARGEST_FILE:
        raise SourceError(f"road square {name} is too big to publish")
    digest = hashlib.sha256(data).hexdigest()[:16]
    (out / f"roads-{name.replace('/', '-')}-{digest}.gph.gz").write_bytes(data)
    return name, [len(data), digest]


def publish(tiles: Path, out: Path, day: date) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("roads-*"):
        old.unlink()
    with ProcessPoolExecutor() as workers:
        jobs = [workers.submit(pack, path, square_name(path, tiles), out) for path in sorted(tiles.rglob("*.gph"))]
        files = dict(sorted(job.result() for job in jobs))
    build = hashlib.sha256(json.dumps(files).encode()).hexdigest()[:16]
    index = {"date": day.isoformat(), "build": build, "credit": CREDIT, "files": files}
    (out / "roads-index.json").write_text(json.dumps(index, separators=(",", ":"), ensure_ascii=False))
    return index


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=Path("maps/public/v1"))
    parser.add_argument("--extract", type=Path, help="an .osm.pbf file, instead of downloading Australia's")
    parser.add_argument("--work", type=Path, help="keeps the working files in this folder")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        folder = options.work or Path(temporary)
        folder.mkdir(parents=True, exist_ok=True)
        extract = options.extract
        if not extract:
            from .osm import download

            extract = download(folder)
        index = publish(make_squares(extract, folder), options.out, date.today())
    count, size = len(index["files"]), sum(entry[0] for entry in index["files"].values())
    print(f"{count} road files, {size / 1e6:.0f} MB")
    if not FEWEST_FILES <= count <= MOST_FILES:
        sys.exit(f"Expected {FEWEST_FILES} to {MOST_FILES} road files, so not publishing")


if __name__ == "__main__":
    main()
