import re
from typing import Literal

from ...core import assets, inputs, links, pages
from ...core import deletes as core_deletes
from ...core import media as media_slot
from ...core.errors import InvalidRequest, SkitError
from ...core.media import Media
from ...core.models import ActingAsset
from ...core.operation import operation
from ...meta import messaging
from ...meta.pages import edge
from .. import PLATFORM, blocking, deletes, graph, likes
from ..models import Block, Comment, Deleted, Like, PrivateReply, WrittenComment
from .post import SITES, node

FIELDS = "id,message,created_time,from,is_hidden,like_count,comment_count,parent{id},permalink_url"
PAGE_CAP = 100
READ_SCOPES = ("pages_read_engagement", "pages_read_user_content")
WRITE_SCOPES = (*READ_SCOPES, "pages_manage_engagement")
BLOCK_SCOPES = (*READ_SCOPES, "pages_manage_metadata")
DM_SCOPES = ("pages_messaging", "pages_manage_metadata")
ORDERS = {"chronological": "chronological", "reverse": "reverse_chronological"}
COMMENT_ID = re.compile(r"\d+(_\d+)*")


@operation(platform=PLATFORM, noun="comment", verb="list", safety="read", scopes=READ_SCOPES, paginated=True)
def list_comments(
    post: str,
    *,
    all: bool = False,
    order: Literal["chronological", "reverse"] | None = None,
    limit: int = 25,
    cursor: str | None = None,
) -> pages.Listing[Comment]:
    """Top-level comments on a post or reel. Replies under them: `comment replies`, or all for every one.

    Args:
        post: The post's id or link, or a reel's video id, as `post get` takes them.
        all: Every comment and reply at any depth, flat, each reply with its parent_id.
        order: chronological (oldest first) or reverse (newest first). Leave out for Meta's own order.
        limit: How many comments, 1 to 500.
        cursor: The next_cursor of the previous page, to read on.
    """
    target, _ = node(post)
    params = {"filter": "stream" if all else None, "order": order and ORDERS[order]}
    fetch = edge(graph, f"/{target}/comments", fields=FIELDS, **params)
    listing = f"facebook comment list {target} {all} {order}"
    return _listing(pages.read(fetch, listing=listing, limit=limit, cursor=cursor, cap=PAGE_CAP), post=target)


@operation(platform=PLATFORM, noun="comment", verb="replies", safety="read", scopes=READ_SCOPES, paginated=True)
def list_replies(comment: str, *, limit: int = 25, cursor: str | None = None) -> pages.Listing[Comment]:
    """The replies under a comment.

    Args:
        comment: The comment's id or link.
        limit: How many replies, 1 to 500.
        cursor: The next_cursor of the previous page, to read on.
    """
    parent = comment_id(comment)
    fetch = edge(graph, f"/{parent}/comments", fields=FIELDS)
    listing = f"facebook comment replies {parent}"
    return _listing(pages.read(fetch, listing=listing, limit=limit, cursor=cursor, cap=PAGE_CAP))


@operation(platform=PLATFORM, noun="comment", verb="create", safety="write", pacing="reply", scopes=WRITE_SCOPES)
def create_comment(
    post: str, text: str | None = None, *, text_file: str | None = None, image: str | None = None
) -> WrittenComment:
    """Comment on a post or reel as your Page, with text, an image or both.

    Mentioning a Page as @[page-id] in the text needs Meta's reviewed Page Mentioning feature.

    Args:
        post: The post's id or link, or a reel's video id, as `post get` takes them.
        text: What to say.
        text_file: Read the text from this file instead (on the command line, - reads standard input).
        image: An image to attach: a local file, or a public URL starting with http:// or https://.
    """
    message, attached = _content(text, text_file, image)
    target, _ = node(post)
    created = _send(f"/{target}/comments", attached, message=message)
    return _read_back(created["id"], {"message": message}, post=target)


