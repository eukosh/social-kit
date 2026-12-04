"""What Instagram operations return."""

from typing import Literal

from pydantic import BaseModel, Field

from ..core.insights import LISTED_INSIGHTS, Lifetime
from ..core.models import ActingAsset, Time, Written


class Profile(BaseModel):
    id: str
    username: str
    name: str | None = None
    biography: str | None = None
    website: str | None = None
    profile_picture_url: str | None = None
    followers_count: int | None = None
    follows_count: int | None = None
    media_count: int | None = Field(None, description="Posts on the profile.")
    url: str
    asset: ActingAsset


class Post(BaseModel):
    """A photo, reel or carousel."""

    id: str
    kind: Literal["photo", "reel", "carousel"]
    username: str | None = Field(None, description="The author, on posts read from other accounts.")
    caption: str | None = None
    media_url: str | None = Field(None, description="The photo or video file. Meta leaves it out for some reels.")
    thumbnail_url: str | None = Field(None, description="A reel's cover image.")
    permalink: str | None = None
    shortcode: str | None = None
    timestamp: Time | None = Field(None, description="When it was published.")
    like_count: int | None = Field(None, description="Absent when the owner hides likes.")
    comments_count: int | None = None
    is_comment_enabled: bool | None = None
    url: str
    asset: ActingAsset


class ListedPost(Post):
    """A photo, reel or carousel."""

    insights: dict[str, Lifetime] | None = Field(None, description=LISTED_INSIGHTS)


class WrittenPost(Post, Written):
    """The post as it stands after the write."""

    note: str | None = None


class Story(BaseModel):
    """A story, up for 24 hours after posting."""

    id: str
    kind: Literal["photo", "video"]
    media_url: str | None = None
    thumbnail_url: str | None = Field(None, description="A video story's cover image.")
    permalink: str | None = None
    timestamp: Time | None = Field(None, description="When it was posted.")
    url: str
    asset: ActingAsset


class WrittenStory(Story, Written):
    """The story as posted."""

    note: str | None = None


class PublishQuota(BaseModel):
    """Publishes in the rolling window Meta counts, as Meta reports them now."""

    quota_usage: int | None = Field(None, description="Posts published through the API in the window.")
    quota_total: int | None = Field(None, description="How many the window allows.")
    quota_duration: int | None = Field(None, description="The window, in seconds.")
    left: int | None = Field(None, description="How many more can go out now.")
    asset: ActingAsset


class Broadcast(BaseModel):
    """A live video being broadcast now."""

    id: str
    username: str | None = None
    url: str | None = None
    asset: ActingAsset


class Comment(BaseModel):
    """A comment on a post, or a reply under one."""

    id: str
    text: str | None = None
    timestamp: Time | None = None
    username: str | None = Field(None, description="Who wrote it.")
    user_id: str | None = Field(None, description="Their Instagram-scoped id (Meta's from.id).")
    hidden: bool | None = None
    like_count: int | None = None
    parent_id: str | None = Field(None, description="The comment it replies to; absent on a top-level comment.")
    post_id: str | None = Field(None, description="The post it is on.")
    url: str | None = Field(None, description="The post it is on.")
    asset: ActingAsset


class WrittenComment(Comment, Written):
    """The comment as it stands after the write."""


class MentionedPost(Post):
    """Another account's post whose caption mentions you, with its comments."""

    comments: list[Comment] = Field(default_factory=list, description="As Meta returns them with the post.")


class Like(Written):
    """A post you liked or unliked."""

    post_id: str
    liked: bool = Field(description="True after a like, false after an unlike.")
    asset: ActingAsset


class Deleted(BaseModel):
    """A post, story or comment deleted, as it stood just before."""

    id: str
    kind: Literal["photo", "reel", "carousel", "story", "comment", "reply"] | None = Field(
        None, description="Absent when it was already gone."
    )
    text: str | None = Field(None, description="The caption or comment, cut to 100 characters.")
    url: str | None = None
    timestamp: Time | None = Field(None, description="When it was published.")
    already_gone: bool | None = Field(None, description="True when Meta had no such thing to delete; success too.")
    note: str | None = None
    asset: ActingAsset


