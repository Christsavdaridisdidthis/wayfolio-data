"""Collects every source into `public/`, ready to publish.

Each file either gets new data or keeps its last good copy, which is downloaded
from the live site. Problems go in `report.json` for `alert.py`.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import traceback
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import cameras, lights, moves, osm_lights
from .common import STATES, SourceError, fetch, unique
from .junctions import centre_lights

ROOT = Path(__file__).parent.parent
# A day short of a week, as scheduled runs can start late.
OSM_INTERVAL = timedelta(days=6)
# A new file with less than this share of the last one's entries is suspect.
SMALLEST_SHARE = 0.7

OSM = ("OpenStreetMap contributors", "ODbL 1.0", "https://www.openstreetmap.org/copyright")
CREDITS = {
    "au/vic/cameras.json": ("State of Victoria", "CC BY 4.0", "https://discover.data.vic.gov.au/dataset/road-safety-camera-network-fixed-camera-locations"),
    "au/nsw/cameras.json": ("Transport for NSW", "CC BY", "https://opendata.transport.nsw.gov.au/data/dataset/nsw-speed-cameras"),
    "au/act/cameras.json": ("ACT Government", "CC BY 4.0", "https://www.data.act.gov.au/d/426s-vdu4"),
    "au/vic/traffic_lights.json": ("Department of Transport and Planning, Victoria", "CC BY 4.0", "https://opendata.transport.vic.gov.au/dataset/victorian-traffic-signals"),
    "au/nsw/traffic_lights.json": ("Transport for NSW", "CC BY 3.0 AU", "https://portal.data.nsw.gov.au/arcgis/rest/services/Hosted/TFNSW_TrafficLights/FeatureServer"),
    "au/wa/traffic_lights.json": ("Main Roads Western Australia", "CC BY 4.0", "https://www.mainroads.wa.gov.au"),
    "au/act/traffic_lights.json": ("ACT Government", "CC BY 4.0", "https://www.data.act.gov.au/d/vfff-rg6q"),
    "au/sa/traffic_lights.json": ("Department for Infrastructure and Transport, South Australia", "CC BY 3.0 AU", "https://www.dptiapps.com.au/dataportal"),
    "au/qld/traffic_lights.json": ("Brisbane City Council", "CC BY 4.0", "https://data.brisbane.qld.gov.au/explore/dataset/traffic-management-signal-locations"),
}
CAMERAS = {f"au/{state}/cameras.json": job for state, job in cameras.FETCHERS.items()}
LIGHTS = {f"au/{state}/traffic_lights.json": job for state, job in lights.FETCHERS.items()}
# Where traffic lights are moved to. Published so later runs can use it again.
JUNCTIONS = "au/junctions.json"
# Every light in OpenStreetMap, to fill gaps with. Published for the same reason.
MORE_LIGHTS = {f"au/{state}/traffic_lights.json": f"au/{state}/osm_traffic_lights.json" for state in osm_lights.STATES}
OSM_FILES = [
    JUNCTIONS,
    "au/tunnels.json",
    *MORE_LIGHTS.values(),
    *[f"au/{state}/{name}" for state in STATES for name in ("speed_bumps.json", "fuel_stations.json", "unsealed_roads.bin")],
    *[f"au/{state}/cameras.json" for state in STATES if state not in cameras.FETCHERS],
]


for name in LIGHTS:
    source, licence, link = CREDITS[name]
    use = "some lights and positions from" if name in MORE_LIGHTS else "positions adjusted with"
    CREDITS[name] = (f"{source}; {use} {OSM[0]}", f"{OSM[1]}, includes {licence} data", link)

for name in CAMERAS:
    source, *rest = CREDITS[name]
    CREDITS[name] = (f"{source}; some positions adjusted by Wayfolio", *rest)
CREDITS[moves.RESULTS] = ("Wayfolio, with positions from the VIC, NSW and ACT cameras", "CC BY", CREDITS["au/vic/cameras.json"][2])


def describe(error: Exception) -> str:
    if isinstance(error, SourceError):
        return str(error)
    traceback.print_exception(type(error), error, error.__traceback__)
    return f"the data wasn't in the expected layout ({type(error).__name__}: {error})"


class Build:
    def __init__(self, out: Path, baseline: dict[str, int], accept_changes: bool, now: datetime):
        self.out = out / "v1"
        self.baseline = baseline
        self.accept_changes = accept_changes
        self.now = now
        self.files: dict[str, dict] = {}
        self.problems: list[dict] = []
        self.moves_to_check: list[dict] = []

    def restore(self, site: str) -> None:
        """Starts from the published files, so nothing is lost if a source fails."""
        self.files = json.loads(fetch(f"{site}/v1/manifest.json"))["files"]

        def copy(entry):
            name, details = entry
            data = fetch(f"{site}/v1/{name}")
            if hashlib.sha256(data).hexdigest() != details["sha256"]:
                raise SourceError(f"{name} on the live site doesn't match its record")
            self.write(name, data)

        with ThreadPoolExecutor(8) as pool:
            list(pool.map(copy, self.files.items()))

    def write(self, name: str, data: bytes) -> None:
        path = self.out / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    def accept(self, name: str, count: int, contents) -> bool:
        """Takes new data for a file, unless far too much of it has vanished.
        Returns whether it was taken."""
        expected = self.files.get(name, {}).get("count") or self.baseline.get(name, 1)
        if count == 0 or (count < expected * SMALLEST_SHARE and not self.accept_changes):
            self.fail(name, f"only {count:,} entries, down from {expected:,}")
            return False
        self.save(name, count, contents)
        return True

    def save(self, name: str, count: int, contents) -> None:
        data = contents if isinstance(contents, bytes) else json.dumps(
            contents, ensure_ascii=False, separators=(",", ":")
        ).encode()
        self.write(name, data)
        source, licence, link = CREDITS.get(name, OSM)
        self.files[name] = {
            "updated": self.now.isoformat(timespec="seconds"),
            "count": count,
            "bytes": len(data),
            "sha256": hashlib.sha256(data).hexdigest(),
            "source": source,
            "licence": licence,
            "link": link,
        }

    def fail(self, name: str, problem: str) -> None:
        kept = self.files.get(name, {}).get("updated")
        print(f"FAILED {name}: {problem}")
        self.problems.append({"file": name, "problem": problem, "kept": kept})

    def osm_is_due(self) -> bool:
        dates = [self.files.get(name, {}).get("updated") for name in OSM_FILES]
        return not all(dates) or self.now - min(map(datetime.fromisoformat, dates)) >= OSM_INTERVAL

    def gather(self, jobs) -> dict[str, list[dict]]:
        """Runs every job, noting any that fail."""
        found = {}
        with ThreadPoolExecutor(5) as pool:
            running = {name: pool.submit(job) for name, job in jobs.items()}
            for name, job in running.items():
                try:
                    found[name] = unique(job.result())
                except Exception as error:
                    self.fail(name, describe(error))
        return found

    def collect_government(self, jobs) -> None:
        for name, items in self.gather(jobs).items():
            self.accept(name, len(items), items)

    def collect_cameras(self, jobs, points: list[dict]) -> None:
        """Government cameras, with the ones listed in the wrong place moved."""
        found = self.gather(jobs)
        before = (self.published(moves.RESULTS) or {}).get("moves", [])
        results = []
        for name in jobs:
            state = name.split("/")[1].upper()
            wanted = [point for point in points if point["type"] == "move" and point["state"] == state]
            if name in found:
                items, latest = moves.apply(found[name], wanted)
                if self.accept(name, len(items), items):
                    results += latest
                    continue
            # The last good copy is still online, with the moves it had then.
            results += [result for result in before if result["state"] == state]
        self.save(moves.RESULTS, len(results), {"moves": results})
        # One that was changed or removed since the last good copy needs nothing more.
        current = [(point["id"], point.get("moves")) for point in points]
        self.moves_to_check = [
            {"id": result["id"], "problem": problem} for result in results
            if (result["id"], result["moves"]) in current and (problem := moves.problem(result))
        ]

    def published(self, name: str):
        return json.loads((self.out / name).read_text()) if name in self.files else None

    def light_places(self, found: dict[str, list[dict]]) -> list[tuple[float, float]]:
        """Every light's position, from the last good copy if its source failed."""
        return [
            (light["lat"], light["lon"])
            for name in LIGHTS
            for light in found.get(name) or self.published(name) or []
        ]

    def accept_lights(self, found: dict[str, list[dict]]) -> None:
        """Takes new lights, each moved to the middle of its junction, and fills
        gaps in them from OpenStreetMap."""
        junctions = self.published(JUNCTIONS)
        for name, items in found.items():
            if junctions:
                items = centre_lights(items, junctions)
                if name in MORE_LIGHTS:
                    state = name.split("/")[1]
                    more = osm_lights.missing(items, self.published(MORE_LIGHTS[name]) or [], state)
                    # On one road it's a crossing, which is already in its place.
                    items += [
                        centre_lights([light], junctions)[0] if " & " in light["name"] else light for light in more
                    ]
                self.accept(name, len(items), items)
            else:
                self.fail(name, "there's no list of junctions to place them by")

    def collect_osm(self, load) -> None:
        try:
            found = load()
        except Exception as error:
            problem = describe(error)
            for name in OSM_FILES:
                self.fail(name, problem)
            return
        for name in OSM_FILES:
            count, contents = found[name]
            self.accept(name, count, contents)

    def finish(self) -> None:
        manifest = {"generated": self.now.isoformat(timespec="seconds"), "files": dict(sorted(self.files.items()))}
        self.write("manifest.json", json.dumps(manifest, indent=2).encode())