@operation(platform=PLATFORM, noun="comment", verb="reply", safety="write", pacing="reply", scopes=WRITE_SCOPES)
def reply_to_comment(
    comment: str, text: str | None = None, *, text_file: str | None = None, image: str | None = None
) -> WrittenComment:
    """Reply under a comment as your Page, with text, an image or both.

    Mentioning a Page as @[page-id] in the text needs Meta's reviewed Page Mentioning feature.

    Args:
        comment: The comment's id or link.
        text: What to say.
        text_file: Read the text from this file instead (on the command line, - reads standard input).
        image: An image to attach: a local file, or a public URL starting with http:// or https://.
    """
    message, attached = _content(text, text_file, image)
    parent = comment_id(comment)
    created = _send(f"/{parent}/comments", attached, message=message)
    return _read_back(created["id"], {"message": message, "parent": {"id": parent}})


@operation(platform=PLATFORM, noun="comment", verb="update", safety="write", pacing="reply", scopes=WRITE_SCOPES)
def update_comment(comment: str, text: str | None = None, *, text_file: str | None = None) -> WrittenComment:
    """Edit the text of a comment your Page wrote.

    Args:
        comment: The comment's id or link.
        text: The new text.
        text_file: Read the text from this file instead (on the command line, - reads standard input).
    """
    message = inputs.text(text, text_file)
    target = comment_id(comment)
    graph.post(f"/{target}", message=message)
    return _read_back(target, {"message": message})


@operation(platform=PLATFORM, noun="comment", verb="hide", safety="write", pacing="reply", scopes=WRITE_SCOPES)
def hide_comment(comment: str) -> WrittenComment:
    """Hide a comment on your Page's post from everyone but its author and their friends.

    Args:
        comment: The comment's id or link.
    """
    return _set_hidden(comment, True)


@operation(platform=PLATFORM, noun="comment", verb="unhide", safety="write", pacing="reply", scopes=WRITE_SCOPES)
def unhide_comment(comment: str) -> WrittenComment:
    """Show a hidden comment again.

    Args:
        comment: The comment's id or link.
    """
    return _set_hidden(comment, False)


@operation(platform=PLATFORM, noun="comment", verb="delete", safety="delete", scopes=WRITE_SCOPES)
def delete_comment(comment: str, *, confirm: str | None = None) -> Deleted:
    """Delete a comment or reply on your Page's posts and reels, anyone's, as the Page.

    Without confirm it deletes nothing and stops (confirmation_required) with what it would delete and the
    exact call that deletes it. A comment already gone is success, with already_gone.

    Args:
        comment: The comment's id or link.
        confirm: The comment's id, once the user agreed to delete it.
    """

    def plan(data: dict) -> Deleted:
        found = _comment(data)
        return Deleted(
            id=found.id,
            kind="reply" if found.parent_id else "comment",
            text=core_deletes.preview(found.message),
            url=found.url,
            created_time=found.created_time,
            asset=found.asset,
        )

    return deletes.delete(comment_id(comment), confirm, fields=FIELDS, plan=plan)


@operation(platform=PLATFORM, noun="comment", verb="dm", safety="write", pacing="dm", scopes=DM_SCOPES)
def dm_commenter(comment: str, *, text: str | None = None, text_file: str | None = None) -> PrivateReply:
    """Answer a comment privately: a Messenger message from your Page to its author.

    One per comment, within 7 days of it; a repeat is success with already_replied. Their answer shows in
    `fb dm list`.

    Args:
        comment: The comment's id or link.
        text: What to say.
        text_file: Read the text from this file instead (on the command line, - reads standard input).
    """
    sent = messaging.private_reply(graph, comment_id(comment), inputs.text(text, text_file))
    return PrivateReply.model_validate(
        {**sent, "note": "Their answer shows in `skit fb dm list`.", "asset": ActingAsset.of(assets.current())}
    )


@operation(platform=PLATFORM, noun="comment", verb="like", safety="write", pacing="reply", scopes=WRITE_SCOPES)
def like_comment(comment: str) -> Like:
    """Like a comment or reply as your Page.

    Args:
        comment: The comment's id or link.
    """
    return likes.like(comment_id(comment), "comment", True)


