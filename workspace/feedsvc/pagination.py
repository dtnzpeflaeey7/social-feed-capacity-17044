"""Feed pagination.

Baseline behaviour: the cursor is a bare row offset.  Offset paging over a
live feed is unstable -- a post inserted at the head between two page
requests shifts every later row by one, so clients see duplicates and skip
posts -- and deep pages force the store to scan and discard all preceding
rows.  This is one of the seeded bottlenecks.
"""
from __future__ import annotations

from feedsvc.errors import ValidationError


def make_cursor(position) -> str:
    """Encode the next-page position (baseline: a plain offset)."""
    return str(int(position))


def parse_cursor(cursor: str | None):
    """Decode a cursor; ``None`` means the first page."""
    if cursor is None or cursor == "":
        return 0
    try:
        offset = int(str(cursor))
    except (TypeError, ValueError):
        raise ValidationError("invalid cursor")
    if offset < 0:
        raise ValidationError("invalid cursor")
    return offset


def paginate(items: list, cursor: str | None, limit: int):
    """Slice one offset page out of a fully materialised list."""
    offset = parse_cursor(cursor)
    page = items[offset: offset + limit]
    next_cursor = None
    if offset + limit < len(items):
        next_cursor = make_cursor(offset + limit)
    return page, next_cursor
