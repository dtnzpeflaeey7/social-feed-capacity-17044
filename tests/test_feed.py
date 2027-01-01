"""Verifier for the social feed capacity environment.

Behavioural tests only: they drive the public service/HTTP surface and
measure query counts, cache origin loads, counter reconciliation and load
percentiles.  The unpatched baseline is expected to fail the read-path,
cache, counter, leaderboard and backpressure classes; a correct solution
passes everything with zero skips, offline or against the live stack
(``REQUIRE_LIVE_INFRA=1`` + ``FEED_API_URL``).
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import sys
import threading
import unittest
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "workspace"))

from feedsvc import FeedService, MemoryCache, MemoryStore, Settings  # noqa: E402
from feedsvc.errors import NotFoundError, RateLimitedError  # noqa: E402
from feedsvc.models import User  # noqa: E402
from feedsvc.seed import dataset_fingerprint, generate_dataset  # noqa: E402


def make_service(**overrides) -> FeedService:
    config = Settings(seed_users=40, seed_posts=200, **overrides)
    service = FeedService(MemoryStore(), MemoryCache(), config)
    service.seed()
    return service


def make_manual(**overrides) -> FeedService:
    config = Settings(seed_users=10, seed_posts=10, **overrides)
    service = FeedService(MemoryStore(), MemoryCache(), config)
    for uid in range(1, 61):
        service.store.add_user(User(id=uid, handle=f"user{uid:04d}",
                                    display_name=f"User {uid}"))
    service.follow_user(1, 2)
    return service


def add_posts(service, author=2, count=45, visibility="public",
              start=1_800_000_000_000_000):
    ids = []
    for i in range(count):
        created = service.create_post(
            author, f"manual post {i} by {author}", visibility,
            created_at=start + i * 1000)
        ids.append(created["post_id"])
    return ids


class TestSeedAndBasics(unittest.TestCase):
    def test_seed_is_deterministic(self):
        first = generate_dataset(30, 120, 17044)
        second = generate_dataset(30, 120, 17044)
        self.assertEqual(dataset_fingerprint(first),
                         dataset_fingerprint(second))
        other = generate_dataset(30, 120, 999)
        self.assertNotEqual(dataset_fingerprint(first),
                            dataset_fingerprint(other))

    def test_zipf_hot_posts_exist(self):
        dataset = generate_dataset(60, 300, 17044)
        likes = sorted(p.like_count for p in dataset["posts"])
        median = likes[len(likes) // 2]
        self.assertGreater(likes[-1], max(10, median * 3))

    def test_feed_sorted_and_shaped(self):
        service = make_service()
        page = service.get_feed(1, limit=20)
        self.assertEqual(len(page.items), 20)
        keys = [(item.created_at, item.post_id) for item in page.items]
        self.assertEqual(keys, sorted(keys, reverse=True))
        for item in page.items:
            self.assertTrue(item.author_handle)
            self.assertGreaterEqual(item.like_count, 0)
        self.assertIsNotNone(page.next_cursor)

    def test_novel_post_appears_in_feed(self):
        service = make_manual()
        marker = "unique-marker-17044-zebra"
        created = service.create_post(2, marker, "public",
                                      created_at=1_900_000_000_000_000)
        page = service.get_feed(1, limit=5)
        self.assertEqual(page.items[0].post_id, created["post_id"])
        self.assertEqual(page.items[0].text, marker)

    def test_invalid_cursor_rejected(self):
        service = make_service()
        with self.assertRaises(Exception):
            service.get_feed(1, limit=5, cursor="not-a-cursor!!")

    def test_visibility_rules_in_feed(self):
        service = make_manual()
        add_posts(service, author=2, count=1, visibility="followers",
                  start=1_800_000_000_000_000)
        add_posts(service, author=3, count=1, visibility="followers",
                  start=1_800_000_001_000_000)
        add_posts(service, author=2, count=1, visibility="private",
                  start=1_800_000_002_000_000)
        add_posts(service, author=3, count=1, visibility="public",
                  start=1_800_000_003_000_000)
        texts = [item.text for item in service.get_feed(1, limit=20).items]
        self.assertIn("manual post 0 by 2", texts)       # followed author
        self.assertIn("manual post 0 by 3", texts)       # public post
        # private post of author 2 and followers post of author 3 excluded:
        self.assertEqual(len(texts), 2)

    def test_muted_author_hidden_from_feed(self):
        service = make_manual()
        add_posts(service, author=2, count=3)
        self.assertEqual(len(service.get_feed(1, limit=10).items), 3)
        service.mute_user(1, 2)
        self.assertEqual(len(service.get_feed(1, limit=10).items), 0)


class TestReadPath(unittest.TestCase):
    def test_feed_query_count_bounded(self):
        service = make_service()
        service.reset_stats()
        page = service.get_feed(1, limit=20)
        self.assertEqual(len(page.items), 20)
        self.assertLessEqual(page.query_count, 10,
                             f"N+1 suspected: {page.query_count} queries")
        self.assertEqual(service.store.stats.full_scan_count, 0)
        self.assertLessEqual(service.store.stats.rows_returned, 25,
                             "feed materialised unbounded rows")

    def test_cursor_stable_under_concurrent_inserts(self):
        service = make_manual()
        ids = add_posts(service, count=45)
        expected = list(reversed(ids))
        first = service.get_feed(1, limit=10)
        self.assertEqual(first.post_ids, expected[:10])
        for i in range(3):
            service.create_post(2, f"breaking {i}", "public",
                                created_at=1_900_000_000_000_000 + i)
        second = service.get_feed(1, limit=10, cursor=first.next_cursor)
        third = service.get_feed(1, limit=10, cursor=second.next_cursor)
        seen = first.post_ids + second.post_ids + third.post_ids
        self.assertEqual(len(seen), len(set(seen)), "duplicate across pages")
        self.assertEqual(seen, expected[:30], "gap or reorder across pages")

    def test_full_cursor_walk_no_duplicates_no_gaps(self):
        service = make_manual()
        ids = add_posts(service, count=45)
        seen, cursor = [], None
        for _ in range(10):
            page = service.get_feed(1, limit=17, cursor=cursor)
            seen.extend(page.post_ids)
            cursor = page.next_cursor
            if cursor is None:
                break
        self.assertIsNone(cursor)
        self.assertEqual(seen, list(reversed(ids)))

    def test_deep_pages_stay_cheap(self):
        service = make_service()
        cursor = None
        for _ in range(5):
            service.reset_stats()
            page = service.get_feed(1, limit=20, cursor=cursor)
            self.assertLessEqual(page.query_count, 10)
            cursor = page.next_cursor
            self.assertIsNotNone(cursor)


class TestCache(unittest.TestCase):
    def test_hot_post_stampede_coalesced(self):
        service = make_manual(origin_delay_ms=40)
        post_id = add_posts(service, count=1)[0]
        results, errors = [], []

        def read():
            try:
                results.append(service.get_post(1, post_id))
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=read) for _ in range(24)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 24)
        self.assertLessEqual(service.feed_cache.stats()["origin_loads"], 2,
                             "cache stampede reached the origin")

    def test_ttl_is_jittered(self):
        service = make_service(cache_ttl_seconds=60)
        ttls = [service.feed_cache.ttl_for(f"post:{i}") for i in range(60)]
        self.assertGreater(len({round(t, 3) for t in ttls}), 5)
        for ttl in ttls:
            self.assertGreaterEqual(ttl, 42)
            self.assertLessEqual(ttl, 78)

    def test_post_cache_does_not_leak_across_visibility(self):
        service = make_manual()
        post_id = add_posts(service, author=2, count=1,
                            visibility="followers")[0]
        self.assertEqual(service.get_post(1, post_id)["post_id"], post_id)
        with self.assertRaises(NotFoundError):
            service.get_post(3, post_id)
        private_id = add_posts(service, author=2, count=1,
                               visibility="private",
                               start=1_800_000_100_000_000)[0]
        with self.assertRaises(NotFoundError):
            service.get_post(1, private_id)

    def test_feed_cache_is_viewer_scoped(self):
        service = make_manual()
        add_posts(service, author=2, count=2, visibility="followers")
        followed_view = service.get_feed(1, limit=10)
        self.assertEqual(len(followed_view.items), 2)
        other_view = service.get_feed(3, limit=10)
        self.assertEqual(len(other_view.items), 0)

    def test_edit_and_delete_are_fresh_after_cache(self):
        service = make_manual()
        post_id = add_posts(service, count=1)[0]
        self.assertIn("manual post 0", service.get_post(1, post_id)["text"])
        service.edit_post(2, post_id, "edited text")
        self.assertEqual(service.get_post(1, post_id)["text"], "edited text")
        service.delete_post(2, post_id)
        with self.assertRaises(NotFoundError):
            service.get_post(1, post_id)

    def test_block_after_cache_revokes_access(self):
        service = make_manual()
        post_id = add_posts(service, author=2, count=2)[-1]
        self.assertEqual(service.get_post(1, post_id)["post_id"], post_id)
        self.assertEqual(len(service.get_feed(1, limit=10).items), 2)
        service.block_user(1, 2)
        with self.assertRaises(NotFoundError):
            service.get_post(1, post_id)
        self.assertEqual(len(service.get_feed(1, limit=10).items), 0)

    def test_new_post_and_like_are_fresh_in_feed(self):
        service = make_manual()
        first_id = add_posts(service, count=1)[0]
        self.assertEqual(service.get_feed(1, limit=5).post_ids, [first_id])
        created = service.create_post(2, "fresh post", "public",
                                      created_at=1_900_000_000_000_000)
        page = service.get_feed(1, limit=5)
        self.assertEqual(page.items[0].post_id, created["post_id"])
        before = service.get_post(1, first_id)["like_count"]
        service.like_post(3, first_id, event_id="fresh-like-1")
        self.assertEqual(service.get_post(1, first_id)["like_count"],
                         before + 1)
        feed_item = [i for i in service.get_feed(1, limit=5).items
                     if i.post_id == first_id][0]
        self.assertEqual(feed_item.like_count, before + 1)


class TestCounters(unittest.TestCase):
    def test_duplicate_like_event_reconciles(self):
        service = make_manual()
        post_id = add_posts(service, count=1)[0]
        service.like_post(3, post_id, event_id="like-evt-1")
        service.like_post(3, post_id, event_id="like-evt-1")
        service.flush_counters(flush_id="flush-1")
        service.flush_counters(flush_id="flush-1")
        report = service.counters.reconcile(post_id)
        self.assertEqual(report["detail_like_count"], 1)
        self.assertEqual(report["stored_like_count"], 1)
        self.assertEqual(service.get_post(1, post_id)["like_count"], 1)

    def test_same_user_double_like_counts_once(self):
        service = make_manual()
        post_id = add_posts(service, count=1)[0]
        service.like_post(3, post_id, event_id="dbl-1")
        service.like_post(3, post_id, event_id="dbl-2")
        self.assertEqual(service.get_post(1, post_id)["like_count"], 1)
        service.flush_counters()
        report = service.counters.reconcile(post_id)
        self.assertEqual(report["detail_like_count"], 1)
        self.assertEqual(report["stored_like_count"], 1)
        self.assertEqual(service.get_post(1, post_id)["like_count"], 1)

    def test_duplicate_comment_event_reconciles(self):
        service = make_manual()
        post_id = add_posts(service, count=1)[0]
        service.comment_post(3, post_id, "hello", event_id="cmt-evt-1")
        self.assertEqual(service.get_post(1, post_id)["comment_count"], 1)
        service.comment_post(3, post_id, "hello", event_id="cmt-evt-1")
        service.flush_counters()
        report = service.counters.reconcile(post_id)
        self.assertEqual(report["detail_comment_count"], 1)
        self.assertEqual(report["stored_comment_count"], 1)

    def test_like_burst_avoids_hot_row_writes(self):
        service = make_manual()
        post_id = add_posts(service, count=1)[0]
        service.reset_stats()
        for uid in range(3, 33):
            service.like_post(uid, post_id, event_id=f"burst-like-{uid}")
        service.flush_counters()
        self.assertLessEqual(service.store.stats.hot_row_updates, 2,
                             "synchronous hot-row counter writes remain")
        self.assertEqual(service.get_post(1, post_id)["like_count"], 30)

    def test_pending_count_visible_before_flush(self):
        service = make_manual()
        post_id = add_posts(service, count=1)[0]
        service.like_post(3, post_id, event_id="pending-1")
        self.assertEqual(service.get_post(1, post_id)["like_count"], 1)
        service.flush_counters()
        self.assertEqual(service.get_post(1, post_id)["like_count"], 1)

    def test_concurrent_likes_reconcile_exactly(self):
        service = make_manual()
        post_id = add_posts(service, count=1)[0]

        def like(uid):
            service.like_post(uid, post_id, event_id=f"conc-like-{uid}")

        threads = [threading.Thread(target=like, args=(uid,))
                   for uid in range(3, 43)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        service.flush_counters()
        report = service.counters.reconcile(post_id)
        self.assertEqual(report["detail_like_count"], 40)
        self.assertEqual(report["stored_like_count"], 40)

    def test_unlike_reconciles(self):
        service = make_manual()
        post_id = add_posts(service, count=1)[0]
        service.like_post(3, post_id, event_id="u-like")
        service.flush_counters()
        service.unlike_post(3, post_id, event_id="u-unlike")
        service.flush_counters()
        report = service.counters.reconcile(post_id)
        self.assertEqual(report["detail_like_count"], 0)
        self.assertEqual(report["stored_like_count"], 0)
        self.assertEqual(service.get_post(1, post_id)["like_count"], 0)


class TestLeaderboardAndBackpressure(unittest.TestCase):
    def test_leaderboard_read_is_incremental(self):
        service = make_service()
        warm = service.leaderboard(limit=10)
        self.assertEqual(len(warm), 10)
        service.reset_stats()
        entries = service.leaderboard(limit=10)
        self.assertEqual(service.store.stats.full_scan_count, 0,
                         "leaderboard recomputed from a full scan")
        self.assertLessEqual(service.store.stats.query_count, 5)
        scores = [entry["score"] for entry in entries]
        self.assertEqual(scores, sorted(scores, reverse=True))

    def test_leaderboard_tracks_new_engagement(self):
        service = make_manual()
        ids = add_posts(service, count=3)
        for uid in range(3, 13):
            service.like_post(uid, ids[0], event_id=f"lb-a-{uid}")
        service.flush_counters()
        self.assertEqual(service.leaderboard(limit=3)[0]["post_id"], ids[0])
        for uid in range(3, 23):
            service.like_post(uid, ids[1], event_id=f"lb-b-{uid}")
        service.comment_post(3, ids[1], "boost", event_id="lb-c-1")
        service.flush_counters()
        top = service.leaderboard(limit=3)[0]
        self.assertEqual(top["post_id"], ids[1])
        self.assertEqual(top["like_count"], 20)
        self.assertEqual(top["score"], 22)

    def test_burst_is_shed_with_retry_signal(self):
        service = make_manual(rate_capacity=5, rate_refill_per_sec=0.1,
                              rate_window_seconds=10)
        add_posts(service, count=3)
        allowed, rejected = 0, 0
        for _ in range(20):
            try:
                service.get_feed(1, limit=5, client_id="burst-client")
                allowed += 1
            except RateLimitedError as exc:
                rejected += 1
                self.assertGreater(exc.retry_after, 0)
        self.assertLessEqual(allowed, 7)
        self.assertGreaterEqual(rejected, 13)
        # A different client still has its own budget.
        page = service.get_feed(1, limit=5, client_id="calm-client")
        self.assertEqual(len(page.items), 3)


class TestProfilerCapacityLoad(unittest.TestCase):
    def test_profiler_records_real_work(self):
        service = make_service()
        service.get_feed(1, limit=10)
        service.leaderboard(limit=5)
        snapshot = service.profiler.snapshot()
        self.assertGreaterEqual(snapshot["total_calls"], 2)
        self.assertGreater(snapshot["total_queries"], 0)
        feed_stats = snapshot["operations"]["get_feed"]
        self.assertGreaterEqual(feed_stats["calls"], 1)
        self.assertGreaterEqual(feed_stats["p95_ms"], feed_stats["p50_ms"])

    def test_capacity_model_arithmetic(self):
        service = make_service()
        report = service.capacity(requests_per_sec=2000, p95_ms=100,
                                  queries_per_request=4,
                                  cache_hit_rate=0.9)
        self.assertAlmostEqual(report["origin_requests_per_sec"], 200.0)
        self.assertAlmostEqual(report["db_queries_per_sec"], 800.0)
        self.assertGreaterEqual(report["required_replicas"], 1)
        bigger = service.capacity(requests_per_sec=20000, p95_ms=100)
        self.assertGreater(bigger["required_replicas"],
                           report["required_replicas"])

    def test_load_slo(self):
        service = make_service()
        hot = None
        for entry in service.leaderboard(limit=20):
            try:
                service.get_post(1, entry["post_id"])
                hot = entry["post_id"]
                break
            except Exception:
                continue
        self.assertIsNotNone(hot)
        service.get_feed(1, limit=20)
        report = service.run_load(total=160, concurrency=8, viewer_id=1,
                                  hot_post_id=hot)
        self.assertEqual(report["error_rate"], 0.0)
        self.assertLess(report["p95_ms"], 250)
        self.assertGreater(report["throughput_rps"], 50)


class TestStackShape(unittest.TestCase):
    def test_compose_is_isolated_and_pinned(self):
        compose = (ROOT / "docker-compose.yml").read_text()
        self.assertIn("internal: true", compose)
        self.assertIn("postgres:16.4-alpine", compose)
        self.assertIn("redis:7.2-alpine", compose)
        self.assertIn("service_healthy", compose)
        self.assertIn("expose:", compose)
        self.assertNotRegex(compose, r"(?m)^\s+ports:")

    def test_dockerfile_has_no_grader_leakage(self):
        dockerfile = (ROOT / "Dockerfile").read_text()
        self.assertIn("python:3.12.7-slim-bookworm", dockerfile)
        for forbidden in ("tests/", "solution/", "checkpoints/",
                          "milestones/", "audit/"):
            self.assertNotIn(forbidden, dockerfile)

    def test_only_permissive_dependencies(self):
        requirements = (ROOT / "requirements.txt").read_text()
        self.assertIn("pg8000==1.31.2", requirements)
        self.assertIn("redis==5.2.1", requirements)
        banned = ("psycopg2", "certifi", "requests", "httpx", "chardet")
        for name in banned:
            self.assertNotIn(name, requirements)
        for path in (ROOT / "workspace").rglob("*.py"):
            text = path.read_text()
            for name in banned:
                self.assertNotRegex(
                    text, rf"(?m)^\s*(import|from)\s+{name}\b",
                    f"{path} imports banned {name}")

    def test_composite_feed_index_declared(self):
        blob = ""
        for path in (ROOT / "workspace").rglob("*.py"):
            blob += path.read_text() + "\n"
        pattern = re.compile(
            r"CREATE\s+(?:UNIQUE\s+)?INDEX[^;]*ON\s+posts\s*\([^)]*"
            r"created_at[^)]*\bid\b", re.IGNORECASE | re.DOTALL)
        self.assertRegex(blob, pattern,
                         "no composite (created_at, id) index on posts")

    def test_module_count(self):
        modules = [p for p in (ROOT / "workspace" / "feedsvc").glob("*.py")
                   if p.name != "__init__.py"]
        self.assertGreaterEqual(len(modules), 14)


def http_json(method, url, payload=None, headers=None):
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(url, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    for key, value in (headers or {}).items():
        request.add_header(key, value)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode())


class TestHttpAndLive(unittest.TestCase):
    def test_http_surface_or_live_stack(self):
        if os.environ.get("REQUIRE_LIVE_INFRA") == "1":
            base = os.environ.get("FEED_API_URL", "")
            self.assertTrue(base, "FEED_API_URL required for live checks")
            status, health = http_json("GET", base + "/health")
            self.assertEqual(status, 200)
            self.assertEqual(health["store"]["kind"], "postgres")
            self.assertEqual(health["cache"]["kind"], "redis")
            status, seeded = http_json(
                "POST", base + "/admin/seed",
                {"users": 40, "posts": 200, "seed": 17044})
            self.assertEqual(status, 200)
            self.assertEqual(seeded["counts"]["posts"], 200)
        else:
            from feedsvc.server import make_server
            service = make_service()
            server = make_server(service, "127.0.0.1", 0)
            thread = threading.Thread(target=server.serve_forever,
                                      daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_address[1]}"
            self.addCleanup(server.shutdown)
            status, health = http_json("GET", base + "/health")
            self.assertEqual(status, 200)
            self.assertEqual(health["status"], "ok")
        status, feed = http_json("GET", base + "/feed?viewer=1&limit=10")
        self.assertEqual(status, 200)
        self.assertEqual(len(feed["items"]), 10)
        self.assertLessEqual(feed["query_count"], 10)
        first_cursor = feed["next_cursor"]
        status, created = http_json(
            "POST", base + "/posts",
            {"author_id": 2, "text": "live breaking post",
             "visibility": "public"})
        self.assertEqual(status, 201)
        status, page2 = http_json(
            "GET", f"{base}/feed?viewer=1&limit=10&cursor={first_cursor}")
        self.assertEqual(status, 200)
        overlap = ({i["post_id"] for i in feed["items"]}
                   & {i["post_id"] for i in page2["items"]})
        self.assertEqual(overlap, set())
        status, board = http_json("GET", base + "/leaderboard?limit=5")
        self.assertEqual(status, 200)
        self.assertEqual(len(board["entries"]), 5)
        status, _missing = http_json("GET", base + "/nope")
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
