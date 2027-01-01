"""Backpressure / rate limiting.

Baseline behaviour (seeded bottleneck): no admission control at all.  A
burst client can drive unbounded concurrent origin work; there is no
shedding, so overload degrades every client instead of rejecting excess
load early with a retry signal.
"""
from __future__ import annotations

import threading

from feedsvc.errors import RateLimitedError


class RateLimiter:
    def __init__(self, config, cache=None):
        self.config = config
        self.cache = cache
        self._lock = threading.Lock()
        self.allowed = 0
        self.rejected = 0

    def allow(self, client_id: str | None) -> bool:
        with self._lock:
            self.allowed += 1
        return True

    def check(self, client_id: str | None) -> None:
        if not self.allow(client_id):
            raise RateLimitedError("rate limited", retry_after=1.0)

    def stats(self) -> dict:
        with self._lock:
            return {"allowed": self.allowed, "rejected": self.rejected}
