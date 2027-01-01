"""PostgreSQL schema for the feed service.

The baseline schema carries only primary keys and single-column foreign-key
indexes.  Feed reads therefore sort and filter without a composite index
that matches the ``(created_at, id)`` ordering plus visibility predicates.
"""
from __future__ import annotations

TABLE_DDL = [
    """
    CREATE TABLE IF NOT EXISTS users (
        id BIGINT PRIMARY KEY,
        handle TEXT NOT NULL UNIQUE,
        display_name TEXT NOT NULL,
        created_at BIGINT NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS follows (
        follower_id BIGINT NOT NULL REFERENCES users(id),
        followee_id BIGINT NOT NULL REFERENCES users(id),
        PRIMARY KEY (follower_id, followee_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS blocks (
        blocker_id BIGINT NOT NULL REFERENCES users(id),
        blocked_id BIGINT NOT NULL REFERENCES users(id),
        PRIMARY KEY (blocker_id, blocked_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS mutes (
        muter_id BIGINT NOT NULL REFERENCES users(id),
        muted_id BIGINT NOT NULL REFERENCES users(id),
        PRIMARY KEY (muter_id, muted_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS posts (
        id BIGINT PRIMARY KEY,
        author_id BIGINT NOT NULL REFERENCES users(id),
        text TEXT NOT NULL,
        visibility TEXT NOT NULL DEFAULT 'public',
        created_at BIGINT NOT NULL,
        like_count BIGINT NOT NULL DEFAULT 0,
        comment_count BIGINT NOT NULL DEFAULT 0,
        deleted BOOLEAN NOT NULL DEFAULT FALSE,
        version BIGINT NOT NULL DEFAULT 1
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS likes (
        post_id BIGINT NOT NULL REFERENCES posts(id),
        user_id BIGINT NOT NULL REFERENCES users(id),
        PRIMARY KEY (post_id, user_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS comments (
        id BIGINT PRIMARY KEY,
        post_id BIGINT NOT NULL REFERENCES posts(id),
        author_id BIGINT NOT NULL REFERENCES users(id),
        text TEXT NOT NULL,
        created_at BIGINT NOT NULL DEFAULT 0,
        event_id TEXT NOT NULL DEFAULT ''
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_posts_author ON posts (author_id)",
    "CREATE INDEX IF NOT EXISTS idx_likes_user ON likes (user_id)",
    "CREATE INDEX IF NOT EXISTS idx_comments_post ON comments (post_id)",
]

# Indexes the optimized read path relies on.  The baseline does not create
# them; they are named here so migrations and audits share one vocabulary.
COMPOSITE_INDEX_DDL: list[str] = []

SEQUENCES_DDL = [
    "CREATE SEQUENCE IF NOT EXISTS posts_id_seq START WITH 1000000",
    "CREATE SEQUENCE IF NOT EXISTS comments_id_seq START WITH 1000000",
]


def all_ddl() -> list[str]:
    return list(TABLE_DDL) + list(COMPOSITE_INDEX_DDL) + list(SEQUENCES_DDL)
