"""Like/comment counters.

Baseline behaviour (seeded bottleneck): every like/comment synchronously
updates the denormalised counter on the post row, so a viral post becomes a
hot-row lock contention point.  Client event ids are ignored, so a retried
request double-counts, and there is no reconciliation pass to repair drift
between the denormalised counters and the detail rows.
"""
from __future__ import annotations

import threading


class CounterService:
    def __init__(self, store, cache, config):
        self.store = store
        self.cache = cache
        self.config = config
        self._lock = threading.Lock()
        self.flush_count = 0

    def record_like(self, user_id: int, post_id: int,
                    event_id: str | None = None) -> dict:
        inserted = self.store.add_like_detail(post_id, user_id)
        self.store.increment_post_counter(post_id, like_delta=1)
        post = self.store.get_post(post_id)
        return {"post_id": post_id, "inserted": inserted,
                "like_count": post.like_count if post else 0,
                "event_id": event_id}

    def record_unlike(self, user_id: int, post_id: int,
                      event_id: str | None = None) -> dict:
        removed = self.store.remove_like_detail(post_id, user_id)
        self.store.increment_post_counter(post_id, like_delta=-1)
        post = self.store.get_post(post_id)
        return {"post_id": post_id, "removed": removed,
                "like_count": post.like_count if post else 0,
                "event_id": event_id}

    def record_comment(self, user_id: int, post_id: int, text: str,
                       event_id: str | None = None) -> dict:
        comment = self.store.add_comment_detail(
            post_id, user_id, text, event_id or "")
        self.store.increment_post_counter(post_id, comment_delta=1)
        post = self.store.get_post(post_id)
        return {"post_id": post_id, "comment_id": comment.id,
                "comment_count": post.comment_count if post else 0,
                "event_id": event_id}

    def pending_overlay(self, post_ids: list[int]) -> dict:
        return {}

    def flush(self, flush_id: str | None = None) -> dict:
        with self._lock:
            self.flush_count += 1
        return {"flushed_posts": 0, "flush_id": flush_id,
                "reconciled": 0}

    def reconcile(self, post_id: int) -> dict:
        post = self.store.get_post(post_id)
        likes, comments = self.store.detail_counts(post_id)
        return {"post_id": post_id,
                "stored_like_count": post.like_count if post else 0,
                "detail_like_count": likes,
                "stored_comment_count": post.comment_count if post else 0,
                "detail_comment_count": comments}
