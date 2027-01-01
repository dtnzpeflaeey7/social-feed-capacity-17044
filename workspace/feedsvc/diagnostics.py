"""Health and diagnostics reporting for the live stack."""
from __future__ import annotations


def health_report(service) -> dict:
    store_ok = service.store.ping()
    cache_ok = service.cache.ping()
    counts = service.store.counts()
    return {
        "status": "ok" if (store_ok and cache_ok) else "degraded",
        "store": {"kind": service.store.kind, "ok": store_ok},
        "cache": {"kind": service.cache.kind, "ok": cache_ok},
        "counts": counts,
        "config": service.config.public_dict(),
    }


def metrics_report(service) -> dict:
    return {
        "store": service.store.stats.to_dict(),
        "cache": service.cache.stats(),
        "feed_cache": service.feed_cache.stats(),
        "rate_limit": service.rate_limiter.stats(),
        "profiler": service.profiler.snapshot(),
    }
