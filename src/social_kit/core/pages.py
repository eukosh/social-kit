"""Listings: `{"items", "next_cursor"?}`, read page by page from the provider.

Each request asks only for the items still missing, so a listing's last request ends exactly on its last
item and `next_cursor` resumes at the first item not returned. The cursor is skit's own: it names the
listing and the asset it came from, so one passed to another listing or asset is refused.
"""

import base64
import binascii
import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from . import assets
from .errors import InvalidRequest

MAX_LIMIT = 500

Resume = dict[str, Any]
"""What the provider needs to read on from where a page ended."""


class Listing[T](BaseModel):
    items: list[T]
    next_cursor: str | None = Field(None, description="Pass as `cursor` to read on. Absent when nothing is left.")


@dataclass(frozen=True)
class Page[T]:
    items: list[T]
    resume: Resume | None
    """None when the provider says nothing follows."""


Fetch = Callable[[Resume | None, int], Page]
"""Reads one page: from `resume` (None for the start), at most this many items."""


def read[T](fetch: Fetch, *, listing: str, limit: int, cursor: str | None, cap: int) -> Listing[T]:
    """Up to `limit` items, from `cursor` or the start. `cap` is the most one request may ask for."""
    if not 1 <= limit <= MAX_LIMIT:
        raise InvalidRequest(f"limit must be 1 to {MAX_LIMIT}, not {limit}. Page on with cursor for more.")
    scope = f"{listing}:{assets.current().id}"
    resume = _decode(cursor, scope) if cursor else None
    items: list = []
    while True:
        page = fetch(resume, min(limit - len(items), cap))
        items += page.items
        if _ended(page, resume):
            return Listing(items=items)
        resume = page.resume
        if len(items) >= limit:
            return Listing(items=items, next_cursor=_encode(scope, resume))


def every(fetch: Fetch, *, cap: int) -> Iterator:
    """Every item from the start, read `cap` at a time as the caller asks for more (to search a listing)."""
    resume = None
    while True:
        page = fetch(resume, cap)
        yield from page.items
        if _ended(page, resume):
            return
        resume = page.resume


def back_to(fetch: Fetch, since: datetime | None, when: Callable[[Any], datetime | None]) -> Fetch:
    """`fetch` of a newest-first listing, ending at the first item `when` puts before `since`.

    For edges that may not honour `since` themselves; on one that does, nothing changes.
    """
    if since is None:
        return fetch

    def bounded(resume: Resume | None, count: int) -> Page:
        page = fetch(resume, count)
        for index, item in enumerate(page.items):
            moment = when(item)
            if moment is not None and moment < since:
                return Page(page.items[:index], None)
        return page

    return bounded


def _ended(page: Page, resume: Resume | None) -> bool:
    # An empty page that resumes where it started would repeat forever.
    return page.resume is None or (not page.items and page.resume == resume)


def _encode(scope: str, resume: Resume) -> str:
    text = json.dumps({"l": scope, "r": resume}, separators=(",", ":"))
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def _decode(cursor: str, scope: str) -> Resume:
    try:
        data = json.loads(base64.urlsafe_b64decode(cursor.strip() + "=" * (-len(cursor.strip()) % 4)))
        found, resume = data["l"], data["r"]
    except (binascii.Error, ValueError, TypeError, KeyError):
        raise invalid_cursor("is not a cursor skit gave") from None
    if found != scope or not isinstance(resume, dict):
        raise invalid_cursor("belongs to another listing or asset")
    return resume


def invalid_cursor(why: str) -> InvalidRequest:
    """A cursor that can't be read on from; the provider uses it for one it rejects as stale."""
    return InvalidRequest(
        f"This cursor {why}. Pass the next_cursor of the same command and asset, or leave cursor out to start over.",
        reason="invalid_cursor",
    )
