"""Traffic lights from government open data, as `[{id, lat, lon, name}]`."""

from __future__ import annotations

import csv
import io
import json
import math
import zipfile
from urllib.parse import urlencode

from .common import SourceError, fetch, fetch_json, position, text

VIC_URL = (
    "https://opendata.transport.vic.gov.au/dataset/923af458-363d-469f-bc5e-84746a80b9a2/"
    "resource/1036a318-8867-4dc6-bd84-fc3bcd6cbdb9/download/victorian_traffic_signals.csv"
)
NSW_URL = "https://portal.data.nsw.gov.au/arcgis/rest/services/Hosted/TFNSW_TrafficLights/FeatureServer/0/query"
WA_URL = "https://services2.arcgis.com/cHGEnmsJ165IBJRM/arcgis/rest/services/Connect/FeatureServer/0/query"
ACT_URL = (
    "https://services1.arcgis.com/E5n4f1VY84i0xSjy/arcgis/rest/services/"
    "ACTGOV_Traffic_Signal_Site_Assets/FeatureServer/1/query"
)
SA_URL = "https://www.dptiapps.com.au/dataportal/TrafficSignals_geojson.zip"
QLD_URL = (
    "https://data.brisbane.qld.gov.au/explore/dataset/"
    "traffic-management-signal-locations/download?format=geojson"
)


def light(identifier: str, place: tuple[float, float], name: str) -> dict:
    return {"id": identifier, "lat": place[0], "lon": place[1], "name": name}


def separate(lights: list[dict], metres: float = 30) -> list[dict]:
    """Some states reuse an id for other intersections, or list each pole.
    Repeats near one another are merged; the rest get an id of their own."""
    kept: dict[str, list[dict]] = {}
    for item in lights:
        others = kept.setdefault(item["id"], [])
        width = 111_320 * math.cos(math.radians(item["lat"]))
        if all(
            math.hypot((item["lat"] - other["lat"]) * 111_320, (item["lon"] - other["lon"]) * width) > metres
            for other in others
        ):
            others.append(item)
    return [
        {**item, "id": f"{identifier}-{number}" if number > 1 else identifier}
        for identifier, others in kept.items()
        for number, item in enumerate(others, 1)
    ]


def points(features: list[dict]):
    """Yields (position, properties) for each usable GeoJSON point."""
    for feature in features:
        coordinates = (feature.get("geometry") or {}).get("coordinates") or []
        place = position(coordinates[1], coordinates[0]) if len(coordinates) >= 2 else None
        if place:
            yield place, feature.get("properties") or {}


def arcgis_features(url: str, page_size: int = 1000) -> list[dict]:
    """Every feature of an ArcGIS layer. A failed page fails the lot, since a
    partial list would look like lights had been removed."""
    features: list[dict] = []
    while True:
        query = {
            "f": "geojson", "where": "1=1", "outFields": "*", "outSR": "4326",
            "resultOffset": len(features), "resultRecordCount": page_size,
        }
        answer = fetch_json(f"{url}?{urlencode(query)}")
        if "features" not in answer:
            raise SourceError(f"service returned an error: {json.dumps(answer)[:200]}")
        if not answer["features"]:
            return features
        features += answer["features"]


def parse_vic(data: bytes) -> list[dict]:
    lights = []
    for row in csv.DictReader(io.StringIO(data.decode("utf-8-sig"))):
        place = position(row.get("LATITUDE"), row.get("LONGITUDE"))
        if text(row.get("TYPE")).upper() == "INT" and place:
            lights.append(light(f"vic-{text(row['SITE_NO'])}", place, text(row["SITE_NAME"])))
    return lights


def parse_nsw(features: list[dict]) -> list[dict]:
    lights = []
    for place, row in points(features):
        if text(row.get("asset_type")).upper() == "VEH":
            streets = [street for street in (text(row.get("street_1")), text(row.get("street_2"))) if street]
            name = " & ".join(streets) or text(row.get("suburb"))
            lights.append(light(f"nsw-{text(row.get('equipment_'))}", place, name))
    return lights


def parse_wa(features: list[dict]) -> list[dict]:
    return [
        light(
            f"wa-{text(row.get('SITE_REFERENCE_ID')) or number}", place,
            text(row.get("NODE_DESCR")) or text(row.get("NODE_NAME")),
        )
        for number, (place, row) in enumerate(points(features))
        if text(row.get("SIGNAL_TYPE")).upper() == "INTERSECTION"
    ]


def parse_act(features: list[dict]) -> list[dict]:
    return [
        light(f"act-{text(row.get('ASSET_ID')) or number}", place, text(row.get("ASSET_NAME")))
        for number, (place, row) in enumerate(points(features))
    ]


def parse_sa(data: bytes) -> list[dict]:
    """A zip with a GeoJSON file for each map datum; either can be empty."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile:
        raise SourceError("link returned something other than a zip file") from None
    files = [item for item in archive.infolist() if item.filename.endswith(".geojson") and item.file_size]
    if not files:
        raise SourceError("the zip file had no data in it")
    files.sort(key=lambda item: "GDA2020" not in item.filename)
    return [
        light(f"sa-{text(row.get('ts_no')) or number}", place, text(row.get("ts_desc")))
        for number, (place, row) in enumerate(points(json.loads(archive.read(files[0]))["features"]))
    ]


def parse_qld(features: list[dict]) -> list[dict]:
    return [
        light(
            f"qld-{text(row.get('objectid')) or number}", place,
            f"Signal {text(row.get('tsc')) or text(row.get('objectid'))}",
        )
        for number, (place, row) in enumerate(points(features))
    ]


SOURCES = {
    "vic": lambda: parse_vic(fetch(VIC_URL)),
    "nsw": lambda: parse_nsw(arcgis_features(NSW_URL)),
    "wa": lambda: parse_wa(arcgis_features(WA_URL)),
    "act": lambda: parse_act(arcgis_features(ACT_URL)),
    "sa": lambda: parse_sa(fetch(SA_URL)),
    "qld": lambda: parse_qld(fetch_json(QLD_URL)["features"]),
}
FETCHERS = {state: lambda load=load: separate(load()) for state, load in SOURCES.items()}
