ITEMS = {"bolt": 12, "nut": 30}


def get_data(name):
    """How many we have."""
    return ITEMS.get(name, 0)
