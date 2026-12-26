"""Fuel stations and EV chargers from OpenStreetMap."""

from __future__ import annotations

KINDS = {"fuel": "fuel", "charging_station": "charger"}
# What the app calls each fuel, and the tags that say whether it's sold.
FUELS = {
    "91": ("fuel:octane_91",),
    "95": ("fuel:octane_95",),
    "98": ("fuel:octane_98",),
    "e10": ("fuel:e10",),
    "e85": ("fuel:e85",),
    "diesel": ("fuel:diesel", "fuel:HGV_diesel"),
    "lpg": ("fuel:lpg",),
}
PRIVATE = {"private", "no"}


def is_station(tags) -> bool:
    return tags.get("amenity") in KINDS and tags.get("access") not in PRIVATE


def station(identifier: str, place: tuple[float, float], tags: dict) -> dict:
    """Fuels that nobody has recorded are in neither list, as they may be sold."""
    result = {
        "id": identifier,
        "kind": KINDS[tags["amenity"]],
        "latitude": round(place[0], 6),
        "longitude": round(place[1], 6),
    }
    brand = tags.get("brand") or tags.get("operator")
    street = " ".join(filter(None, (tags.get("addr:housenumber"), tags.get("addr:street"))))
    address = ", ".join(filter(None, (street, tags.get("addr:suburb") or tags.get("addr:city"))))
    for key, value in (("name", tags.get("name") or brand), ("brand", brand), ("address", address)):
        if value:
            result[key] = value
    if result["kind"] == "fuel":
        answers = {fuel: {tags.get(key) for key in keys} for fuel, keys in FUELS.items()}
        result["sells"] = [fuel for fuel, found in answers.items() if "yes" in found]
        result["lacks"] = [fuel for fuel, found in answers.items() if "no" in found and "yes" not in found]
    return result
