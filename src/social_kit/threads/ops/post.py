import contextlib
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Literal

from ...core import assets, insights, links, pages, times
from ...core import deletes as core_deletes
from ...core.assets import Asset
from ...core.errors import Forbidden, InvalidRequest, NetworkError, NotFound, SkitError
from ...core.insights import Insights
from ...core.models import ActingAsset
from ...core.operation import operation
from ...meta import insights as meta_insights
from ...meta.pages import edge, stamped
from .. import PLATFORM, deletes, graph, reach
from .. import insights as th_insights
from ..models import Deleted, ListedPost, Post, Quota, Quotas, SearchedKeyword, Unreposted, WrittenPost
from ..publish import WhoCanReply, draft, publish

FIELDS = (
    "id,media_type,media_url,thumbnail_url,alt_text,link_attachment_url,topic_tag,permalink,shortcode,text,"
    "timestamp,username,is_quote_post,reposted_post"
)
OTHERS_FIELDS = FIELDS.replace("topic_tag,", "")
"""Another account's posts, as discovery and search document them."""
GHOST_FIELDS = f"{FIELDS},ghost_post_status,ghost_post_expiration_timestamp"
SITES = ("threads.com", "threads.net")
SHORTCODE = re.compile(r"[A-Za-z0-9_-]+")
PAGE_CAP = 100
"""The most posts one /threads request asks for."""
SCOPES = ("threads_basic",)
DISCOVERY = "threads_profile_discovery"
QUOTAS = (
    ("posts", "", None),
    ("replies", "reply_", "threads_manage_replies"),
    ("deletes", "delete_", "threads_delete"),
)
"""What `post quota` shows: its name, the prefix of Meta's fields, and the scope it needs beyond the operation's."""
CHECK = "skit th post list --limit 3"
"""Shows whether a publish whose outcome is unknown went out."""
KINDS = {
    "TEXT_POST": "text",
    "IMAGE": "image",
    "VIDEO": "video",
    "CAROUSEL_ALBUM": "carousel",
    "AUDIO": "audio",
    "REPOST_FACADE": "repost",
}
Mine = Literal["threads", "replies"]
MINE: dict[Mine, str] = {"threads": "posts", "replies": "replies"}
"""Your own edges a link or shortcode is looked up in, and what they hold."""
EITHER: tuple[Mine, ...] = ("threads", "replies")
"""A post given by link or shortcode is one of your posts, else one of your replies."""


