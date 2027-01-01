"""Capacity model: translate load targets into resource requirements.

Uses Little's law (concurrency = throughput x latency) plus simple
per-request cost accounting for database queries, cache memory and origin
load after cache hit-rate absorption.  The model is intentionally explicit
so a solver can compare predicted headroom against measured load reports.
"""
from __future__ import annotations

import math


def required_concurrency(requests_per_sec: float, p95_ms: float) -> float:
    return requests_per_sec * (p95_ms / 1000.0)


def required_replicas(requests_per_sec: float, p95_ms: float,
                      per_replica_concurrency: float = 32.0,
                      headroom: float = 1.5) -> int:
    if per_replica_concurrency <= 0:
        raise ValueError("per_replica_concurrency must be positive")
    needed = required_concurrency(requests_per_sec, p95_ms) * headroom
    return max(1, math.ceil(needed / per_replica_concurrency))


def origin_requests_per_sec(requests_per_sec: float,
                            cache_hit_rate: float) -> float:
    hit = min(0.999, max(0.0, cache_hit_rate))
    return requests_per_sec * (1.0 - hit)


def db_queries_per_sec(requests_per_sec: float, queries_per_request: float,
                       cache_hit_rate: float = 0.0) -> float:
    return origin_requests_per_sec(requests_per_sec,
                                   cache_hit_rate) * queries_per_request


def cache_memory_mb(entries: int, avg_entry_bytes: int = 2048,
                    overhead_factor: float = 1.4) -> float:
    return entries * avg_entry_bytes * overhead_factor / (1024 * 1024)


def capacity_report(requests_per_sec: float = 1000.0, p95_ms: float = 120.0,
                    queries_per_request: float = 4.0,
                    cache_hit_rate: float = 0.9,
                    hot_entries: int = 50000) -> dict:
    replicas = required_replicas(requests_per_sec, p95_ms)
    origin_rps = origin_requests_per_sec(requests_per_sec, cache_hit_rate)
    return {
        "requests_per_sec": requests_per_sec,
        "p95_ms": p95_ms,
        "required_concurrency": round(
            required_concurrency(requests_per_sec, p95_ms), 2),
        "required_replicas": replicas,
        "origin_requests_per_sec": round(origin_rps, 2),
        "db_queries_per_sec": round(
            db_queries_per_sec(requests_per_sec, queries_per_request,
                               cache_hit_rate), 2),
        "cache_memory_mb": round(cache_memory_mb(hot_entries), 2),
        "cache_hit_rate": cache_hit_rate,
        "queries_per_request": queries_per_request,
        "headroom_factor": 1.5,
    }


def slo_verdict(p95_ms: float, throughput_rps: float, error_rate: float,
                p95_budget_ms: float = 250.0,
                min_throughput_rps: float = 50.0,
                max_error_rate: float = 0.01) -> dict:
    checks = {
        "p95_within_budget": p95_ms <= p95_budget_ms,
        "throughput_met": throughput_rps >= min_throughput_rps,
        "error_rate_within_budget": error_rate <= max_error_rate,
    }
    return {"ok": all(checks.values()), "checks": checks,
            "p95_ms": p95_ms, "throughput_rps": throughput_rps,
            "error_rate": error_rate}