class Audio(BaseModel):
    """A track or original sound a reel can use."""

    audio_id: str = Field(description="Pass to `post create --audio`.")
    kind: Literal["music", "original"]
    title: str | None = None
    display_artist: str | None = Field(None, description="Music only.")
    ig_username: str | None = Field(None, description="Original sounds only: whose sound it is.")
    duration_in_ms: int | None = None
    cover_artwork_thumbnail_uri: str | None = Field(None, description="Music only.")
    profile_picture_url: str | None = Field(None, description="Original sounds only.")
    download_url: str | None = Field(None, description="A preview; expires after about 1.5 days.")
    on_platform_audio_preview_link: str | None = None
    is_ads_eligible: bool | None = None
    asset: ActingAsset


class CollabInvite(BaseModel):
    """Another account's post inviting you to be a collaborator."""

    media_id: str
    media_owner_username: str | None = None
    caption: str | None = None
    media_url: str | None = Field(None, description="Meta leaves it out for some videos.")
    asset: ActingAsset


class CollabAnswer(Written):
    """An invite you accepted or declined."""

    media_id: str = Field(description="The post the invite was for.")
    accepted: bool = Field(description="True when you accepted, false when you declined.")
    asset: ActingAsset


class Hashtag(BaseModel):
    id: str
    name: str | None = Field(None, description="Lowercase, without #.")
    url: str | None = None
    asset: ActingAsset


class Attachment(BaseModel):
    kind: Literal["image", "video", "audio", "file"]
    url: str | None = Field(None, description="Meta's CDN link to the file.")
    preview_url: str | None = None
    name: str | None = None
    mime_type: str | None = None
    path: str | None = Field(None, description="Where --save put it.")


class Reaction(BaseModel):
    reaction: str | None = Field(None, description="The emoji or Meta's name for it.")
    users: list[str] = Field(default_factory=list, description="Who reacted, by username.")


class Message(BaseModel):
    """One message in a conversation."""

    id: str
    created_time: Time | None = None
    kind: Literal["text", "image", "video", "audio", "file", "share", "story_mention", "story_reply", "unsupported"]
    text: str | None = None
    mine: bool = Field(description="Sent by your account.")
    username: str | None = Field(None, description="Who sent it.")
    user_id: str | None = Field(None, description="Their Instagram-scoped id (IGSID).")
    link: str | None = Field(None, description="The shared post, or the story it mentions or answers.")
    attachments: list[Attachment] | None = None
    reactions: list[Reaction] | None = None
    reply_to: str | None = Field(None, description="The message it answers.")


class Conversation(BaseModel):
    """Your account's private messages with one person."""

    id: str
    username: str | None = Field(None, description="The other person.")
    user_id: str | None = Field(None, description="Their Instagram-scoped id (IGSID).")
    updated_time: Time | None = Field(None, description="The latest activity.")
    last_message: Message | None = Field(None, description="Its text cut to 100 characters.")
    waiting: bool = Field(description="The last message is theirs.")
    reply_window_ends: Time | None = Field(
        None, description="24 h after their last message; absent when it isn't among the last 10."
    )
    reply_window_left: int | None = Field(None, description="Seconds left to answer freely; 0 once it closed.")
    asset: ActingAsset


class Conversations(BaseModel):
    items: list[Conversation]
    next_cursor: str | None = Field(None, description="Pass as `cursor` to read on. Absent when nothing is left.")
    note: str


class ConversationMessages(Conversation):
    """A conversation with its messages."""

    messages: list[Message] = Field(description="Oldest first.")
    note: str | None = None


class SentMessage(Written):
    """What went out: the text, then the media."""

    recipient_id: str
    conversation_id: str | None = Field(None, description="When the target was a conversation or found through one.")
    message_ids: list[str] = Field(description="One per message sent, in order.")
    asset: ActingAsset


class DmAction(Written):
    """What Meta took on in a conversation; nothing was sent as a message."""

    action: Literal["react", "unreact", "seen", "block", "unblock", "spam"]
    recipient_id: str = Field(description="The other person's Instagram-scoped id (IGSID).")
    conversation_id: str | None = Field(None, description="When the target was a conversation or found through one.")
    message_id: str | None = Field(None, description="The message reacted to.")
    reaction: str | None = None
    asset: ActingAsset


class PrivateReply(Written):
    """A private reply to a comment's author."""

    comment_id: str
    recipient_id: str | None = None
    message_id: str | None = None
    already_replied: bool | None = Field(
        None, description="True when the comment already had its one private reply; success too, nothing sent."
    )
    note: str | None = None
    asset: ActingAsset