@operation(platform=PLATFORM, noun="post", verb="list", safety="read", scopes=(*SCOPES, DISCOVERY), paginated=True)
@insights.documented(th_insights.POST)
def list_posts(
    user: str | None = None,
    *,
    ghost: bool = False,
    limit: int = 25,
    cursor: str | None = None,
    since: str | None = None,
    until: str | None = None,
    insights: bool = False,
    metric: list[str] | None = None,
) -> pages.Listing[ListedPost]:
    """Posts and reposts, newest first: yours, your ghost posts, or another account's public posts.
    Replies are not posts: see `reply list`.

    Another account's posts come through discovery: public profiles with 100 or more followers, 1,000 lookups
    a day; until the app passes App Review, only @threads, @meta, @instagram and @facebook.

    With insights or metric, each of your posts carries its lifetime insights, read in the same request as
    the page. A repost has none.

    Args:
        user: Another account's @username or profile link. Omit for your own posts.
        ghost: Your ghost posts, active and archived, instead.
        limit: How many posts, 1 to 500.
        cursor: The next_cursor of the previous page, to read on.
        since: Only posts published from then: ISO date or datetime (naive is local time), or a span back like 12h, 3d, 2w.
        until: Only posts published before then, in the same forms as since.
        insights: Add each post's default insights: what `post insights` reads. Your own posts only.
        metric: A metric to read instead of the default set; repeat for several. Sent as typed. Known: {metrics}.
    """
    asset = assets.current()
    if user is not None and ghost:
        raise InvalidRequest("Ghost posts are listed for your own account only. Pass a user or ghost, not both.")
    names = _listed(insights, metric)
    if user is not None and names:
        raise InvalidRequest("Insights are read for your own posts only. Leave out user.")
    start, end = span(since, until)
    if user is not None:
        name = links.username(user, sites=SITES)
        path, fields, listing, params = (
            "/profile_posts",
            OTHERS_FIELDS,
            f"threads post list @{name}",
            {"username": name},
        )
    elif ghost:
        path, fields, listing, params = f"/{asset.id}/ghost_posts", GHOST_FIELDS, "threads post list --ghost", {}
    else:
        path, fields, listing, params = f"/{asset.id}/threads", FIELDS, "threads post list", {}
    if names:
        fields = f"{fields},{meta_insights.expanded(names)}"
    fetch = edge(graph, path, fields=fields, since=start, until=end, **params)
    if start is not None:
        fetch = pages.back_to(fetch, datetime.fromtimestamp(start, UTC), stamped("timestamp"))
    try:
        with meta_insights.refusals(names, th_insights.POST, "th post list") if names else contextlib.nullcontext():
            read = pages.read(fetch, listing=listing, limit=limit, cursor=cursor, cap=PAGE_CAP)
    except SkitError as e:
        if user is None:
            raise
        raise reach.discovery(e) from e
    items = [{**item, "insights": _item_insights(item, names)} for item in read.items]
    return pages.Listing(items=[to_post(item, asset, ListedPost) for item in items], next_cursor=read.next_cursor)


def _listed(wanted: bool, metric: list[str] | None) -> list[str]:
    return insights.choose(metric, th_insights.POST_DEFAULT, (), {}) if wanted or metric else []


def _item_insights(item: dict, names: list[str]) -> dict | None:
    if not names:
        return None
    found = th_insights.read((item.get("insights") or {}).get("data") or [])
    return {name: found[name] for name in names if name in found}


def span(since: str | None, until: str | None) -> tuple[int | None, int | None]:
    """since and until as unix times for Graph."""
    start, end = (None if value is None else times.parse(value) for value in (since, until))
    if start and end and start >= end:
        raise InvalidRequest("since must be before until.")
    return (start and int(start.timestamp())), (end and int(end.timestamp()))


@operation(platform=PLATFORM, noun="post", verb="get", safety="read", scopes=SCOPES)
def get_post(post: str) -> Post:
    """One post by id; your own also by link or shortcode, found by reading your posts newest first.

    Args:
        post: The post's id; your own posts also by link (threads.com or threads.net) or shortcode.
    """
    asset = assets.current()
    code = shortcode(post, asset)
    if code is not None:
        return to_post(find(code, asset), asset)
    try:
        return to_post(graph.get(f"/{post.strip()}", fields=FIELDS), asset)
    except (NotFound, Forbidden) as e:
        raise reach.beyond(e) from e


