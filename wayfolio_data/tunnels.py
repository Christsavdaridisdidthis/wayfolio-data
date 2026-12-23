"""Lines of the main road tunnels, so the app can tell a speed bump on a street above
one from a bump on the road inside."""

from __future__ import annotations

from .junctions import metres

TUNNEL_ROADS = {
    kind + suffix
    for kind in ("motorway", "trunk", "primary", "secondary", "tertiary")
    for suffix in ("", "_link")
}
# Underpasses shorter than this can't be told from the street crossing them.
SHORTEST = 100

Point = tuple  # (id, longitude, latitude)


def is_tunnel(tags) -> bool:
    return tags.get("tunnel") == "yes" and tags.get("highway") in TUNNEL_ROADS


def joined(ways: dict[int, list[Point]]) -> list[list[Point]]:
    """Joins ways that simply follow on from each other. They stay apart at ramps."""
    lines = dict(ways)
    ends: dict[int, list[int]] = {}
    for identifier, line in lines.items():
        for point in (line[0], line[-1]):
            ends.setdefault(point[0], []).append(identifier)
    owner = {identifier: identifier for identifier in lines}

    def current(identifier: int) -> int:
        while owner[identifier] != identifier:
            identifier = owner[identifier]
        return identifier

    for node, touching in ends.items():
        if len(touching) != 2:
            continue
        first, second = map(current, touching)
        if first == second:
            continue
        one, other = lines[first], lines[second]
        if one[-1][0] != node:
            one = one[::-1]
        if other[0][0] != node:
            other = other[::-1]
        lines[first] = one + other[1:]
        del lines[second]
        owner[second] = first
    return list(lines.values())


def tunnels(ways: dict[int, list[Point]]) -> list[list[float]]:
    """Each tunnel as a flat list of latitude, longitude, latitude, longitude..."""
    lines = sorted([(latitude, longitude) for _, longitude, latitude in line] for line in joined(ways))
    return [
        [round(value, 6) for place in line for value in place]
        for line in lines
        if sum(map(metres, line, line[1:])) >= SHORTEST
    ]
