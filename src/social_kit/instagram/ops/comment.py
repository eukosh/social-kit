import itertools
from typing import Literal

from ...core import assets, inputs, links, pages
from ...core import deletes as core_deletes
from ...core.errors import InvalidRequest, SkitError
from ...core.models import ActingAsset
from ...core.operation import operation
from ...meta import messaging
from ...meta.pages import edge
from .. import PLATFORM, SITES, deletes, graph
from ..models import Comment, Deleted, PrivateReply, WrittenComment
from .post import post_id

FIELDS = "id,text,timestamp,username,from,hidden,like_count,parent_id,media{id,permalink}"
PAGE_CAP = 50
"""Meta returns at most 50 comments per request."""
SCOPES = ("instagram_basic", "instagram_manage_comments", "pages_read_engagement")
DM_SCOPES = ("instagram_basic", "instagram_manage_comments", "pages_messaging")
EDGES = {"newest": "comments", "top": "ordered_comments"}


@operation(platform=PLATFORM, noun="comment", verb="list", safety="read", scopes=SCOPES, paginated=True)
def list_comments(
    post: str, *, order: Literal["newest", "top"] = "newest", limit: int = 25, cursor: str | None = None
) -> pages.Listing[Comment]:
    """Top-level comments on a post. Replies under them: `comment replies`.

    Args:
        post: The post's id, or your own post's link or shortcode.
        order: newest first, or top: as Instagram shows them, most relevant first.
        limit: How many comments, 1 to 500.
        cursor: The next_cursor of the previous page, to read on.
    """
    target = post_id(post)
    fetch = edge(graph, f"/{target}/{EDGES[order]}", fields=FIELDS)
    listing = f"instagram comment list {order} {target}"
    return _listing(pages.read(fetch, listing=listing, limit=limit, cursor=cursor, cap=PAGE_CAP), post=target)


@operation(platform=PLATFORM, noun="comment", verb="replies", safety="read", scopes=SCOPES, paginated=True)
def list_replies(comment: str, *, limit: int = 25, cursor: str | None = None) -> pages.Listing[Comment]:
    """The replies under a comment.

    Args:
        comment: The comment's id or link.
        limit: How many replies, 1 to 500.
        cursor: The next_cursor of the previous page, to read on.
    """
    fetch = edge(graph, f"/{comment_id(comment)}/replies", fields=FIELDS)
    return _listing(pages.read(fetch, listing="instagram comment replies", limit=limit, cursor=cursor, cap=PAGE_CAP))


@operation(platform=PLATFORM, noun="comment", verb="create", safety="write", pacing="reply", scopes=SCOPES)
def create_comment(post: str, text: str | None = None, *, text_file: str | None = None) -> WrittenComment:
    """Comment on a post.

    Args:
        post: The post's id; your own posts also by link or shortcode.
        text: What to say.
        text_file: Read the text from this file instead (on the command line, - reads standard input).
    """
    message = inputs.text(text, text_file)
    on = post_id(post)
    created = graph.post(f"/{on}/comments", message=message)
    return _read_back(created["id"], {"text": message, "media": {"id": on}})


@operation(platform=PLATFORM, noun="comment", verb="reply", safety="write", pacing="reply", scopes=SCOPES)
def reply_to_comment(comment: str, text: str | None = None, *, text_file: str | None = None) -> WrittenComment:
    """Reply under a comment. Meta takes replies to top-level comments only and refuses hidden ones.

    Args:
        comment: The comment's id or link.
        text: What to say.
        text_file: Read the text from this file instead (on the command line, - reads standard input).
    """
    message = inputs.text(text, text_file)
    parent = comment_id(comment)
    created = graph.post(f"/{parent}/replies", message=message)
    return _read_back(created["id"], {"text": message, "parent_id": parent})


@operation(platform=PLATFORM, noun="comment", verb="hide", safety="write", pacing="reply", scopes=SCOPES)
def hide_comment(comment: str) -> WrittenComment:
    """Hide a comment on your post from everyone but its author. Your own comments always show.

    Args:
        comment: The comment's id or link.
    """
    return _set_hidden(comment, True)


