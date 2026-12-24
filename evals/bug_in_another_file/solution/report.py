from money import show, to_cents


def total_line(prices):
    """The last line of the receipt."""
    return "TOTAL " + show(sum(to_cents(p) for p in prices))


if __name__ == "__main__":
    print(total_line(["12.50", "3.5", "4"]))
