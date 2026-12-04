from ...core import assets, pages
from ...core.operation import operation
from ...meta.pages import edge
from .. import PLATFORM, graph
from ..models import Post
from .post import OTHERS_FIELDS, PAGE_CAP, span, to_post


@operation(
    platform=PLATFORM,
    noun="mention",
    verb="list",
    safety="read",
    scopes=("threads_basic", "threads_manage_mentions"),
    paginated=True,
)
def list_mentions(
    *, limit: int = 25, cursor: str | None = None, since: str | None = None, until: str | None = None
) -> pages.Listing[Post]:
    """Public posts that mention you, newest first.

    Until the app passes App Review, only Threads Testers' mentions show (live); private accounts' never do.

    Args:
        limit: How many posts, 1 to 500.
        cursor: The next_cursor of the previous page, to read on.
        since: Only posts published from then: ISO date or datetime (naive is local time), or a span back like 12h, 3d, 2w.
        until: Only posts published before then, in the same forms as since.
    """
    asset = assets.current()
    start, end = span(since, until)
    fetch = edge(graph, f"/{asset.id}/mentions", fields=OTHERS_FIELDS, since=start, until=end)
    read = pages.read(fetch, listing="threads mention list", limit=limit, cursor=cursor, cap=PAGE_CAP)
    return pages.Listing(items=[to_post(item, asset) for item in read.items], next_cursor=read.next_cursor)
