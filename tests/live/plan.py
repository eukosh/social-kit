"""What the live suite calls: every read operation once per platform, plus variants that reach the Meta shapes
earlier tickets guessed (paging, business discovery, insights in listings, breakdowns), and a few paced writes.

READS run in order; a step finds what later ones act on. WRITES run round by round, one round per platform at a
time, so each account's publishes fall about 15 minutes apart. WAIVED are the operations no run covers.
"""

import inspect
from collections.abc import Callable
from typing import Any

from social_kit.facebook.ops import comment as fb_comment
from social_kit.facebook.ops import dm as fb_dm
from social_kit.facebook.ops import lead as fb_lead
from social_kit.facebook.ops import page as fb_page
from social_kit.facebook.ops import post as fb_post
from social_kit.facebook.ops import story as fb_story
from social_kit.instagram.ops import audio as ig_audio
from social_kit.instagram.ops import collab as ig_collab
from social_kit.instagram.ops import comment as ig_comment
from social_kit.instagram.ops import dm as ig_dm
from social_kit.instagram.ops import hashtag as ig_hashtag
from social_kit.instagram.ops import mention as ig_mention
from social_kit.instagram.ops import post as ig_post
from social_kit.instagram.ops import profile as ig_profile
from social_kit.instagram.ops import story as ig_story
from social_kit.threads.ops import mention as th_mention
from social_kit.threads.ops import post as th_post
from social_kit.threads.ops import profile as th_profile
from social_kit.threads.ops import reply as th_reply

from .acceptance import operation_name
from .harness import Context, Missing, Step

IG, FB, TH = "instagram", "facebook", "threads"


def first(where: Callable[[Any], bool] = lambda item: True, field: str = "id") -> Callable[[Any], str | None]:
    return lambda result: next((getattr(item, field) for item in result.items if where(item)), None)


def kind(*kinds: str) -> Callable[[Any], bool]:
    return lambda item: item.kind in kinds


def found(platform: str, what: str, name: str | None = None, **extra: Any) -> Callable[[Context], dict]:
    """Arguments: the `what` an earlier read found, as `name` (default: `what`), plus `extra`."""
    return lambda ctx: {name or what: ctx.find(platform, what), **extra}


def given(**kwargs: Any) -> Callable[[Context], dict]:
    return lambda ctx: kwargs


def items(what: str) -> Callable[[Any], str | None]:
    return lambda result: None if result.items else f"no {what} came back"


def metrics(result: Any) -> str | None:
    return None if result.metrics or result.note else "no metric and no note came back"


def listed_insights(result: Any) -> str | None:
    if not result.items or any(item.insights for item in result.items):
        return None
    return "no listed post carries insights"


def username(result: Any) -> str | None:
    return None if result.username else "no username came back"


def first_word(result: Any) -> str | None:
    for item in result.items:
        for word in (item.text or "").split():
            if word.isalpha() and len(word) >= 4:
                return word
    return None


def mention(ctx: Context) -> dict:
    link, _, author = ctx.settings.get("SKIT_LIVE_IG_MENTION", "").partition(" ")
    if not author.strip():
        raise Missing("no mention to read: set SKIT_LIVE_IG_MENTION to 'LINK @author' of a post mentioning you")
    return {"link": link, "from_": author.strip()}


IG_OTHER = "SKIT_LIVE_IG_OTHER"
TH_OTHER = "SKIT_LIVE_TH_OTHER"
TAG = "SKIT_LIVE_IG_HASHTAG"

