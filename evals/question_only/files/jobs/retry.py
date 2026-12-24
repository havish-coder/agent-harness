MAX_TRIES = 4


def wait_before(attempt):
    """Seconds to wait before try number `attempt` (the first try is 1)."""
    return 0 if attempt == 1 else 5 * 2 ** (attempt - 2)
