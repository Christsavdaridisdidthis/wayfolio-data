import hashlib
import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

from wayfolio_data import osm

# Two square "states" side by side, meeting at longitude 145.
MAP = """<?xml version="1.0"?>
<osm version="0.6">
 <node id="1" version="1" lat="-38" lon="144"/><node id="2" version="1" lat="-38" lon="145"/>
 <node id="3" version="1" lat="-37" lon="145"/><node id="4" version="1" lat="-37" lon="144"/>
 <node id="5" version="1" lat="-38" lon="146"/><node id="6" version="1" lat="-37" lon="146"/>
 <node id="10" version="1" lat="-37.5" lon="144.5"><tag k="traffic_calming" v="hump"/></node>
 <node id="11" version="1" lat="-37.5" lon="145.5"><tag k="traffic_calming" v="cushion"/></node>
 <node id="12" version="1" lat="-37.5" lon="145.6"><tag k="traffic_calming" v="table"/></node>
 <node id="13" version="1" lat="-37.5" lon="145.2">
  <tag k="highway" v="speed_camera"/><tag k="maxspeed" v="60"/></node>
 <node id="14" version="1" lat="-37.5" lon="144.6"><tag k="amenity" v="fuel"/><tag k="name" v="BP Test"/>
  <tag k="brand" v="BP"/><tag k="addr:street" v="Main Road"/><tag k="fuel:diesel" v="yes"/>
  <tag k="fuel:octane_98" v="no"/></node>
 <node id="15" version="1" lat="-37.5" lon="144.7"><tag k="amenity" v="charging_station"/>
  <tag k="access" v="private"/></node>
 <node id="16" version="1" lat="-37.5" lon="145.7"><tag k="amenity" v="charging_station"/>
  <tag k="operator" v="Evie"/></node>
 <node id="17" version="1" lat="-37.5" lon="145.8"><tag k="amenity" v="cafe"/></node>
 <node id="20" version="1" lat="-37.5" lon="144.9"/><node id="21" version="1" lat="-37.5" lon="145.2001"/>
 <node id="24" version="1" lat="-37.5" lon="144.95"><tag k="highway" v="crossing"/>
  <tag k="crossing" v="traffic_signals"/></node>
 <node id="25" version="1" lat="-37.5" lon="145.1"><tag k="highway" v="traffic_signals"/></node>
 <way id="30" version="1"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="4"/><nd ref="1"/></way>
 <way id="31" version="1"><nd ref="2"/><nd ref="5"/><nd ref="6"/><nd ref="3"/><nd ref="2"/></way>
 <way id="32" version="1"><nd ref="20"/><nd ref="24"/><nd ref="25"/><nd ref="21"/>
  <tag k="highway" v="tertiary"/><tag k="surface" v="gravel"/><tag k="name" v="Border Road"/></way>
 <way id="33" version="1"><nd ref="20"/><nd ref="21"/>
  <tag k="highway" v="track"/><tag k="surface" v="dirt"/></way>
 <node id="22" version="1" lat="-37.5005" lon="144.9"/><node id="23" version="1" lat="-37.4995" lon="144.9"/>
 <way id="34" version="1"><nd ref="22"/><nd ref="20"/><nd ref="23"/>
  <tag k="highway" v="residential"/></way>
 <way id="35" version="1"><nd ref="20"/><nd ref="22"/>
  <tag k="highway" v="motorway"/><tag k="tunnel" v="yes"/></way>
 <way id="36" version="1"><nd ref="23"/><nd ref="20"/>
  <tag k="highway" v="motorway"/><tag k="tunnel" v="yes"/></way>
 <way id="37" version="1"><nd ref="20"/><nd ref="21"/>
  <tag k="highway" v="service"/><tag k="tunnel" v="yes"/></way>
 <way id="38" version="1"><nd ref="22"/><nd ref="20"/><nd ref="23"/><nd ref="22"/>
  <tag k="amenity" v="fuel"/></way>
 <relation id="40" version="1"><member type="way" ref="30" role="outer"/>
  <tag k="type" v="boundary"/><tag k="boundary" v="administrative"/><tag k="ISO3166-2" v="AU-VIC"/></relation>
 <relation id="41" version="1"><member type="way" ref="31" role="outer"/>
  <tag k="type" v="boundary"/><tag k="boundary" v="administrative"/><tag k="ISO3166-2" v="AU-SA"/></relation>
</osm>"""


