"""Publishes the points approved on Wayfolio's additional data page.

The copy kept in `points/points.json` is a backup, and shows what was published when.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import moves
from .common import STATES, SourceError, fetch_json, position

SOURCE = "https://wayfolio-additionaldata.chrisdidthis.net/v1/points.json"
FOLDER = Path("points")
# Anything else in the source is left out, so nothing private can be published.
FIELDS = ["id", "type", "latitude", "longitude", "state", "title", "road", "suburb", "course", "confirmedAt", "hides", "moves"]
HEADERS = "/v1/*\n  Cache-Control: public, max-age=300\n"


def checked(source) -> list[dict]:
    """The points, or a SourceError if any is unusable."""
    points = source.get("points") if isinstance(source, dict) else None
    if not isinstance(points, list):
        raise SourceError("the page returned something other than a list of points")
    results = []
    for point in points:
        if not isinstance(point, dict) or not point.get("id") or not point.get("type"):
            raise SourceError("a point has no id or type")
        if not position(point.get("latitude"), point.get("longitude")):
            raise SourceError(f"{point['id']} isn't in Australia")
        if str(point.get("state")).lower() not in STATES:
            raise SourceError(f"{point['id']} has no state")
        if point["type"] == "move":
            check_move(point)
        results.append({key: point[key] for key in FIELDS if key in point})
    if len({point["id"] for point in results}) != len(results):
        raise SourceError("two points have the same id")
    moved = [(point["state"], point["moves"]["id"]) for point in results if point["type"] == "move"]
    if len(set(moved)) != len(moved):
        raise SourceError("a camera is moved twice")
    return results


def check_move(point: dict) -> None:
    old = point.get("moves")
    if not isinstance(old, dict) or not old.get("id") or not position(old.get("latitude"), old.get("longitude")):
        raise SourceError(f"{point['id']} doesn't say which camera to move")
    if point["state"].lower() not in moves.STATES:
        raise SourceError(f"{point['id']} moves a camera that isn't in a government list")


def lost_too_many(before: int, after: int) -> bool:
    """Whether so many points have gone that it's more likely a fault."""
    return before - after > 3 and after < before * 0.7


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", default=SOURCE)
    parser.add_argument("--accept-changes", action="store_true")
    options = parser.parse_args()

    try:
        points = checked(fetch_json(options.source))
    except SourceError as error:
        raise SystemExit(f"Nothing was published: {error}") from None
    backup = FOLDER / "points.json"
    before = json.loads(backup.read_text())["points"] if backup.exists() else []
    if lost_too_many(len(before), len(points)) and not options.accept_changes:
        raise SystemExit(
            f"Nothing was published: there were {len(before)} points and now there are {len(points)}. "
            "If that's right, run it again with the box ticked."
        )

    public = FOLDER / "public"
    file = public / "v1" / "au" / "points.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps({"points": points}, ensure_ascii=False, separators=(",", ":")))
    (public / "_headers").write_text(HEADERS)
    backup.write_text(json.dumps({"points": points}, ensure_ascii=False, indent=1) + "\n")
    print(f"{len(points)} points ready to publish")


if __name__ == "__main__":
    main()
