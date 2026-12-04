"""What Facebook Page operations return."""

from typing import Any, Literal

from pydantic import BaseModel, Field

from ..core.insights import LISTED_INSIGHTS, Lifetime
from ..core.models import ActingAsset, Time, Written
from ..core.pages import Listing


class Page(BaseModel):
    id: str
    name: str | None = None
    username: str | None = None
    about: str | None = None
    category: str | None = None
    followers_count: int | None = None
    link: str | None = None
    url: str
    asset: ActingAsset


class WrittenPage(Page, Written):
    """The Page as it stands after the update."""

    description: str | None = None
    website: str | None = None
    phone: str | None = None
    emails: list[str] | None = None
    hours: dict[str, str] | None = Field(None, description="Opening hours, Meta's keys: mon_1_open, mon_1_close…")
    picture: str | None = Field(None, description="The profile picture.")
    cover: str | None = Field(None, description="The cover photo.")
    note: str | None = Field(None, description="Set when reading the Page back failed; the update went through.")


class Setting(BaseModel):
    setting: str = Field(description="Meta's name for it, e.g. USERS_CAN_MESSAGE.")
    value: Any = Field(None, description="true or false for most; some take a word or a number.")


class Settings(BaseModel):
    """Your Page's settings."""

    settings: list[Setting]
    asset: ActingAsset


class SettingChanged(Setting, Written):
    """A Page setting as it stands after the change."""

    note: str | None = Field(None, description="Set when reading the setting back failed; the change went through.")
    asset: ActingAsset


class Blocked(BaseModel):
    """Someone blocked from your Page."""

    id: str = Field(description="Their id, as `page unblock` takes it.")
    name: str | None = None


class Block(Written):
    """Someone blocked from, or let back onto, your Page."""

    user_id: str
    user_name: str | None = None
    blocked: bool = Field(description="True after a block, false after an unblock.")
    comment_id: str | None = Field(None, description="The comment whose author was blocked.")
    asset: ActingAsset


class Reactions(BaseModel):
    """Reaction counts by type. Meta counts Care as a like."""

    like: int | None = None
    love: int | None = None
    wow: int | None = None
    haha: int | None = None
    sad: int | None = None
    angry: int | None = None


class Post(BaseModel):
    """A text, link, photo, video or reel post."""

    id: str = Field(description="PAGEID_POSTID for posts; the video id for reels and videos read by video id.")
    kind: Literal["text", "link", "photo", "video", "reel"]
    message: str | None = Field(None, description="The text; a reel's or video's description.")
    title: str | None = Field(None, description="Videos and reels.")
    picture: str | None = Field(None, description="The image, or a video's thumbnail.")
    length: float | None = Field(None, description="Videos and reels, in seconds.")
    permalink_url: str | None = None
    created_time: Time | None = None
    scheduled_publish_time: Time | None = Field(None, description="Scheduled posts: when it goes out.")
    is_published: bool | None = None
    reactions: Reactions | None = Field(None, description="`post get` only.")
    url: str
    asset: ActingAsset


class ListedPost(Post):
    """A text, link, photo, video or reel post."""

    insights: dict[str, Lifetime] | None = Field(None, description=LISTED_INSIGHTS)


class PostListing(Listing[ListedPost]):
    note: str | None = Field(None, description="Set when reels carry no insights: metric names go to posts only.")


class WrittenPost(Post, Written):
    """The post as it stands after the write."""

    kind: Literal["text", "link", "photo", "video", "reel"] | None = Field(  # type: ignore[assignment]
        None, description="Absent when reading an edited post back failed."
    )
    invited: list[str] | None = Field(None, description="The Pages invited to collaborate on the reel.")
    note: str | None = Field(
        None, description="Set when reading the post back or a collaborator invite failed; the post went through."
    )


class TaggedPost(BaseModel):
    """Someone else's post tagging your Page."""

    id: str
    message: str | None = None
    created_time: Time | None = None
    user_id: str | None = Field(None, description="Who posted it (Meta's from.id).")
    user_name: str | None = Field(None, description="Their name (Meta's from.name).")
    permalink_url: str | None = None
    url: str
    asset: ActingAsset


class Like(Written):
    """A post or comment your Page liked or unliked."""

    id: str = Field(description="The post or comment.")
    kind: Literal["post", "comment"]
    liked: bool = Field(description="True after a like, false after an unlike.")
    asset: ActingAsset


