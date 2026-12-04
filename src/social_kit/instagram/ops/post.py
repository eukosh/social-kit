import contextlib
import functools
import re
from typing import Literal

from ...core import assets, insights, links, pages, times
from ...core import deletes as core_deletes
from ...core import media as media_slot
from ...core.assets import Asset
from ...core.errors import InvalidRequest, NotFound, SkitError
from ...core.insights import Insights
from ...core.media.tunnel import Tunnel
from ...core.models import ActingAsset
from ...core.operation import operation
from ...meta import containers
from ...meta import insights as meta_insights
from ...meta.pages import edge, stamped
from .. import PLATFORM, SITES, deletes, discovery, extras, graph, publishing
from .. import insights as ig_insights
from ..models import Broadcast, Deleted, Like, ListedPost, Post, PublishQuota, WrittenPost

FIELDS = (
    "id,caption,media_type,media_product_type,media_url,thumbnail_url,permalink,shortcode,timestamp,"
    "like_count,comments_count,is_comment_enabled"
)
OTHERS_FIELDS = (
    "id,caption,media_type,media_product_type,media_url,permalink,timestamp,like_count,comments_count,username"
)
"""Posts of other accounts: no shortcode (business discovery refuses it) or comment switch."""
KIND_FIELDS = "media_product_type,media_type"
POST_PATHS = ("p", "reel", "reels", "tv")
SHORTCODE = re.compile(r"[A-Za-z0-9_-]+")
PAGE_CAP = 100
"""The most posts one /media request asks for."""
SCOPES = ("instagram_basic", "pages_read_engagement")
PUBLISH_SCOPES = (*SCOPES, "instagram_content_publish")
CHECK = "skit ig post list --limit 3"
"""Shows whether a publish whose outcome is unknown went out."""


@operation(
    platform=PLATFORM,
    noun="post",
    verb="list",
    safety="read",
    scopes=SCOPES,
    paginated=True,
)
@insights.documented(ig_insights.POST)
def list_posts(
    user: str | None = None,
    *,
    collab: bool = False,
    limit: int = 25,
    cursor: str | None = None,
    since: str | None = None,
    until: str | None = None,
    insights: bool = False,
    metric: list[str] | None = None,
) -> pages.Listing[ListedPost]:
    """Posts, newest first: photos, reels and carousels. Yours, another account's, or others' you collaborate on.

    Another account's posts come through business discovery: Business and Creator accounts only.
    With insights or metric, each of your posts carries its lifetime insights, read in the same request
    as the page; a metric that doesn't fit a post's kind is left out of that post's.

    Args:
        user: Another account's @username or profile link. Omit for your own posts.
        collab: Posts by other accounts that you accepted as a collaborator on.
        limit: How many posts, 1 to 500.
        cursor: The next_cursor of the previous page, to read on.
        since: Only posts published from then: ISO date or datetime (naive is local time), or a span back like 12h, 3d, 2w. Your own posts only.
        until: Only posts published before then, in the same forms as since. Your own posts only.
        insights: Add each post's default insights: what `post insights` reads for its kind. Your own posts only.
        metric: A metric to read instead of the default set; repeat for several. Sent as typed. Known: {metrics}.
    """
    asset = assets.current()
    if user is not None and collab:
        raise InvalidRequest("Pass a user or collab, not both.")
    if (user is not None or collab) and (since or until):
        raise InvalidRequest("since and until apply to your own posts only.")
    names = _listed(insights, metric)
    if (user is not None or collab) and names:
        raise InvalidRequest("Insights are read for your own posts only. Leave out user and collab.")
    if user is not None:
        name = links.username(user, sites=SITES)
        fetch, listing = discovery.media(name, OTHERS_FIELDS), f"instagram post list @{name}"
    elif collab:
        fetch = edge(graph, f"/{asset.id}/collaborative_media", fields=f"{OTHERS_FIELDS},thumbnail_url")
        listing = "instagram post list --collab"
    else:
        start, end = (None if value is None else times.parse(value) for value in (since, until))
        if start and end and start >= end:
            raise InvalidRequest("since must be before until.")
        fetch = edge(
            graph,
            f"/{asset.id}/media",
            fields=f"{FIELDS},{meta_insights.expanded(names)}" if names else FIELDS,
            since=start and int(start.timestamp()),
            until=end and int(end.timestamp()),
        )
        fetch = pages.back_to(fetch, start, stamped("timestamp"))
        listing = "instagram post list"
    with ig_insights.refusals(names, ig_insights.POST, "ig post list") if names else contextlib.nullcontext():
        read = pages.read(fetch, listing=listing, limit=limit, cursor=cursor, cap=PAGE_CAP)
    items = [{**item, "insights": _item_insights(item, names, given=bool(metric))} for item in read.items]
    return pages.Listing(items=[to_post(item, asset, ListedPost) for item in items], next_cursor=read.next_cursor)


