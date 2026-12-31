"""Cameras the government lists in the wrong place, moved by hand.

A move is only used while the government's list still has that camera where it
was when the move was made. Otherwise it needs checking on the additional data page.
"""

from __future__ import annotations

from .junctions import metres

# The states with a government list. The rest are fixed in OpenStreetMap.
STATES = ["vic", "nsw", "act"]
# Read by the additional data page. The apps don't use it.
RESULTS = "au/camera_moves.json"
SAME_PLACE_METRES = 10
NEARBY_METRES = 100
MOST_NEARBY = 3


def place(item: dict) -> tuple[float, float]:
    return item["latitude"], item["longitude"]


def apply(cameras: list[dict], moves: list[dict]) -> tuple[list[dict], list[dict]]:
    """One state's cameras with its moves made, and what happened to each move."""
    listed = {camera["id"]: camera for camera in cameras}
    placed, results = {}, []
    for move in moves:
        old = move["moves"]
        result = {"id": move["id"], "state": move["state"], "moves": old}
        camera = listed.get(old["id"])
        if camera is None:
            near = sorted(
                (metres(place(old), place(other)), other["id"], other) for other in cameras
                if not other.get("cameraType", "").lower().startswith("mobile speed")
            )
            result["result"] = "missing"
            result["nearby"] = [
                {"id": identifier, "name": other.get("name", ""), "latitude": other["latitude"], "longitude": other["longitude"]}
                for distance, identifier, other in near[:MOST_NEARBY] if distance <= NEARBY_METRES
            ]
        else:
            result["latitude"], result["longitude"] = place(camera)
            if metres(place(old), place(camera)) > SAME_PLACE_METRES:
                result["result"] = "changed"
            else:
                result["result"] = "moved"
                placed[old["id"]] = {"latitude": move["latitude"], "longitude": move["longitude"]}
        results.append(result)
    return [{**camera, **placed.get(camera["id"], {})} for camera in cameras], results


def problem(result: dict) -> str | None:
    """What needs checking, or None if the camera was moved."""
    old = result["moves"]
    camera = f"{result['state']} camera {old['id']}"
    if result["result"] == "changed":
        distance = round(metres(place(old), place(result)))
        return f"**{camera}:** the government moved it {distance:,} m, so its new position is used instead of yours"
    if result["result"] == "missing":
        names = ", ".join(f"{near['name']} ({near['id']})" for near in result["nearby"])
        return f"**{camera}:** it's no longer in the government's list. " + (
            f"It may have a new ID. Nearby: {names}" if names else "There are no others nearby, so it was probably removed"
        )
    return None
