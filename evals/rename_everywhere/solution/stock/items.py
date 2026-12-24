ITEMS = {"bolt": 12, "nut": 30}


def count_of(name):
    """How many we have."""
    return ITEMS.get(name, 0)