def _listed(wanted: bool, metric: list[str] | None) -> list[str]:
    """The metrics `post list` reads on every post: all kinds' default sets, as Meta drops those not fitting."""
    if not wanted and not metric:
        return []
    return insights.choose(metric, list(dict.fromkeys([*ig_insights.PHOTO_DEFAULT, *ig_insights.REEL_DEFAULT])), (), {})


def _item_insights(item: dict, names: list[str], *, given: bool) -> dict | None:
    if not names:
        return None
    found = ig_insights.totals((item.get("insights") or {}).get("data") or [], ())
    return {name: found[name] for name in (names if given else _defaults(item)) if name in found}


@operation(
    platform=PLATFORM,
    noun="post",
    verb="tagged",
    safety="read",
    scopes=(*SCOPES, "instagram_manage_comments"),
    paginated=True,
)
def tagged_posts(*, limit: int = 25, cursor: str | None = None) -> pages.Listing[Post]:
    """Posts other accounts tagged you in. Private accounts' posts are left out.

    Args:
        limit: How many posts, 1 to 500.
        cursor: The next_cursor of the previous page, to read on.
    """
    asset = assets.current()
    fetch = edge(graph, f"/{asset.id}/tags", fields=OTHERS_FIELDS, cursors=True)
    read = pages.read(fetch, listing="instagram post tagged", limit=limit, cursor=cursor, cap=PAGE_CAP)
    return pages.Listing(items=[to_post(item, asset) for item in read.items], next_cursor=read.next_cursor)


@operation(platform=PLATFORM, noun="post", verb="live", safety="read", scopes=SCOPES)
def live_broadcasts() -> pages.Listing[Broadcast]:
    """Your live video broadcasting right now, if any. The API can't start one."""
    asset = assets.current()
    data = graph.get(f"/{asset.id}/live_media", fields="id,username")
    # Meta documents a `data` list but its sample answers with the one broadcast itself.
    found = data["data"] if "data" in data else [data] if data.get("id") else []
    return pages.Listing(items=[_broadcast(item, asset) for item in found])


def _broadcast(data: dict, asset: Asset) -> Broadcast:
    username = data.get("username")
    url = f"https://www.instagram.com/{username}/live/" if username else None
    return Broadcast.model_validate({**data, "url": url, "asset": ActingAsset.of(asset)})


@operation(platform=PLATFORM, noun="post", verb="get", safety="read", scopes=SCOPES)
def get_post(post: str) -> Post:
    """One of your posts by id, link or shortcode.

    A link (/p/, /reel/, /tv/) or shortcode is found by reading your posts newest first.

    Args:
        post: The post's id, its link, or the shortcode from its link.
    """
    asset = assets.current()
    code = _code(post)
    if code is None:
        return to_post(graph.get(f"/{post.strip()}", fields=FIELDS), asset)
    return _find(code, asset)


