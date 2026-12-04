from ...core import assets, insights, pages
from ...core.errors import Forbidden, InvalidRequest, NetworkError, NotFound, SkitError
from ...core.insights import Insights
from ...core.models import ActingAsset
from ...core.operation import operation
from ...meta.errors import FINAL_HINT
from ...meta.pages import edge
from .. import PLATFORM, deletes, graph, reach
from .. import insights as th_insights
from ..models import Deleted, Reply, WrittenReply
from ..publish import WhoCanReply, draft, publish
from .post import EITHER, PAGE_CAP, deleted, lifetime_insights, post_id, shortcode, to_post
from .post import FIELDS as POST_FIELDS

FIELDS = f"{POST_FIELDS},root_post,replied_to,is_reply_owned_by_me,hide_status,has_replies"
PENDING_FIELDS = f"{FIELDS},reply_approval_status"
SCOPES = ("threads_basic", "threads_read_replies")
WRITE_SCOPES = ("threads_basic", "threads_manage_replies")
CHECK = "skit th reply list --limit 3"
"""Shows whether a reply whose outcome is unknown went out."""


@operation(platform=PLATFORM, noun="reply", verb="list", safety="read", scopes=SCOPES, paginated=True)
def list_replies(
    target: str | None = None, *, all: bool = False, limit: int = 25, cursor: str | None = None
) -> pages.Listing[Reply]:
    """Replies, newest first: without a target the replies you wrote; with one, the replies directly under it.

    Others' replies under your posts show too, also in development mode.

    Args:
        target: A post or reply: its id, or your own one's link or shortcode.
        all: The whole conversation under a root post, every reply at every depth, flattened.
        limit: How many replies, 1 to 500.
        cursor: The next_cursor of the previous page, to read on.
    """
    asset = assets.current()
    if target is None:
        if all:
            raise InvalidRequest("--all lists the whole conversation under a post: name the post.")
        fetch = edge(graph, f"/{asset.id}/replies", fields=FIELDS)
        listing = "threads reply list"
    else:
        on = post_id(target, EITHER)
        path = "conversation" if all else "replies"
        fetch = edge(graph, f"/{on}/{path}", fields=FIELDS)
        listing = f"threads reply list {path} {on}"
    read = pages.read(fetch, listing=listing, limit=limit, cursor=cursor, cap=PAGE_CAP)
    return pages.Listing(items=[to_post(item, asset, Reply) for item in read.items], next_cursor=read.next_cursor)


@operation(platform=PLATFORM, noun="reply", verb="pending", safety="read", scopes=SCOPES, paginated=True)
def pending_replies(
    post: str, *, ignored: bool = False, limit: int = 25, cursor: str | None = None
) -> pages.Listing[Reply]:
    """Replies to your post awaiting your approval, newest first; they stay hidden until approved.
    Only posts published with reply approval have them. `reply approve` or `reply ignore` each.

    Args:
        post: Your post: its id, link or shortcode.
        ignored: The replies you ignored instead; they can still be approved.
        limit: How many replies, 1 to 500.
        cursor: The next_cursor of the previous page, to read on.
    """
    asset = assets.current()
    on = post_id(post, EITHER)
    status = "ignored" if ignored else "pending"
    fetch = edge(graph, f"/{on}/pending_replies", fields=PENDING_FIELDS, approval_status=status)
    read = pages.read(fetch, listing=f"threads reply pending {status} {on}", limit=limit, cursor=cursor, cap=PAGE_CAP)
    return pages.Listing(items=[to_post(item, asset, Reply) for item in read.items], next_cursor=read.next_cursor)


@operation(platform=PLATFORM, noun="reply", verb="approve", safety="write", pacing="reply", scopes=WRITE_SCOPES)
def approve_reply(reply: str) -> WrittenReply:
    """Approve a reply awaiting approval, pending or ignored, which publishes it under your post.

    Args:
        reply: The reply's id, as `reply pending` lists it.
    """
    return _manage_pending(reply, True)