READS: list[Step] = [
    # Instagram
    Step(ig_profile.get_profile),
    Step(
        ig_profile.get_profile,
        lambda c: {"user": c.setting(IG_OTHER)},
        check=username,
        label="business discovery",
    ),
    Step(
        ig_post.list_posts,
        keep={
            "post": first(),
            "reel": first(kind("reel")),
            "carousel": first(kind("carousel")),
            "post with comments": first(lambda item: (item.comments_count or 0) > 0),
        },
    ),
    Step(ig_post.list_posts, given(limit=150), label="past one page of 100"),
    Step(ig_post.list_posts, given(limit=2), keep={"second page": lambda r: r.next_cursor}, label="first page"),
    Step(ig_post.list_posts, found(IG, "second page", "cursor", limit=2), label="cursor"),
    Step(ig_post.list_posts, given(since="400d", until="1d", limit=10), label="since and until"),
    Step(ig_post.list_posts, given(insights=True, limit=5), check=listed_insights, label="insights"),
    Step(
        ig_post.list_posts,
        lambda c: {"user": c.setting(IG_OTHER), "limit": 5},
        check=items("post"),
        label="business discovery",
    ),
    Step(ig_post.list_posts, given(collab=True, limit=5), label="collab"),
    Step(ig_post.tagged_posts, given(limit=5)),
    Step(ig_post.live_broadcasts),
    Step(ig_post.get_post, found(IG, "post")),
    Step(ig_post.get_post, found(IG, "carousel", "post"), label="carousel"),
    Step(ig_post.publish_quota),
    Step(ig_post.post_insights, found(IG, "post"), check=metrics),
    Step(ig_post.post_insights, found(IG, "reel", "post"), check=metrics, label="reel"),
    Step(
        ig_comment.list_comments,
        found(IG, "post with comments", "post"),
        keep={"comment": first()},
        check=items("comment"),
    ),
    Step(ig_comment.list_comments, found(IG, "post with comments", "post", order="top"), label="top"),
    Step(ig_comment.list_replies, found(IG, "comment")),
    Step(ig_story.list_stories, keep={"story up now": first()}),
    Step(ig_story.story_insights, found(IG, "story up now", "story"), check=metrics),
    Step(ig_hashtag.search_hashtag, lambda c: {"tag": c.setting(TAG)}, check=lambda r: None if r.id else "no id"),
    Step(ig_hashtag.hashtag_posts, lambda c: {"tag": c.setting(TAG), "top": True}, check=items("post"), label="top"),
    Step(ig_hashtag.hashtag_posts, lambda c: {"tag": c.setting(TAG), "recent": True}, label="recent"),
    Step(
        ig_hashtag.searched_hashtags,
        check=lambda r: None if r.items and all(item.name for item in r.items) else "no named hashtag came back",
    ),
    Step(ig_audio.search_audio, lambda c: {"query": c.setting("SKIT_LIVE_IG_AUDIO")}, check=items("audio")),
    Step(ig_audio.search_audio, lambda c: {"query": c.setting("SKIT_LIVE_IG_AUDIO"), "music": True}, label="music"),
    Step(ig_collab.list_invites),
    Step(ig_mention.get_mention, mention),
    Step(ig_profile.profile_insights, check=metrics),
    Step(ig_profile.profile_insights, given(daily=True, since="7d"), check=metrics, label="daily"),
    Step(ig_profile.profile_insights, given(breakdown=["media_product_type"]), check=metrics, label="breakdown"),
    Step(ig_profile.profile_audience),
    Step(ig_profile.profile_audience, given(engaged=True, timeframe="this_month"), label="engaged"),
    Step(ig_dm.list_conversations, keep={"conversation": first()}),
    Step(ig_dm.get_conversation, found(IG, "conversation")),
    # Facebook
    Step(fb_page.get_page),
    Step(fb_page.get_settings),
    Step(fb_page.list_blocked),
    Step(fb_page.page_insights, check=metrics),
    Step(fb_page.page_insights, given(breakdown=["is_from_ads"]), check=metrics, label="breakdown"),
    Step(fb_page.page_insights, given(daily=True, since="7d"), check=metrics, label="daily"),
    Step(fb_page.page_audience),
    Step(fb_post.list_posts, keep={"post": first(), "video or reel": first(kind("video", "reel"))}),
    Step(fb_post.list_posts, given(limit=2), keep={"second page": lambda r: r.next_cursor}, label="first page"),
    Step(fb_post.list_posts, found(FB, "second page", "cursor", limit=2), label="cursor"),
    Step(fb_post.list_posts, given(since="400d", until="1d", limit=10), label="since and until"),
    Step(fb_post.list_posts, given(scheduled=True), label="scheduled"),
    Step(fb_post.list_posts, given(insights=True, limit=5), check=listed_insights, label="insights"),
    Step(
        fb_post.get_post,
        found(FB, "post"),
        check=lambda r: None if r.reactions is not None else "no reaction counts came back",
    ),
    Step(fb_post.post_insights, found(FB, "post"), check=metrics),
    Step(fb_post.post_insights, found(FB, "video or reel", "post"), check=metrics, label="video or reel"),
    Step(fb_post.list_tagged, given(limit=5)),
    Step(
        fb_comment.list_comments,
        found(FB, "post"),
        keep={"comment": first()},
        check=lambda r: None if all(c.is_hidden is not None for c in r.items) else "is_hidden came back unset",
    ),
    Step(fb_comment.list_comments, found(FB, "post", all=True, order="reverse"), label="all, reverse"),
    Step(fb_comment.list_replies, found(FB, "comment")),
    Step(fb_story.list_stories),
    Step(fb_dm.list_conversations, keep={"conversation": first()}),
    Step(fb_dm.get_conversation, found(FB, "conversation")),
    Step(fb_lead.list_forms, keep={"lead form": first()}),
    Step(fb_lead.list_leads, found(FB, "lead form", "form"), keep={"lead": first()}),
    Step(fb_lead.get_lead, found(FB, "lead")),
    # Threads
    Step(th_profile.get_profile),
    Step(th_profile.get_profile, lambda c: {"user": c.setting(TH_OTHER)}, check=username, label="other"),
    Step(
        th_profile.follow,
        lambda c: {"user": c.setting(TH_OTHER), "no_browser": True},
        check=lambda r: None if r.url else "no address came back",
    ),
    Step(th_profile.profile_insights, check=metrics),
    Step(th_profile.profile_insights, given(daily=True, since="7d"), check=metrics, label="daily"),
    Step(th_profile.profile_audience),
    Step(th_post.list_posts, keep={"post": first(), "word from a post": first_word}),
    Step(th_post.list_posts, given(limit=2), keep={"second page": lambda r: r.next_cursor}, label="first page"),
    Step(th_post.list_posts, found(TH, "second page", "cursor", limit=2), label="cursor"),
    Step(th_post.list_posts, given(since="400d", until="1d", limit=10), label="since and until"),
    Step(th_post.list_posts, given(insights=True, limit=5), check=listed_insights, label="insights"),
    Step(th_post.list_posts, given(ghost=True, insights=True), label="ghost posts"),
    Step(th_post.list_posts, lambda c: {"user": c.setting(TH_OTHER), "limit": 5}, check=items("post"), label="other"),
    Step(th_post.get_post, found(TH, "post")),
    Step(th_post.post_insights, found(TH, "post"), check=metrics),
    Step(th_post.post_quota),
    Step(th_post.search_posts, found(TH, "word from a post", "query"), check=items("post")),
    Step(th_post.search_posts, given(history=True), label="history"),
    Step(th_mention.list_mentions, given(limit=5)),
    Step(th_reply.list_replies, keep={"reply": first()}, label="yours"),
    Step(th_reply.list_replies, found(TH, "post", "target"), label="under a post"),
    Step(th_reply.list_replies, found(TH, "post", "target", all=True), label="whole conversation"),
    Step(th_reply.pending_replies, found(TH, "post")),
    Step(th_reply.reply_insights, found(TH, "reply"), check=metrics),
]


