"""Persistence layer: in-memory store for offline work, PostgreSQL in the
live stack.

Both stores expose the same primitives and count every query they issue, so
the profiler and verifier can measure N+1 behaviour and full scans
identically offline and against real PostgreSQL (via the permissively
licensed ``pg8000`` driver).  Detail rows (``likes``/``comments``) are the
source of truth for counters; ``posts.like_count`` is a denormalised copy
that must be reconciled against them.
"""
from __future__ import annotations

import copy
import threading
import time
from urllib.parse import urlparse

from feedsvc import schema as schema_mod
from feedsvc.models import Comment, Post, User


class StoreStats:
    def __init__(self):
        self.query_count = 0
        self.full_scan_count = 0
        self.hot_row_updates = 0
        self.origin_loads = 0
        self.rows_returned = 0
        self._lock = threading.Lock()

    def bump_query(self, n: int = 1) -> None:
        with self._lock:
            self.query_count += n

    def bump_scan(self) -> None:
        with self._lock:
            self.full_scan_count += 1

    def bump_hot_row(self) -> None:
        with self._lock:
            self.hot_row_updates += 1

    def bump_origin(self) -> None:
        with self._lock:
            self.origin_loads += 1

    def reset(self) -> None:
        with self._lock:
            self.query_count = 0
            self.full_scan_count = 0
            self.hot_row_updates = 0
            self.origin_loads = 0
            self.rows_returned = 0

    def to_dict(self) -> dict:
        return {
            "query_count": self.query_count,
            "full_scan_count": self.full_scan_count,
            "hot_row_updates": self.hot_row_updates,
            "origin_loads": self.origin_loads,
            "rows_returned": self.rows_returned,
        }


