"""Bookings: a stay is a start date and a number of nights."""
from datetime import timedelta


def checkout(start, nights):
    """The day the guest leaves."""
    return start + timedelta(days=nights)


def overlaps(a_start, a_nights, b_start, b_nights):
    return a_start < checkout(b_start, b_nights) and b_start < checkout(a_start, a_nights)
