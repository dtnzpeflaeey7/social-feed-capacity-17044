"""Feed service orchestration.

Wires the store, cache, timeline, counters, leaderboard, rate limiter and
profiler into the operations the HTTP layer and verifier exercise.  Every
mutation path notifies the cache and leaderboard so freshness, visibility
and ranking stay consistent with the write that caused them.
"""
from __future__ import annotations

from feedsvc import capacity as capacity_mod
from feedsvc import diagnostics, loadgen, seed as seed_mod, timeline, visibility
from feedsvc.cache_layer import FeedCache
from feedsvc.config import Settings
from feedsvc.counters import CounterService
from feedsvc.errors import ForbiddenError, NotFoundError, ValidationError
from feedsvc.leaderboard import LeaderboardService
from feedsvc.models import VISIBILITIES, FeedItem, Page
from feedsvc.profiler import Profiler
from feedsvc.ratelimit import RateLimiter


class FeedService:
    def __init__(self, store, cache, config: Settings | None = None):
        self.store = store
        self.cache = cache
        self.config = (config or Settings()).validate()
        self.profiler = Profiler()
        self.feed_cache = FeedCache(cache, self.config)
        self.counters = CounterService(store, cache, self.config)
        self.leaderboard_svc = LeaderboardService(store, cache, self.config)
        self.rate_limiter = RateLimiter(self.config, cache)

    # -- setup ---------------------------------------------------------
    def seed(self, n_users: int | None = None, n_posts: int | None = None,
             seed_value: int | None = None) -> dict:
        dataset = seed_mod.generate_dataset(
            n_users or self.config.seed_users,
            n_posts or self.config.seed_posts,
            self.config.seed_value if seed_value is None else seed_value)
        counts = self.store.load_dataset(dataset)
        self.cache.delete_prefix("post:")
        self.cache.delete_prefix("feed:")
        self.leaderboard_svc.rebuild()
        return {"counts": counts,
                "fingerprint": seed_mod.dataset_fingerprint(dataset),
                "hot_post_id": seed_mod.hot_post_id(dataset)}

    # -- reads ---------------------------------------------------------
    def get_feed(self, viewer_id: int, limit: int | None = None,
                 cursor: str | None = None,
                 client_id: str | None = None) -> Page:
        self.rate_limiter.check(client_id)
        page_size = self.config.clamp_limit(limit)
        start_queries = self.store.query_count
        with self.profiler.measure("get_feed", self.store):
            cached = self.feed_cache.get_feed(
                viewer_id, page_size, cursor,
                lambda: self._build_feed(viewer_id, page_size, cursor))
        page = Page(items=[FeedItem(**item) if isinstance(item, dict) else item
                           for item in cached["items"]],
                    next_cursor=cached["next_cursor"])
        page.query_count = max(0, self.store.query_count - start_queries)
        return page

    def _build_feed(self, viewer_id: int, limit: int,
                    cursor: str | None) -> dict:
        page = timeline.build_feed(
            self.store, self.config, viewer_id, limit, cursor,
            counter_overlay=self.counters.pending_overlay)
        return {"items": [item.to_dict() for item in page.items],
                "next_cursor": page.next_cursor}

    def get_post(self, viewer_id: int, post_id: int,
                 client_id: str | None = None) -> dict:
        self.rate_limiter.check(client_id)
        with self.profiler.measure("get_post", self.store):
            result = self.feed_cache.get_post(
                viewer_id, post_id,
                lambda: self._load_post(viewer_id, post_id))
        if result is None:
            raise NotFoundError(f"post {post_id} not visible")
        return result

    def _load_post(self, viewer_id: int, post_id: int) -> dict | None:
        post = self.store.get_post(post_id, count_origin=True)
        if post is None or post.deleted:
            return None
        following = self.store.following_set(viewer_id)
        blocked = self.store.blocked_set(viewer_id)
        blocking = self.store.blocking_viewer_set(viewer_id)
        if not visibility.can_view(viewer_id, post, following, blocked,
                                   blocking):
            return None
        author = self.store.get_user(post.author_id)
        overlay = self.counters.pending_overlay([post_id]).get(post_id, {})
        item = FeedItem.from_post(
            post, author.handle if author else "",
            like_count=post.like_count + overlay.get("likes", 0),
            comment_count=post.comment_count + overlay.get("comments", 0))
        return item.to_dict()

    def leaderboard(self, limit: int | None = None,
                    client_id: str | None = None) -> list[dict]:
        self.rate_limiter.check(client_id)
        with self.profiler.measure("leaderboard", self.store):
            return self.leaderboard_svc.top(limit)

    # -- writes --------------------------------------------------------
    def create_post(self, author_id: int, text: str,
                    visibility_name: str = "public",
                    created_at: int | None = None) -> dict:
        if visibility_name not in VISIBILITIES:
            raise ValidationError(f"unknown visibility {visibility_name}")
        if not text or not str(text).strip():
            raise ValidationError("text must not be empty")
        if self.store.get_user(author_id) is None:
            raise NotFoundError(f"user {author_id} not found")
        with self.profiler.measure("create_post", self.store):
            post = self.store.create_post(author_id, str(text),
                                          visibility_name, created_at)
        self.leaderboard_svc.record_post(post)
        self.feed_cache.bump_feed_version()
        author = self.store.get_user(author_id)
        return FeedItem.from_post(
            post, author.handle if author else "").to_dict()

    def edit_post(self, author_id: int, post_id: int, text: str) -> dict:
        post = self.store.get_post(post_id)
        if post is None or post.deleted:
            raise NotFoundError(f"post {post_id} not found")
        if post.author_id != author_id:
            raise ForbiddenError("only the author may edit")
        updated = self.store.update_post_text(post_id, str(text))
        self.feed_cache.invalidate_post(post_id)
        self.feed_cache.bump_feed_version()
        author = self.store.get_user(author_id)
        return FeedItem.from_post(
            updated, author.handle if author else "").to_dict()

    def delete_post(self, author_id: int, post_id: int) -> dict:
        post = self.store.get_post(post_id)
        if post is None or post.deleted:
            raise NotFoundError(f"post {post_id} not found")
        if post.author_id != author_id:
            raise ForbiddenError("only the author may delete")
        self.store.soft_delete_post(post_id)
        self.feed_cache.invalidate_post(post_id)
        self.feed_cache.bump_feed_version()
        return {"post_id": post_id, "deleted": True}

    def like_post(self, user_id: int, post_id: int,
                  event_id: str | None = None) -> dict:
        self._require_visible(user_id, post_id)
        with self.profiler.measure("like_post", self.store):
            result = self.counters.record_like(user_id, post_id, event_id)
        if result.get("inserted"):
            self.leaderboard_svc.record_like(post_id, 1)
        self.feed_cache.invalidate_post(post_id)
        self.feed_cache.bump_feed_version()
        return result

    def unlike_post(self, user_id: int, post_id: int,
                    event_id: str | None = None) -> dict:
        self._require_visible(user_id, post_id)
        result = self.counters.record_unlike(user_id, post_id, event_id)
        if result.get("removed"):
            self.leaderboard_svc.record_like(post_id, -1)
        self.feed_cache.invalidate_post(post_id)
        self.feed_cache.bump_feed_version()
        return result

    def comment_post(self, user_id: int, post_id: int, text: str,
                     event_id: str | None = None) -> dict:
        self._require_visible(user_id, post_id)
        if not text or not str(text).strip():
            raise ValidationError("comment text must not be empty")
        with self.profiler.measure("comment_post", self.store):
            result = self.counters.record_comment(user_id, post_id,
                                                  str(text), event_id)
        if result.get("comment_id"):
            self.leaderboard_svc.record_comment(post_id, 1)
        self.feed_cache.invalidate_post(post_id)
        self.feed_cache.bump_feed_version()
        return result

    def block_user(self, user_id: int, blocked_id: int) -> dict:
        self.store.add_block(user_id, blocked_id)
        self.feed_cache.bump_feed_version()
        self.feed_cache.invalidate_all_posts()
        return {"blocker_id": user_id, "blocked_id": blocked_id}

    def mute_user(self, user_id: int, muted_id: int) -> dict:
        self.store.add_mute(user_id, muted_id)
        self.feed_cache.bump_feed_version()
        return {"muter_id": user_id, "muted_id": muted_id}

    def follow_user(self, user_id: int, followee_id: int) -> dict:
        self.store.add_follow(user_id, followee_id)
        self.feed_cache.bump_feed_version()
        return {"follower_id": user_id, "followee_id": followee_id}

    def flush_counters(self, flush_id: str | None = None) -> dict:
        with self.profiler.measure("flush_counters", self.store):
            result = self.counters.flush(flush_id)
        self.feed_cache.bump_feed_version()
        return result

    def _require_visible(self, viewer_id: int, post_id: int) -> None:
        post = self.store.get_post(post_id)
        if post is None or post.deleted:
            raise NotFoundError(f"post {post_id} not found")
        following = self.store.following_set(viewer_id)
        blocked = self.store.blocked_set(viewer_id)
        blocking = self.store.blocking_viewer_set(viewer_id)
        if not visibility.can_view(viewer_id, post, following, blocked,
                                   blocking):
            raise ForbiddenError(f"post {post_id} not visible")

    # -- reporting -----------------------------------------------------
    def health(self) -> dict:
        return diagnostics.health_report(self)

    def metrics(self) -> dict:
        return diagnostics.metrics_report(self)

    def capacity(self, **kwargs) -> dict:
        return capacity_mod.capacity_report(**kwargs)

    def run_load(self, **kwargs) -> dict:
        return loadgen.run_load(self, **kwargs)

    def reset_stats(self) -> None:
        self.store.reset_stats()
        self.profiler.reset()