class MemoryStore:
    """Thread-safe in-memory store with identical semantics to PostgreSQL."""

    kind = "memory"

    def __init__(self):
        self.stats = StoreStats()
        self._lock = threading.RLock()
        self.users: dict[int, User] = {}
        self.follows: set[tuple[int, int]] = set()
        self.blocks: set[tuple[int, int]] = set()
        self.mutes: set[tuple[int, int]] = set()
        self.posts: dict[int, Post] = {}
        self.likes: set[tuple[int, int]] = set()
        self.comments: dict[int, Comment] = {}
        self._next_post_id = 1
        self._next_comment_id = 1
        self._clock = 1_700_000_000_000_000

    @property
    def query_count(self) -> int:
        return self.stats.query_count

    def reset_stats(self) -> None:
        self.stats.reset()

    def next_timestamp(self) -> int:
        with self._lock:
            self._clock += 1_000_000
            return self._clock

    def clear(self) -> None:
        with self._lock:
            self.users.clear()
            self.follows.clear()
            self.blocks.clear()
            self.mutes.clear()
            self.posts.clear()
            self.likes.clear()
            self.comments.clear()
            self._next_post_id = 1
            self._next_comment_id = 1

    def load_dataset(self, dataset: dict) -> dict:
        with self._lock:
            self.clear()
            for user in dataset["users"]:
                self.users[user.id] = copy.deepcopy(user)
            self.follows = set(dataset["follows"])
            self.blocks = set(dataset["blocks"])
            self.mutes = set(dataset["mutes"])
            for post in dataset["posts"]:
                self.posts[post.id] = copy.deepcopy(post)
                self._clock = max(self._clock, post.created_at)
            self.likes = set(dataset["likes"])
            for comment in dataset["comments"]:
                self.comments[comment.id] = copy.deepcopy(comment)
            self._next_post_id = max(self.posts, default=0) + 1
            self._next_comment_id = max(self.comments, default=0) + 1
            self.stats.bump_query()
            return self.counts()

    def counts(self) -> dict:
        with self._lock:
            return {
                "users": len(self.users),
                "posts": len([p for p in self.posts.values() if not p.deleted]),
                "likes": len(self.likes),
                "comments": len(self.comments),
                "follows": len(self.follows),
            }

    def count_posts(self) -> int:
        self.stats.bump_query()
        with self._lock:
            return len(self.posts)

    def get_user(self, user_id: int) -> User | None:
        self.stats.bump_query()
        with self._lock:
            user = self.users.get(int(user_id))
            return copy.deepcopy(user) if user else None

    def add_user(self, user: User) -> User:
        self.stats.bump_query()
        with self._lock:
            self.users[user.id] = copy.deepcopy(user)
            return copy.deepcopy(user)

    def following_set(self, viewer_id: int) -> set[int]:
        self.stats.bump_query()
        with self._lock:
            return {b for (a, b) in self.follows if a == viewer_id}

    def is_following(self, viewer_id: int, author_id: int) -> bool:
        self.stats.bump_query()
        with self._lock:
            return (viewer_id, author_id) in self.follows

    def add_follow(self, viewer_id: int, author_id: int) -> None:
        self.stats.bump_query()
        with self._lock:
            self.follows.add((int(viewer_id), int(author_id)))

    def blocked_set(self, viewer_id: int) -> set[int]:
        self.stats.bump_query()
        with self._lock:
            return {b for (a, b) in self.blocks if a == viewer_id}

    def blocking_viewer_set(self, viewer_id: int) -> set[int]:
        self.stats.bump_query()
        with self._lock:
            return {a for (a, b) in self.blocks if b == viewer_id}

    def is_blocked_pair(self, viewer_id: int, author_id: int) -> bool:
        self.stats.bump_query()
        with self._lock:
            return ((viewer_id, author_id) in self.blocks
                    or (author_id, viewer_id) in self.blocks)

    def add_block(self, blocker_id: int, blocked_id: int) -> None:
        self.stats.bump_query()
        with self._lock:
            self.blocks.add((int(blocker_id), int(blocked_id)))

    def muted_set(self, viewer_id: int) -> set[int]:
        self.stats.bump_query()
        with self._lock:
            return {b for (a, b) in self.mutes if a == viewer_id}

    def add_mute(self, muter_id: int, muted_id: int) -> None:
        self.stats.bump_query()
        with self._lock:
            self.mutes.add((int(muter_id), int(muted_id)))

    def create_post(self, author_id: int, text: str, visibility: str,
                    created_at: int | None = None) -> Post:
        self.stats.bump_query()
        with self._lock:
            post = Post(
                id=self._next_post_id,
                author_id=int(author_id),
                text=text,
                visibility=visibility,
                created_at=created_at if created_at is not None
                else self.next_timestamp(),
            )
            self._next_post_id += 1
            self.posts[post.id] = post
            return copy.deepcopy(post)

    def get_post(self, post_id: int, count_origin: bool = False) -> Post | None:
        self.stats.bump_query()
        if count_origin:
            self.stats.bump_origin()
        with self._lock:
            post = self.posts.get(int(post_id))
            return copy.deepcopy(post) if post else None

    def list_posts(self) -> list[Post]:
        """Every non-deleted post, newest first (a full scan)."""
        self.stats.bump_query()
        self.stats.bump_scan()
        with self._lock:
            posts = [copy.deepcopy(p) for p in self.posts.values()
                     if not p.deleted]
        posts.sort(key=lambda p: (p.created_at, p.id), reverse=True)
        self.stats.rows_returned += len(posts)
        return posts

    def update_post_text(self, post_id: int, text: str) -> Post | None:
        self.stats.bump_query()
        with self._lock:
            post = self.posts.get(int(post_id))
            if post is None:
                return None
            post.text = text
            post.version += 1
            return copy.deepcopy(post)

    def soft_delete_post(self, post_id: int) -> bool:
        self.stats.bump_query()
        with self._lock:
            post = self.posts.get(int(post_id))
            if post is None:
                return False
            post.deleted = True
            post.version += 1
            return True

    def count_likes(self, post_id: int) -> int:
        self.stats.bump_query()
        with self._lock:
            return sum(1 for (pid, _u) in self.likes if pid == post_id)

    def count_comments(self, post_id: int) -> int:
        self.stats.bump_query()
        with self._lock:
            return sum(1 for c in self.comments.values()
                       if c.post_id == post_id)

    def detail_counts(self, post_id: int) -> tuple[int, int]:
        self.stats.bump_query()
        with self._lock:
            likes = sum(1 for (pid, _u) in self.likes if pid == post_id)
            comments = sum(1 for c in self.comments.values()
                           if c.post_id == post_id)
            return likes, comments

    def add_like_detail(self, post_id: int, user_id: int) -> bool:
        self.stats.bump_query()
        with self._lock:
            key = (int(post_id), int(user_id))
            if key in self.likes:
                return False
            self.likes.add(key)
            return True

    def remove_like_detail(self, post_id: int, user_id: int) -> bool:
        self.stats.bump_query()
        with self._lock:
            key = (int(post_id), int(user_id))
            if key not in self.likes:
                return False
            self.likes.discard(key)
            return True

    def add_comment_detail(self, post_id: int, author_id: int, text: str,
                           event_id: str = "") -> Comment:
        self.stats.bump_query()
        with self._lock:
            comment = Comment(
                id=self._next_comment_id,
                post_id=int(post_id),
                author_id=int(author_id),
                text=text,
                created_at=self.next_timestamp(),
                event_id=event_id,
            )
            self._next_comment_id += 1
            self.comments[comment.id] = comment
            return copy.deepcopy(comment)

    def set_post_counters(self, post_id: int, like_count: int,
                          comment_count: int) -> None:
        """Synchronous hot-row counter write (write amplification point)."""
        self.stats.bump_query()
        self.stats.bump_hot_row()
        with self._lock:
            post = self.posts.get(int(post_id))
            if post is not None:
                post.like_count = int(like_count)
                post.comment_count = int(comment_count)

    def increment_post_counter(self, post_id: int, like_delta: int = 0,
                               comment_delta: int = 0) -> None:
        self.stats.bump_query()
        self.stats.bump_hot_row()
        with self._lock:
            post = self.posts.get(int(post_id))
            if post is not None:
                post.like_count += int(like_delta)
                post.comment_count += int(comment_delta)

    def ping(self) -> bool:
        return True


