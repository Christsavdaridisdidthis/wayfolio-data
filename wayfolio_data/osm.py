"""Speed bumps, dirt roads, cameras, fuel stations and traffic lights from an OpenStreetMap extract."""

from __future__ import annotations

import hashlib
import math
import re
import urllib.request
import zlib
from pathlib import Path

import numpy
import osmium
import shapely

from . import osm_lights
from .cameras import camera
from .common import STATES, USER_AGENT, SourceError, fetch
from .fuel import is_station, station
from .junctions import Junctions
from .tunnels import is_tunnel, tunnels

EXTRACT_URL = "https://download.geofabrik.de/australia-oceania/australia-latest.osm.pbf"
CAMERA_STATES = ["qld", "wa", "sa", "tas", "nt"]

BUMPS = {"bump", "hump", "cushion"}
ROADS = {
    kind + suffix
    for kind in ("trunk", "primary", "secondary", "tertiary", "unclassified", "residential", "road")
    for suffix in ("", "_link")
}
# Roads whose crossings can have traffic lights. Turning lanes and ramps are left
# out, so they don't pull a junction's middle to one side.
JUNCTION_ROADS = {road for road in ROADS if not road.endswith("_link")} | {"living_street"}
UNSEALED = {"unpaved", "gravel", "fine_gravel", "dirt", "earth", "ground", "sand", "compacted", "mud", "clay"}
ENFORCEMENT = re.compile("traffic_signals|red_light_camera|maxspeed|average_speed")

# How close a named road must be to lend its name to a camera, in degrees.
ROAD_REACH = 0.0005