@operation(platform=PLATFORM, noun="post", verb="create", safety="write", pacing="publish", scopes=PUBLISH_SCOPES)
def create_post(
    media: list[str],
    *,
    caption: str | None = None,
    alt_text: str | None = None,
    cover: str | None = None,
    thumb_offset: int | None = None,
    no_feed: bool = False,
    ai_generated: bool = False,
    collaborator: list[str] | None = None,
    tag: list[str] | None = None,
    location: str | None = None,
    audio: str | None = None,
    trial: extras.Trial | None = None,
    poll: str | None = None,
    comment_prompt: bool = False,
    sponsor: list[str] | None = None,
) -> WrittenPost:
    """Publish to your grid: one photo is a photo post, one video a reel, two or more items a carousel.

    A local file reaches Meta through a temporary Cloudflare Quick Tunnel that lasts only this command
    (needs cloudflared installed); a URL must be public. HEIC is refused: convert it to JPEG first.
    Meta may process a video for up to 15 minutes before skit publishes it.

    Args:
        media: The photos and videos, in order: local files, or URLs starting with http:// or https://.
        caption: The caption: up to 2,200 characters, 30 hashtags and 20 @mentions.
        alt_text: Text describing the photo for people using screen readers. A single photo only.
        cover: A reel's cover image: a local file or a URL. Reels only.
        thumb_offset: The reel frame to use as its cover, in milliseconds from the start; cover wins. Reels only.
        no_feed: Show the reel only in the Reels tab, not on your grid. Reels only.
        ai_generated: Label the post as made or edited with AI.
        collaborator: Invite an account as a collaborator (@username); repeat for up to 3. The post shows on their profile once they accept.
        tag: Tag an account: @username, or @username:x,y with x and y from 0 to 1 placing the tag from the photo's left and top edges (the middle when left out). Repeat for several. On a carousel the tags go on the first item.
        location: The location's Facebook Page id (a Page with an address).
        audio: Music or an original sound for the reel: an audio_id from `audio search`. Reels only.
        trial: Publish a trial reel, shown to non-followers first: manual shares it with your followers when you choose in the app, auto when it performs well. Reels only.
        poll: Add a poll: 2 to 4 options split by |, each 1 to 25 characters, e.g. "Yes|No". The caption is its question. Not with comment_prompt.
        comment_prompt: Turn the caption into a prompt inviting comments. Not with poll.
        sponsor: The brand that paid for the post (@username of a Business account); repeat for up to 2. Adds the Paid partnership label.
    """
    asset = assets.current()
    found = media_slot.items([*media, *([cover] if cover is not None else [])])
    items = found[: len(media)]
    kind = _publishing(items)
    _check_options(kind, found[len(media) :], alt_text=alt_text, thumb_offset=thumb_offset, no_feed=no_feed)
    chosen = extras.checked(
        kind,
        caption=caption,
        collaborator=collaborator,
        tag=tag,
        location=location,
        audio=audio,
        trial=trial,
        poll=poll,
        comment_prompt=comment_prompt,
        sponsor=sponsor,
    )
    added = chosen.resolved()
    with Tunnel() as tunnel:
        urls = tunnel.urls(found)
        labels = {"caption": caption, "is_ai_generated": "true" if ai_generated else None, **added}
        create = functools.partial(containers.create, graph, f"/{asset.id}/media", tunnel=tunnel)
        wait = functools.partial(containers.wait, graph, tunnel=tunnel, check=CHECK)
        if kind == "photo":
            container = create(
                urls=urls, image_url=urls[0], alt_text=alt_text, user_tags=chosen.tags_param(image=True), **labels
            )
        elif kind == "reel":
            # Meta may never fetch the cover of a video it rejects; only the video says the tunnel failed.
            container = create(
                urls=urls[:1],
                media_type="REELS",
                video_url=urls[0],
                cover_url=urls[1] if cover is not None else None,
                thumb_offset=thumb_offset,
                share_to_feed="false" if no_feed else None,
                user_tags=chosen.tags_param(image=False),
                **labels,
            )
        else:
            pairs = list(zip(items, urls, strict=True))
            first = {"user_tags": chosen.tags_param(image=items[0].kind == "image")}
            children = [
                create(urls=[url], is_carousel_item="true", **_source(item, url), **(first if index == 0 else {}))
                for index, (item, url) in enumerate(pairs)
            ]
            # Meta processes the children side by side; each still gets its own full wait.
            for (item, url), child in zip(pairs, children, strict=True):
                wait(child, kind=item.kind, urls=[url])
            container = create(urls=urls, media_type="CAROUSEL", children=",".join(children), **labels)
        wait(container, kind="video" if kind == "reel" else "image", urls=urls[:1] if kind == "reel" else urls)
        published = publishing.publish(container, check=CHECK)
    try:
        return to_post(graph.get(f"/{published}", fields=FIELDS), asset, WrittenPost)
    except SkitError:
        return WrittenPost(
            id=published,
            kind=kind,
            caption=caption,
            url=f"https://www.instagram.com/{asset.username or ''}",
            asset=ActingAsset.of(asset),
            note="Published, but reading it back failed, so url is your profile. `skit ig post list` shows it.",
        )


@operation(platform=PLATFORM, noun="post", verb="quota", safety="read", scopes=PUBLISH_SCOPES)
def publish_quota() -> PublishQuota:
    """How many posts you have published through the API in the rolling 24 hours, and how many are left.

    Meta's documents name both 50 and 100 as the limit, so skit reads it from Meta each time.
    """
    asset = assets.current()
    data = graph.get(f"/{asset.id}/content_publishing_limit", fields="quota_usage,config")
    entry = (data.get("data") or [{}])[0]
    config = entry.get("config") or {}
    used, total = entry.get("quota_usage"), config.get("quota_total")
    return PublishQuota(
        quota_usage=used,
        quota_total=total,
        quota_duration=config.get("quota_duration"),
        left=max(total - used, 0) if used is not None and total is not None else None,
        asset=ActingAsset.of(asset),
    )


