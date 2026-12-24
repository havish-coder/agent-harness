import unittest

from store import Store


class Hidden(unittest.TestCase):
    def test_rollback_undoes_set_and_delete(self):
        s = Store()
        s.set("a", 1)
        s.begin()
        s.set("a", 2)
        s.set("b", 3)
        s.delete("a")
        s.rollback()
        self.assertEqual((s.get("a"), s.get("b")), (1, None))

    def test_inner_commit_outer_rollback(self):
        s = Store()
        s.set("a", 1)
        s.begin()
        s.set("a", 2)
        s.begin()
        s.set("a", 3)
        s.commit()
        self.assertEqual(s.get("a"), 3)
        s.rollback()
        self.assertEqual(s.get("a"), 1)

    def test_commit_keeps_and_errors_stay(self):
        s = Store()
        s.begin()
        s.set("x", 1)
        s.commit()
        self.assertEqual(s.get("x"), 1)
        self.assertRaises(RuntimeError, s.commit)
        self.assertRaises(RuntimeError, s.rollback)
