"""Graph edges as page readers for `core.pages`: Meta's `paging.next` link is where the next page resumes."""

from collections.abc import Callable, Generator
from contextlib import contextmanager
from datetime import datetime
from typing import Any

import httpx

from ..core import pages
from ..core.errors import SkitError
from .graph import Graph

# Sent on every request anyway, so not part of where a page resumes.
_OWN_PARAMS = {"access_token", "appsecret_proof", "limit", "fields"}


def edge(graph: Graph, path: str, *, cursors: bool = False, **params: Any) -> pages.Fetch:
    """Reads `path` page by page; `params` that aren't None go on every request.

    `cursors`: for edges where Meta may give only `paging.cursors` and no `next` link; a page with items
    and an `after` cursor then resumes there.
    """
    params = {key: value for key, value in params.items() if value is not None}

    def fetch(resume: pages.Resume | None, count: int) -> pages.Page[dict]:
        with stale_cursor(resume):
            data = graph.get(path, **{**params, **(resume or {}), "limit": count})
        return pages.Page(data.get("data") or [], _resume(data) or (after(data) if cursors else None))

    return fetch


def stamped(key: str) -> Callable[[dict], datetime | None]:
    """Reads when an item was made from its `key`, in Meta's form (2026-11-30T10:00:00+0000)."""

    def when(item: dict) -> datetime | None:
        return datetime.strptime(item[key], "%Y-%m-%dT%H:%M:%S%z") if item.get(key) else None

    return when


def after(data: dict) -> pages.Resume | None:
    """Where a cursor-only page resumes: its `after` cursor, when the page has items."""
    cursor = ((data.get("paging") or {}).get("cursors") or {}).get("after")
    return {"after": cursor} if cursor and data.get("data") else None


@contextmanager
def stale_cursor(resume: pages.Resume | None) -> Generator[None]:
    """Meta's code 100 on a request that resumes a listing means the cursor went stale."""
    try:
        yield
    except SkitError as e:
        if resume is not None and e.details.get("meta", {}).get("code") == 100:
            raise pages.invalid_cursor("is no longer valid") from e
        raise


def _resume(data: dict) -> pages.Resume | None:
    """The query of `paging.next` (cursor or time bounds); None when Meta says nothing follows."""
    link = (data.get("paging") or {}).get("next")
    if not link:
        return None
    return {key: value for key, value in httpx.URL(link).params.items() if key not in _OWN_PARAMS}
