"""Money is kept in cents."""


def to_cents(text):
    """'12.50' -> 1250"""
    whole, _, part = text.partition(".")
    return int(whole) * 100 + int(part.ljust(2, "0"))


def show(cents):
    return f"{cents // 100}.{cents % 100:02d}"
