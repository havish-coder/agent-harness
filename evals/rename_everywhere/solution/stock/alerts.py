from stock.items import count_of


def low(name, limit=20):
    return count_of(name) < limit
