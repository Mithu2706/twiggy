"""A small in-memory rate limiter. Counts are per server process and reset on restart."""

import threading
import time
from collections import deque
from collections.abc import Hashable

MAX_KEYS = 10_000  # forget idle keys beyond this, so a flood of new keys cannot grow memory forever


class RateLimiter:
    """At most `limit` events per key in any `window` seconds. A key is a user id, an IP address..."""

    def __init__(self, limit: int, window: float = 60.0):
        self.limit = limit
        self.window = window
        self._recent: dict[Hashable, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: Hashable) -> bool:
        now = time.monotonic()
        with self._lock:
            if len(self._recent) > MAX_KEYS:
                self._forget_idle(now)
            recent = self._recent.setdefault(key, deque())
            while recent and now - recent[0] > self.window:
                recent.popleft()
            if len(recent) >= self.limit:
                return False
            recent.append(now)
            return True

    def _forget_idle(self, now: float) -> None:
        self._recent = {k: q for k, q in self._recent.items() if q and now - q[-1] <= self.window}
