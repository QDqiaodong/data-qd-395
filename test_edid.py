import unittest

from edid import EdidError, choose, timings
from sample import fixture, seal


class EdidTests(unittest.TestCase):
    def test_link_budget_and_refresh(self):
        preferred, fallback = timings(fixture())
        self.assertEqual((preferred.horizontal_total, preferred.vertical_total, preferred.hz), (2200, 1125, 60))
        self.assertEqual(choose((preferred, fallback), 150000), preferred)
        self.assertEqual(choose((preferred, fallback), 75000), fallback)
        self.assertIsNone(choose((fallback,), 75000, 61))
        self.assertIsNone(choose((fallback,), 70000))

    def test_checksums_and_declared_length(self):
        blob = fixture()
        for broken in (blob[:-1], blob[:-1] + bytes([blob[-1] ^ 1]), blob + bytes(128)):
            with self.assertRaises(EdidError):
                timings(broken)

    def test_cta_collection_cannot_overlap_timing(self):
        blob = fixture()
        cta = bytearray(blob[128:])
        cta[2:5] = bytes((5, 0, 0x41))
        with self.assertRaisesRegex(EdidError, 'data block'):
            timings(blob[:128] + seal(cta))
