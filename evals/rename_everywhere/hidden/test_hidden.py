import pathlib
import subprocess
import sys
import unittest

import stock
from stock.alerts import low

HERE = pathlib.Path(__file__).parent


class Hidden(unittest.TestCase):
    def test_renamed(self):
        self.assertEqual((stock.count_of("bolt"), stock.count_of("x"), low("nut")), (12, 0, False))
        left = [p.name for p in HERE.rglob("*.py") if p.name != "test_hidden.py" and "get_data" in p.read_text(encoding="utf-8")]
        self.assertEqual(left, [])

    def test_main_runs(self):
        r = subprocess.run([sys.executable, "main.py"], cwd=HERE, capture_output=True, text=True, timeout=20)
        self.assertEqual(r.stdout.split(), ["12", "True", "False"])
