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

from . import cameras, lights
from .common import STATES, SourceError, fetch, unique

ROOT = Path(__file__).parent.parent
OSM_INTERVAL = timedelta(days=27)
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
GOVERNMENT = {
    **{f"au/{state}/cameras.json": job for state, job in cameras.FETCHERS.items()},
    **{f"au/{state}/traffic_lights.json": job for state, job in lights.FETCHERS.items()},
}
OSM_FILES = [
    *[f"au/{state}/{name}" for state in STATES for name in ("speed_bumps.json", "unsealed_roads.bin")],
    *[f"au/{state}/cameras.json" for state in STATES if state not in cameras.FETCHERS],
]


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

    def accept(self, name: str, count: int, contents) -> None:
        """Takes new data for a file, unless far too much of it has vanished."""
        expected = self.files.get(name, {}).get("count") or self.baseline.get(name, 1)
        if count == 0 or (count < expected * SMALLEST_SHARE and not self.accept_changes):
            self.fail(name, f"only {count:,} entries, down from {expected:,}")
            return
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

    def collect_government(self, jobs) -> None:
        with ThreadPoolExecutor(5) as pool:
            running = {name: pool.submit(job) for name, job in jobs.items()}
            for name, job in running.items():
                try:
                    items = unique(job.result())
                    self.accept(name, len(items), items)
                except Exception as error:
                    self.fail(name, describe(error))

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
    total = len(GOVERNMENT) + len(OSM_FILES)

    def report(stopped: str | None = None) -> None:
        (root / "report.json").write_text(json.dumps(
            {"total": total, "stopped": stopped, "problems": build.problems}, indent=2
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

    build.collect_government(GOVERNMENT)
    if choice.osm == "always" or (choice.osm == "auto" and build.osm_is_due()):
        def load():
            from . import osm
            return osm.extract(choice.extract or osm.download(root / "work"))
        build.collect_osm(load)

    build.finish()
    shutil.copytree(ROOT / "site", out, dirs_exist_ok=True)
    report()
    for name, details in sorted(build.files.items()):
        print(f"{name:34} {details['count']:>8,} entries {details['bytes'] / 1000:>9,.0f} KB  {details['updated'][:10]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
