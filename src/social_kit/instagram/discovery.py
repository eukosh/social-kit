"""Business discovery: other professional accounts' profiles and posts, read through your own account."""

from ..core import assets, pages
from ..core.errors import NotFound, SkitError
from ..meta.pages import after, stale_cursor
from . import graph

NOT_FOUND_SUBCODE = 2207013
"""Meta's "user cannot be found": no such username, or not a professional account."""


def discover(username: str, fields: str) -> dict:
    """`fields` of @username's account; nested edges like `media.limit(n){...}` go in `fields` too."""
    try:
        data = graph.get(f"/{assets.current().id}", fields=f"business_discovery.username({username}){{{fields}}}")
    except SkitError as e:
        if e.details.get("meta", {}).get("error_subcode") == NOT_FOUND_SUBCODE:
            raise NotFound(
                f"Meta finds no @{username} to read. Only Business or Creator accounts can be read, "
                "and not age-gated ones.",
                details=e.details,
            ) from e
        raise
    return data["business_discovery"]


def media(username: str, fields: str) -> pages.Fetch:
    """@username's posts page by page. Discovery pages by `after` cursor only, inside the field expansion."""

    def fetch(resume: pages.Resume | None, count: int) -> pages.Page[dict]:
        start = f".after({resume['after']})" if resume else ""
        with stale_cursor(resume):
            block = discover(username, f"media{start}.limit({count}){{{fields}}}").get("media") or {}
        return pages.Page(block.get("data") or [], after(block))

    return fetch
