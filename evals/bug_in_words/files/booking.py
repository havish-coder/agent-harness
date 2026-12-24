"""Bookings: a stay is a start date and a number of nights."""
from datetime import date


def checkout(start, nights):
    """The day the guest leaves."""
    return date(start.year, start.month, start.day + nights)


def overlaps(a_start, a_nights, b_start, b_nights):
    return a_start < checkout(b_start, b_nights) and b_start < checkout(a_start, a_nights)
