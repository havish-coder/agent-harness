import unittest

from calc import calculate


class Hidden(unittest.TestCase):
    def test_answers(self):
        for text, answer in (("10-2-3", 5), ("10-2+3", 11), ("20-5-5-5", 5), ("2^3^2", 512), ("-2^2", -4), ("(-2)^2", 4), ("2^-1", 0.5),
                             ("2*-3", -6), ("1+2*3", 7), ("(1+2)*3", 9), ("8/4/2", 1), ("--3", 3), ("3-(2-1)", 2), ("2*3^2", 18)):
            self.assertAlmostEqual(calculate(text), answer, msg=text)
