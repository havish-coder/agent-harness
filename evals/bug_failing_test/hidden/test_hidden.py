import unittest

from cart import Cart


class Hidden(unittest.TestCase):
    def test_quantities_count(self):
        cart = Cart()
        cart.add("a", 1.5, 4)
        cart.add("b", 3.0, 2)
        self.assertEqual(cart.subtotal(), 12.0)
        self.assertEqual(cart.total(), 12.0)
        self.assertEqual(cart.total(50), 6.0)

    def test_empty(self):
        self.assertEqual(Cart().total(), 0)
