"""Read sizes such as '10 KB' or '2 GB' into bytes."""
import re

UNITS = {"B": 1, "KB": 1024, "MB": 1024 ** 2, "GB": 1024 ** 3}


def parse_size(text):
    found = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([kmg]?b)\s*", text, re.IGNORECASE)
    if not found:
        raise ValueError(f"not a size: {text!r}")
    return int(float(found[1]) * UNITS[found[2].upper()])