def made(platform: str, what: str, name: str, **extra: Any) -> Callable[[Context], dict]:
    """Arguments: the `what` an earlier write made, as `name`, plus `extra`."""
    return lambda ctx: {name: ctx.take(platform, what), **extra}


def deleting(op: Callable, platform: str, what: str) -> Step:
    target = next(iter(inspect.signature(op).parameters))
    return Step(op, lambda ctx: {target: ctx.take(platform, what), "confirm": ctx.take(platform, what)}, label=what)


IMAGE, VIDEO = "SKIT_LIVE_IMAGE", "SKIT_LIVE_VIDEO"

WRITES: dict[str, list[list[Step]]] = {
    IG: [
        [
            Step(
                ig_post.create_post,
                lambda c: {"media": [c.setting(IMAGE)], "caption": c.text("a photo post, deleted in a few minutes")},
                makes="post",
                undo=ig_post.delete_post,
            ),
            Step(
                ig_comment.create_comment,
                lambda c: {"post": c.take(IG, "post"), "text": c.text("a comment")},
                makes="comment",
                undo=ig_comment.delete_comment,
            ),
            Step(
                ig_comment.reply_to_comment,
                lambda c: {"comment": c.take(IG, "comment"), "text": c.text("a reply to the comment")},
                makes="reply",
                undo=ig_comment.delete_comment,
            ),
            Step(ig_comment.hide_comment, made(IG, "reply", "comment")),
            Step(ig_comment.unhide_comment, made(IG, "reply", "comment")),
            Step(ig_post.update_post, made(IG, "post", "post", comments="off"), label="comments off"),
            Step(ig_post.update_post, made(IG, "post", "post", comments="on"), label="comments on"),
            Step(ig_post.like_post, made(IG, "post", "post")),
            Step(ig_post.unlike_post, made(IG, "post", "post")),
            deleting(ig_comment.delete_comment, IG, "reply"),
            deleting(ig_comment.delete_comment, IG, "comment"),
            deleting(ig_post.delete_post, IG, "post"),
        ],
        [
            Step(
                ig_story.create_story, lambda c: {"media": c.setting(IMAGE)}, makes="story", undo=ig_story.delete_story
            ),
            deleting(ig_story.delete_story, IG, "story"),
        ],
        [
            Step(
                ig_post.create_post,
                lambda c: {"media": [c.setting(VIDEO)], "caption": c.text("a reel, deleted in a few minutes")},
                makes="reel",
                undo=ig_post.delete_post,
                label="reel",
            ),
            deleting(ig_post.delete_post, IG, "reel"),
        ],
    ],
    FB: [
        [
            Step(
                fb_post.create_post,
                lambda c: {"text": c.text("a text post, deleted in about 15 minutes")},
                makes="post",
                undo=fb_post.delete_post,
            ),
            Step(
                fb_comment.create_comment,
                lambda c: {"post": c.take(FB, "post"), "text": c.text("a comment")},
                makes="comment",
                undo=fb_comment.delete_comment,
            ),
            Step(
                fb_comment.reply_to_comment,
                lambda c: {"comment": c.take(FB, "comment"), "text": c.text("a reply to the comment")},
                makes="reply",
                undo=fb_comment.delete_comment,
            ),
            Step(
                fb_comment.update_comment,
                lambda c: {"comment": c.take(FB, "reply"), "text": c.text("the reply, edited")},
            ),
            Step(fb_comment.hide_comment, made(FB, "reply", "comment")),
            Step(fb_comment.unhide_comment, made(FB, "reply", "comment")),
            Step(fb_comment.like_comment, made(FB, "comment", "comment")),
            Step(fb_comment.unlike_comment, made(FB, "comment", "comment")),
            Step(fb_post.like_post, made(FB, "post", "post")),
            Step(fb_post.unlike_post, made(FB, "post", "post")),
            deleting(fb_comment.delete_comment, FB, "reply"),
            deleting(fb_comment.delete_comment, FB, "comment"),
        ],
        [
            Step(fb_post.update_post, lambda c: {"post": c.take(FB, "post"), "text": c.text("the post, edited")}),
            deleting(fb_post.delete_post, FB, "post"),
        ],
        [
            Step(
                fb_story.create_story, lambda c: {"media": c.setting(IMAGE)}, makes="story", undo=fb_story.delete_story
            ),
            deleting(fb_story.delete_story, FB, "story"),
        ],
    ],
    TH: [
        [
            Step(
                th_post.create_post,
                lambda c: {"text": c.text("a text post, deleted in about 30 minutes")},
                makes="post",
                undo=th_post.delete_post,
            ),
            Step(
                th_reply.create_reply,
                lambda c: {"target": c.take(TH, "post"), "text": c.text("a reply")},
                makes="reply",
                undo=th_reply.delete_reply,
            ),
            Step(th_reply.hide_reply, made(TH, "reply", "reply")),
            Step(th_reply.unhide_reply, made(TH, "reply", "reply")),
            deleting(th_reply.delete_reply, TH, "reply"),
        ],
        [Step(th_post.repost, made(TH, "post", "post"))],
        [Step(th_post.unrepost, made(TH, "post", "post")), deleting(th_post.delete_post, TH, "post")],
    ],
}

