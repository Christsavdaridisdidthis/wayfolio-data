"""Reads one PMTiles map file over the web, fetching only the parts it needs.

The format: https://github.com/protomaps/PMTiles/blob/main/spec/v3/spec.md
"""

from __future__ import annotations

import bisect
import gzip
import http.client
import struct
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from .common import USER_AGENT, SourceError


def varint(data: bytes, at: int) -> tuple[int, int]:
    value = shift = 0
    while True:
        byte = data[at]
        at += 1
        value |= (byte & 127) << shift
        if byte < 128:
            return value, at
        shift += 7


def tile_id(z: int, x: int, y: int) -> int:
    """Where a square comes in the file, which follows a Hilbert curve."""
    distance, side = 0, 1 << z >> 1
    while side:
        right, down = int(x & side > 0), int(y & side > 0)
        distance += side * side * ((3 * right) ^ down)
        if not down:
            if right:
                x, y = side - 1 - (x & side - 1), side - 1 - (y & side - 1)
            x, y = y, x
        x &= side - 1
        y &= side - 1
        side >>= 1
    return (4**z - 1) // 3 + distance


connections = threading.local()


def fetch_range(url: str, start: int, length: int, attempts: int = 4) -> bytes:
    """Each thread keeps its connection open, as there are thousands of requests."""
    host, path = urllib.parse.urlsplit(url)[1:3]
    problem = ""
    for attempt in range(attempts):
        if attempt:
            time.sleep(2 * attempt)
        known = connections.__dict__.setdefault("open", {})
        connection = known.pop(host, None) or http.client.HTTPSConnection(host, timeout=90)
        try:
            connection.request(
                "GET", path, headers={"User-Agent": USER_AGENT, "Range": f"bytes={start}-{start + length - 1}"}
            )
            response = connection.getresponse()
            if response.status == 206:
                data = response.read()
                if len(data) == length:
                    known[host] = connection
                    return data
                problem = "part of the map file was cut short"
            else:
                # Not read, as it could be the whole file.
                problem = f'the map file returned "{response.status} {response.reason}"'
        except (OSError, http.client.HTTPException) as error:
            problem = f"couldn't download part of the map file ({error})"
        connection.close()
    raise SourceError(problem)


class TileFile:
    """`read(start, length)` returns bytes of the file."""

    # Parts closer together than this are fetched as one.
    GAP = 16_384
    LARGEST = 8_000_000
    # Open sea is the same few squares over and over.
    SMALL, KEPT = 2_000, 5_000

    def __init__(self, read, threads: int = 12):
        self.read = read
        self.pool = ThreadPoolExecutor(threads)
        self.lock = threading.Lock()
        header = read(0, 16_384)
        if header[:8] != b"PMTiles\x03" or header[97:99] != b"\x02\x02" or header[99] != 1:
            raise SourceError("the map file isn't in the expected format")
        (root, root_length, _, _, self.leaves, _, self.tiles, _) = struct.unpack("<8Q", header[8:72])
        self.root = self.directory(header[root : root + root_length])
        self.starts = [entry[0] for entry in self.root]
        self.loaded: dict[int, tuple[list[int], list]] = {}
        self.common: dict[tuple[int, int], bytes] = {}

    @staticmethod
    def directory(packed: bytes) -> list[tuple[int, int, int, int]]:
        """(first id, how many squares share it, length, offset) entries."""
        data, at = gzip.decompress(packed), 0

        def column(count):
            nonlocal at
            values = []
            for _ in range(count):
                value, at = varint(data, at)
                values.append(value)
            return values

        (count,) = column(1)
        ids, total = [], 0
        for step in column(count):
            total += step
            ids.append(total)
        runs, lengths = column(count), column(count)
        offsets: list[int] = []
        for index, value in enumerate(column(count)):
            offsets.append(value - 1 if value else offsets[-1] + lengths[index - 1])
        return list(zip(ids, runs, lengths, offsets))

    def find(self, tile: int) -> tuple[int, int] | None:
        """The offset and length of a square."""
        index = bisect.bisect_right(self.starts, tile) - 1
        if index < 0:
            return None
        entry = self.root[index]
        if entry[1] == 0:
            with self.lock:
                if index not in self.loaded:
                    entries = self.directory(self.read(self.leaves + entry[3], entry[2]))
                    self.loaded[index] = ([each[0] for each in entries], entries)
            starts, entries = self.loaded[index]
            place = bisect.bisect_right(starts, tile) - 1
            if place < 0:
                return None
            entry = entries[place]
        first, run, length, offset = entry
        return (offset, length) if first <= tile < first + run else None

    def get(self, keys: list[tuple[int, int, int]]) -> dict[tuple[int, int, int], bytes]:
        """The squares that exist, still compressed."""
        places = {key: place for key in keys if (place := self.find(tile_id(*key)))}
        data = {place: self.common[place] for place in places.values() if place in self.common}
        parts: list[list[int]] = []
        missing = sorted(set(places.values()) - data.keys())
        for offset, length in missing:
            if parts and offset - parts[-1][1] <= self.GAP and offset + length - parts[-1][0] <= self.LARGEST:
                parts[-1][1] = max(parts[-1][1], offset + length)
            else:
                parts.append([offset, offset + length])
        fetched = list(self.pool.map(lambda part: self.read(self.tiles + part[0], part[1] - part[0]), parts))
        firsts = [part[0] for part in parts]
        for offset, length in missing:
            index = bisect.bisect_right(firsts, offset) - 1
            start = offset - firsts[index]
            data[offset, length] = fetched[index][start : start + length]
            if length <= self.SMALL and len(self.common) < self.KEPT:
                self.common[offset, length] = data[offset, length]
        return {key: data[place] for key, place in places.items()}
