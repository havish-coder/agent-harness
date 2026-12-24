import time

from jobs.retry import MAX_TRIES, wait_before


def run(job):
    for attempt in range(1, MAX_TRIES + 1):
        time.sleep(wait_before(attempt))
        if job():
            return True
    return False
