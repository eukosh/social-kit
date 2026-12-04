from datetime import UTC, datetime

from ...core import assets, pages
from ...core import deletes as core_deletes
from ...core import media as media_slot
from ...core.assets import Asset
from ...core.errors import InvalidRequest, NetworkError, SkitError
from ...core.models import ActingAsset
from ...core.operation import operation
from ...meta.pages import edge
from .. import PLATFORM, deletes, graph, videos
from ..models import Deleted, Story, WrittenStory
from .post import SCOPES, VIDEO_FIELDS, WRITE_SCOPES

CHECK = "skit fb story list"
"""Shows whether a story whose outcome is unknown went out."""
PAGE_CAP = 100
SCAN_PAGES = 5
"""Pages of the stories edge read to find one story: a day's stories fit in the first."""
PHOTO_STORY = "Meta has no delete for photo stories; it expires 24 h after posting."


@operation(platform=PLATFORM, noun="story", verb="list", safety="read", scopes=SCOPES, paginated=True)
def list_stories(*, limit: int = 25, cursor: str | None = None) -> pages.Listing[Story]:
    """Your Page's stories, newest first: up now, and archived ones when the Page keeps its story archive.

    Args:
        limit: How many stories, 1 to 500.
        cursor: The next_cursor of the previous page, to read on.
    """
    asset = assets.current()
    fetch = edge(graph, f"/{asset.id}/stories")
    read = pages.read(fetch, listing="facebook story list", limit=limit, cursor=cursor, cap=PAGE_CAP)
    return pages.Listing(items=[_story(item, asset) for item in read.items], next_cursor=read.next_cursor)


@operation(platform=PLATFORM, noun="story", verb="create", safety="write", pacing="publish", scopes=WRITE_SCOPES)
def create_story(media: str, *, ai_generated: bool = False) -> WrittenStory:
    """Post a photo or video story as your Page, up for 24 hours.

    A local file goes to Meta as bytes, no tunnel; a URL must be public. Meta takes photos up to 10 MB and
    videos up to 60 seconds, not used in an earlier post. HEIC is refused: convert it to JPEG first.

    Args:
        media: The photo or video: a local file, or a URL starting with http:// or https://.
        ai_generated: Label the story as made with AI. Video stories only.
    """
    asset = assets.current()
    item = media_slot.item(media)
    if ai_generated and item.kind == "image":
        raise InvalidRequest("Meta takes the AI label on video stories only, not on photo stories.")
    try:
        if item.kind == "video":
            post, media_id = videos.story(asset.id, item, check=CHECK, is_ai_generated="true" if ai_generated else None)
        else:
            media_id = str(_photo(asset.id, item)["id"])
            answer = graph.post(f"/{asset.id}/photo_stories", photo_id=media_id)
            post = str(answer.get("post_id") or media_id)
    except NetworkError as e:
        raise NetworkError(str(e), reason=e.reason, details={**e.details, "check": CHECK}) from e
    kind = "video" if item.kind == "video" else "photo"
    try:
        found = _find(post)
    except SkitError:
        found = None
    if found:
        return WrittenStory.model_validate(found.model_dump())
    return WrittenStory(
        id=post,
        kind=kind,
        media_id=media_id,
        url=f"https://www.facebook.com/{post}",
        asset=ActingAsset.of(asset),
        note="Posted, but it wasn't in your stories yet when read back. `skit fb story list` shows it.",
    )


@operation(platform=PLATFORM, noun="story", verb="delete", safety="delete", scopes=WRITE_SCOPES)
def delete_story(story: str, *, confirm: str | None = None) -> Deleted:
    """Delete one of your Page's video stories, with its video. Photo stories can't be deleted: they expire.

    Without confirm it deletes nothing and stops (confirmation_required) with what it would delete and the
    exact call that deletes it. A story already gone is success, with already_gone.

    Args:
        story: The story's id or its video's id, as story list gives them.
        confirm: The id given as story, once the user agreed to delete it.
    """
    given = story.strip()
    core_deletes.check(confirm, target=given, names=())
    found = _find(given)
    if found is None:
        return deletes.gone(given)
    if found.kind == "photo":
        raise InvalidRequest(f"{given} is a photo story. {PHOTO_STORY}")
    assert found.media_id is not None

    def plan(data: dict) -> Deleted:
        return Deleted(id=found.id, kind="story", url=found.url, created_time=found.created_time, asset=found.asset)

    return deletes.delete(found.media_id, confirm, names={given, found.id}, fields=VIDEO_FIELDS, plan=plan)


def _find(story: str) -> Story | None:
    """The story with this post or media id, from the stories edge."""
    asset = assets.current()
    resume: pages.Resume | None = None
    fetch = edge(graph, f"/{asset.id}/stories")
    for _ in range(SCAN_PAGES):
        page = fetch(resume, PAGE_CAP)
        for item in page.items:
            if story in (str(item.get("post_id")), str(item.get("media_id"))):
                return _story(item, asset)
        if page.resume is None:
            return None
        resume = page.resume
    return None


def _photo(page: str, item: media_slot.Media) -> dict:
    if item.url:
        return graph.post(f"/{page}/photos", url=item.url, published="false")
    assert item.path is not None
    source = (item.path.name, item.path, item.content_type)
    return graph.upload(f"/{page}/photos", {"source": source}, published="false")


def _story(data: dict, asset: Asset) -> Story:
    created = data.get("creation_time")
    return Story(
        id=str(data.get("post_id") or data.get("media_id")),
        kind="video" if data.get("media_type") == "video" else "photo",
        media_id=data.get("media_id") and str(data["media_id"]),
        status=data.get("status"),
        created_time=datetime.fromtimestamp(int(created), UTC) if created else None,
        url=data.get("url") or f"https://www.facebook.com/{data.get('post_id')}",
        asset=ActingAsset.of(asset),
    )
