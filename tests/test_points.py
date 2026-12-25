import unittest

from wayfolio_data.common import SourceError
from wayfolio_data.points import checked, lost_too_many

POINT = {"id": "wf-1", "type": "soundCamera", "latitude": -37.85, "longitude": 144.99, "state": "VIC"}


class PointsTests(unittest.TestCase):
    def test_keeps_only_public_fields(self):
        self.assertEqual(checked({"points": [{**POINT, "private_note": "x"}]}), [POINT])

    def test_an_empty_list_is_fine(self):
        self.assertEqual(checked({"points": []}), [])

    def test_refuses_unusable_points(self):
        for source in (
            [],
            {"error": "Sign in first"},
            {"points": [{**POINT, "latitude": 51.5}]},
            {"points": [{**POINT, "state": ""}]},
            {"points": [{**POINT, "id": ""}]},
            {"points": [POINT, POINT]},
        ):
            with self.assertRaises(SourceError):
                checked(source)

    def test_stops_when_most_points_vanish(self):
        self.assertTrue(lost_too_many(10, 0))
        self.assertFalse(lost_too_many(3, 0))
        self.assertFalse(lost_too_many(10, 8))
        self.assertFalse(lost_too_many(0, 5))


if __name__ == "__main__":
    unittest.main()
