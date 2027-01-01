"""In-process profiler: per-operation latency and query-count accounting.

The profiler is deliberately real: every service operation records its wall
duration and the number of store queries it issued, so load reports and the
verifier can check p50/p95/p99 and query budgets from observed data rather
than from constants.
"""
from __future__ import annotations

import math
import threading
import time
from contextlib import contextmanager


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    rank = (pct / 100.0) * (len(ordered) - 1)
    low = math.floor(rank)
    high = math.ceil(rank)
    if low == high:
        return ordered[int(rank)]
    frac = rank - low
    return ordered[low] * (1.0 - frac) + ordered[high] * frac


class Profiler:
    def __init__(self, max_samples: int = 10000):
        self._lock = threading.Lock()
        self._durations: dict[str, list[float]] = {}
        self._queries: dict[str, int] = {}
        self._errors: dict[str, int] = {}
        self.max_samples = max_samples

    def record(self, operation: str, duration_ms: float,
               query_count: int = 0, error: bool = False) -> None:
        with self._lock:
            bucket = self._durations.setdefault(operation, [])
            bucket.append(max(0.0, float(duration_ms)))
            if len(bucket) > self.max_samples:
                del bucket[: len(bucket) - self.max_samples]
            self._queries[operation] = (
                self._queries.get(operation, 0) + int(query_count))
            if error:
                self._errors[operation] = self._errors.get(operation, 0) + 1

    @contextmanager
    def measure(self, operation: str, store=None):
        start_queries = store.query_count if store is not None else 0
        start = time.perf_counter()
        failed = False
        try:
            yield self
        except Exception:
            failed = True
            raise
        finally:
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            used = 0
            if store is not None:
                used = max(0, store.query_count - start_queries)
            self.record(operation, elapsed_ms, used, error=failed)

    def snapshot(self) -> dict:
        with self._lock:
            operations = {}
            total_calls = 0
            total_queries = 0
            for name, durations in sorted(self._durations.items()):
                calls = len(durations)
                total_calls += calls
                queries = self._queries.get(name, 0)
                total_queries += queries
                operations[name] = {
                    "calls": calls,
                    "errors": self._errors.get(name, 0),
                    "total_queries": queries,
                    "avg_queries": round(queries / calls, 3) if calls else 0.0,
                    "p50_ms": round(percentile(durations, 50), 3),
                    "p95_ms": round(percentile(durations, 95), 3),
                    "p99_ms": round(percentile(durations, 99), 3),
                    "max_ms": round(max(durations), 3) if durations else 0.0,
                    "mean_ms": round(sum(durations) / calls, 3) if calls else 0.0,
                }
            return {
                "operations": operations,
                "total_calls": total_calls,
                "total_queries": total_queries,
            }

    def reset(self) -> None:
        with self._lock:
            self._durations.clear()
            self._queries.clear()
            self._errors.clear()