@operation(
    platform=PLATFORM,
    noun="post",
    verb="search",
    safety="read",
    scopes=(*SCOPES, "threads_keyword_search"),
    paginated=True,
)
def search_posts(
    query: str | None = None,
    *,
    history: bool = False,
    topic: bool = False,
    recent: bool = False,
    author: str | None = None,
    type: Literal["text", "image", "video"] | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 25,
    cursor: str | None = None,
) -> pages.Listing[Post] | pages.Listing[SearchedKeyword]:
    """Public posts matching a keyword or topic, the most popular first; or, with history, your recent searches.

    Until the app passes App Review, Threads searches only your own posts. 2,200 searches per 24 h; one that
    finds nothing doesn't count.

    Args:
        query: The keyword(s), or with topic the topic tag. Needed unless history.
        history: The keywords you searched recently, instead of searching. Takes no other option.
        topic: Search the query as a topic tag instead of a keyword.
        recent: The most recent posts first instead of the most popular.
        author: Only posts by this account: @username or profile link.
        type: Only text, image or video posts.
        since: Only posts published from then: ISO date or datetime (naive is local time), or a span back like 12h, 3d, 2w.
        until: Only posts published before then, in the same forms as since.
        limit: How many posts, 1 to 500.
        cursor: The next_cursor of the previous page, to read on.
    """
    asset = assets.current()
    if history:
        options = {"query": query, "topic": topic, "recent": recent, "author": author, "type": type}
        options |= {"since": since, "until": until, "cursor": cursor}
        if given := [name for name, value in options.items() if value not in (None, False)]:
            raise InvalidRequest(f"history takes no other option; leave out {', '.join(given)}.")
        data = graph.get(f"/{asset.id}", fields="recently_searched_keywords")
        return pages.Listing(
            items=[SearchedKeyword.model_validate(item) for item in data.get("recently_searched_keywords") or []]
        )
    if query is None or not query.strip():
        raise InvalidRequest("Pass what to search for, or history for your recent searches.")
    start, end = span(since, until)
    fetch = edge(
        graph,
        "/keyword_search",
        fields=OTHERS_FIELDS,
        q=query.strip(),
        search_type="RECENT" if recent else "TOP",
        search_mode="TAG" if topic else "KEYWORD",
        media_type=type and type.upper(),
        author_username=author and links.username(author, sites=SITES),
        since=start,
        until=end,
    )
    read = pages.read(fetch, listing=f"threads post search {query.strip()}", limit=limit, cursor=cursor, cap=PAGE_CAP)
    return pages.Listing(items=[to_post(item, asset) for item in read.items], next_cursor=read.next_cursor)


