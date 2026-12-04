"""Mentions, from a link: Meta lists none without webhooks. Business discovery on the author finds the post
(matched on `permalink`: discovery refuses `shortcode`), and Meta checks the mention itself."""

from ...core import assets, inputs, links, pages
from ...core.errors import InvalidRequest, NotFound
from ...core.models import ActingAsset
from ...core.operation import operation
from .. import PLATFORM, SITES, discovery, graph
from ..models import Comment, MentionedPost, WrittenComment
from .comment import comment_id
from .post import PAGE_CAP, POST_PATHS, SHORTCODE, to_post

SCOPES = ("instagram_basic", "instagram_manage_comments", "pages_read_engagement")
FIELDS = "id,caption,media_type,media_url,timestamp,username,like_count,comments_count"
COMMENT_FIELDS = "id,text,timestamp,username,like_count"


@operation(platform=PLATFORM, noun="mention", verb="get", safety="read", scopes=SCOPES)
def get_mention(link: str, *, from_: str) -> MentionedPost:
    """A post whose caption mentions you, with its comments, from its link (as Instagram's notification gives it).

    The author must be a Business or Creator account. Mentions only in a comment, and in stories, can't be read
    this way (story mentions arrive as messages).

    Args:
        link: The post's link (/p/, /reel/) or the shortcode from it.
        from_: The author's @username or profile link.
    """
    asset = assets.current()
    found = _find(link, from_)
    data = graph.get(
        f"/{asset.id}",
        fields=f"mentioned_media.media_id({found['id']}){{{FIELDS},comments{{{COMMENT_FIELDS}}}}}",
    )["mentioned_media"]
    acting = ActingAsset.of(asset)
    comments = [
        Comment.model_validate({**item, "post_id": found["id"], "url": found["permalink"], "asset": acting})
        for item in (data.get("comments") or {}).get("data") or []
    ]
    return to_post({**data, "permalink": found["permalink"], "comments": comments}, asset, MentionedPost)


@operation(platform=PLATFORM, noun="mention", verb="reply", safety="write", pacing="reply", scopes=SCOPES)
def reply_to_mention(
    link: str,
    text: str | None = None,
    *,
    from_: str,
    comment: str | None = None,
    text_file: str | None = None,
) -> WrittenComment:
    """Comment on a post whose caption mentions you, or reply under a comment on it that mentions you.

    Args:
        link: The post's link (/p/, /reel/) or the shortcode from it.
        text: What to say.
        from_: The author's @username or profile link.
        comment: Reply under this comment, which must mention you, instead of commenting on the post.
        text_file: Read the text from this file instead (on the command line, - reads standard input).
    """
    message = inputs.text(text, text_file)
    parent = comment_id(comment) if comment is not None else None
    asset = assets.current()
    found = _find(link, from_)
    under = {"comment_id": parent} if parent else {}
    created = graph.post(f"/{asset.id}/mentions", media_id=found["id"], **under, message=message)
    return WrittenComment(
        id=created["id"],
        text=message,
        username=asset.username,
        parent_id=parent,
        post_id=found["id"],
        url=found["permalink"],
        asset=ActingAsset.of(asset),
    )


def _find(link: str, author: str) -> dict:
    """The author's post with this link: its `id` and `permalink`, from business discovery."""
    given = link.strip()
    code = links.post_code(given, sites=SITES, kinds=POST_PATHS)
    if code is None and not SHORTCODE.fullmatch(given):
        raise InvalidRequest(f"{given!r} is not an Instagram post link. Pass the post's /p/ or /reel/ link.")
    code = code or given
    name = links.username(author, sites=SITES)
    read = 0
    for item in pages.every(discovery.media(name, "id,permalink"), cap=PAGE_CAP):
        read += 1
        if links.post_code(item.get("permalink") or "", sites=SITES, kinds=POST_PATHS) == code:
            return item
    raise NotFound(
        f"None of @{name}'s {read} posts has the link {given}. Check the author: the post must be theirs, "
        "and only Business or Creator accounts can be read."
    )
