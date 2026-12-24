import unittest

from sizes import parse_size


class Hidden(unittest.TestCase):
    def test_accepted(self):
        for text, size in (("1.5 MB", 1572864), ("10kb", 10240), (" 2 GB ", 2 * 1024 ** 3), ("10 KB", 10240), ("7 B", 7), ("0.5Kb", 512)):
            self.assertEqual(parse_size(text), size, text)
            self.assertIsInstance(parse_size(text), int)

    def test_refused(self):
        for text in ("abc", "5 XB", "", "MB"):
            with self.assertRaises(ValueError, msg=text):
                parse_size(text)
