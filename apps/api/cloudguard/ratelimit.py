"""Fixed-window rate limiter. Uses Redis when configured, otherwise an in-process store (dev/test)."""

import threading
import time

from fastapi import HTTPException, Request

from .config import get_settings

_lock = threading.Lock()
_mem: dict[str, tuple[int, float]] = {}
_redis = None


def _client():
    global _redis
    url = get_settings().redis_url
    if not url:
        return None
    if _redis is None:
        import redis

        _redis = redis.Redis.from_url(url, socket_timeout=1, socket_connect_timeout=1)
    return _redis


def hit(key: str, limit: int, window: int = 60) -> bool:
    """Returns True if allowed."""
    r = _client()
    if r is not None:
        try:
            k = f"rl:{key}:{int(time.time() // window)}"
            n = r.incr(k)
            if n == 1:
                r.expire(k, window + 1)
            return n <= limit
        except Exception:  # Redis outage must not take auth down; fall through to memory
            pass
    now = time.time()
    with _lock:
        count, start = _mem.get(key, (0, now))
        if now - start >= window:
            count, start = 0, now
        count += 1
        _mem[key] = (count, start)
        if len(_mem) > 50000:
            _mem.clear()
        return count <= limit


def reset() -> None:
    with _lock:
        _mem.clear()


def client_ip(request: Request) -> str:
    # Nginx sets X-Real-IP; only trust it because the API is not publicly exposed.
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "unknown")


def enforce(request: Request, bucket: str, limit: int, extra: str = "") -> None:
    if not hit(f"{bucket}:{client_ip(request)}:{extra}", limit):
        raise HTTPException(status_code=429, detail="Too many requests. Please wait and try again.")
