"""Timeline assembly.

Baseline read path (seeded bottleneck): load every post, then for each
candidate issue separate per-post queries for the author record, the like
count, the comment count and the block relation -- the classic N+1 pattern
-- before slicing an offset page out of the fully materialised list.
"""
from __future__ import annotations

from feedsvc import pagination, visibility
from feedsvc.models import FeedItem, Page


def build_feed(store, config, viewer_id: int, limit: int,
               cursor: str | None = None, counter_overlay=None) -> Page:
    following = store.following_set(viewer_id)
    muted = store.muted_set(viewer_id)
    candidates = store.list_posts()
    items: list[FeedItem] = []
    for post in candidates:
        author = store.get_user(post.author_id)
        like_count = store.count_likes(post.id)
        comment_count = store.count_comments(post.id)
        blocked_pair = store.is_blocked_pair(viewer_id, post.author_id)
        if blocked_pair and post.author_id != viewer_id:
            continue
        blocked = {post.author_id} if blocked_pair else set()
        if not visibility.feed_eligible(viewer_id, post, following, blocked,
                                        set(), muted):
            continue
        handle = author.handle if author else f"user{post.author_id:04d}"
        items.append(FeedItem.from_post(post, handle, like_count,
                                        comment_count))
    page_items, next_cursor = pagination.paginate(items, cursor, limit)
    return Page(items=page_items, next_cursor=next_cursor)
