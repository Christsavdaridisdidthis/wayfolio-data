"""Shared helpers: downloads and small clean-ups."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

USER_AGENT = "wayfolio-data/1.0"
STATES = ["vic", "nsw", "act", "qld", "wa", "sa", "tas", "nt"]


class SourceError(Exception):
    """A source couldn't be used; the last good copy is kept."""


def fetch(url: str, *, timeout: int = 90, attempts: int = 3, pause: float = 5) -> bytes:
    """Downloads a URL, retrying problems that may pass."""
    problem = ""
    for attempt in range(attempts):
        if attempt:
            time.sleep(pause * attempt)
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            problem = f'link returned "{error.code} {error.reason}"'
            if error.code < 500 and error.code != 429:
                break
        except OSError as error:
            problem = f"couldn't connect ({getattr(error, 'reason', error)})"
    raise SourceError(problem)


def fetch_json(url: str, **options):
    try:
        return json.loads(fetch(url, **options).decode("utf-8-sig"))
    except ValueError:
        raise SourceError("link returned something other than the expected data") from None


def text(value) -> str:
    return "" if value is None else str(value).strip()


def position(latitude, longitude) -> tuple[float, float] | None:
    """A (latitude, longitude) pair, or None if it isn't in Australia."""
    try:
        latitude, longitude = float(latitude), float(longitude)
    except (TypeError, ValueError):
        return None
    if -44 <= latitude <= -9 and 112 <= longitude <= 154:
        return latitude, longitude
    return None


def unique(items: list[dict]) -> list[dict]:
    """Drops repeated ids, keeping the first."""
    return list({item["id"]: item for item in reversed(items)}.values())[::-1]
