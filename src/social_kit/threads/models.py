"""What Threads operations return."""

from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, Field

from ..core.insights import LISTED_INSIGHTS, Lifetime
from ..core.models import ActingAsset, Time, Written

Kind = Literal["text", "image", "video", "carousel", "audio", "repost"]


def _id(value: object) -> object:
    """Meta gives a related post as `{"id": ...}`; skit shows just the id."""
    return value.get("id") if isinstance(value, dict) else value


MediaId = Annotated[str | None, BeforeValidator(_id)]


class Profile(BaseModel):
    id: str | None = Field(None, description="Absent on another account's profile: discovery gives no id.")
    username: str
    name: str | None = None
    threads_biography: str | None = None
    threads_profile_picture_url: str | None = None
    is_verified: bool | None = None
    follower_count: int | None = Field(None, description="On another account's profile only, like the other counts.")
    likes_count: int | None = None
    quotes_count: int | None = None
    replies_count: int | None = None
    reposts_count: int | None = None
    views_count: int | None = None
    url: str
    asset: ActingAsset


class FollowLink(BaseModel):
    """Threads' web page for following an account: you click Follow there yourself."""

    username: str
    url: str
    opened: bool = Field(description="Whether skit opened it in the browser.")
    note: str
    asset: ActingAsset


class Post(BaseModel):
    """A text, image, video or carousel post, or a repost of someone else's."""

    id: str
    kind: Kind = Field(description="text also covers posts with a GIF or a poll.")
    text: str | None = None
    username: str | None = Field(None, description="The author.")
    media_url: str | None = Field(None, description="The image or video file.")
    thumbnail_url: str | None = Field(None, description="A video's cover image.")
    alt_text: str | None = None
    link_attachment_url: str | None = None
    topic_tag: str | None = None
    permalink: str | None = None
    shortcode: str | None = None
    timestamp: Time | None = Field(None, description="When it was published.")
    is_quote_post: bool | None = None
    reposted_post: MediaId = Field(None, description="On a repost: the id of the post it reposts.")
    ghost_post_status: Literal["ACTIVE", "ARCHIVED"] | None = Field(
        None, description="On a ghost post: ACTIVE, or ARCHIVED once expired."
    )
    ghost_post_expiration_timestamp: Time | None = Field(
        None, description="On a ghost post: when it expires or expired."
    )
    url: str
    asset: ActingAsset


class ListedPost(Post):
    """A text, image, video or carousel post, or a repost of someone else's."""

    insights: dict[str, Lifetime] | None = Field(None, description=LISTED_INSIGHTS)


class WrittenPost(Post, Written):
    """The post as published."""

    note: str | None = None


class Reply(Post):
    """A reply: a post in its own right, under a root post."""

    root_post: MediaId = Field(None, description="The id of the post the conversation started from.")
    replied_to: MediaId = Field(None, description="The id of the post or reply it answers.")
    is_reply_owned_by_me: bool | None = None
    hide_status: str | None = Field(
        None, description="HIDDEN when hidden, NOT_HUSHED or UNHUSHED when shown; also COVERED, BLOCKED, RESTRICTED."
    )
    has_replies: bool | None = None
    reply_approval_status: Literal["pending", "ignored"] | None = Field(
        None, description="On a reply awaiting your approval: pending, or ignored (which can still be approved)."
    )


class WrittenReply(Reply, Written):
    """The reply as it stands after the write."""

    kind: Kind | None = Field(None, description="Absent when reading a hidden or shown reply back failed.")  # type: ignore[assignment]
    note: str | None = Field(None, description="Set when reading the reply back failed; the write went through.")


class SearchedKeyword(BaseModel):
    """A search you ran recently."""

    query: str
    timestamp: Time | None = Field(None, description="When you searched it.")


class Unreposted(Written):
    """A repost taken back."""

    id: str | None = Field(None, description="The repost deleted. Absent when there was none.")
    reposted_post: str = Field(description="The post it reposted.")
    already_gone: bool | None = Field(None, description="True when you had no repost of it; success too.")
    note: str | None = None
    asset: ActingAsset


class Quota(BaseModel):
    """One of Meta's publishing limits, over a rolling window."""

    quota_usage: int | None = Field(None, description="Used in the window. Meta updates it with a delay.")
    quota_total: int | None = None
    left: int | None = None
    quota_duration: int | None = Field(None, description="The window, in seconds.")


class Quotas(BaseModel):
    posts: Quota | None = None
    replies: Quota | None = None
    deletes: Quota | None = None
    note: str | None = None
    asset: ActingAsset


class Deleted(BaseModel):
    """A post or reply deleted, as it stood just before."""

    id: str
    kind: Kind | None = Field(None, description="Absent when it was already gone.")
    text: str | None = Field(None, description="Cut to 100 characters.")
    url: str | None = None
    timestamp: Time | None = Field(None, description="When it was published.")
    already_gone: bool | None = Field(None, description="True when Meta had no such thing to delete; success too.")
    note: str | None = None
    asset: ActingAsset
