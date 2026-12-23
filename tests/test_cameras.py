import unittest

from wayfolio_data import cameras


class ActCameras(unittest.TestCase):
    def test_asks_for_every_row(self):
        # The source sends 1,000 rows unless asked for more, and lists fixed cameras last.
        self.assertIn("$limit=", cameras.ACT_URL)

    def test_tidies_fixed_cameras(self):
        fixed, mobile = cameras.parse_act([
            {"location_code": "1034", "camera_type": "FIXED ONLY SPEED CAMERA", "latitude": "-35.3", "longitude": "149.1",
             "location_description": "TUGGERANONG PARKWAY NEAR COTTER ROAD OVERPASS, NORTHBOUND"},
            {"location_code": "0005A", "camera_type": "MOBILE SPEED CAMERA", "latitude": "-35.3", "longitude": "149.1",
             "location_description": "3-9 Bowen Dr, Barton ACT 2600, Australia"},
        ])
        self.assertEqual(fixed["name"], "Tuggeranong Parkway near Cotter Road Overpass, Northbound")
        self.assertEqual(fixed["road"], "Tuggeranong Parkway near Cotter Road Overpass")
        self.assertEqual(fixed["suburb"], "Canberra")
        self.assertEqual(mobile["name"], "3-9 Bowen Dr, Barton ACT 2600, Australia")


if __name__ == "__main__":
    unittest.main()
