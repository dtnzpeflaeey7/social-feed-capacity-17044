"""Runtime configuration for the social feed capacity service.

All tunables that affect correctness or load behaviour are injectable so the
verifier can run deterministic scenarios (fixed seed, small rate-limit
buckets, artificial origin latency) without editing code.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except ValueError:
        return default


@dataclass
class Settings:
    """Service settings; defaults describe the seeded demo workload."""

    database_url: str = ""
    redis_url: str = ""
    host: str = "0.0.0.0"
    port: int = 8080
    cache_ttl_seconds: float = 60.0
    rate_capacity: int = 1000
    rate_refill_per_sec: float = 1000.0
    rate_window_seconds: float = 1.0
    origin_delay_ms: float = 0.0
    seed_users: int = 120
    seed_posts: int = 600
    seed_value: int = 17044
    page_max: int = 50
    page_default: int = 20
    leaderboard_size: int = 20
    hot_post_threshold: int = 50
    counter_flush_batch: int = 500
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_env(cls) -> "Settings":
        return cls(
            database_url=os.environ.get("DATABASE_URL", ""),
            redis_url=os.environ.get("REDIS_URL", ""),
            host=os.environ.get("FEED_HOST", "0.0.0.0"),
            port=_env_int("FEED_PORT", 8080),
            cache_ttl_seconds=_env_float("FEED_CACHE_TTL", 60.0),
            rate_capacity=_env_int("FEED_RATE_CAPACITY", 1000),
            rate_refill_per_sec=_env_float("FEED_RATE_REFILL", 1000.0),
            rate_window_seconds=_env_float("FEED_RATE_WINDOW", 1.0),
            origin_delay_ms=_env_float("FEED_ORIGIN_DELAY_MS", 0.0),
            seed_users=_env_int("FEED_SEED_USERS", 120),
            seed_posts=_env_int("FEED_SEED_POSTS", 600),
            seed_value=_env_int("FEED_SEED_VALUE", 17044),
            page_max=_env_int("FEED_PAGE_MAX", 50),
            page_default=_env_int("FEED_PAGE_DEFAULT", 20),
            leaderboard_size=_env_int("FEED_LEADERBOARD_SIZE", 20),
        )

    def validate(self) -> "Settings":
        if self.port <= 0 or self.port > 65535:
            raise ValueError("port out of range")
        if self.cache_ttl_seconds <= 0:
            raise ValueError("cache_ttl_seconds must be positive")
        if self.rate_capacity <= 0:
            raise ValueError("rate_capacity must be positive")
        if self.page_max <= 0 or self.page_default <= 0:
            raise ValueError("page sizes must be positive")
        if self.page_default > self.page_max:
            self.page_default = self.page_max
        if self.seed_users < 2 or self.seed_posts < 1:
            raise ValueError("seed sizes too small")
        return self

    def clamp_limit(self, limit: int | None) -> int:
        if limit is None:
            return self.page_default
        limit = int(limit)
        if limit < 1:
            return 1
        return min(limit, self.page_max)

    def public_dict(self) -> dict:
        return {
            "port": self.port,
            "cache_ttl_seconds": self.cache_ttl_seconds,
            "rate_capacity": self.rate_capacity,
            "rate_refill_per_sec": self.rate_refill_per_sec,
            "seed_users": self.seed_users,
            "seed_posts": self.seed_posts,
            "seed_value": self.seed_value,
            "page_max": self.page_max,
            "leaderboard_size": self.leaderboard_size,
            "uses_postgres": bool(self.database_url),
            "uses_redis": bool(self.redis_url),
        }
