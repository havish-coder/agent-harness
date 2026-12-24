import unittest

from cart import Cart


class CartTest(unittest.TestCase):
    def test_total_with_discount(self):
        cart = Cart()
        cart.add("pen", 2.0, 5)
        cart.add("book", 10.0)
        self.assertEqual(cart.total(discount=10), 18.0)


if __name__ == "__main__":
    unittest.main()