@operation(platform=PLATFORM, noun="reply", verb="ignore", safety="write", pacing="reply", scopes=WRITE_SCOPES)
def ignore_reply(reply: str) -> WrittenReply:
    """Ignore a reply awaiting approval: it stays hidden, listed by `reply pending --ignored`, and can still be
    approved.

    Args:
        reply: The reply's id, as `reply pending` lists it.
    """
    return _manage_pending(reply, False)


def _manage_pending(reply: str, approve: bool) -> WrittenReply:
    target = post_id(reply, ("replies",))
    graph.post(f"/{target}/manage_pending_reply", approve="true" if approve else "false")
    status = None if approve else "ignored"
    done = _read_back(
        target,
        {},
        note=f"{'Approved' if approve else 'Ignored'}, but reading it back failed. "
        f"`skit th reply {'list' if approve else 'pending --ignored'} POST` shows it.",
    )
    return done.model_copy(update={"reply_approval_status": status})


@operation(platform=PLATFORM, noun="reply", verb="insights", safety="read", scopes=th_insights.SCOPES)
@insights.documented(th_insights.POST)
def reply_insights(reply: str, *, metric: list[str] | None = None) -> Insights:
    """A reply's insights over its lifetime, the same metrics as a post's.

    replies counts only the direct replies under it. clicks is {total, by_link: {url: n}}.

    Args:
        reply: The reply's id, or your own reply's link or shortcode, found by reading your replies.
        metric: A metric to read instead of the default set; repeat for several. Sent as typed. Known: {metrics}.
    """
    return lifetime_insights(post_id(reply, ("replies",)), metric, "th reply insights")


@operation(
    platform=PLATFORM,
    noun="reply",
    verb="create",
    safety="write",
    pacing="reply",
    scopes=(*WRITE_SCOPES, "threads_content_publish"),
)
def create_reply(
    target: str,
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
    spoiler: bool = False,
    long_text: str | None = None,
    long_text_file: str | None = None,
    long_text_link: str | None = None,
    gif: str | None = None,
    reply_approval: bool = False,
    raw: bool = False,
) -> WrittenReply:
    """Reply to a post or a reply. A reply is a post in its own right: no media is a text reply, one image or
    video an image or video reply, 2 to 20 a carousel.

    A local file reaches Meta through a temporary Cloudflare Quick Tunnel that lasts only this command
    (needs cloudflared installed); a URL must be public. Images: JPEG or PNG up to 8 MB. Videos: MP4 or MOV
    up to 5 min and 1 GB. Text: up to 500 characters, emoji counting as their UTF-8 bytes; Meta checks it.
    1,000 replies per 24 h (`post quota`). In development mode Threads reaches your own posts, the replies
    under them and Threads Testers' posts only. No ghost replies and no geo-gating: Meta refuses both.

    Markup: ||text|| in the text is a spoiler. In the long text **bold**, *italic*, ==highlight==,
    ++underline++, ~~strike~~ and ***bold italic*** style the words between them; styles may nest but not
    partly overlap. A backslash before a marker keeps it as written.

    Refused before any call: long text (long_text or long_text_file) with poll; long_text with long_text_file;
    long_text_link with link, or without long text; link, gif, poll and long text with media; alt_text and
    spoiler without media.

    Args:
        target: The post or reply to answer: its id, or your own one's link or shortcode.
        media: Images and videos, in order: local files, or URLs starting with http:// or https://.
        text: What to say. Needed without media or a GIF.
        text_file: Read the text from this file instead (on the command line, - reads standard input).
        alt_text: Text describing a media item for screen readers; repeat for each item, in order.
        topic: One topic tag: 1 to 50 characters, without . or &.
        link: A URL shown as a link card. Text replies only.
        who_can_reply: Who may reply to it: everyone (default), following (accounts you follow), followers, mentioned (accounts mentioned in the text) or author (only you).
        quote: Quote a post: its id, or your own post's or reply's link or shortcode. In development mode only your own posts, the replies under them and Threads Testers' posts.
        poll: Add a poll: 2 to 4 options split by |, each 1 to 25 characters, e.g. "Yes|No". Text replies only; it can't be closed.
        spoiler: Blur the media as a spoiler (on a carousel, every item).
        long_text: Text up to 10,000 characters attached below the text, with styling. Text replies only.
        long_text_file: Read the long text from this file instead (on the command line, - reads standard input).
        long_text_link: A URL shown at the end of the long text. Not with link.
        gif: Add a GIF by its GIPHY id. Text replies only.
        reply_approval: Hold replies to it until you approve them.
        raw: Send the text and long text as written: no spoilers, no styling, backslashes kept.
    """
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
        spoiler=spoiler,
        long_text=long_text,
        long_text_file=long_text_file,
        long_text_link=long_text_link,
        gif=gif,
        reply_approval=reply_approval,
        raw=raw,
    )
    to = post_id(target, EITHER)
    quoted = post_id(quote, EITHER) if quote is not None else None
    try:
        done = publish(ready, check=CHECK, reply_to_id=to, quote_post_id=quoted)
    except (NotFound, Forbidden) as e:
        raise reach.beyond(e) from e
    return _read_back(
        done.id,
        {"kind": done.kind, "replied_to": to},
        note="Published, but reading it back failed, so url is your profile. `skit th reply list` shows it.",
    )


