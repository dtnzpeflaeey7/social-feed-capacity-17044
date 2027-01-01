"""Cache layer primitives: in-memory cache offline, Redis in the live stack.

The interface covers the structures the feed needs -- string values with
TTL, hashes for pending counter deltas, sets for event deduplication,
sorted sets for the trending leaderboard, and set-if-absent for locks.
Values are JSON so both implementations behave identically.
"""
from __future__ import annotations

import json
import threading
import time


class MemoryCache:
    kind = "memory"

    def __init__(self):
        self._lock = threading.RLock()
        self._values: dict[str, tuple[str, float | None]] = {}
        self._hashes: dict[str, dict[str, str]] = {}
        self._sets: dict[str, set[str]] = {}
        self._zsets: dict[str, dict[str, float]] = {}
        self.hits = 0
        self.misses = 0

    def _expired(self, key: str) -> bool:
        entry = self._values.get(key)
        if entry is None:
            return True
        _value, expires = entry
        if expires is not None and time.monotonic() >= expires:
            del self._values[key]
            return True
        return False

    def get(self, key: str):
        with self._lock:
            if self._expired(key):
                self.misses += 1
                return None
            self.hits += 1
            return json.loads(self._values[key][0])

    def set(self, key: str, value, ttl: float | None = None) -> None:
        expires = time.monotonic() + ttl if ttl else None
        with self._lock:
            self._values[key] = (json.dumps(value), expires)

    def set_nx(self, key: str, value, ttl: float | None = None) -> bool:
        with self._lock:
            if not self._expired(key):
                return False
            self.set(key, value, ttl)
            return True

    def delete(self, *keys: str) -> int:
        removed = 0
        with self._lock:
            for key in keys:
                for store in (self._values, self._hashes, self._sets,
                              self._zsets):
                    if key in store:
                        del store[key]
                        removed += 1
        return removed

    def delete_prefix(self, prefix: str) -> int:
        with self._lock:
            keys = [k for store in (self._values, self._hashes, self._sets,
                                    self._zsets)
                    for k in list(store) if k.startswith(prefix)]
        return self.delete(*keys) if keys else 0

    def ttl_of(self, key: str) -> float | None:
        with self._lock:
            if self._expired(key):
                return None
            expires = self._values[key][1]
            if expires is None:
                return None
            return max(0.0, expires - time.monotonic())

    def incr(self, key: str, amount: int = 1) -> int:
        with self._lock:
            current = 0
            if not self._expired(key):
                current = int(json.loads(self._values[key][0]))
            current += amount
            self._values[key] = (json.dumps(current), None)
            return current

    def hset(self, key: str, field: str, value) -> None:
        with self._lock:
            self._hashes.setdefault(key, {})[str(field)] = json.dumps(value)

    def hincrby(self, key: str, field: str, amount: int) -> int:
        with self._lock:
            bucket = self._hashes.setdefault(key, {})
            current = int(json.loads(bucket.get(str(field), "0")))
            current += int(amount)
            bucket[str(field)] = json.dumps(current)
            return current

    def hgetall(self, key: str) -> dict:
        with self._lock:
            return {f: json.loads(v)
                    for f, v in self._hashes.get(key, {}).items()}

    def hdel(self, key: str, *fields: str) -> int:
        removed = 0
        with self._lock:
            bucket = self._hashes.get(key, {})
            for field in fields:
                if str(field) in bucket:
                    del bucket[str(field)]
                    removed += 1
        return removed

    def sadd(self, key: str, member: str) -> bool:
        with self._lock:
            bucket = self._sets.setdefault(key, set())
            if member in bucket:
                return False
            bucket.add(member)
            return True

    def sismember(self, key: str, member: str) -> bool:
        with self._lock:
            return member in self._sets.get(key, set())

    def zadd(self, key: str, member: str, score: float) -> None:
        with self._lock:
            self._zsets.setdefault(key, {})[str(member)] = float(score)

    def zincrby(self, key: str, member: str, amount: float) -> float:
        with self._lock:
            bucket = self._zsets.setdefault(key, {})
            bucket[str(member)] = bucket.get(str(member), 0.0) + float(amount)
            return bucket[str(member)]

    def zrevrange(self, key: str, start: int, stop: int) -> list:
        with self._lock:
            items = sorted(self._zsets.get(key, {}).items(),
                           key=lambda kv: (-kv[1], -int(kv[0])
                                           if kv[0].isdigit() else 0))
            end = None if stop < 0 else stop + 1
            return [(member, score) for member, score in items[start:end]]

    def zcard(self, key: str) -> int:
        with self._lock:
            return len(self._zsets.get(key, {}))

    def ping(self) -> bool:
        return True

    def stats(self) -> dict:
        with self._lock:
            return {"kind": self.kind, "hits": self.hits,
                    "misses": self.misses, "keys": len(self._values)}


