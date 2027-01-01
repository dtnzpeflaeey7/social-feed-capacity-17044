"""Visibility, block and mute rules for feed and post reads.

A post is visible to a viewer when it is not deleted, neither side blocks
the other, and its visibility class admits the viewer: public posts admit
everyone, followers posts admit the author and their followers, private
posts admit only the author.  Mutes hide an author from the feed but do not
revoke direct access to a public post.
"""
from __future__ import annotations

import hashlib

from feedsvc.models import Post


def can_view(viewer_id: int, post: Post, following: set[int],
             blocked_authors: set[int], authors_blocking_viewer: set[int]) -> bool:
    if post.deleted:
        return False
    if post.author_id == viewer_id:
        return True
    if post.author_id in blocked_authors:
        return False
    if post.author_id in authors_blocking_viewer:
        return False
    if post.visibility == "public":
        return True
    if post.visibility == "followers":
        return post.author_id in following
    if post.visibility == "private":
        return False
    return False


def feed_eligible(viewer_id: int, post: Post, following: set[int],
                  blocked_authors: set[int],
                  authors_blocking_viewer: set[int],
                  muted_authors: set[int]) -> bool:
    if post.author_id != viewer_id and post.author_id in muted_authors:
        return False
    return can_view(viewer_id, post, following, blocked_authors,
                    authors_blocking_viewer)


def visibility_scope(viewer_id: int, following: set[int],
                     blocked_authors: set[int]) -> str:
    """Stable fingerprint of everything that changes what a viewer may see."""
    material = ",".join(str(x) for x in sorted(following))
    blocked = ",".join(str(x) for x in sorted(blocked_authors))
    digest = hashlib.sha256(
        f"{viewer_id}|{material}|{blocked}".encode("utf-8")).hexdigest()
    return digest[:16]


def filter_visible(viewer_id: int, posts: list[Post], following: set[int],
                   blocked_authors: set[int],
                   authors_blocking_viewer: set[int],
                   muted_authors: set[int] | None = None) -> list[Post]:
    muted = muted_authors or set()
    return [post for post in posts
            if feed_eligible(viewer_id, post, following, blocked_authors,
                             authors_blocking_viewer, muted)]