@operation(
    platform=PLATFORM,
    noun="post",
    verb="create",
    safety="write",
    pacing="publish",
    scopes=(*SCOPES, "threads_content_publish"),
)
def create_post(
    media: list[str] | None = None,
    *,
    text: str | None = None,
    text_file: str | None = None,
    alt_text: list[str] | None = None,
    topic: str | None = None,
    link: str | None = None,
    who_can_reply: WhoCanReply | None = None,
    quote: str | None = None,
    poll: str | None = None,
    ghost: bool = False,
    spoiler: bool = False,
    long_text: str | None = None,
    long_text_file: str | None = None,
    long_text_link: str | None = None,
    gif: str | None = None,
    reply_approval: bool = False,
    countries: str | None = None,
    raw: bool = False,
) -> WrittenPost:
    """Publish a post: no media is a text post, one image or video an image or video post, 2 to 20 a carousel.

    A local file reaches Meta through a temporary Cloudflare Quick Tunnel that lasts only this command
    (needs cloudflared installed); a URL must be public. Images: JPEG or PNG up to 8 MB. Videos: MP4 or MOV
    up to 5 min and 1 GB. Text: up to 500 characters, emoji counting as their UTF-8 bytes; Meta checks it.
    At most 5 unique links per post. 250 posts per 24 h (`post quota`).

    Markup: ||text|| in the text is a spoiler. In the long text **bold**, *italic*, ==highlight==,
    ++underline++, ~~strike~~ and ***bold italic*** style the words between them; styles may nest but not
    partly overlap. A backslash before a marker keeps it as written.

    Refused before any call: long text (long_text or long_text_file) with poll; long_text with long_text_file;
    long_text_link with link, or without long text; ghost with any option but the text; link, gif, poll and
    long text with media; alt_text and spoiler without media.

    Args:
        media: Images and videos, in order: local files, or URLs starting with http:// or https://.
        text: What to say. Needed without media or a GIF.
        text_file: Read the text from this file instead (on the command line, - reads standard input).
        alt_text: Text describing a media item for screen readers; repeat for each item, in order.
        topic: One topic tag: 1 to 50 characters, without . or &.
        link: A URL shown as a link card. Text posts only.
        who_can_reply: Who may reply: everyone (default), following (accounts you follow), followers, mentioned (accounts mentioned in the text) or author (only you).
        quote: Quote a post: its id, or your own post's or reply's link or shortcode. In development mode only your own posts, the replies under them and Threads Testers' posts.
        poll: Add a poll: 2 to 4 options split by |, each 1 to 25 characters, e.g. "Yes|No". Text posts only; it can't be closed.
        ghost: Publish a ghost post: text only, archived after 24 h.
        spoiler: Blur the media as a spoiler (on a carousel, every item).
        long_text: Text up to 10,000 characters attached below the text, with styling. Text posts only.
        long_text_file: Read the long text from this file instead (on the command line, - reads standard input).
        long_text_link: A URL shown at the end of the long text. Not with link.
        gif: Add a GIF by its GIPHY id. Text posts only.
        reply_approval: Hold replies until you approve them.
        countries: Show the post only in these countries: two-letter codes split by commas, e.g. DE,AT. Accounts Meta made eligible only.
        raw: Send the text and long text as written: no spoilers, no styling, backslashes kept.
    """
    asset = assets.current()
    ready = draft(
        media,
        text=text,
        text_file=text_file,
        alt_text=alt_text,
        topic=topic,
        link=link,
        who_can_reply=who_can_reply,
        quote=quote,
        poll=poll,
        ghost=ghost,
        spoiler=spoiler,
        long_text=long_text,
        long_text_file=long_text_file,
        long_text_link=long_text_link,
        gif=gif,
        reply_approval=reply_approval,
        countries=countries,
        raw=raw,
    )
    quoted = post_id(quote, ("threads", "replies")) if quote is not None else None
    try:
        done = publish(ready, check=CHECK, quote_post_id=quoted)
    except (NotFound, Forbidden) as e:
        raise (reach.beyond(e) if quoted else e) from e
    try:
        return to_post(graph.get(f"/{done.id}", fields=FIELDS), asset, WrittenPost)
    except SkitError:
        return WrittenPost(
            id=done.id,
            kind=done.kind,
            url=f"https://www.threads.com/@{asset.username or ''}",
            asset=ActingAsset.of(asset),
            note="Published, but reading it back failed, so url is your profile. `skit th post list` shows it.",
        )


@operation(
    platform=PLATFORM,
    noun="post",
    verb="repost",
    safety="write",
    pacing="publish",
    scopes=(*SCOPES, "threads_content_publish"),
)
def repost(post: str) -> WrittenPost:
    """Repost a post to your profile. `post unrepost` takes it back.

    In development mode Threads reaches your own posts, the replies under them and Threads Testers' posts only.

    Args:
        post: The post's id; your own posts and replies also by link or shortcode.
    """
    asset = assets.current()
    target = post_id(post, EITHER)
    try:
        made = graph.post(f"/{target}/repost")["id"]
    except (NotFound, Forbidden) as e:
        raise reach.beyond(e) from e
    except NetworkError as e:
        raise NetworkError(str(e), reason=e.reason, details={**e.details, "check": CHECK}) from e
    try:
        return to_post(graph.get(f"/{made}", fields=FIELDS), asset, WrittenPost)
    except SkitError:
        return WrittenPost(
            id=made,
            kind="repost",
            reposted_post=target,
            url=f"https://www.threads.com/@{asset.username or ''}",
            asset=ActingAsset.of(asset),
            note="Reposted, but reading it back failed, so url is your profile. `skit th post list` shows it.",
        )


