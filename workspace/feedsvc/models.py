"""Domain records for users, posts, comments and feed pages.

``created_at`` is an integer microsecond-style sequence value.  Using a
monotonic integer sort key (instead of wall-clock floats) makes the feed
ordering total and reproducible: posts sort by ``(created_at, post_id)``
descending, which is exactly the key a stable cursor must encode.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

VISIBILITIES = ("public", "followers", "private")


@dataclass
class User:
    id: int
    handle: str
    display_name: str
    created_at: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Post:
    id: int
    author_id: int
    text: str
    visibility: str = "public"
    created_at: int = 0
    like_count: int = 0
    comment_count: int = 0
    deleted: bool = False
    version: int = 1

    def sort_key(self) -> tuple[int, int]:
        return (self.created_at, self.id)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Post":
        return cls(
            id=int(data["id"]),
            author_id=int(data["author_id"]),
            text=str(data["text"]),
            visibility=str(data.get("visibility", "public")),
            created_at=int(data.get("created_at", 0)),
            like_count=int(data.get("like_count", 0)),
            comment_count=int(data.get("comment_count", 0)),
            deleted=bool(data.get("deleted", False)),
            version=int(data.get("version", 1)),
        )


@dataclass
class Comment:
    id: int
    post_id: int
    author_id: int
    text: str
    created_at: int = 0
    event_id: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class FeedItem:
    post_id: int
    author_id: int
    author_handle: str
    text: str
    visibility: str
    created_at: int
    like_count: int
    comment_count: int
    version: int = 1

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_post(cls, post: Post, author_handle: str,
                  like_count: int | None = None,
                  comment_count: int | None = None) -> "FeedItem":
        return cls(
            post_id=post.id,
            author_id=post.author_id,
            author_handle=author_handle,
            text=post.text,
            visibility=post.visibility,
            created_at=post.created_at,
            like_count=post.like_count if like_count is None else like_count,
            comment_count=(post.comment_count if comment_count is None
                           else comment_count),
            version=post.version,
        )


@dataclass
class Page:
    items: list = field(default_factory=list)
    next_cursor: str | None = None
    query_count: int = 0

    def to_dict(self) -> dict:
        return {
            "items": [item.to_dict() if isinstance(item, FeedItem) else item
                      for item in self.items],
            "next_cursor": self.next_cursor,
            "query_count": self.query_count,
            "count": len(self.items),
        }

    @property
    def post_ids(self) -> list[int]:
        ids = []
        for item in self.items:
            if isinstance(item, FeedItem):
                ids.append(item.post_id)
            else:
                ids.append(int(item["post_id"]))
        return ids


def engagement_score(like_count: int, comment_count: int) -> int:
    """Trending score: a comment is worth two likes."""
    return int(like_count) + 2 * int(comment_count)
