from ...core import assets, insights, pages
from ...core import media as media_slot
from ...core.assets import Asset
from ...core.errors import InvalidRequest, SkitError
from ...core.insights import Insights
from ...core.media.tunnel import Tunnel
from ...core.models import ActingAsset
from ...core.operation import operation
from ...meta import containers
from ...meta import insights as meta_insights
from ...meta.pages import edge
from .. import PLATFORM, deletes, graph, publishing
from .. import insights as ig_insights
from ..models import Deleted, Story, WrittenStory

FIELDS = "id,media_type,media_product_type,media_url,thumbnail_url,permalink,timestamp"
SCOPES = ("instagram_basic", "pages_read_engagement")
CHECK = "skit ig story list"
"""Shows whether a story whose outcome is unknown went out."""
PAGE_CAP = 100


@operation(platform=PLATFORM, noun="story", verb="list", safety="read", scopes=SCOPES, paginated=True)
def list_stories(*, limit: int = 25, cursor: str | None = None) -> pages.Listing[Story]:
    """Your stories up now: posted in the last 24 hours. Older ones aren't listed, even in a highlight.

    Args:
        limit: How many stories, 1 to 500.
        cursor: The next_cursor of the previous page, to read on.
    """
    asset = assets.current()
    fetch = edge(graph, f"/{asset.id}/stories", fields=FIELDS)
    read = pages.read(fetch, listing="instagram story list", limit=limit, cursor=cursor, cap=PAGE_CAP)
    return pages.Listing(items=[_story(item, asset) for item in read.items], next_cursor=read.next_cursor)


@operation(
    platform=PLATFORM,
    noun="story",
    verb="create",
    safety="write",
    pacing="publish",
    scopes=(*SCOPES, "instagram_content_publish"),
)
def create_story(media: str) -> WrittenStory:
    """Post a photo or video story, up for 24 hours.

    A local file reaches Meta through a temporary Cloudflare Quick Tunnel that lasts only this command
    (needs cloudflared installed); a URL must be public. HEIC is refused: convert it to JPEG first.

    Args:
        media: The photo or video: a local file, or a URL starting with http:// or https://.
    """
    asset = assets.current()
    items = media_slot.items([media])
    kind = items[0].kind
    with Tunnel() as tunnel:
        urls = tunnel.urls(items)
        source = {"image_url": urls[0]} if kind == "image" else {"video_url": urls[0]}
        container = containers.create(
            graph, f"/{asset.id}/media", tunnel=tunnel, urls=urls, media_type="STORIES", **source
        )
        containers.wait(graph, container, kind=kind, tunnel=tunnel, urls=urls, check=CHECK)
        published = publishing.publish(container, check=CHECK)
    try:
        return _story(graph.get(f"/{published}", fields=FIELDS), asset, WrittenStory)
    except SkitError:
        return WrittenStory(
            id=published,
            kind="photo" if kind == "image" else "video",
            url=_stories_url(asset),
            asset=ActingAsset.of(asset),
            note="Posted, but reading it back failed, so url is your stories. `skit ig story list` shows it.",
        )


@operation(
    platform=PLATFORM,
    noun="story",
    verb="delete",
    safety="delete",
    scopes=("instagram_basic", "instagram_manage_contents"),
)
def delete_story(story: str, *, confirm: str | None = None) -> Deleted:
    """Delete one of your stories.

    Without confirm it deletes nothing and stops (confirmation_required) with what it would delete and the
    exact call that deletes it. A story already gone is success, with already_gone.

    Args:
        story: The story's id, as story list gives it.
        confirm: The story's id, once the user agreed to delete it.
    """
    asset = assets.current()

    def plan(data: dict) -> Deleted:
        found = _story(data, asset)
        return Deleted(id=found.id, kind="story", url=found.url, timestamp=found.timestamp, asset=found.asset)

    return deletes.delete(_story_id(story), confirm, fields=FIELDS, plan=plan)


def _story_id(story: str) -> str:
    story_id = story.strip()
    if not story_id.isdigit():
        raise InvalidRequest(f"{story!r} is not a story id. Story ids are numbers, as story list gives them.")
    return story_id


def _story[T: Story](data: dict, asset: Asset, model: type[T] = Story) -> T:
    kind = "video" if data.get("media_type") == "VIDEO" else "photo"
    url = data.get("permalink") or _stories_url(asset)
    return model.model_validate({**data, "kind": kind, "url": url, "asset": ActingAsset.of(asset)})


def _stories_url(asset: Asset) -> str:
    return f"https://www.instagram.com/stories/{asset.username or ''}/"


@operation(platform=PLATFORM, noun="story", verb="insights", safety="read", scopes=ig_insights.SCOPES)
@insights.documented(ig_insights.STORY)
def story_insights(story: str, *, metric: list[str] | None = None, breakdown: list[str] | None = None) -> Insights:
    """A story's insights over its lifetime.

    By default reach, views, replies, shares, total_interactions, follows, profile_visits, navigation
    and link_clicks. Meta keeps them 24 hours after posting (longer in a highlight) and shows none under
    5 viewers. replies is 0 in the EU and Japan.

    Args:
        story: The story's id.
        metric: A metric to read instead of the default set; repeat for several. Sent as typed. Known: {metrics}.
        breakdown: Split each total by this; repeat for several. With the default set, only the metrics that take it are read. Known: {breakdowns}.
    """
    asset = assets.current()
    story_id = _story_id(story)
    breakdowns = list(breakdown or ())
    names = insights.choose(metric, ig_insights.STORY_DEFAULT, breakdowns, ig_insights.STORY)
    extra = {"breakdown": ",".join(breakdowns)} if breakdowns else {}
    try:
        with ig_insights.refusals(names, ig_insights.STORY, "ig story insights"):
            data = graph.get(f"/{story_id}/insights", metric=",".join(names), **extra)
    except SkitError as e:
        if meta_insights.meta_code(e) != 10 or "not enough viewers" not in str(e).casefold():
            raise
        note = "Fewer than 5 accounts viewed this story; Meta shows story insights from 5 viewers."
        return Insights(asset=ActingAsset.of(asset), metrics={}, note=note)
    found = ig_insights.totals(data.get("data") or [], breakdowns)
    missing = [name for name in names if name not in found]
    return Insights(
        asset=ActingAsset.of(asset),
        metrics={name: found[name] for name in names if name in found},
        missing=missing or None,
        note="Meta left out metrics it has no value for." if missing else None,
    )
