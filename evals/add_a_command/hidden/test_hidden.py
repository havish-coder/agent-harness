import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


class Hidden(unittest.TestCase):
    def run_notes(self, *args):
        return subprocess.run([sys.executable, os.path.join(HERE, "notes.py"), *args], cwd=self.dir, capture_output=True, text=True, timeout=20)

    def test_remove(self):
        with tempfile.TemporaryDirectory() as self.dir:
            for word in ("one", "two", "three"):
                self.assertEqual(self.run_notes("add", word).returncode, 0)
            self.assertEqual(self.run_notes("remove", "2").returncode, 0)
            self.assertEqual(self.run_notes("list").stdout.split(), ["1.", "one", "2.", "three"])
            for bad in ("0", "3", "x", "-1"):
                r = self.run_notes("remove", bad)
                self.assertEqual((r.returncode, r.stdout.strip()), (1, "no such note"), bad)
            self.assertEqual(self.run_notes("list").stdout.split(), ["1.", "one", "2.", "three"])