class PostgresStore:
    """PostgreSQL-backed store using the BSD-licensed pg8000 driver."""

    kind = "postgres"

    def __init__(self, database_url: str):
        import pg8000.native  # deferred: only needed in the live stack

        parsed = urlparse(database_url)
        self._conn = pg8000.native.Connection(
            user=parsed.username or "feed",
            password=parsed.password or "",
            host=parsed.hostname or "db",
            port=parsed.port or 5432,
            database=(parsed.path or "/feed").lstrip("/"),
        )
        self.stats = StoreStats()
        self._lock = threading.RLock()
        self._clock = 1_700_000_000_000_000

    @property
    def query_count(self) -> int:
        return self.stats.query_count

    def reset_stats(self) -> None:
        self.stats.reset()

    def _run(self, sql: str, **params):
        self.stats.bump_query()
        with self._lock:
            return self._conn.run(sql, **params)

    def init_schema(self) -> None:
        for ddl in schema_mod.all_ddl():
            self._run(ddl)

    def next_timestamp(self) -> int:
        with self._lock:
            self._clock = max(self._clock + 1_000_000,
                              int(time.time() * 1_000_000))
            return self._clock

    def clear(self) -> None:
        for table in ("comments", "likes", "posts", "mutes", "blocks",
                      "follows", "users"):
            self._run(f"DELETE FROM {table}")

    def load_dataset(self, dataset: dict) -> dict:
        self.init_schema()
        self.clear()
        for user in dataset["users"]:
            self._run(
                "INSERT INTO users (id, handle, display_name, created_at) "
                "VALUES (:id, :handle, :name, :created)",
                id=user.id, handle=user.handle, name=user.display_name,
                created=user.created_at)
        for a, b in dataset["follows"]:
            self._run("INSERT INTO follows VALUES (:a, :b) "
                      "ON CONFLICT DO NOTHING", a=a, b=b)
        for a, b in dataset["blocks"]:
            self._run("INSERT INTO blocks VALUES (:a, :b) "
                      "ON CONFLICT DO NOTHING", a=a, b=b)
        for a, b in dataset["mutes"]:
            self._run("INSERT INTO mutes VALUES (:a, :b) "
                      "ON CONFLICT DO NOTHING", a=a, b=b)
        for post in dataset["posts"]:
            self._run(
                "INSERT INTO posts (id, author_id, text, visibility, "
                "created_at, like_count, comment_count, deleted, version) "
                "VALUES (:id, :author, :text, :vis, :created, :likes, "
                ":comments, FALSE, 1)",
                id=post.id, author=post.author_id, text=post.text,
                vis=post.visibility, created=post.created_at,
                likes=post.like_count, comments=post.comment_count)
            self._clock = max(self._clock, post.created_at)
        for post_id, user_id in dataset["likes"]:
            self._run("INSERT INTO likes VALUES (:p, :u) "
                      "ON CONFLICT DO NOTHING", p=post_id, u=user_id)
        for comment in dataset["comments"]:
            self._run(
                "INSERT INTO comments (id, post_id, author_id, text, "
                "created_at, event_id) VALUES (:id, :p, :a, :text, "
                ":created, :event)",
                id=comment.id, p=comment.post_id, a=comment.author_id,
                text=comment.text, created=comment.created_at,
                event=comment.event_id)
        return self.counts()

    def counts(self) -> dict:
        rows = self._run(
            "SELECT (SELECT COUNT(*) FROM users), "
            "(SELECT COUNT(*) FROM posts WHERE NOT deleted), "
            "(SELECT COUNT(*) FROM likes), "
            "(SELECT COUNT(*) FROM comments), "
            "(SELECT COUNT(*) FROM follows)")
        users, posts, likes, comments, follows = rows[0]
        return {"users": users, "posts": posts, "likes": likes,
                "comments": comments, "follows": follows}

    def count_posts(self) -> int:
        return int(self._run("SELECT COUNT(*) FROM posts")[0][0])

    @staticmethod
    def _row_to_post(row) -> Post:
        return Post(id=row[0], author_id=row[1], text=row[2],
                    visibility=row[3], created_at=row[4], like_count=row[5],
                    comment_count=row[6], deleted=bool(row[7]),
                    version=row[8])

    _POST_COLS = ("id, author_id, text, visibility, created_at, like_count, "
                  "comment_count, deleted, version")

    def get_user(self, user_id: int) -> User | None:
        rows = self._run(
            "SELECT id, handle, display_name, created_at FROM users "
            "WHERE id = :id", id=int(user_id))
        if not rows:
            return None
        row = rows[0]
        return User(id=row[0], handle=row[1], display_name=row[2],
                    created_at=row[3])

    def add_user(self, user: User) -> User:
        self._run(
            "INSERT INTO users (id, handle, display_name, created_at) "
            "VALUES (:id, :handle, :name, :created) "
            "ON CONFLICT (id) DO UPDATE SET handle = EXCLUDED.handle",
            id=user.id, handle=user.handle, name=user.display_name,
            created=user.created_at)
        return user

    def following_set(self, viewer_id: int) -> set[int]:
        rows = self._run("SELECT followee_id FROM follows "
                         "WHERE follower_id = :v", v=int(viewer_id))
        return {row[0] for row in rows}

    def is_following(self, viewer_id: int, author_id: int) -> bool:
        rows = self._run(
            "SELECT 1 FROM follows WHERE follower_id = :v "
            "AND followee_id = :a", v=int(viewer_id), a=int(author_id))
        return bool(rows)

    def add_follow(self, viewer_id: int, author_id: int) -> None:
        self._run("INSERT INTO follows VALUES (:v, :a) "
                  "ON CONFLICT DO NOTHING",
                  v=int(viewer_id), a=int(author_id))

    def blocked_set(self, viewer_id: int) -> set[int]:
        rows = self._run("SELECT blocked_id FROM blocks "
                         "WHERE blocker_id = :v", v=int(viewer_id))
        return {row[0] for row in rows}

    def blocking_viewer_set(self, viewer_id: int) -> set[int]:
        rows = self._run("SELECT blocker_id FROM blocks "
                         "WHERE blocked_id = :v", v=int(viewer_id))
        return {row[0] for row in rows}

    def is_blocked_pair(self, viewer_id: int, author_id: int) -> bool:
        rows = self._run(
            "SELECT 1 FROM blocks WHERE (blocker_id = :v AND "
            "blocked_id = :a) OR (blocker_id = :a AND blocked_id = :v)",
            v=int(viewer_id), a=int(author_id))
        return bool(rows)

    def add_block(self, blocker_id: int, blocked_id: int) -> None:
        self._run("INSERT INTO blocks VALUES (:a, :b) "
                  "ON CONFLICT DO NOTHING",
                  a=int(blocker_id), b=int(blocked_id))

    def muted_set(self, viewer_id: int) -> set[int]:
        rows = self._run("SELECT muted_id FROM mutes WHERE muter_id = :v",
                         v=int(viewer_id))
        return {row[0] for row in rows}

    def add_mute(self, muter_id: int, muted_id: int) -> None:
        self._run("INSERT INTO mutes VALUES (:a, :b) "
                  "ON CONFLICT DO NOTHING",
                  a=int(muter_id), b=int(muted_id))

    def create_post(self, author_id: int, text: str, visibility: str,
                    created_at: int | None = None) -> Post:
        created = created_at if created_at is not None else self.next_timestamp()
        rows = self._run(
            "INSERT INTO posts (id, author_id, text, visibility, created_at) "
            "VALUES (nextval('posts_id_seq'), :author, :text, :vis, :created) "
            f"RETURNING {self._POST_COLS}",
            author=int(author_id), text=text, vis=visibility, created=created)
        return self._row_to_post(rows[0])

    def get_post(self, post_id: int, count_origin: bool = False) -> Post | None:
        if count_origin:
            self.stats.bump_origin()
        rows = self._run(
            f"SELECT {self._POST_COLS} FROM posts WHERE id = :id",
            id=int(post_id))
        return self._row_to_post(rows[0]) if rows else None

    def list_posts(self) -> list[Post]:
        self.stats.bump_scan()
        rows = self._run(
            f"SELECT {self._POST_COLS} FROM posts WHERE NOT deleted "
            "ORDER BY created_at DESC, id DESC")
        return [self._row_to_post(row) for row in rows]

    def update_post_text(self, post_id: int, text: str) -> Post | None:
        rows = self._run(
            "UPDATE posts SET text = :text, version = version + 1 "
            f"WHERE id = :id RETURNING {self._POST_COLS}",
            text=text, id=int(post_id))
        return self._row_to_post(rows[0]) if rows else None

    def soft_delete_post(self, post_id: int) -> bool:
        rows = self._run(
            "UPDATE posts SET deleted = TRUE, version = version + 1 "
            "WHERE id = :id RETURNING id", id=int(post_id))
        return bool(rows)

    def count_likes(self, post_id: int) -> int:
        return int(self._run("SELECT COUNT(*) FROM likes WHERE post_id = :p",
                             p=int(post_id))[0][0])

    def count_comments(self, post_id: int) -> int:
        return int(self._run(
            "SELECT COUNT(*) FROM comments WHERE post_id = :p",
            p=int(post_id))[0][0])

    def detail_counts(self, post_id: int) -> tuple[int, int]:
        rows = self._run(
            "SELECT (SELECT COUNT(*) FROM likes WHERE post_id = :p), "
            "(SELECT COUNT(*) FROM comments WHERE post_id = :p)",
            p=int(post_id))
        return int(rows[0][0]), int(rows[0][1])

    def add_like_detail(self, post_id: int, user_id: int) -> bool:
        rows = self._run(
            "INSERT INTO likes VALUES (:p, :u) ON CONFLICT DO NOTHING "
            "RETURNING post_id", p=int(post_id), u=int(user_id))
        return bool(rows)

    def remove_like_detail(self, post_id: int, user_id: int) -> bool:
        rows = self._run(
            "DELETE FROM likes WHERE post_id = :p AND user_id = :u "
            "RETURNING post_id", p=int(post_id), u=int(user_id))
        return bool(rows)

    def add_comment_detail(self, post_id: int, author_id: int, text: str,
                           event_id: str = "") -> Comment:
        created = self.next_timestamp()
        rows = self._run(
            "INSERT INTO comments (id, post_id, author_id, text, created_at, "
            "event_id) VALUES (nextval('comments_id_seq'), :p, :a, :text, "
            ":created, :event) RETURNING id",
            p=int(post_id), a=int(author_id), text=text, created=created,
            event=event_id)
        return Comment(id=rows[0][0], post_id=int(post_id),
                       author_id=int(author_id), text=text,
                       created_at=created, event_id=event_id)

    def set_post_counters(self, post_id: int, like_count: int,
                          comment_count: int) -> None:
        self.stats.bump_hot_row()
        self._run(
            "UPDATE posts SET like_count = :likes, "
            "comment_count = :comments WHERE id = :id",
            likes=int(like_count), comments=int(comment_count),
            id=int(post_id))

    def increment_post_counter(self, post_id: int, like_delta: int = 0,
                               comment_delta: int = 0) -> None:
        self.stats.bump_hot_row()
        self._run(
            "UPDATE posts SET like_count = like_count + :ld, "
            "comment_count = comment_count + :cd WHERE id = :id",
            ld=int(like_delta), cd=int(comment_delta), id=int(post_id))

    def ping(self) -> bool:
        try:
            self._run("SELECT 1")
            return True
        except Exception:
            return False
