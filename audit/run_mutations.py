#!/usr/bin/env python3
"""Business mutation testing against the reference solution.

Each mutation breaks one engineering invariant (index shape, keyset
cursor, singleflight, visibility-scoped cache key, counter idempotency,
incremental leaderboard, backpressure, ...).  A mutation is killed when
its targeted verifier tests fail on the mutated reference copy.
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from harness import experiment  # noqa: E402

F = "workspace/feedsvc/"
T = "tests.test_feed."


def mut(mid, description, edits, tests):
    return {"id": mid, "description": description, "edits": edits,
            "tests": [T + name for name in tests]}


def edit(file, old, new, all_=False):
    return {"file": F + file, "old": old, "new": new, "all": all_}


MUTATIONS = [
    mut("M01", "drop id from composite feed indexes",
        [edit("schema.py", "created_at DESC, id DESC", "created_at DESC",
              all_=True)],
        ["TestStackShape.test_composite_feed_index_declared"]),
    mut("M02", "ignore cursor (revert to first-page/offset behaviour)",
        [edit("timeline.py", "cursor_key = pagination.parse_cursor(cursor)",
              "cursor_key = None")],
        ["TestReadPath.test_cursor_stable_under_concurrent_inserts"]),
    mut("M03", "cursor encodes wrong post id (off by one)",
        [edit("pagination.py", 'raw = f"{int(created_at)}:{int(post_id)}"',
              'raw = f"{int(created_at)}:{int(post_id) + 1}"')],
        ["TestReadPath.test_full_cursor_walk_no_duplicates_no_gaps"]),
    mut("M04", "fetch exactly limit rows (lose has-more signal)",
        [edit("timeline.py", "limit + 1", "limit")],
        ["TestReadPath.test_full_cursor_walk_no_duplicates_no_gaps"]),
    mut("M05", "drop pending counter overlay in timeline",
        [edit("timeline.py",
              "overlay = counter_overlay([row[\"post_id\"] for row in rows])",
              "overlay = {}")],
        ["TestCache.test_new_post_and_like_are_fresh_in_feed"]),
    mut("M06", "feed sort ascending instead of descending",
        [edit("db.py",
              "key=lambda p: (p.created_at, p.id), reverse=True)\n"
              "            for post in posts:",
              "key=lambda p: (p.created_at, p.id), reverse=False)\n"
              "            for post in posts:")],
        ["TestSeedAndBasics.test_feed_sorted_and_shaped"]),
    mut("M07", "private posts leak into feed query",
        [edit("db.py", 'if post.visibility == "private":',
              "if False:")],
        ["TestSeedAndBasics.test_visibility_rules_in_feed"]),
    mut("M08", "followers visibility check removed in feed query",
        [edit("db.py", "post.author_id not in following", "False")],
        ["TestSeedAndBasics.test_visibility_rules_in_feed"]),
    mut("M09", "block check removed in feed query",
        [edit("db.py",
              "if post.author_id in blocked or post.author_id in blocking:",
              "if False:")],
        ["TestCache.test_block_after_cache_revokes_access"]),
    mut("M10", "mute check removed in feed query",
        [edit("db.py", "if post.author_id in muted:", "if False:")],
        ["TestSeedAndBasics.test_muted_author_hidden_from_feed"]),
    mut("M11", "post cache key omits viewer dimension",
        [edit("cache_layer.py",
              'return (f"post:{post_id}:viewer:{viewer_id}"',
              'return (f"post:{post_id}"')],
        ["TestCache.test_post_cache_does_not_leak_across_visibility"]),
    mut("M12", "feed cache key omits viewer dimension",
        [edit("cache_layer.py",
              'return (f"feed:viewer:{viewer_id}:limit:{limit}"',
              'return (f"feed:limit:{limit}"')],
        ["TestCache.test_feed_cache_is_viewer_scoped"]),
    mut("M13", "feed cache key omits cursor dimension",
        [edit("cache_layer.py", 'f":cursor:{cursor or \'first\'}"',
              'f":cursor:first"')],
        ["TestReadPath.test_full_cursor_walk_no_duplicates_no_gaps"]),
    mut("M14", "TTL jitter removed",
        [edit("cache_layer.py",
              "jitter = (digest[0] % 41 - 20) / 100.0", "jitter = 0.0")],
        ["TestCache.test_ttl_is_jittered"]),
    mut("M15", "TTL inflated tenfold",
        [edit("cache_layer.py",
              "return float(self.config.cache_ttl_seconds) * (1.0 + jitter)",
              "return float(self.config.cache_ttl_seconds) * 10.0")],
        ["TestCache.test_ttl_is_jittered"]),
    mut("M16", "singleflight coalescing removed",
        [edit("cache_layer.py", "with self._flight_lock(key):",
              "with threading.Lock():"),
         edit("cache_layer.py",
              "acquired = self.cache.set_nx(lock_key, 1, ttl=5.0)",
              "acquired = True")],
        ["TestCache.test_hot_post_stampede_coalesced"]),
    mut("M17", "post invalidation becomes no-op",
        [edit("cache_layer.py",
              'self.cache.delete_prefix(f"post:{post_id}:")',
              "return None")],
        ["TestCache.test_edit_and_delete_are_fresh_after_cache"]),
    mut("M18", "feed version bump becomes no-op",
        [edit("cache_layer.py", 'self.cache.incr("meta:feed_version")',
              "return None")],
        ["TestCache.test_new_post_and_like_are_fresh_in_feed"]),
    mut("M19", "post generation bump becomes no-op",
        [edit("cache_layer.py", 'self.cache.incr("meta:post_generation")',
              "return None")],
        ["TestCache.test_block_after_cache_revokes_access"]),
    mut("M20", "counter event deduplication removed",
        [edit("counters.py",
              "return self.cache.sadd(EVENTS_KEY, str(event_id))",
              "return True")],
        ["TestCounters.test_duplicate_comment_event_reconciles"]),
    mut("M21", "counter flush skips reconciliation write",
        [edit("counters.py",
              "self.store.set_post_counters(post_id, likes, comments)",
              "pass")],
        ["TestCounters.test_duplicate_like_event_reconciles"]),
    mut("M22", "pending counter overlay dropped",
        [edit("counters.py",
              "wanted = {int(pid) for pid in post_ids}",
              "return {}\n        wanted = {int(pid) for pid in post_ids}")],
        ["TestCounters.test_pending_count_visible_before_flush"]),
    mut("M23", "likes write hot row synchronously again",
        [edit("counters.py",
              'self.cache.hincrby(PENDING_KEY, f"{post_id}:likes", 1)',
              "self.store.increment_post_counter(post_id, like_delta=1)")],
        ["TestCounters.test_like_burst_avoids_hot_row_writes"]),
    mut("M24", "flush leaves pending deltas behind (not idempotent)",
        [edit("counters.py",
              "self.cache.hdel(PENDING_KEY, *pending.keys())", "pass")],
        ["TestCounters.test_duplicate_like_event_reconciles"]),
    mut("M25", "comment delta buffered as zero",
        [edit("counters.py",
              'self.cache.hincrby(PENDING_KEY, f"{post_id}:comments", 1)',
              'self.cache.hincrby(PENDING_KEY, f"{post_id}:comments", 0)')],
        ["TestCounters.test_duplicate_comment_event_reconciles"]),
    mut("M26", "like detail deduplication removed",
        [edit("db.py",
              "            if key in self.likes:\n                return False\n"
              "            self.likes.add(key)",
              "            self.likes.add(key)\n"
              "            if False:\n                return False")],
        ["TestCounters.test_same_user_double_like_counts_once"]),
    mut("M27", "leaderboard recomputes on every read",
        [edit("leaderboard.py", "if self.cache.zcard(BOARD_KEY) == 0:",
              "if True:")],
        ["TestLeaderboardAndBackpressure."
         "test_leaderboard_read_is_incremental"]),
    mut("M28", "leaderboard ignores like events",
        [edit("leaderboard.py",
              "self.cache.zincrby(BOARD_KEY, str(post_id), float(delta))",
              "return None")],
        ["TestLeaderboardAndBackpressure."
         "test_leaderboard_tracks_new_engagement"]),
    mut("M29", "leaderboard comment weight zeroed",
        [edit("leaderboard.py", "float(2 * delta)", "float(0 * delta)")],
        ["TestLeaderboardAndBackpressure."
         "test_leaderboard_tracks_new_engagement"]),
    mut("M30", "leaderboard order reversed",
        [edit("leaderboard.py",
              "ranked = self.cache.zrevrange(BOARD_KEY, 0, size * 2 - 1)",
              "ranked = list(reversed(self.cache.zrevrange("
              "BOARD_KEY, 0, size * 2 - 1)))")],
        ["TestLeaderboardAndBackpressure."
         "test_leaderboard_read_is_incremental"]),
    mut("M31", "rate limiter admits everything",
        [edit("ratelimit.py", "if tokens >= 1.0:", "if True:")],
        ["TestLeaderboardAndBackpressure."
         "test_burst_is_shed_with_retry_signal"]),
    mut("M32", "rate limiter capacity inflated",
        [edit("ratelimit.py",
              "capacity = float(self.config.rate_capacity)",
              "capacity = float(self.config.rate_capacity) * 100")],
        ["TestLeaderboardAndBackpressure."
         "test_burst_is_shed_with_retry_signal"]),
    mut("M33", "retry-after signal zeroed",
        [edit("ratelimit.py", "retry_after=1.0 / refill", "retry_after=0.0")],
        ["TestLeaderboardAndBackpressure."
         "test_burst_is_shed_with_retry_signal"]),
    mut("M34", "profiler reports zero queries",
        [edit("profiler.py", '"total_queries": total_queries,',
              '"total_queries": 0,')],
        ["TestProfilerCapacityLoad.test_profiler_records_real_work"]),
    mut("M35", "capacity model inverts cache hit rate",
        [edit("capacity.py", "return requests_per_sec * (1.0 - hit)",
              "return requests_per_sec * hit")],
        ["TestProfilerCapacityLoad.test_capacity_model_arithmetic"]),
    mut("M36", "seed generator loses determinism",
        [edit("seed.py", "rng = random.Random(seed_value)",
              "rng = random.Random()")],
        ["TestSeedAndBasics.test_seed_is_deterministic"]),
    mut("M37", "N+1 author queries reintroduced in timeline",
        [edit("timeline.py",
              "rows = store.fetch_feed_rows(viewer_id, cursor_key, limit + 1)",
              "rows = store.fetch_feed_rows(viewer_id, cursor_key, limit + 1)\n"
              "    [store.get_user(r[\"author_id\"]) for r in rows]")],
        ["TestReadPath.test_feed_query_count_bounded"]),
    mut("M38", "cursor validation removed",
        [edit("pagination.py",
              "if not isinstance(cursor, str) or not cursor.startswith(_PREFIX):\n"
              "        raise ValidationError(\"invalid cursor\")",
              "if not isinstance(cursor, str) or not cursor.startswith(_PREFIX):\n"
              "        return None")],
        ["TestSeedAndBasics.test_invalid_cursor_rejected"]),
    mut("M39", "can_view allows private posts",
        [edit("visibility.py",
              'if post.visibility == "private":\n        return False',
              'if post.visibility == "private":\n        return True')],
        ["TestCache.test_post_cache_does_not_leak_across_visibility"]),
    mut("M40", "can_view ignores blocks",
        [edit("visibility.py",
              "if post.author_id in blocked_authors:\n        return False",
              "if False:\n        return False")],
        ["TestCache.test_block_after_cache_revokes_access"]),
]


def run_all() -> dict:
    results = []
    for mutation in MUTATIONS:
        outcome = experiment(mutation["edits"], mutation["tests"])
        killed = not outcome["passed"]
        results.append({"id": mutation["id"],
                        "description": mutation["description"],
                        "killed": killed,
                        "tests": mutation["tests"]})
        print(f"{mutation['id']} {'KILLED' if killed else 'SURVIVED'} "
              f"{mutation['description']}")
    killed = sum(1 for r in results if r["killed"])
    report = {"total": len(results), "killed": killed,
              "kill_rate": round(killed / len(results), 4) if results else 0,
              "mutations": results}
    print(json.dumps({k: report[k] for k in ("total", "killed",
                                             "kill_rate")}))
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="")
    args = parser.parse_args()
    report = run_all()
    if args.out:
        pathlib.Path(args.out).write_text(json.dumps(report, indent=2) + "\n")
    return 0 if report["kill_rate"] >= 0.90 else 1


if __name__ == "__main__":
    raise SystemExit(main())
