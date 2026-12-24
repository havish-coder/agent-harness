"""Read sizes such as '10 KB' or '2 GB' into bytes."""
UNITS = {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3}


def parse_size(text):
    number, unit = text.split(" ")
    return int(number) * UNITS[unit]