@operation(
    platform=PLATFORM,
    noun="post",
    verb="unrepost",
    safety="write",
    pacing="publish",
    scopes=(*SCOPES, "threads_delete"),
)
def unrepost(post: str) -> Unreposted:
    """Take back your repost of a post, found among your posts newest first. Counts against the 100 deletes
    per 24 h (`post quota`). No repost of it is success, with already_gone.

    Args:
        post: The reposted post's id; your own posts and replies also by link or shortcode.
    """
    asset = assets.current()
    target = post_id(post, EITHER)
    count, found = 0, None
    for item in pages.every(edge(graph, f"/{asset.id}/threads", fields=FIELDS), cap=PAGE_CAP):
        count += 1
        if item.get("media_type") == "REPOST_FACADE" and (item.get("reposted_post") or {}).get("id") == target:
            found = item["id"]
            break
    gone = Unreposted(
        reposted_post=target,
        already_gone=True,
        note=f"None of your {count} posts is a repost of {target}: it isn't reposted, or not by "
        f"{asset.label()}. If another of your Threads accounts reposted it, act as that one.",
        asset=ActingAsset.of(asset),
    )
    if found is None:
        return gone
    try:
        # Undocumented: Meta takes a DELETE on the repost's id (live).
        answer = graph.delete(f"/{found}")
    except NotFound:
        return gone
    if answer.get("success") is False:
        raise SkitError(
            f"Meta answered that it did not take back the repost {found}. Check whether it is still there before "
            "retrying.",
            details={"check": f"{CHECK} --as {asset.id}"},
        )
    return Unreposted(id=found, reposted_post=target, asset=ActingAsset.of(asset))