_DM = "Writes into a real person's conversation, and the suite messages no one. Check it by hand with a role holder."
_PAGE = "Changes the Page's public details or settings, which the suite leaves as they are."
WAIVED: dict[str, str] = {
    **{
        f"{platform} dm {verb}": _DM
        for platform in (IG, FB)
        for verb in ("send", "react", "unreact", "seen", "block", "unblock", "spam")
    },
    "instagram comment dm": "Messages a comment's author privately: needs someone else's comment, and reaches a person.",
    "facebook comment dm": "Messages a comment's author privately: needs someone else's comment, and reaches a person.",
    "facebook comment block": "Blocks a real person from the Page: needs someone else's comment.",
    "facebook page unblock": "Needs a person blocked from the Page.",
    "facebook page update": _PAGE,
    "facebook page settings set": _PAGE,
    "instagram collab accept": "Needs a collaboration invite from another account.",
    "instagram collab decline": "Needs a collaboration invite from another account.",
    "instagram mention reply": "Replies publicly on another account's post that mentions the test account.",
    "threads reply approve": "Needs another account's pending reply on a post published with reply approval.",
    "threads reply ignore": "Needs another account's pending reply on a post published with reply approval.",
}


def covered() -> set[str]:
    """Every operation some step calls."""
    steps = [*READS, *(step for rounds in WRITES.values() for steps in rounds for step in steps)]
    return {operation_name(step.op) for step in steps}
