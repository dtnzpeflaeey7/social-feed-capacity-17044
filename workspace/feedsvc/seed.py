"""Deterministic synthetic social graph and content generator.

A fixed seed produces byte-identical datasets: authors and posts follow a
Zipf-like popularity law so a few hot authors/posts attract most follows,
likes and comments, mirroring the burst shape the capacity work targets.
All handles, names and texts are synthetic; no real user data is involved.
"""
from __future__ import annotations

import hashlib
import json
import random

from feedsvc.models import Comment, Post, User

TOPICS = [
    "release notes", "match thread", "photo walk", "recipe swap",
    "study group", "trail report", "book club", "garden log",
    "code review", "travel diary", "music practice", "market watch",
]
BASE_TIME = 1_700_000_000_000_000


def zipf_weights(n: int, exponent: float = 1.1) -> list[float]:
    return [1.0 / ((rank + 1) ** exponent) for rank in range(n)]


def _weighted_choice(rng: random.Random, weights: list[float]) -> int:
    total = sum(weights)
    pick = rng.random() * total
    acc = 0.0
    for idx, weight in enumerate(weights):
        acc += weight
        if pick <= acc:
            return idx
    return len(weights) - 1


def generate_dataset(n_users: int = 120, n_posts: int = 600,
                     seed_value: int = 17044) -> dict:
    rng = random.Random(seed_value)
    users = []
    for uid in range(1, n_users + 1):
        users.append(User(
            id=uid,
            handle=f"user{uid:04d}",
            display_name=f"Synthetic User {uid}",
            created_at=BASE_TIME + uid * 1000,
        ))
    author_weights = zipf_weights(n_users, 1.05)

    follows: set[tuple[int, int]] = set()
    for uid in range(1, n_users + 1):
        degree = 5 + int(40 * (rng.random() ** 2))
        attempts = 0
        while degree > 0 and attempts < degree * 4 + 10:
            attempts += 1
            target = _weighted_choice(rng, author_weights) + 1
            if target == uid or (uid, target) in follows:
                continue
            follows.add((uid, target))
            degree -= 1
    # Viewer 1 follows a broad slice so feed pages are deep and stable.
    for target in range(2, min(n_users, 60) + 1):
        follows.add((1, target))

    blocks: set[tuple[int, int]] = set()
    mutes: set[tuple[int, int]] = set()
    for _ in range(max(2, n_users // 12)):
        a = rng.randint(1, n_users)
        b = rng.randint(1, n_users)
        if a != b:
            blocks.add((a, b))
    for _ in range(max(2, n_users // 15)):
        a = rng.randint(1, n_users)
        b = rng.randint(1, n_users)
        if a != b:
            mutes.add((a, b))
    blocks.discard((1, 2))
    mutes.discard((1, 2))

    posts: list[Post] = []
    for pid in range(1, n_posts + 1):
        author = _weighted_choice(rng, author_weights) + 1
        roll = rng.random()
        if roll < 0.70:
            visibility = "public"
        elif roll < 0.90:
            visibility = "followers"
        else:
            visibility = "private"
        topic = TOPICS[rng.randrange(len(TOPICS))]
        posts.append(Post(
            id=pid,
            author_id=author,
            text=f"{topic} update {pid} from user{author:04d}",
            visibility=visibility,
            created_at=BASE_TIME + pid * 60_000_000 + rng.randint(0, 999),
        ))

    post_weights = zipf_weights(n_posts, 0.9)
    # Shuffle popularity ranks so hot posts are not simply the oldest ones.
    rank_order = list(range(n_posts))
    rng.shuffle(rank_order)
    hotness = [0.0] * n_posts
    for rank, post_idx in enumerate(rank_order):
        hotness[post_idx] = post_weights[rank]

    likes: set[tuple[int, int]] = set()  # (post_id, user_id)
    like_budget = n_posts * 6
    for _ in range(like_budget):
        post_idx = _weighted_choice(rng, hotness)
        uid = rng.randint(1, n_users)
        likes.add((posts[post_idx].id, uid))

    comments: list[Comment] = []
    comment_budget = n_posts * 2
    for cid in range(1, comment_budget + 1):
        post_idx = _weighted_choice(rng, hotness)
        uid = rng.randint(1, n_users)
        comments.append(Comment(
            id=cid,
            post_id=posts[post_idx].id,
            author_id=uid,
            text=f"synthetic comment {cid}",
            created_at=BASE_TIME + cid * 30_000_000,
            event_id=f"seed-comment-{cid}",
        ))

    like_counts: dict[int, int] = {}
    for post_id, _uid in likes:
        like_counts[post_id] = like_counts.get(post_id, 0) + 1
    comment_counts: dict[int, int] = {}
    for comment in comments:
        comment_counts[comment.post_id] = (
            comment_counts.get(comment.post_id, 0) + 1)
    for post in posts:
        post.like_count = like_counts.get(post.id, 0)
        post.comment_count = comment_counts.get(post.id, 0)

    return {
        "users": users,
        "follows": sorted(follows),
        "blocks": sorted(blocks),
        "mutes": sorted(mutes),
        "posts": posts,
        "likes": sorted(likes),
        "comments": comments,
        "seed_value": seed_value,
    }


def dataset_fingerprint(dataset: dict) -> str:
    payload = {
        "users": [u.to_dict() for u in dataset["users"]],
        "follows": dataset["follows"],
        "blocks": dataset["blocks"],
        "mutes": dataset["mutes"],
        "posts": [p.to_dict() for p in dataset["posts"]],
        "likes": dataset["likes"],
        "comments": [c.to_dict() for c in dataset["comments"]],
    }
    blob = json.dumps(payload, sort_keys=True).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def hot_post_id(dataset: dict) -> int:
    best = max(dataset["posts"],
               key=lambda p: (p.like_count + 2 * p.comment_count, p.id))
    return best.id
