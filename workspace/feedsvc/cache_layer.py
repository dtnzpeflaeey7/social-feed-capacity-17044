"""Feed/post caching.

Baseline behaviour (seeded bottlenecks): cache keys do not include the
viewer or any visibility scope, every entry shares one unjittered TTL so
hot entries expire in lock-step, there is no singleflight coalescing so a
cold hot post stampedes the origin, and invalidation deletes a key shape
that is never written, leaving stale entries to expire on their own.
"""
from __future__ import annotations

import threading
import time


class FeedCache:
    def __init__(self, cache, config):
        self.cache = cache
        self.config = config
        self._lock = threading.Lock()
        self.origin_loads = 0
        self.hits = 0
        self.misses = 0

    def ttl_for(self, key: str) -> float:
        return float(self.config.cache_ttl_seconds)

    def post_key(self, viewer_id: int, post_id: int) -> str:
        return f"post:{post_id}"

    def feed_key(self, viewer_id: int, limit: int,
                 cursor: str | None) -> str:
        return f"feed:{limit}:{cursor or 'first'}"

    def _load(self, loader):
        with self._lock:
            self.origin_loads += 1
        if self.config.origin_delay_ms:
            time.sleep(self.config.origin_delay_ms / 1000.0)
        return loader()

    def get_post(self, viewer_id: int, post_id: int, loader):
        key = self.post_key(viewer_id, post_id)
        cached = self.cache.get(key)
        if cached is not None:
            with self._lock:
                self.hits += 1
            return cached
        with self._lock:
            self.misses += 1
        value = self._load(loader)
        if value is not None:
            self.cache.set(key, value, ttl=self.ttl_for(key))
        return value

    def get_feed(self, viewer_id: int, limit: int, cursor, loader):
        key = self.feed_key(viewer_id, limit, cursor)
        cached = self.cache.get(key)
        if cached is not None:
            with self._lock:
                self.hits += 1
            return cached
        with self._lock:
            self.misses += 1
        value = self._load(loader)
        if value is not None:
            self.cache.set(key, value, ttl=self.ttl_for(key))
        return value

    def invalidate_post(self, post_id: int) -> None:
        self.cache.delete(f"post:{post_id}:v1")

    def invalidate_all_posts(self) -> None:
        return None

    def bump_feed_version(self) -> None:
        return None

    def stats(self) -> dict:
        with self._lock:
            return {"origin_loads": self.origin_loads, "hits": self.hits,
                    "misses": self.misses}
