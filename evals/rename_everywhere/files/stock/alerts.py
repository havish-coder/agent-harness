from stock.items import get_data


def low(name, limit=20):
    return get_data(name) < limit