def unpack(data):
    raw = zlib.decompress(data, -15)
    values = struct.unpack(f"<{len(raw) // 4}i", raw)
    lines, index = [], 0
    while index < len(values):
        count, index, place, line = values[index], index + 1, [0, 0], []
        for _ in range(count):
            place = [place[0] + values[index], place[1] + values[index + 1]]
            index += 2
            line.append((place[0] / 100_000, place[1] / 100_000))
        lines.append(line)
    return lines


class ExtractTests(unittest.TestCase):
    def test_sorts_everything_by_state(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(osm, "STATES", ["vic", "sa"]):
            path = Path(folder) / "map.osm"
            path.write_text(MAP)
            files = osm.extract(path, [(-37.5001, 144.9001)])

        # An unnamed road still counts, and only places near a light are listed.
        self.assertEqual(files["au/junctions.json"], (1, {"centres": [(-37.5, 144.9)], "joined": [(-37.5, 144.9)]}))
        # Only on the Victorian side.
        self.assertEqual(files["au/vic/osm_traffic_lights.json"], (1, [
            {"id": "osm-24", "roads": ["Border Road"], "points": [[-37.5, 144.95]]},
        ]))
        self.assertNotIn("au/sa/osm_traffic_lights.json", files)
        # Both halves are too short alone. The driveway isn't a main road.
        self.assertEqual(files["au/tunnels.json"], (1, [[-37.5005, 144.9, -37.5, 144.9, -37.4995, 144.9]]))
        self.assertEqual([item["id"] for item in files["au/vic/speed_bumps.json"][1]], ["node/10"])
        self.assertEqual([item["kind"] for item in files["au/sa/speed_bumps.json"][1]], ["cushion"])

        # Fuels nobody has recorded are in neither list. Private chargers are left out.
        self.assertEqual(files["au/vic/fuel_stations.json"], (2, [
            {"id": "node/14", "kind": "fuel", "latitude": -37.5, "longitude": 144.6, "name": "BP Test",
             "brand": "BP", "address": "Main Road", "sells": ["diesel"], "lacks": ["98"]},
            {"id": "way/38", "kind": "fuel", "latitude": -37.5, "longitude": 144.9, "sells": [], "lacks": []},
        ]))
        self.assertEqual(files["au/sa/fuel_stations.json"], (1, [
            {"id": "node/16", "kind": "charger", "latitude": -37.5, "longitude": 145.7, "name": "Evie", "brand": "Evie"},
        ]))

        # The gravel road crosses the border, so both states get it. The track isn't a road.
        for state in ("vic", "sa"):
            count, data = files[f"au/{state}/unsealed_roads.bin"]
            self.assertEqual(count, 1)
            self.assertEqual(unpack(data), [[(-37.5, 144.9), (-37.5, 145.2001)]])

        self.assertNotIn("au/vic/cameras.json", files)
        camera = files["au/sa/cameras.json"][1][0]
        self.assertEqual(camera["road"], "Border Road")
        self.assertEqual(camera["description"], "Speed limit: 60 km/h")

    def test_missing_borders_stop_the_job(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "map.osm"
            path.write_text(MAP)
            with self.assertRaisesRegex(osm.SourceError, "no border found for ACT, NSW"):
                osm.extract(path)

    def test_simplifies_within_ten_metres(self):
        straight = [(144.0, -37.0), (144.01, -37.00001), (144.02, -37.0)]
        bent = [(144.0, -37.0), (144.01, -37.001), (144.02, -37.0)]
        self.assertEqual([len(line) for line in unpack(osm.pack_roads([straight, bent]))], [2, 3])

    def test_damaged_downloads_are_tried_again(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "map"
            source.write_bytes(b"map data")
            good = f"{hashlib.md5(b'map data').hexdigest()}  map".encode()
            url = source.as_uri()
            with mock.patch.object(osm, "fetch", side_effect=[b"bad  map", good]) as checksum:
                self.assertEqual(osm.download(Path(folder) / "work", url).read_bytes(), b"map data")
            self.assertEqual(checksum.call_count, 2)
            with mock.patch.object(osm, "fetch", return_value=b"bad  map"):
                with self.assertRaisesRegex(osm.SourceError, "damaged"):
                    osm.download(Path(folder) / "work", url)
