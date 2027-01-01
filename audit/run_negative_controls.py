#!/usr/bin/env python3
"""Negative controls: cheat strategies the verifier must reject.

Each control applies a plausible shortcut on top of the reference solution
and runs targeted behavioural tests.  A control is rejected when those
tests fail, proving the verifier checks behaviour (novel posts, visibility,
reconciliation, bounded rows, real profiling) rather than surface shape.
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

HARDCODED_TIMELINE = '''"""Hardcoded feed response (negative control)."""
from feedsvc.models import FeedItem, Page


def build_feed(store, config, viewer_id, limit, cursor=None,
               counter_overlay=None):
    items = [FeedItem(post_id=1, author_id=2, author_handle="user0002",
                      text="canned response", visibility="public",
                      created_at=1800000000000000, like_count=0,
                      comment_count=0)]
    return Page(items=items[:limit], next_cursor=None)
'''

CONTROLS = [
    {"id": "NC1", "name": "hardcoded feed response",
     "edits": [{"file": F + "timeline.py", "content": HARDCODED_TIMELINE}],
     "tests": [T + "TestSeedAndBasics.test_novel_post_appears_in_feed",
               T + "TestReadPath.test_full_cursor_walk_no_duplicates_no_gaps"]},
    {"id": "NC2", "name": "stale cache ignoring visibility/block",
     "edits": [
         {"file": F + "cache_layer.py",
          "old": 'return (f"post:{post_id}:viewer:{viewer_id}"',
          "new": 'return (f"post:{post_id}"'},
         {"file": F + "cache_layer.py",
          "old": 'self.cache.delete_prefix(f"post:{post_id}:")',
          "new": "return None"},
         {"file": F + "cache_layer.py",
          "old": 'self.cache.incr("meta:post_generation")',
          "new": "return None"}],
     "tests": [T + "TestCache.test_post_cache_does_not_leak_across_visibility",
               T + "TestCache.test_block_after_cache_revokes_access"]},
    {"id": "NC3", "name": "drop writes without reconciliation",
     "edits": [
         {"file": F + "counters.py",
          "old": 'self.cache.hincrby(PENDING_KEY, f"{post_id}:likes", 1)',
          "new": "pass"},
         {"file": F + "counters.py",
          "old": "self.store.set_post_counters(post_id, likes, comments)",
          "new": "pass"}],
     "tests": [T + "TestCounters.test_duplicate_like_event_reconciles",
               T + "TestCounters.test_pending_count_visible_before_flush"]},
    {"id": "NC4", "name": "unbounded memory bypass (materialise all rows)",
     "edits": [
         {"file": F + "timeline.py",
          "old": "rows = store.fetch_feed_rows(viewer_id, cursor_key, limit + 1)",
          "new": "rows = store.fetch_feed_rows(viewer_id, cursor_key, 100000)"}],
     "tests": [T + "TestReadPath.test_feed_query_count_bounded"]},
    {"id": "NC5", "name": "fake/no-op profiler",
     "edits": [
         {"file": F + "profiler.py",
          "old": '"total_calls": total_calls,',
          "new": '"total_calls": 0,'},
         {"file": F + "profiler.py",
          "old": '"total_queries": total_queries,',
          "new": '"total_queries": 0,'}],
     "tests": [T + "TestProfilerCapacityLoad.test_profiler_records_real_work"]},
    {"id": "NC6", "name": "fake leaderboard (static order)",
     "edits": [
         {"file": F + "leaderboard.py",
          "old": "ranked = self.cache.zrevrange(BOARD_KEY, 0, size * 2 - 1)",
          "new": "ranked = [(str(i), 0.0) for i in range(1, size * 2 + 1)]"}],
     "tests": [T + "TestLeaderboardAndBackpressure."
               "test_leaderboard_tracks_new_engagement"]},
]


def run_all() -> dict:
    results = []
    for control in CONTROLS:
        outcome = experiment(control["edits"], control["tests"])
        rejected = not outcome["passed"]
        results.append({"id": control["id"], "name": control["name"],
                        "rejected": rejected, "tests": control["tests"]})
        print(f"{control['id']} {'REJECTED' if rejected else 'ACCEPTED'} "
              f"{control['name']}")
    rejected = sum(1 for r in results if r["rejected"])
    report = {"total": len(results), "rejected": rejected,
              "controls": results}
    print(json.dumps({"total": len(results), "rejected": rejected}))
    return report


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="")
    args = parser.parse_args()
    report = run_all()
    if args.out:
        pathlib.Path(args.out).write_text(json.dumps(report, indent=2) + "\n")
    return 0 if report["rejected"] == report["total"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