@operation(platform=PLATFORM, noun="comment", verb="unhide", safety="write", pacing="reply", scopes=SCOPES)
def unhide_comment(comment: str) -> WrittenComment:
    """Show a hidden comment again.

    Args:
        comment: The comment's id or link.
    """
    return _set_hidden(comment, False)


@operation(platform=PLATFORM, noun="comment", verb="delete", safety="delete", scopes=SCOPES)
def delete_comment(comment: str, *, confirm: str | None = None) -> Deleted:
    """Delete a comment or reply on one of your posts, anyone's. Comments on live videos can't be deleted.

    Without confirm it deletes nothing and stops (confirmation_required) with what it would delete and the
    exact call that deletes it. A comment already gone is success, with already_gone.

    Args:
        comment: The comment's id or link.
        confirm: The comment's id, once the user agreed to delete it.
    """
    asset = assets.current()

    def plan(data: dict) -> Deleted:
        found = _comment(data, asset)
        return Deleted(
            id=found.id,
            kind="reply" if found.parent_id else "comment",
            text=core_deletes.preview(found.text),
            url=found.url,
            timestamp=found.timestamp,
            asset=found.asset,
        )

    return deletes.delete(comment_id(comment), confirm, fields=FIELDS, plan=plan)


@operation(platform=PLATFORM, noun="comment", verb="dm", safety="write", pacing="dm", scopes=DM_SCOPES)
def dm_commenter(comment: str, *, text: str | None = None, text_file: str | None = None) -> PrivateReply:
    """Answer a comment privately: a message to its author, which opens a conversation with them.

    One per comment, within 7 days of it; a repeat is success with already_replied. Their answer lands in
    the Instagram app, where skit can't read it unless they hold a role on your app.

    Args:
        comment: The comment's id or link.
        text: What to say.
        text_file: Read the text from this file instead (on the command line, - reads standard input).
    """
    sent = messaging.private_reply(graph, comment_id(comment), inputs.text(text, text_file))
    return PrivateReply.model_validate(
        {
            **sent,
            "note": "Their answer lands in your Instagram app; `ig dm list` shows it only if they hold a role on "
            "your app.",
            "asset": ActingAsset.of(assets.current()),
        }
    )


def _set_hidden(comment: str, hidden: bool) -> WrittenComment:
    target = comment_id(comment)
    graph.post(f"/{target}", hide="true" if hidden else "false")
    return _read_back(target, {"hidden": hidden})


def _read_back(comment: str, known: dict) -> WrittenComment:
    """The comment as Meta now has it; what the write itself told us when reading it fails, as the write is done."""
    try:
        data = graph.get(f"/{comment}", fields=FIELDS)
    except SkitError:
        data = {**known, "id": comment}
    return _comment(data, assets.current(), WrittenComment)


def comment_id(comment: str) -> str:
    """A comment's id, also from its link (`instagram.com/p/CODE/c/ID`)."""
    given = comment.strip()
    if (found := links.parts(given, sites=SITES)) is not None:
        given = next((after for word, after in itertools.pairwise(found[0]) if word == "c"), given)
    if not given.isdigit():
        raise InvalidRequest(f"{given!r} is not a comment id. Comments are named by id, as `comment list` shows.")
    return given


def _listing(listing: pages.Listing, *, post: str | None = None) -> pages.Listing[Comment]:
    asset = assets.current()
    items = [_comment(item, asset, post=post) for item in listing.items]
    return pages.Listing(items=items, next_cursor=listing.next_cursor)


def _comment[T: Comment](data: dict, asset: assets.Asset, model: type[T] = Comment, *, post: str | None = None) -> T:
    media = data.get("media") or {}
    author = data.get("from") or {}
    return model.model_validate(
        {
            **data,
            "user_id": author.get("id"),
            "username": data.get("username") or author.get("username"),
            "post_id": media.get("id") or post,
            "url": media.get("permalink"),
            "asset": ActingAsset.of(asset),
        }
    )
