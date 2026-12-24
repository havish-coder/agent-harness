import unittest

from temps import average, warmest


class TempsTest(unittest.TestCase):
    def test_average(self):
        self.assertEqual(average([10, 20]), 15)

    def test_warmest(self):
        self.assertEqual(warmest([3, 9, 5]), 9)
