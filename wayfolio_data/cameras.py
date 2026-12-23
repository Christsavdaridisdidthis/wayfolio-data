"""Road safety cameras from government feeds, in the app's own format."""

from __future__ import annotations

import csv
import io
import re
from urllib.parse import urlencode

from .common import fetch, fetch_json, position, text

VIC_URL = (
    "https://www.vic.gov.au/api/tide/elasticsearch/"
    "content-vic__production__sdp_data_pipelines_scl/_search"
)
# Without a limit only the first 1,000 rows come, which leaves out every fixed camera.
ACT_URL = "https://www.data.act.gov.au/resource/426s-vdu4.json?$limit=50000"
NSW_FILES = "https://opendata.transport.nsw.gov.au/data/dataset/fb34bd89-443a-448c-a4a5-7c8caab70c44/resource"
NSW_RED_LIGHT_URL = f"{NSW_FILES}/debd70a9-f9f4-471c-81ae-c84098576ea6/download/red-light-speed-cameras_1.csv"
NSW_FIXED_URL = f"{NSW_FILES}/bcf2f6f4-ecfb-40e1-a807-0d5eb5f51507/download/fixed-speed-cameras_1.csv"
VIC_FIELDS = [
    "camera_id", "offence_location", "street", "suburb", "camera_type", "latitude", "longitude",
    "site_type", "status", "last_annual_test", "certificate", "link", "description",
]


def camera(identifier: str, place: tuple[float, float], state: str, **details) -> dict:
    """Empty details are left out. Links the app couldn't read are dropped,
    because one bad link would stop it reading the whole file."""
    item = {"id": identifier, "latitude": place[0], "longitude": place[1], "state": state.upper()}
    for key, value in details.items():
        if key.endswith("URL") and not re.fullmatch(r"https?://[!-~]+", value or ""):
            continue
        if value:
            item[key] = value
    return item


def parse_vic(answer: dict) -> list[dict]:
    cameras = []
    for hit in answer["hits"]["hits"]:
        row = {key: text(value) for key, value in hit["_source"].items()}
        place = position(row.get("latitude"), row.get("longitude"))
        if not place or not row.get("camera_id"):
            continue
        cameras.append(camera(
            row["camera_id"], place, "vic",
            name=row.get("offence_location") or row.get("street") or "Road Safety Camera",
            road=row.get("street") or "Unknown road",
            suburb=row.get("suburb") or "Unknown suburb",
            cameraType=row.get("camera_type") or "Road Safety Camera",
            siteType=row.get("site_type"),
            status=row.get("status"),
            lastAnnualTest=row.get("last_annual_test"),
            certificateURL=row.get("certificate"),
            referenceURL=row.get("link"),
            description=row.get("description"),
        ))
    return cameras


def parse_act(rows: list[dict]) -> list[dict]:
    cameras = []
    for row in rows:
        nested = row.get("location") or {}
        place = position(row.get("latitude"), row.get("longitude")) or position(
            nested.get("latitude"), nested.get("longitude")
        )
        identifier = text(row.get("location_code")) or text(row.get("camera_location_code"))
        if text(row.get("decommissioned_camera_date")) or not place or not identifier:
            continue

        description = text(row.get("location_description"))
        parts = [part.strip() for part in description.split(",")]
        suburb = ""
        if len(parts) >= 2:
            words = parts[-2].split(" ")
            suburb = " ".join(words[1:]) if len(words) >= 2 else parts[-2]
        kind = text(row.get("camera_type")) or "Road Safety Camera"
        # Fixed cameras are listed in capitals, and without a suburb.
        if description.isupper():
            description = re.sub(r"\b(Between|And|Near)\b", lambda word: word[0].lower(), description.title())
            parts = [part.strip() for part in description.split(",")]
            suburb = "Canberra"
        cameras.append(camera(
            identifier, place, "act",
            name=description or kind,
            road=parts[0] or "Unknown road",
            suburb=suburb or "Unknown suburb",
            cameraType=kind,
        ))
    return cameras


def parse_nsw(data: bytes, kind: str = "Red Light Speed Camera", prefix: str = "nsw") -> list[dict]:
    """Each row holds up to three camera positions at one place."""
    try:
        content = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        content = data.decode("latin-1")
    rows = [[text(field) for field in row] for row in csv.reader(io.StringIO(content)) if any(row)]
    headers = [header.lower() for header in rows[0]]

    def column(prefix: str) -> int:
        return next(index for index, header in enumerate(headers) if header.startswith(prefix))

    suburb_column, road_column = column("suburb"), column("road")
    zone_column = next((index for index, header in enumerate(headers) if header.startswith("sz")), None)

    cameras = []
    for row in rows[1:]:
        row += [""] * (len(headers) - len(row))
        # One fixed camera is listed with a position but no names.
        suburb = row[suburb_column] or "Unknown suburb"
        road = row[road_column] or "Unknown road"
        slug = "".join(letter for letter in f"{suburb}-{road}".lower() if letter.isalnum())
        in_school_zone = zone_column is not None and row[zone_column].upper() == "Y"
        for number in (1, 2, 3):
            if f"lat({number})" not in headers or f"long({number})" not in headers:
                continue
            place = position(row[headers.index(f"lat({number})")], row[headers.index(f"long({number})")])
            # Drops obviously bad rows in the source data.
            if not place or not (-37.6 <= place[0] <= -28.1 and 140.9 <= place[1] <= 153.7):
                continue
            cameras.append(camera(
                f"{prefix}-{slug}-{number}", place, "nsw",
                name=road, road=road, suburb=suburb,
                cameraType=kind,
                siteType="School zone" if in_school_zone else None,
            ))
    return cameras


def fetch_nsw() -> list[dict]:
    """If either file fails, so does NSW, which keeps its last good copy."""
    return [
        *parse_nsw(fetch(NSW_RED_LIGHT_URL)),
        *parse_nsw(fetch(NSW_FIXED_URL), "Fixed Speed Camera", "nsw-fixed"),
    ]


FETCHERS = {
    "vic": lambda: parse_vic(fetch_json(
        f"{VIC_URL}?{urlencode({'size': 1000, '_source': ','.join(VIC_FIELDS)})}"
    )),
    "nsw": fetch_nsw,
    "act": lambda: parse_act(fetch_json(ACT_URL)),
}
