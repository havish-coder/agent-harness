import unittest

from money import show, to_cents
from report import total_line


class Hidden(unittest.TestCase):
    def test_cents(self):
        for text, cents in (("3.5", 350), ("3.05", 305), ("4", 400), ("12.50", 1250), ("0.9", 90)):
            self.assertEqual(to_cents(text), cents, text)

    def test_report(self):
        self.assertEqual(total_line(["12.50", "3.5", "4"]), "TOTAL 20.00")
        self.assertEqual(total_line(["0.1", "0.2"]), "TOTAL 0.30")
        self.assertEqual(show(5), "0.05")