@operation(platform=PLATFORM, noun="post", verb="delete", safety="delete", scopes=(*SCOPES, "threads_delete"))
def delete_post(post: str, *, confirm: str | None = None) -> Deleted:
    """Delete one of your posts. 100 deletes per 24 h (`post quota`).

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
        names={post.strip(), *filter(None, [shortcode(post, asset)])},
        fields=FIELDS,
        plan=lambda data: deleted(to_post(data, asset)),
    )


@operation(platform=PLATFORM, noun="post", verb="quota", safety="read", scopes=(*SCOPES, "threads_content_publish"))
def post_quota() -> Quotas:
    """Posts, replies and deletes used and left in the rolling 24 h: 250 posts (a carousel is one),
    1,000 replies, 100 deletes. Meta updates the counts with a delay.

    Replies and deletes are read only when the login has threads_manage_replies and threads_delete.
    """
    asset = assets.current()
    # Unpinned: which scope each pair of fields needs (the docs don't say); posts are always asked for.
    wanted = [(name, prefix) for name, prefix, scope in QUOTAS if scope is None or _granted(asset, scope)]
    fields = ",".join(f"{prefix}quota_usage,{prefix}config" for _, prefix in wanted)
    data = (graph.get(f"/{asset.id}/threads_publishing_limit", fields=fields).get("data") or [{}])[0]
    quotas = {name: _quota(data.get(f"{prefix}quota_usage"), data.get(f"{prefix}config")) for name, prefix in wanted}
    missing = [scope for name, _, scope in QUOTAS if scope and name not in quotas]
    note = (
        f"Left out: this login lacks {' and '.join(missing)}. "
        f"Run `skit auth login threads` and grant {'it' if len(missing) == 1 else 'them'} to see the rest."
        if missing
        else None
    )
    return Quotas(**quotas, note=note, asset=ActingAsset.of(asset))


@operation(platform=PLATFORM, noun="post", verb="insights", safety="read", scopes=th_insights.SCOPES)
@insights.documented(th_insights.POST)
def post_insights(post: str, *, metric: list[str] | None = None) -> Insights:
    """A post's insights over its lifetime. Takes a reply's id too: Meta doesn't tell them apart.

    replies counts every reply under a post, but only the direct ones under a reply. clicks is
    {total, by_link: {url: n}}. A repost has no insights.

    Args:
        post: The post's id, its link, or the shortcode from its link.
        metric: A metric to read instead of the default set; repeat for several. Sent as typed. Known: {metrics}.
    """
    return lifetime_insights(post_id(post), metric, "th post insights")


def lifetime_insights(media: str, metric: list[str] | None, command: str) -> Insights:
    """A post's or reply's lifetime insights."""
    names = insights.choose(metric, th_insights.POST_DEFAULT, (), th_insights.POST)
    with meta_insights.refusals(names, th_insights.POST, command):
        data = graph.get(f"/{media}/insights", metric=",".join(names))
    found = th_insights.read(data.get("data") or [])
    missing = [name for name in names if name not in found]
    return Insights(
        asset=ActingAsset.of(assets.current()),
        metrics={name: found[name] for name in names if name in found},
        missing=missing or None,
        note=th_insights.LEFT_OUT if missing else None,
    )


def _granted(asset: Asset, scope: str) -> bool:
    return asset.scopes is None or scope in asset.scopes


def _quota(used: int | None, config: dict | None) -> Quota:
    total = (config or {}).get("quota_total")
    left = max(total - used, 0) if total is not None and used is not None else None
    return Quota(quota_usage=used, quota_total=total, left=left, quota_duration=(config or {}).get("quota_duration"))


def deleted(post: Post) -> Deleted:
    """What a delete result shows of the post or reply it deleted."""
    return Deleted(
        id=post.id,
        kind=post.kind,
        text=core_deletes.preview(post.text),
        url=post.url,
        timestamp=post.timestamp,
        asset=post.asset,
    )


def post_id(post: str, mine: Sequence[Mine] = ("threads",)) -> str:
    """The id of a post or reply given by id, or of your own given by link or shortcode, looked for in `mine`."""
    asset = assets.current()
    code = shortcode(post, asset)
    return post.strip() if code is None else find(code, asset, mine)["id"]


def shortcode(post: str, asset: Asset) -> str | None:
    """The shortcode of a link to your post or reply, or a bare shortcode; None for an id."""
    given = post.strip()
    if given.isdigit():
        return None
    found = links.parts(given, sites=SITES)
    if found is None:
        if not SHORTCODE.fullmatch(given):
            raise InvalidRequest(f"{given!r} is not a post id, link or shortcode.")
        return given
    code = links.post_code(given, sites=SITES, kinds=("post",))
    if code is None:
        raise InvalidRequest(f"{given!r} is not a link to a post. Links look like threads.com/@user/post/CODE.")
    author = next((segment[1:] for segment in found[0] if segment.startswith("@")), None)
    if author and author.casefold() != (asset.username or "").casefold():
        raise InvalidRequest(
            f"That link is to @{author}'s post or reply, and only your own posts and replies are found by link. "
            "Pass its id; for a reply under your post, `skit th reply list POST` shows it."
        )
    return code


def find(code: str, asset: Asset, mine: Sequence[Mine] = ("threads",)) -> dict:
    """Your post or reply as Graph returns it (`FIELDS`) with this shortcode, reading each edge in `mine` in turn."""
    read = []
    for name in mine:
        count = 0
        for item in pages.every(edge(graph, f"/{asset.id}/{name}", fields=FIELDS), cap=PAGE_CAP):
            count += 1
            link = links.post_code(item.get("permalink") or "", sites=SITES, kinds=("post",))
            if code in (item.get("shortcode"), link):
                return item
        read.append(f"{count} {MINE[name]}")
    raise NotFound(
        f"None of your {' or '.join(read)} has the shortcode {code}. Only your own posts and replies are found by "
        "link or shortcode; pass anyone else's by id."
    )


def to_post[T: Post](data: dict, asset: Asset, model: type[T] = Post) -> T:
    """A post or reply as Graph returns it (`FIELDS`), anyone's."""
    author = data.get("username") or asset.username
    url = data.get("permalink") or (
        f"https://www.threads.com/@{author}/post/{data['shortcode']}"
        if data.get("shortcode")
        else f"https://www.threads.com/@{author}"
    )
    kind = KINDS.get(data.get("media_type") or "", "text")
    return model.model_validate({**data, "kind": kind, "url": url, "asset": ActingAsset.of(asset)})
