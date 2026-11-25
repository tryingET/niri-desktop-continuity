"""Window discovery for a single serial launch; never issues actions or retries a launch."""

QUIET = 5.0
POLL_INTERVAL = 0.4


def collect(desktop, known, app_id, wanted, timeout, wake, timing):
    """Only full window queries select candidates. Wake hints never supply IDs or extend waits."""
    start = desktop.monotonic()
    deadline = start + timeout
    seen = set()
    last = None
    early = 0
    while True:
        current = {
            w["id"]: w
            for w in desktop.windows()
            if w["id"] not in known and app_id is not None and w.get("app_id") == app_id
        }
        moment = desktop.monotonic()
        cutoff = min(deadline, last + QUIET) if last is not None else deadline
        if moment > cutoff:
            # A windows query has its own I/O budget. A late answer can disqualify an
            # observation, never introduce a new candidate or renew the quiet interval.
            excess = len(seen | current.keys()) > wanted
            return [current[key] for key in sorted(seen & current.keys())], excess
        if current.keys() - seen:
            if last is None:
                timing["first_seen_ms"] = round(1000 * (moment - start))
            last = moment
            seen.update(current)
            early = 0
        bound = min(deadline, last + QUIET) if last is not None else deadline
        if len(seen) > wanted or len(current) >= wanted or moment >= bound:
            return [current[key] for key in sorted(current)], len(seen) > wanted
        delay = min(POLL_INTERVAL, bound - moment)
        if wake is None or early >= 2:
            desktop.sleep(delay)
            early = 0
        else:
            before = wake.wakes
            wake.wait(delay, app_id)
            early = early + 1 if wake.wakes > before else 0
