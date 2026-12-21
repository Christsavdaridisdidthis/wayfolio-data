"""Junction centres from OpenStreetMap roads, and moving traffic lights to them.

Governments place a light anywhere from the middle of its junction to a corner
or the control box beside it.
"""

from __future__ import annotations

import math
import re

# How far a light may move. Much further and it's probably another junction.
REACH = 30
# How far apart the crossings of one junction can be, e.g. the two sides of a
# divided road, and how big the whole junction can be.
CROSSING_GAP = 45
LARGEST_JUNCTION = 80
# Centres this close are as good as the same place.
SAME_PLACE = 5
# How many times farther the next junction must be for the nearest to be clear.
CLEARLY_CLOSER = 1.5

# Lights away from junctions, which belong where the government put them.
NOT_A_JUNCTION = re.compile(r"\b(ped|pedestrian|crossing|xing|safety camera)\b", re.IGNORECASE)

Place = tuple  # (latitude, longitude)


def metres(one: Place, other: Place) -> float:
    width = math.cos(math.radians(one[0]))
    return 111_320 * math.hypot(one[0] - other[0], (one[1] - other[1]) * width)


def cell(latitude: float, longitude: float) -> tuple[int, int]:
    """A square about 100 m across."""
    return math.floor(latitude * 1000), math.floor(longitude * 1000)


def around(place: tuple[int, int]):
    return ((place[0] + dy, place[1] + dx) for dy in (-1, 0, 1) for dx in (-1, 0, 1))


class Junctions:
    """Finds the junctions near `places` as roads stream past."""

    def __init__(self, places: list[Place]):
        self.cells = {near for place in places for near in around(cell(*place))}
        # For each point on a road: its place, the roads there, and how many
        # ways lead out of it.
        self.points: dict[int, list] = {}

    def add(self, road: str, line: list[tuple[int, float, float]]) -> None:
        """`line` holds each point's (id, longitude, latitude)."""
        for index, (identifier, longitude, latitude) in enumerate(line):
            if cell(latitude, longitude) in self.cells:
                point = self.points.setdefault(identifier, [(latitude, longitude), set(), 0])
                point[1].add(road)
                point[2] += 1 if index in (0, len(line) - 1) else 2

    def middles(self) -> dict[str, list[Place]]:
        """The middle of each junction. A divided road crosses another at two or
        four points, which count as one junction. `joined` has the same places,
        but with neighbours put together where three roads all meet."""
        meetings = [(place, roads) for place, roads, _ in self.points.values() if len(roads) > 1]
        # Two roads meeting end to end are one road changing its name.
        crossings = [(place, roads) for place, roads, ways in self.points.values() if len(roads) > 1 and ways > 2]
        near_meetings = Nearby(meetings)

        def same_roads(one: int, other: int) -> bool:
            return len(crossings[one][1] & crossings[other][1]) > 1

        def triangle(one: int, other: int) -> bool:
            """Whether both are on one road, and the roads they cross meet too.
            That's how a junction looks when a road has a different name on each
            side. Side roads that never meet are junctions of their own."""
            (place, roads), (place2, roads2) = crossings[one], crossings[other]
            shared = roads & roads2
            return bool(shared) and any(
                metres(place2, meetings[number][0]) <= CROSSING_GAP
                and (roads - shared) & meetings[number][1]
                and (roads2 - shared) & meetings[number][1]
                for number in near_meetings.to(place)
            )

        near_crossings = Nearby(crossings)
        groups = near_crossings.groups(same_roads)
        middles = [middle([crossings[number][0] for number in group]) for group in groups]
        # Gaps along a median can chain together, and mustn't drag others along.
        spread = {number for group, place in zip(groups, middles) if not place for number in group}

        joined = []
        for whole in near_crossings.groups(
            lambda one, other: not {one, other} & spread and (same_roads(one, other) or triangle(one, other))
        ):
            place = middle([crossings[number][0] for number in whole])
            # If it's too big for one junction, its parts are more likely right.
            inside = set(whole)
            joined += [place] if place else [part for group, part in zip(groups, middles) if group[0] in inside and part]
        return {
            "centres": sorted(place for place in middles if place),
            "joined": sorted(set(joined)),
        }


class Nearby:
    """Looks up which of `items`, each starting with its place, are close."""

    def __init__(self, items: list[tuple]):
        self.items = items
        self.cells: dict[tuple[int, int], list[int]] = {}
        for number, item in enumerate(items):
            self.cells.setdefault(cell(*item[0]), []).append(number)

    def to(self, place: Place) -> list[int]:
        return [
            number for square in around(cell(*place)) for number in self.cells.get(square, ())
            if metres(place, self.items[number][0]) <= CROSSING_GAP
        ]

    def groups(self, together) -> list[list[int]]:
        """Splits the items into groups linked by close pairs that belong `together`."""
        found = []
        seen: set[int] = set()
        for start in range(len(self.items)):
            if start in seen:
                continue
            seen.add(start)
            group = [start]
            for number in group:  # Grows as members are found.
                for other in self.to(self.items[number][0]):
                    if other not in seen and together(number, other):
                        seen.add(other)
                        group.append(other)
            found.append(group)
        return found


def middle(places: list[Place]) -> Place | None:
    """The middle of a junction's crossings, or None if they're too spread out."""
    latitudes, longitudes = zip(*places)
    corners = (min(latitudes), min(longitudes)), (max(latitudes), max(longitudes))
    if metres(*corners) > LARGEST_JUNCTION:
        return None
    return tuple(round((low + high) / 2, 6) for low, high in zip(*corners))


def centre_lights(lights: list[dict], junctions: dict[str, list[Place]]) -> list[dict]:
    """Moves each light to the middle of its junction. It stays where it is if
    no junction is near, or if it could belong to either of two."""
    finders = [Finder(junctions["centres"]), Finder(junctions["joined"])]

    def moved(light: dict) -> dict:
        if NOT_A_JUNCTION.search(light["name"]):
            return light
        place = light["lat"], light["lon"]
        # Joined junctions only settle what the simple ones can't.
        best = finders[0].find(place) or finders[1].find(place)
        return {**light, "lat": best[0], "lon": best[1]} if best else light

    return [moved(light) for light in lights]


class Finder:
    def __init__(self, centres: list[Place]):
        self.cells: dict[tuple[int, int], list[Place]] = {}
        for centre in centres:
            self.cells.setdefault(cell(*centre), []).append(centre)

    def find(self, place: Place) -> Place | None:
        """The one junction near `place`, or None if there's no clear answer."""
        near = sorted(
            (metres(place, centre), centre) for square in around(cell(*place)) for centre in self.cells.get(square, ())
        )
        if not near or near[0][0] > REACH:
            return None
        distance, best = near[0]
        if any(other < CLEARLY_CLOSER * distance and metres(best, centre) > SAME_PLACE for other, centre in near[1:]):
            return None
        return best