@operation(
    platform=PLATFORM,
    noun="post",
    verb="update",
    safety="write",
    pacing="reply",
    scopes=(*SCOPES, "instagram_manage_comments"),
)
def update_post(post: str, *, comments: Literal["on", "off"]) -> WrittenPost:
    """Turn comments on or off on one of your posts. The API can't edit a caption: this is the only edit.

    Args:
        post: The post's id, its link, or the shortcode from its link.
        comments: on lets people comment, off stops them.
    """
    asset = assets.current()
    target = post_id(post)
    graph.post(f"/{target}", comment_enabled="true" if comments == "on" else "false")
    return to_post(graph.get(f"/{target}", fields=FIELDS), asset, WrittenPost)


LIKE_SCOPES = ("instagram_basic", "instagram_manage_engagement")


@operation(platform=PLATFORM, noun="post", verb="like", safety="write", pacing="reply", scopes=LIKE_SCOPES)
def like_post(post: str) -> Like:
    """Like a post: a photo, reel or carousel, not a story. Liking one you already like changes nothing.

    Private accounts' posts can't be liked. Meta locks the account out for an hour past 50 likes in 5 seconds.

    Args:
        post: The post's id; your own posts also by link or shortcode.
    """
    return _like(post, True)


@operation(platform=PLATFORM, noun="post", verb="unlike", safety="write", pacing="reply", scopes=LIKE_SCOPES)
def unlike_post(post: str) -> Like:
    """Take back your like on a post. Unliking one you don't like changes nothing.

    Args:
        post: The post's id; your own posts also by link or shortcode.
    """
    return _like(post, False)


def _like(post: str, liked: bool) -> Like:
    asset = assets.current()
    target = post_id(post)
    (graph.post if liked else graph.delete)(f"/{asset.id}/likes", media_id=target)
    return Like(post_id=target, liked=liked, asset=ActingAsset.of(asset))


def _publishing(items: list[media_slot.Media]) -> Literal["photo", "reel", "carousel"]:
    """What the items publish as."""
    if len(items) > 1:
        return "carousel"
    if not items:
        raise InvalidRequest("Give a photo or video to publish.")
    return "photo" if items[0].kind == "image" else "reel"


def _source(item: media_slot.Media, url: str) -> dict[str, str]:
    """The container parameters naming an image or a video."""
    return {"image_url": url} if item.kind == "image" else {"media_type": "VIDEO", "video_url": url}


def _check_options(
    kind: str, cover: list[media_slot.Media], *, alt_text: str | None, thumb_offset: int | None, no_feed: bool
) -> None:
    if alt_text is not None and kind != "photo":
        raise InvalidRequest("alt_text applies to a single photo; Meta takes none for a reel or a carousel.")
    given = {"cover": bool(cover), "thumb_offset": thumb_offset is not None, "no_feed": no_feed}
    if kind != "reel" and (reel_only := [name for name, on in given.items() if on]):
        raise InvalidRequest(f"{', '.join(reel_only)} applies to a reel only: publish a single video.")
    if cover and cover[0].kind != "image":
        raise InvalidRequest(f"The cover {cover[0].given} is a video; give an image.")


@operation(
    platform=PLATFORM,
    noun="post",
    verb="delete",
    safety="delete",
    scopes=("instagram_basic", "instagram_manage_contents"),
)
def delete_post(post: str, *, confirm: str | None = None) -> Deleted:
    """Delete one of your posts: a photo, a reel or a whole carousel.

    Without confirm it deletes nothing and stops (confirmation_required) with what it would delete and the
    exact call that deletes it. A post already gone is success, with already_gone.

    Args:
        post: The post's id, its link, or the shortcode from its link.
        confirm: The post's id, once the user agreed to delete it.
    """
    asset = assets.current()
    target = post_id(post)
    return deletes.delete(
        target,
        confirm,
        names={post.strip(), *filter(None, [_code(post)])},
        fields=FIELDS,
        plan=lambda data: _deleted(to_post(data, asset)),
    )


def _deleted(post: Post) -> Deleted:
    return Deleted(
        id=post.id,
        kind=post.kind,
        text=core_deletes.preview(post.caption),
        url=post.url,
        timestamp=post.timestamp,
        asset=post.asset,
    )


def post_id(post: str) -> str:
    """The id of a post given by id, or of your own post given by link or shortcode."""
    code = _code(post)
    return post.strip() if code is None else _find(code, assets.current()).id


