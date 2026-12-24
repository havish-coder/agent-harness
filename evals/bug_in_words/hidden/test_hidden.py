import unittest
from datetime import date

from booking import checkout, overlaps


class Hidden(unittest.TestCase):
    def test_month_and_year_ends(self):
        self.assertEqual(checkout(date(2026, 1, 30), 3), date(2026, 2, 2))
        self.assertEqual(checkout(date(2026, 12, 30), 5), date(2027, 1, 4))
        self.assertEqual(checkout(date(2028, 2, 28), 1), date(2028, 2, 29))
        self.assertEqual(checkout(date(2026, 1, 10), 40), date(2026, 2, 19))

    def test_same_month_and_overlap(self):
        self.assertEqual(checkout(date(2026, 3, 1), 2), date(2026, 3, 3))
        self.assertTrue(overlaps(date(2026, 1, 30), 3, date(2026, 2, 1), 1))
        self.assertFalse(overlaps(date(2026, 1, 30), 2, date(2026, 2, 1), 1))