@operation(platform=PLATFORM, noun="comment", verb="unlike", safety="write", pacing="reply", scopes=WRITE_SCOPES)
def unlike_comment(comment: str) -> Like:
    """Take back your Page's like on a comment or reply.

    Args:
        comment: The comment's id or link.
    """
    return likes.like(comment_id(comment), "comment", False)


@operation(platform=PLATFORM, noun="comment", verb="block", safety="write", pacing="reply", scopes=BLOCK_SCOPES)
def block_author(comment: str) -> Block:
    """Block a comment's author from your Page: they can no longer comment on, like or message it.

    `page blocked` lists who is blocked, `page unblock` lets them back.

    Args:
        comment: The comment's id or link.
    """
    target = comment_id(comment)
    author = graph.get(f"/{target}", fields="from").get("from") or {}
    if not author.get("id"):
        raise InvalidRequest(
            f"Meta didn't say who wrote {target}, so there is no one to block. "
            "It names a comment's author only to a login that can read user content."
        )
    done = blocking.block(author["id"])
    return done.model_copy(update={"user_name": author.get("name"), "comment_id": target})


def _content(text: str | None, text_file: str | None, image: str | None) -> tuple[str | None, Media | None]:
    """The comment's text and image; at least one."""
    message = inputs.optional_text(text, text_file)
    attached = media_slot.item(image) if image is not None else None
    if attached is not None and attached.kind != "image":
        raise InvalidRequest("A comment takes an image (JPEG, PNG or GIF), not a video.")
    if message is None and attached is None:
        raise InvalidRequest("Give the comment's text, an image, or both.")
    return message, attached


def _send(path: str, image: Media | None, **params: object) -> dict:
    """Meta fetches an image URL itself; a local image goes as bytes."""
    given = {key: value for key, value in params.items() if value is not None}
    if image is None:
        return graph.post(path, **given)
    if image.url:
        return graph.post(path, attachment_url=image.url, **given)
    assert image.path is not None
    return graph.upload(path, {"source": (image.path.name, image.path, image.content_type)}, **given)


def _set_hidden(comment: str, hidden: bool) -> WrittenComment:
    target = comment_id(comment)
    graph.post(f"/{target}", is_hidden="true" if hidden else "false")
    return _read_back(target, {"is_hidden": hidden})


def _read_back(comment: str, known: dict, *, post: str | None = None) -> WrittenComment:
    """The comment as Meta now has it; what the write itself told us when reading it fails, as the write is done."""
    try:
        data = graph.get(f"/{comment}", fields=FIELDS)
    except SkitError:
        data = {**known, "id": comment}
    return _comment(data, WrittenComment, post=post)


def comment_id(comment: str) -> str:
    """A comment's id, also from a link carrying `comment_id` (and `reply_comment_id` for a reply)."""
    given = comment.strip()
    if (found := links.parts(given, sites=SITES)) is not None:
        segments, query = found
        on = query.get("story_fbid") or next((part for part in reversed(segments) if part.isdigit()), None)
        if (reply := query.get("reply_comment_id") or query.get("comment_id")) and on:
            given = f"{on}_{reply}"
    if not COMMENT_ID.fullmatch(given):
        raise InvalidRequest(f"{given!r} is not a comment id. Comments are named by id, as `comment list` shows.")
    return given


def _listing(listing: pages.Listing, *, post: str | None = None) -> pages.Listing[Comment]:
    return pages.Listing(items=[_comment(item, post=post) for item in listing.items], next_cursor=listing.next_cursor)


def _comment[T: Comment](data: dict, model: type[T] = Comment, *, post: str | None = None) -> T:
    author = data.get("from") or {}
    return model.model_validate(
        {
            **data,
            "user_id": author.get("id"),
            "user_name": author.get("name"),
            "parent_id": (data.get("parent") or {}).get("id"),
            "post_id": post,
            "url": data.get("permalink_url"),
            "asset": ActingAsset.of(assets.current()),
        }
    )
