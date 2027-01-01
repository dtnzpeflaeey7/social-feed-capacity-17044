"""Trending leaderboard.

Baseline behaviour (seeded bottleneck): every leaderboard read recomputes
the ranking from scratch by scanning all posts and sorting in process, so
read cost grows linearly with corpus size and there is no incremental
structure to serve hot reads.
"""
from __future__ import annotations

from feedsvc.models import engagement_score


class LeaderboardService:
    def __init__(self, store, cache, config):
        self.store = store
        self.cache = cache
        self.config = config
        self.rebuild_count = 0

    def rebuild(self) -> int:
        self.rebuild_count += 1
        return 0

    def record_post(self, post) -> None:
        return None

    def record_like(self, post_id: int, delta: int = 1) -> None:
        return None

    def record_comment(self, post_id: int, delta: int = 1) -> None:
        return None

    def top(self, limit: int | None = None) -> list[dict]:
        size = limit or self.config.leaderboard_size
        posts = self.store.list_posts()
        ranked = sorted(
            posts,
            key=lambda p: (engagement_score(p.like_count, p.comment_count),
                           p.id),
            reverse=True)
        entries = []
        for rank, post in enumerate(ranked[:size], start=1):
            author = self.store.get_user(post.author_id)
            entries.append({
                "rank": rank,
                "post_id": post.id,
                "author_id": post.author_id,
                "author_handle": author.handle if author else "",
                "score": engagement_score(post.like_count,
                                          post.comment_count),
                "like_count": post.like_count,
                "comment_count": post.comment_count,
            })
        return entries
