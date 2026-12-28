"""When a host counts as offline."""

from .config import get_settings


def offline_after(srv) -> int:
    """Seconds of silence before a host is offline: the configured floor, but never less than three heartbeat
    intervals, so a host collecting every 60 s or more does not flap offline over one late heartbeat."""
    return max(get_settings().offline_after_seconds, int(srv.collect_interval or 30) * 3 + 15)
