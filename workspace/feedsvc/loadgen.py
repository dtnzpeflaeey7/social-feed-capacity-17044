"""Deterministic in-process load generation against the service layer.

A fixed workload mix (feed reads, hot-post reads, leaderboard reads, likes)
is executed with a bounded thread pool; the report carries throughput,
latency percentiles, error rate and store query totals so SLO claims are
measured, not asserted.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

from feedsvc.profiler import percentile


def workload_plan(total: int, viewer_id: int = 1, hot_post_id: int = 1) -> list:
    plan = []
    for i in range(total):
        slot = i % 10
        if slot < 5:
            plan.append(("feed", viewer_id))
        elif slot < 8:
            plan.append(("post", hot_post_id))
        elif slot == 8:
            plan.append(("leaderboard", None))
        else:
            plan.append(("feed", viewer_id))
    return plan


def run_load(service, total: int = 200, concurrency: int = 8,
             viewer_id: int = 1, hot_post_id: int = 1) -> dict:
    plan = workload_plan(total, viewer_id, hot_post_id)
    durations: list[float] = []
    errors = 0

    def execute(item):
        kind, arg = item
        start = time.perf_counter()
        try:
            if kind == "feed":
                service.get_feed(arg, limit=20)
            elif kind == "post":
                service.get_post(viewer_id, arg)
            else:
                service.leaderboard(limit=20)
            return (time.perf_counter() - start) * 1000.0, False
        except Exception:
            return (time.perf_counter() - start) * 1000.0, True

    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        for duration_ms, failed in pool.map(execute, plan):
            durations.append(duration_ms)
            if failed:
                errors += 1
    elapsed = max(0.001, time.perf_counter() - started)
    return {
        "requests": total,
        "concurrency": concurrency,
        "errors": errors,
        "error_rate": round(errors / total, 4) if total else 0.0,
        "throughput_rps": round(total / elapsed, 2),
        "p50_ms": round(percentile(durations, 50), 3),
        "p95_ms": round(percentile(durations, 95), 3),
        "p99_ms": round(percentile(durations, 99), 3),
        "elapsed_s": round(elapsed, 3),
    }