def _code(post: str) -> str | None:
    """The shortcode of a post link or bare shortcode; None for a post id."""
    given = post.strip()
    code = links.post_code(given, sites=SITES, kinds=POST_PATHS)
    if code is None and given.isdigit():
        return None
    if code is None and not SHORTCODE.fullmatch(given):
        raise InvalidRequest(f"{given!r} is not a post id, link or shortcode.")
    return code or given


@operation(platform=PLATFORM, noun="post", verb="insights", safety="read", scopes=ig_insights.SCOPES)
@insights.documented(ig_insights.POST)
def post_insights(post: str, *, metric: list[str] | None = None, breakdown: list[str] | None = None) -> Insights:
    """A post's insights over its lifetime.

    By default photos and carousels get reach, views, likes, comments, shares, saved, reposts,
    total_interactions, follows and profile_visits; reels the same up to total_interactions, then
    ig_reels_avg_watch_time, ig_reels_video_view_total_time and reels_skip_rate. facebook_views and
    crossposted_views fail on a post never shared to Facebook. Carousel items have no insights.

    Args:
        post: The post's id, its link, or the shortcode from its link.
        metric: A metric to read instead of the default set; repeat for several. Sent as typed. Known: {metrics}.
        breakdown: Split each total by this; repeat for several. With the default set, only the metrics that take it are read. Known: {breakdowns}.
    """
    asset = assets.current()
    media_id = post_id(post)
    breakdowns = list(breakdown or ())
    default = list(dict.fromkeys([*ig_insights.PHOTO_DEFAULT, *ig_insights.REEL_DEFAULT]))
    names = insights.choose(metric, default, breakdowns, ig_insights.POST)
    split = {"breakdown": ",".join(breakdowns)} if breakdowns else {}
    expansion = f"insights.metric({','.join(names)})" + "".join(f".{key}({value})" for key, value in split.items())
    with ig_insights.refusals(names, ig_insights.POST, "ig post insights"):
        try:
            data = graph.get(f"/{media_id}", fields=f"{KIND_FIELDS},{expansion}")
            entries = (data.get("insights") or {}).get("data") or []
        except SkitError as e:
            # Expansion drops metrics that don't fit the kind on a list; on one post Meta may refuse instead.
            if metric or meta_insights.meta_code(e) != 100 or "media product type" not in str(e):
                raise
            data = graph.get(f"/{media_id}", fields=KIND_FIELDS)
            names = insights.choose(None, _defaults(data), breakdowns, ig_insights.POST)
            entries = graph.get(f"/{media_id}/insights", metric=",".join(names), **split).get("data") or []
    expected = names if metric else insights.choose(None, _defaults(data), breakdowns, ig_insights.POST)
    found = ig_insights.totals(entries, breakdowns)
    missing = [name for name in expected if name not in found]
    return Insights(
        asset=ActingAsset.of(asset),
        metrics={name: found[name] for name in expected if name in found},
        missing=missing or None,
        note="Meta left out metrics it has no value for, or that don't apply to this kind of post."
        if missing
        else None,
    )


def _defaults(data: dict) -> tuple[str, ...]:
    return ig_insights.REEL_DEFAULT if _kind(data) == "reel" else ig_insights.PHOTO_DEFAULT


def _find(code: str, asset: Asset) -> Post:
    read = 0
    for item in pages.every(edge(graph, f"/{asset.id}/media", fields=FIELDS), cap=PAGE_CAP):
        read += 1
        if code in (item.get("shortcode"), links.post_code(item.get("permalink") or "", sites=SITES, kinds=POST_PATHS)):
            return to_post(item, asset)
    raise NotFound(
        f"None of your {read} posts has the shortcode {code}. Only your own posts are found by link or shortcode; "
        "pass anyone else's post by id."
    )


def to_post[T: Post](data: dict, asset: Asset, model: type[T] = Post) -> T:
    """A post as Graph returns it, anyone's: needs `permalink` or `shortcode` for its url."""
    url = data.get("permalink") or f"https://www.instagram.com/p/{data['shortcode']}/"
    return model.model_validate({**data, "kind": _kind(data), "url": url, "asset": ActingAsset.of(asset)})


def _kind(data: dict) -> str:
    """From the post's KIND_FIELDS."""
    if data.get("media_type") == "CAROUSEL_ALBUM":
        return "carousel"
    if data.get("media_product_type") == "REELS" or data.get("media_type") == "VIDEO":
        return "reel"
    return "photo"
