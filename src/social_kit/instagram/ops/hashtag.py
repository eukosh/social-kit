import re

from ...core import assets, pages
from ...core.errors import InvalidRequest, NotFound
from ...core.models import ActingAsset
from ...core.operation import operation
from ...meta.pages import edge
from .. import PLATFORM, graph
from ..models import Hashtag, Post
from .post import to_post

SCOPES = ("instagram_basic",)
WORD = re.compile(r"\w+")
# Hashtag media refuse username, shortcode and media_product_type.
MEDIA_FIELDS = "id,caption,media_type,media_url,permalink,timestamp,like_count,comments_count"
PAGE_CAP = 50
WEEKLY_SLOTS = 30


@operation(platform=PLATFORM, noun="hashtag", verb="search", safety="read", scopes=SCOPES)
def search_hashtag(tag: str) -> Hashtag:
    """The id of a hashtag.

    Meta allows 30 unique hashtags per account in a rolling 7 days: searching one or reading its posts takes
    a slot, repeats within the 7 days don't. `hashtag searched` lists the ones taken.

    Args:
        tag: The hashtag, with or without #. No spaces or emoji.
    """
    return _find(_name(tag))


@operation(platform=PLATFORM, noun="hashtag", verb="posts", safety="read", scopes=SCOPES, paginated=True)
def hashtag_posts(
    tag: str, *, top: bool = False, recent: bool = False, limit: int = 25, cursor: str | None = None
) -> pages.Listing[Post]:
    """Public posts under a hashtag: the top ones, or those from the last 24 hours.

    Meta allows 30 unique hashtags per account in a rolling 7 days: searching one or reading its posts takes
    a slot, repeats within the 7 days don't. Posts come without their author.

    Args:
        tag: The hashtag, with or without #.
        top: The most popular posts (the default).
        recent: Posts published in the last 24 hours, not always in order.
        limit: How many posts, 1 to 500.
        cursor: The next_cursor of the previous page, to read on.
    """
    if top and recent:
        raise InvalidRequest("Pass top or recent, not both.")
    order = "recent" if recent else "top"
    hashtag = _find(_name(tag))
    asset = assets.current()
    fetch = edge(graph, f"/{hashtag.id}/{order}_media", user_id=asset.id, fields=MEDIA_FIELDS)
    listing = pages.read(
        fetch, listing=f"instagram hashtag posts {order} {hashtag.id}", limit=limit, cursor=cursor, cap=PAGE_CAP
    )
    return pages.Listing(items=[to_post(item, asset) for item in listing.items], next_cursor=listing.next_cursor)


@operation(platform=PLATFORM, noun="hashtag", verb="searched", safety="read", scopes=SCOPES)
def searched_hashtags() -> pages.Listing[Hashtag]:
    """The hashtags searched or read in the last 7 days, each taking one of the 30 weekly slots."""
    data = graph.get(f"/{assets.current().id}/recently_searched_hashtags", fields="id,name", limit=WEEKLY_SLOTS)
    return pages.Listing(items=[_hashtag(item) for item in data.get("data") or []])


def _name(tag: str) -> str:
    name = tag.strip().removeprefix("#")
    if not WORD.fullmatch(name):
        raise InvalidRequest(f"{tag.strip()!r} is not a hashtag. Pass letters, digits and underscores, no emoji.")
    return name.casefold()


def _find(name: str) -> Hashtag:
    found = graph.get("/ig_hashtag_search", user_id=assets.current().id, q=name).get("data") or []
    if not found:
        raise NotFound(f"Instagram has no hashtag #{name}.")
    return _hashtag({"id": found[0]["id"], "name": name})


def _hashtag(data: dict) -> Hashtag:
    name = data.get("name")
    url = f"https://www.instagram.com/explore/tags/{name}/" if name else None
    return Hashtag.model_validate({**data, "url": url, "asset": ActingAsset.of(assets.current())})