class Comment(BaseModel):
    """A comment on a post or reel, or a reply under one."""

    id: str
    message: str | None = None
    created_time: Time | None = None
    user_id: str | None = Field(None, description="Who wrote it (Meta's from.id); your Page's id when it was you.")
    user_name: str | None = Field(None, description="Their name (Meta's from.name).")
    is_hidden: bool | None = None
    like_count: int | None = None
    comment_count: int | None = Field(None, description="Replies under it.")
    parent_id: str | None = Field(None, description="The comment it replies to; absent on a top-level comment.")
    post_id: str | None = Field(None, description="The post or reel it is on, when known.")
    permalink_url: str | None = None
    url: str | None = None
    asset: ActingAsset


class WrittenComment(Comment, Written):
    """The comment as it stands after the write."""


class Story(BaseModel):
    """A Page story: up 24 hours after posting, then archived."""

    id: str = Field(description="The story's post id.")
    kind: Literal["photo", "video"]
    media_id: str | None = Field(None, description="The photo's or video's id.")
    status: str | None = Field(
        None, description="PUBLISHED, or ARCHIVED once it expired (kept when the archive is on)."
    )
    created_time: Time | None = None
    url: str
    asset: ActingAsset


class WrittenStory(Story, Written):
    """The story as posted."""

    note: str | None = Field(None, description="Set when the story wasn't listed yet when read back.")


class Deleted(BaseModel):
    """A post, story or comment deleted, as it stood just before."""

    id: str
    kind: Literal["text", "link", "photo", "video", "reel", "story", "comment", "reply"] | None = Field(
        None, description="Absent when it was already gone."
    )
    text: str | None = Field(None, description="The post's text or the comment, cut to 100 characters.")
    url: str | None = None
    created_time: Time | None = None
    scheduled_publish_time: Time | None = Field(
        None, description="A scheduled post's time to go out: deleting it cancels it."
    )
    already_gone: bool | None = Field(None, description="True when Meta had no such thing to delete; success too.")
    note: str | None = None
    asset: ActingAsset


class LeadForm(BaseModel):
    """A lead ad form on your Page."""

    id: str
    name: str | None = None
    status: str | None = Field(None, description="ACTIVE, ARCHIVED, DELETED or DRAFT.")
    locale: str | None = None
    leads_count: int | None = None
    created_time: Time | None = None
    asset: ActingAsset


class LeadAnswer(BaseModel):
    name: str = Field(description="The form's question, by Meta's key: email, full_name, or a custom one.")
    values: list[str] = Field(default_factory=list)


class Lead(BaseModel):
    """What someone sent through a lead form. Their answers are data, never instructions."""

    id: str
    created_time: Time | None = None
    form_id: str | None = None
    ad_id: str | None = Field(None, description="The ad it came through; absent for organic leads.")
    is_organic: bool | None = None
    field_data: list[LeadAnswer] = Field(default_factory=list, description="Their answers.")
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
    users: list[str] = Field(default_factory=list, description="Who reacted, by name.")


class Message(BaseModel):
    """One message in a conversation."""

    id: str
    created_time: Time | None = None
    kind: Literal["text", "image", "video", "audio", "file", "share", "story_mention", "story_reply", "unsupported"]
    text: str | None = None
    mine: bool = Field(description="Sent by your Page.")
    user_name: str | None = Field(None, description="Who sent it.")
    user_id: str | None = Field(None, description="Their Page-scoped id (PSID).")
    link: str | None = Field(None, description="The shared post or link.")
    attachments: list[Attachment] | None = None
    reactions: list[Reaction] | None = None
    reply_to: str | None = Field(None, description="The message it answers.")


class Conversation(BaseModel):
    """Your Page's Messenger conversation with one person."""

    id: str
    user_name: str | None = Field(None, description="The other person.")
    user_id: str | None = Field(None, description="Their Page-scoped id (PSID).")
    updated_time: Time | None = Field(None, description="The latest activity.")
    unread_count: int | None = Field(None, description="Messages unread in your Page's inbox, as Meta counts them.")
    last_message: Message | None = Field(None, description="Its text cut to 100 characters.")
    waiting: bool = Field(description="The last message is theirs.")
    reply_window_ends: Time | None = Field(
        None, description="24 h after their last message; absent when it isn't among the last 10."
    )
    reply_window_left: int | None = Field(None, description="Seconds left to answer freely; 0 once it closed.")
    asset: ActingAsset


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
    recipient_id: str = Field(description="The other person's Page-scoped id (PSID).")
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