class RedisCache:
    """Redis-backed cache using the MIT-licensed redis-py client."""

    kind = "redis"

    def __init__(self, redis_url: str):
        import redis  # deferred: only needed in the live stack

        self._client = redis.Redis.from_url(redis_url,
                                            decode_responses=True)
        self.hits = 0
        self.misses = 0

    def get(self, key: str):
        raw = self._client.get(key)
        if raw is None:
            self.misses += 1
            return None
        self.hits += 1
        return json.loads(raw)

    def set(self, key: str, value, ttl: float | None = None) -> None:
        if ttl:
            self._client.set(key, json.dumps(value), px=int(ttl * 1000))
        else:
            self._client.set(key, json.dumps(value))

    def set_nx(self, key: str, value, ttl: float | None = None) -> bool:
        kwargs = {"nx": True}
        if ttl:
            kwargs["px"] = int(ttl * 1000)
        return bool(self._client.set(key, json.dumps(value), **kwargs))

    def delete(self, *keys: str) -> int:
        return int(self._client.delete(*keys)) if keys else 0

    def delete_prefix(self, prefix: str) -> int:
        keys = list(self._client.scan_iter(match=prefix + "*"))
        return int(self._client.delete(*keys)) if keys else 0

    def ttl_of(self, key: str) -> float | None:
        ttl = self._client.pttl(key)
        if ttl is None or ttl < 0:
            return None
        return ttl / 1000.0

    def incr(self, key: str, amount: int = 1) -> int:
        return int(self._client.incrby(key, amount))

    def hset(self, key: str, field: str, value) -> None:
        self._client.hset(key, str(field), json.dumps(value))

    def hincrby(self, key: str, field: str, amount: int) -> int:
        return int(self._client.hincrby(key, str(field), int(amount)))

    def hgetall(self, key: str) -> dict:
        return {f: json.loads(v)
                for f, v in self._client.hgetall(key).items()}

    def hdel(self, key: str, *fields: str) -> int:
        return int(self._client.hdel(key, *[str(f) for f in fields]))

    def sadd(self, key: str, member: str) -> bool:
        return bool(self._client.sadd(key, member))

    def sismember(self, key: str, member: str) -> bool:
        return bool(self._client.sismember(key, member))

    def zadd(self, key: str, member: str, score: float) -> None:
        self._client.zadd(key, {str(member): float(score)})

    def zincrby(self, key: str, member: str, amount: float) -> float:
        return float(self._client.zincrby(key, float(amount), str(member)))

    def zrevrange(self, key: str, start: int, stop: int) -> list:
        rows = self._client.zrevrange(key, start, stop, withscores=True)
        return [(member, float(score)) for member, score in rows]

    def zcard(self, key: str) -> int:
        return int(self._client.zcard(key))

    def ping(self) -> bool:
        try:
            return bool(self._client.ping())
        except Exception:
            return False

    def stats(self) -> dict:
        return {"kind": self.kind, "hits": self.hits, "misses": self.misses}