@operation(platform=PLATFORM, noun="reply", verb="hide", safety="write", pacing="reply", scopes=WRITE_SCOPES)
def hide_reply(reply: str) -> WrittenReply:
    """Hide a top-level reply under your post, and the replies under it, from everyone but its author.
    Meta can't hide a nested reply on its own.

    Args:
        reply: The reply's id, or your own reply's link or shortcode.
    """
    return _set_hidden(reply, True)


@operation(platform=PLATFORM, noun="reply", verb="unhide", safety="write", pacing="reply", scopes=WRITE_SCOPES)
def unhide_reply(reply: str) -> WrittenReply:
    """Show a hidden reply again.

    Args:
        reply: The reply's id, or your own reply's link or shortcode.
    """
    return _set_hidden(reply, False)


def _set_hidden(reply: str, hidden: bool) -> WrittenReply:
    target = post_id(reply, ("replies",))
    try:
        graph.post(f"/{target}/manage_reply", hide="true" if hidden else "false")
    except NetworkError as e:
        # Live, Meta answers a nested reply with code 2, which reads as Meta being unavailable.
        if (meta := e.details.get("meta") or {}).get("code") == 2:
            raise InvalidRequest(
                f"Meta can only hide top-level replies. {FINAL_HINT}",
                reason="not_top_level",
                details={"meta": meta, "final": True},
            ) from e
        raise
    return _read_back(
        target,
        {"hide_status": "HIDDEN" if hidden else None},
        note=f"{'Hidden' if hidden else 'Shown'}, but reading it back failed. `skit th reply list POST` shows it.",
    )


def _read_back(reply: str, known: dict, *, note: str) -> WrittenReply:
    """The reply as Meta now has it; when reading it fails, what the write told us, as the write is done."""
    asset = assets.current()
    try:
        return to_post(graph.get(f"/{reply}", fields=FIELDS), asset, WrittenReply)
    except SkitError:
        return WrittenReply.model_validate(
            {
                **known,
                "id": reply,
                "url": f"https://www.threads.com/@{asset.username or ''}",
                "asset": ActingAsset.of(asset),
                "note": note,
            }
        )


@operation(platform=PLATFORM, noun="reply", verb="delete", safety="delete", scopes=("threads_basic", "threads_delete"))
def delete_reply(reply: str, *, confirm: str | None = None) -> Deleted:
    """Delete one of your replies. 100 deletes per 24 h, shared with posts (`post quota`).

    Without confirm it deletes nothing and stops (confirmation_required) with what it would delete and the
    exact call that deletes it. A reply already gone is success, with already_gone.

    Args:
        reply: The reply's id, its link, or the shortcode from its link.
        confirm: The reply's id, once the user agreed to delete it.
    """
    asset = assets.current()
    return deletes.delete(
        post_id(reply, ("replies",)),
        confirm,
        names={reply.strip(), *filter(None, [shortcode(reply, asset)])},
        fields=FIELDS,
        plan=lambda data: deleted(to_post(data, asset)),
    )