def main() -> int:
    options = argparse.ArgumentParser(description=__doc__)
    options.add_argument("--site", default="", help="address of the published files")
    options.add_argument("--osm", choices=["auto", "always", "never"], default="auto")
    options.add_argument("--extract", type=Path, help="use this OpenStreetMap file instead of downloading one")
    options.add_argument("--accept-changes", action="store_true", help="publish even if far fewer entries are found")
    options.add_argument("--root", type=Path, default=ROOT)
    choice = options.parse_args()

    root = choice.root
    out = root / "public"
    shutil.rmtree(out, ignore_errors=True)
    build = Build(
        out, json.loads((ROOT / "baseline.json").read_text()), choice.accept_changes, datetime.now(timezone.utc)
    )
    total = len(CAMERAS) + len(LIGHTS) + len(OSM_FILES)

    def report(stopped: str | None = None) -> None:
        (root / "report.json").write_text(json.dumps(
            {"total": total, "stopped": stopped, "problems": build.problems, "moves": build.moves_to_check}, indent=2
        ))

    # status.json is saved after the first publish. From then on the live files
    # must be found, or publishing would delete the last good copies.
    if (root / "status.json").exists():
        try:
            if not choice.site:
                raise SourceError("the DATA_SITE_URL variable isn't set")
            build.restore(choice.site.rstrip("/"))
        except Exception as error:
            message = f"Couldn't read the files already published: {describe(error)}. Nothing was changed."
            print(message)
            report(stopped=message)
            return 1

    build.collect_cameras(CAMERAS, json.loads((ROOT / "points" / "points.json").read_text())["points"])
    found_lights = build.gather(LIGHTS)
    if choice.osm == "always" or (choice.osm == "auto" and build.osm_is_due()):
        def load():
            from . import osm
            return osm.extract(
                choice.extract or osm.download(root / "work"), build.light_places(found_lights)
            )
        build.collect_osm(load)
    build.accept_lights(found_lights)

    build.finish()
    shutil.copytree(ROOT / "site", out, dirs_exist_ok=True)
    report()
    for name, details in sorted(build.files.items()):
        print(f"{name:34} {details['count']:>8,} entries {details['bytes'] / 1000:>9,.0f} KB  {details['updated'][:10]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
