"""A shopping cart."""


class Cart:
    def __init__(self):
        self.lines = []

    def add(self, name, price, quantity=1):
        self.lines.append((name, price, quantity))

    def subtotal(self):
        return sum(price * quantity for _, price, quantity in self.lines)

    def total(self, discount=0):
        """The subtotal minus `discount` percent."""
        return round(self.subtotal() * (100 - discount) / 100, 2)
