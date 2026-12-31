"""Traffic lights from OpenStreetMap, where a government's list has none."""

from __future__ import annotations

import math
import re

from .junctions import Nearby, metres

# States whose gaps are filled.
STATES = ["vic"]

# Signals that aren't ordinary traffic lights.
OTHER_SIGNALS = {"ramp_meter", "emergency", "tram_priority", "bus_priority", "taxi_priority", "two aspect"}

# A light this close to a government one is the same light. OpenStreetMap marks
# stop lines and crossings, which can be well out from a big junction's middle.
SAME_LIGHT = 75
# Governments sometimes place a light farther off than that. Up to here it's still
# the same one if two of its streets are in the government's name for it.
SAME_NAMES = 150


def is_signal(tags) -> bool:
    if tags.get("traffic_signals") in OTHER_SIGNALS:
        return False
    return (
        "traffic_signals" in (tags.get("highway"), tags.get("crossing"))
        or tags.get("crossing:signals") == "yes"
    )


def collect(signals: dict[int, tuple], roads: dict[int, set[str]]) -> list[dict]:
    """One entry for each set of lights. Every approach and crossing is marked
    separately, so marks close together are put together. `signals` holds places
    by point id, and `roads` the names of the roads each is on. Marks that aren't
    on a road, such as those on footpaths, aren't in `roads`."""
    marks = [(signals[number], number) for number in sorted(signals) if number in roads]
    found = []
    for group in Nearby(marks).groups(lambda one, other: True):
        numbers = sorted(marks[index][1] for index in group)
        found.append({
            "id": f"osm-{numbers[0]}",
            "roads": sorted(set().union(*(roads[number] for number in numbers))),
            "points": [[round(value, 6) for value in signals[number]] for number in numbers],
        })
    return found


def words(name: str) -> set[str]:
    return set(re.findall(r"[a-z]{3,}", name.lower()))


def shares_streets(roads: list[str], name: str) -> bool:
    """Whether two of `roads` are in `name`, going by each one's first word."""
    listed = words(name)
    firsts = {road.lower().split()[0] for road in roads}
    return len(firsts & listed) > 1


class Known:
    """Looks up the lights already listed around a place."""

    SQUARE = 0.002  # Degrees; over 150 m either way anywhere in Australia.

    def __init__(self):
        self.squares: dict[tuple[int, int], list[tuple]] = {}

    def square(self, place) -> tuple[int, int]:
        return math.floor(place[0] / self.SQUARE), math.floor(place[1] / self.SQUARE)

    def add(self, place, name: str) -> None:
        self.squares.setdefault(self.square(place), []).append((place, name))

    def has(self, points: list, roads: list[str]) -> bool:
        for point in points:
            row, column = self.square(point)
            for square in ((row + dy, column + dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1)):
                for place, name in self.squares.get(square, ()):
                    away = metres(point, place)
                    if away <= SAME_LIGHT or (away <= SAME_NAMES and shares_streets(roads, name)):
                        return True
        return False


def missing(listed: list[dict], candidates: list[dict], state: str) -> list[dict]:
    """The `candidates` that aren't in `listed`, as lights."""
    known = Known()
    for light in listed:
        known.add((light["lat"], light["lon"]), light["name"])
    found = []
    # Those with the most marks go first, so a stray one beside them is left out.
    for item in sorted(candidates, key=lambda item: (-len(item["points"]), item["id"])):
        points, roads = item["points"], item["roads"]
        if known.has(points, roads):
            continue
        latitudes, longitudes = zip(*points)
        name = " & ".join(roads) or "Traffic lights"
        for point in points:
            known.add(point, name)
        found.append({
            "id": f"{state}-{item['id']}",
            "lat": round((min(latitudes) + max(latitudes)) / 2, 6),
            "lon": round((min(longitudes) + max(longitudes)) / 2, 6),
            "name": name,
        })
    return found