def download(folder: Path, url: str = EXTRACT_URL, attempts: int = 3) -> Path:
    """Fetches the extract and checks it arrived intact. Stalled or damaged
    downloads are tried again."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "australia.osm.pbf"
    problem = ""
    for _ in range(attempts):
        expected = fetch(url + ".md5").decode().split()[0]
        digest = hashlib.md5()
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=60) as response, open(path, "wb") as file:
                while chunk := response.read(1 << 20):
                    file.write(chunk)
                    digest.update(chunk)
        except OSError as error:
            problem = f"couldn't download the OpenStreetMap file ({error})"
            continue
        if digest.hexdigest() == expected:
            return path
        problem = "the OpenStreetMap file arrived damaged"
    raise SourceError(problem)


def state_shapes(path: Path) -> dict[str, shapely.Geometry]:
    """Official state borders, which are in the extract too."""
    wanted = {f"AU-{state.upper()}": state for state in STATES}
    factory = osmium.geom.WKBFactory()
    shapes = {}
    borders = osmium.FileProcessor(str(path)).with_areas(osmium.filter.KeyFilter("ISO3166-2"))
    for item in borders.with_filter(osmium.filter.KeyFilter("ISO3166-2")):
        state = wanted.get(item.tags.get("ISO3166-2")) if item.is_area() else None
        if state:
            shape = shapely.from_wkb(factory.create_multipolygon(item))
            shapes[state] = shape if state not in shapes else shapes[state].union(shape)
    missing = set(STATES) - set(shapes)
    if missing:
        raise SourceError(f"no border found for {', '.join(sorted(missing)).upper()}")
    return shapes


def camera_type(tags: dict) -> str:
    enforcement = tags.get("enforcement", "").lower()
    combined = f"{enforcement} {tags.get('name', '')} {tags.get('description', '')}".lower()
    if "average" in combined:
        return "Average Speed Camera"
    red_light = "traffic_signals" in enforcement or "red_light" in combined or "red light" in combined
    speed = "maxspeed" in enforcement or tags.get("highway") == "speed_camera"
    if red_light:
        return "Red Light & Speed Camera" if speed else "Red Light Camera"
    return "Speed Camera"


class NearestRoads:
    """Finds the named road nearest each camera as roads stream past."""

    def __init__(self, places: list[tuple[float, float]]):
        self.best: list[tuple[float, str | None]] = [(ROAD_REACH ** 2, None)] * len(places)
        self.places = places
        self.cells: dict[tuple[int, int], list[int]] = {}
        for number, (latitude, longitude) in enumerate(places):
            row, column = int(latitude * 1000), int(longitude * 1000)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    self.cells.setdefault((row + dy, column + dx), []).append(number)

    def add(self, name: str, line: list[tuple[float, float]]) -> None:
        for longitude, latitude in line:
            for number in self.cells.get((int(latitude * 1000), int(longitude * 1000)), ()):
                place = self.places[number]
                dy = latitude - place[0]
                dx = (longitude - place[1]) * math.cos(math.radians(place[0]))
                distance = dx * dx + dy * dy
                if distance < self.best[number][0]:
                    self.best[number] = (distance, name)


def osm_camera(identifier: int, place: tuple[float, float], tags: dict, road: str | None, state: str) -> dict:
    kind = camera_type(tags)
    road = tags.get("addr:street") or road
    details = [
        f"Speed limit: {tags['maxspeed']} km/h" if tags.get("maxspeed") else "",
        f"Ref: {tags['ref']}" if tags.get("ref") else "",
        tags.get("description", ""),
    ]
    return camera(
        f"osm-{identifier}", (round(place[0], 6), round(place[1], 6)), state,
        name=tags.get("name") or road or kind,
        road=road or "Unknown road",
        suburb=tags.get("addr:suburb") or tags.get("addr:city") or state.upper(),
        cameraType=kind,
        description=" • ".join(detail for detail in details if detail),
    )


def pack_roads(lines: list[list[tuple[float, float]]]) -> bytes:
    """The app's road format: for each line a point count, then the points as
    differences in 1/100,000 degree, all 32-bit and DEFLATE-compressed.
    `lines` hold (longitude, latitude). Points within 10 m of a line are dropped."""
    values = []
    for line in lines:
        points = numpy.asarray(line)
        if len(points) > 2:
            stretch = numpy.array([math.cos(math.radians(points[:, 1].mean())), 1.0])
            simple = shapely.simplify(
                shapely.linestrings(points * stretch), 10 / 111_320, preserve_topology=False
            )
            points = shapely.get_coordinates(simple) / stretch
        whole = numpy.rint(points[:, ::-1] * 100_000).astype("<i4")
        values.append(numpy.array([len(whole)], dtype="<i4"))
        values.append(numpy.diff(whole, axis=0, prepend=numpy.zeros((1, 2), dtype="<i4")).astype("<i4").ravel())
    packer = zlib.compressobj(9, zlib.DEFLATED, -15)
    return packer.compress(numpy.concatenate(values).tobytes()) + packer.flush()


def extract(path: Path, lights: list[tuple[float, float]] = ()) -> dict[str, tuple[int, object]]:
    """Reads the extract into {file name: (count, contents)}. Only junctions near
    `lights`, or near OpenStreetMap's own where those fill gaps, are kept."""
    shapes = state_shapes(path)
    for shape in shapes.values():
        shapely.prepare(shape)

    def in_state(state: str, places: list[tuple[float, float]]):
        if not places:
            return numpy.zeros(0, dtype=bool)
        array = numpy.asarray(places)
        return shapely.contains_xy(shapes[state], array[:, 1], array[:, 0])

    bumps: list[tuple[str, str, tuple[float, float]]] = []
    cameras: list[tuple[int, dict, tuple[float, float]]] = []
    stations: list[tuple[str, dict, tuple[float, float]]] = []
    roads: list[list[tuple[float, float]]] = []
    nearest: NearestRoads | None = None
    signals: dict[int, tuple[float, float]] = {}
    signal_roads: dict[int, set[str]] = {}
    junctions = Junctions(lights)
    tunnel_ways: dict[int, list[tuple[int, float, float]]] = {}

    items = osmium.FileProcessor(str(path), osmium.osm.NODE | osmium.osm.WAY).with_locations()
    for item in items.with_filter(osmium.filter.KeyFilter("highway", "traffic_calming", "enforcement", "amenity")):
        tags = item.tags
        bump = tags.get("traffic_calming")
        if item.is_node():
            place = (item.location.lat, item.location.lon)
            if bump in BUMPS:
                bumps.append((f"node/{item.id}", bump, place))
            if tags.get("highway") == "speed_camera" or ENFORCEMENT.search(tags.get("enforcement", "")):
                cameras.append((item.id, dict(tags), place))
            if is_station(tags):
                stations.append((f"node/{item.id}", dict(tags), place))
            if osm_lights.is_signal(tags):
                signals[item.id] = place
            continue

        # Every node comes before the first way, so all cameras and lights are known now.
        if nearest is None:
            nearest = NearestRoads([place for _, _, place in cameras])
            places = list(signals.values())
            wanted = numpy.zeros(len(places), dtype=bool)
            for state in osm_lights.STATES:
                wanted |= in_state(state, places)
            signals = {number: place for (number, place), inside in zip(signals.items(), wanted) if inside}
            junctions = Junctions([*lights, *signals.values()])
        unsealed = tags.get("highway") in ROADS and tags.get("surface") in UNSEALED
        name = tags.get("name") if "highway" in tags else None
        crosses = tags.get("highway") in JUNCTION_ROADS
        lit = crosses or tags.get("highway") in ROADS
        tunnel = is_tunnel(tags)
        fuel = is_station(tags)
        if not (unsealed or name or lit or tunnel or fuel or bump in BUMPS):
            continue
        points = [(node.ref, node.lon, node.lat) for node in item.nodes if node.location.valid()]
        if not points:
            continue
        line = [point[1:] for point in points]
        if tunnel and len(points) > 1:
            tunnel_ways[item.id] = points
        if lit:
            for number, _, _ in points:
                if number in signals:
                    signal_roads.setdefault(number, set()).update([name] if name else [])
        if crosses:
            junctions.add(name or f"way/{item.id}", points)
        if bump in BUMPS or fuel:
            longitudes, latitudes = zip(*line)
            middle = ((min(latitudes) + max(latitudes)) / 2, (min(longitudes) + max(longitudes)) / 2)
            if bump in BUMPS:
                bumps.append((f"way/{item.id}", bump, middle))
            if fuel:
                stations.append((f"way/{item.id}", dict(tags), middle))
        if unsealed and len(line) > 1:
            roads.append(line)
        if name:
            nearest.add(name, line)

    middles = junctions.middles()
    found_tunnels = tunnels(tunnel_ways)
    files: dict[str, tuple[int, object]] = {
        "au/junctions.json": (len(middles["centres"]), middles),
        "au/tunnels.json": (len(found_tunnels), found_tunnels),
    }
    ends = [
        [(line[position][1], line[position][0]) for line in roads]
        for position in (0, -1)
    ]
    middles = [(line[len(line) // 2][1], line[len(line) // 2][0]) for line in roads]
    sets = osm_lights.collect(signals, signal_roads)
    for state in osm_lights.STATES:
        inside = in_state(state, [item["points"][0] for item in sets])
        found = [item for item, belongs in zip(sets, inside) if belongs]
        files[f"au/{state}/osm_traffic_lights.json"] = (len(found), found)
    for state in STATES:
        found = [
            {
                "id": identifier, "latitude": round(place[0], 6), "longitude": round(place[1], 6),
                "kind": kind, "state": state.upper(),
            }
            for (identifier, kind, place), inside in zip(bumps, in_state(state, [bump[2] for bump in bumps]))
            if inside
        ]
        files[f"au/{state}/speed_bumps.json"] = (len(found), found)

        found = [
            station(identifier, place, tags)
            for (identifier, tags, place), inside in zip(stations, in_state(state, [item[2] for item in stations]))
            if inside
        ]
        files[f"au/{state}/fuel_stations.json"] = (len(found), found)

        # A road over a border belongs to both states.
        inside = in_state(state, ends[0]) | in_state(state, ends[1]) | in_state(state, middles)
        lines = [road for road, belongs in zip(roads, inside) if belongs]
        files[f"au/{state}/unsealed_roads.bin"] = (len(lines), pack_roads(lines) if lines else b"")

        if state in CAMERA_STATES:
            belongs = in_state(state, [place for _, _, place in cameras])
            found = [
                osm_camera(identifier, place, tags, nearest.best[number][1] if nearest else None, state)
                for number, (identifier, tags, place) in enumerate(cameras)
                if belongs[number]
            ]
            files[f"au/{state}/cameras.json"] = (len(found), found)
    return files
