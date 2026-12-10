"""General rate limit (Requirement 44.7): sliding 60-second window per authenticated user (/api/v1) and per
gateway (/edge/v1). Rejected requests are not counted, so the client recovers after Retry-After.

State is per API process (in memory). The deployment runs exactly one ASGI worker (Requirement 43.1); with
several workers the effective limit would be multiplied by the worker count.
"""
import threading
import time
from collections import deque

from .errors import ApiError

WINDOW_S = 60.0
_lock = threading.Lock()
_hits: dict = {}


def hit(key, limit, clock=time.monotonic):
    t = clock()
    with _lock:
        q = _hits.setdefault(key, deque())
        while q and t - q[0] >= WINDOW_S:
            q.popleft()
        if len(q) >= limit:
            raise ApiError(429, 'RATE_LIMITED', retry_after=max(1.0, WINDOW_S - (t - q[0])))
        q.append(t)


def reset():
    with _lock:
        _hits.clear()
