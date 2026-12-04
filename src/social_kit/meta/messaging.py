"""Conversations and the Send API on the Page token, shared by Instagram DMs and Messenger.

Pull-style and stateless: nothing here marks anything read. Results are plain dicts with the keys both
platforms' models pick from (`username` on Instagram, `user_name` on Facebook).
"""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from ..core import assets, downloads, pages
from ..core.deletes import preview
from ..core.errors import InvalidRequest, NotFound, SkitError
from ..core.media import Media
from .errors import WINDOW_HINT
from .graph import Graph
from .pages import edge

WINDOW = timedelta(hours=24)
"""The reply window after a person's last message."""
LAST = 10
"""Messages nested per conversation in a listing, enough to find their last one for the reply window."""
RECENT = 20
LIST_CAP = 25
FIND_CAP = 100
MESSAGES_CAP = 50
# Undocumented; from third-party reports of "(#10900) Activity already replied to". Pin from a live refusal.
ALREADY_REPLIED_CODE = 10900
ALREADY_REPLIED = re.compile(r"already replied", re.IGNORECASE)
IMAGES_PER_MESSAGE = 10
"""Instagram's cap; Messenger takes more, but a message of 10 suits both."""
MESSAGE_FIELDS = (
    "id,created_time,from,message,"
    "attachments{id,mime_type,name,file_url,image_data{url,preview_url},video_data{url,preview_url}},"
    "shares{link},story,reactions,reply_to,is_unsupported"
)


@dataclass(frozen=True)
class Inbox:
    graph: Graph
    platform: str
    """Meta's `platform` on the Page's conversations: instagram or messenger."""
    conversation_id: re.Pattern
    """What a conversation id looks like, to tell it from a person."""
    person: Callable[[str], Callable[[dict], bool]]
    """A person as given (username, name or scoped id) -> whether a participant is them."""
    unique: Callable[[str], bool]
    """Whether that way of naming a person names one only (a username does, a name may not)."""
    unread: bool = False
    """Ask for Messenger's undocumented `unread_count`, dropping it silently once Meta refuses it."""
    note: str | None = None
    """Why someone may be missing from the conversations."""

    def fields(self, messages: int, *, unread: bool = False) -> str:
        fields = f"id,updated_time,participants,messages.limit({messages}){{{MESSAGE_FIELDS}}}"
        return f"{fields},unread_count" if unread else fields


def conversations(
    inbox: Inbox, *, limit: int, cursor: str | None, waiting: bool, since: datetime | None, unread: bool = False
) -> pages.Listing[dict]:
    """Newest activity first. `waiting`: their message is the last; `unread`: Meta counts it unread."""
    asset = assets.current()

    def reader(fields: str) -> pages.Fetch:
        return edge(inbox.graph, "/me/conversations", platform=inbox.platform, fields=fields)

    fetch = _unread_fallback(reader, inbox) if inbox.unread else reader(inbox.fields(LAST))

    def filtered(resume: pages.Resume | None, count: int) -> pages.Page[dict]:
        page = fetch(resume, count)
        items = []
        for raw in page.items:
            found = conversation(raw, asset)
            if since and found["updated_time"] and found["updated_time"] < since:
                return pages.Page(items, None)  # newest first: everything after is older still
            if waiting and not found["waiting"]:
                continue
            if unread and not _unread(found):
                continue
            items.append(found)
        return pages.Page(items, page.resume)

    return pages.read(filtered, listing=f"{inbox.platform} dm list", limit=limit, cursor=cursor, cap=LIST_CAP)


def _unread_fallback(reader: Callable[[str], pages.Fetch], inbox: Inbox) -> pages.Fetch:
    """Reads with `unread_count` until Meta refuses the field, then without it for good."""
    state: dict[str, Any] = {"fetch": reader(inbox.fields(LAST, unread=True)), "fell_back": False}

    def fetch(resume: pages.Resume | None, count: int) -> pages.Page[dict]:
        try:
            return state["fetch"](resume, count)
        except SkitError as e:
            refused = e.reason == "invalid_cursor" or e.details.get("meta", {}).get("code") == 100
            if state["fell_back"] or not refused:
                raise
            state.update(fetch=reader(inbox.fields(LAST)), fell_back=True)
            return state["fetch"](resume, count)

    return fetch


def _unread(found: dict) -> bool:
    """Meta's unread count when it gave one, else whether they wrote last."""
    count = found.get("unread_count")
    return found["waiting"] if count is None else count > 0


def find(inbox: Inbox, target: str) -> str:
    """The conversation `target` names: its id, or the person on the other side, found by paging the list."""
    given = target.strip()
    if inbox.conversation_id.fullmatch(given):
        return given
    match, unique = inbox.person(given), inbox.unique(given)
    asset = assets.current()
    fetch = edge(inbox.graph, "/me/conversations", platform=inbox.platform, fields="id,participants")
    found: list[str] = []
    for raw in pages.every(fetch, cap=FIND_CAP):
        if match(_other(raw, asset)):
            found.append(raw["id"])
            if unique:
                break
    if not found:
        details = {"note": inbox.note} if inbox.note else {}
        raise NotFound(f"No conversation with {given} among yours. `dm list` shows them.", details=details)
    if len(found) > 1:
        raise InvalidRequest(f"{given!r} names several conversations: {', '.join(found)}. Pass one of their ids.")
    return found[0]


def read(inbox: Inbox, target: str, *, every: bool = False, save: str | None = None) -> dict:
    """A conversation with its messages oldest first: the 20 most recent, or `every` one."""
    asset = assets.current()
    conversation_id = find(inbox, target)
    if every:
        raw = inbox.graph.get(f"/{conversation_id}", fields="id,updated_time,participants")
        fetch = edge(inbox.graph, f"/{conversation_id}/messages", fields=MESSAGE_FIELDS)
        raw["messages"] = {"data": list(pages.every(fetch, cap=MESSAGES_CAP))}
    else:
        raw = inbox.graph.get(f"/{conversation_id}", fields=inbox.fields(RECENT))
    found = conversation(raw, asset)
    found["messages"].reverse()
    if save is not None:
        for item in found["messages"]:
            for number, attachment in enumerate(item["attachments"] or [], 1):
                if attachment["url"]:
                    attachment["path"] = str(downloads.save(attachment["url"], save, f"{item['id']}-{number}"))
    older = not every and ((raw.get("messages") or {}).get("paging") or {}).get("next")
    if older:
        found["note"] = (
            f"These are the {RECENT} most recent messages; older ones exist. "
            "Pass --all (MCP: all) to read the whole conversation."
        )
    return found


def send(
    inbox: Inbox,
    target: str,
    text: str | None,
    items: list[Media],
    *,
    reply_to: str | None = None,
    human_agent: bool = False,
) -> dict:
    """The text as one message, then the media: images together (up to 10 a message), each video alone.

    Local files are uploaded as bytes before anything is sent. `reply_to` makes the first message answer that
    one; `human_agent` sends under Meta's HUMAN_AGENT tag, open 7 days after their last message.
    """
    if not text and not items:
        raise InvalidRequest("Nothing to send: give --text (MCP: text), --text-file or MEDIA.")
    recipient, conversation_id = _recipient(inbox, target)
    attachments = [_attachment_payload(inbox, item) for item in items]
    bodies = ([{"text": text}] if text else []) + _bundled(attachments)
    kind = {"messaging_type": "MESSAGE_TAG", "tag": "HUMAN_AGENT"} if human_agent else {"messaging_type": "RESPONSE"}
    sent: list[str] = []
    for body in bodies:
        answering = {"reply_to": json.dumps({"mid": reply_to})} if reply_to and not sent else {}
        try:
            answer = inbox.graph.post(
                "/me/messages", recipient=json.dumps({"id": recipient}), **kind, message=json.dumps(body), **answering
            )
        except SkitError as e:
            details = {**e.details, "sent": sent} if sent else e.details
            if human_agent and WINDOW_HINT in str(e):
                # Pointing back at --human-agent is no help: Meta's refusal stands as is.
                raise type(e)(str(e).replace(f" {WINDOW_HINT}", ""), details=details) from e
            if not sent:
                raise
            raise type(e)(str(e), details=details) from e
        sent.append(answer.get("message_id"))
    return {"recipient_id": recipient, "conversation_id": conversation_id, "message_ids": sent}


def react(inbox: Inbox, message_id: str, reaction: str | None) -> dict:
    """React to a message, or with no `reaction` take yours back. The other person comes from the message."""
    raw = inbox.graph.get(f"/{message_id}", fields="from,to")
    asset = assets.current()
    sender = raw.get("from") or {}
    people = [sender] if not _mine(sender, asset) else (raw.get("to") or {}).get("data") or []
    person = next((person for person in people if person.get("id") and not _mine(person, asset)), None)
    if person is None:
        raise NotFound(f"Message {message_id} has no one else on it to react for.")
    payload = {"message_id": message_id, **({"reaction": reaction} if reaction else {})}
    _sender_action(inbox, person["id"], "react" if reaction else "unreact", payload=payload)
    return {
        "action": "react" if reaction else "unreact",
        "recipient_id": person["id"],
        "message_id": message_id,
        "reaction": reaction,
    }


def mark_seen(inbox: Inbox, target: str) -> dict:
    """Mark their messages seen, the one thing that does: reading never marks anything."""
    recipient, conversation_id = _recipient(inbox, target)
    _sender_action(inbox, recipient, "mark_seen")
    return {"action": "seen", "recipient_id": recipient, "conversation_id": conversation_id}


MODERATIONS = {"block": "block_user", "unblock": "unblock_user", "spam": "move_to_spam"}
"""skit's verb -> Meta's action on `moderate_conversations`."""


def moderate(inbox: Inbox, target: str, action: str) -> dict:
    """Block, unblock, or move to spam the person on the other side of a conversation."""
    recipient, conversation_id = _recipient(inbox, target)
    answer = inbox.graph.post(
        "/me/moderate_conversations",
        user_ids=json.dumps([{"id": recipient}]),
        actions=json.dumps([MODERATIONS[action]]),
    )
    # Meta's docs give `success` as the string "true" or "false".
    if str(answer.get("success")).lower() != "true":
        raise SkitError(f"Meta did not take {MODERATIONS[action]} for {recipient}; it answered {answer}.")
    return {"action": action, "recipient_id": recipient, "conversation_id": conversation_id}


def _sender_action(inbox: Inbox, recipient: str, action: str, *, payload: dict | None = None) -> None:
    body = {"payload": json.dumps(payload)} if payload else {}
    inbox.graph.post("/me/messages", recipient=json.dumps({"id": recipient}), sender_action=action, **body)


def private_reply(graph: Graph, comment: str, text: str) -> dict:
    """A message to a comment's author, opening a conversation. Meta takes one per comment, so a repeat is done."""
    try:
        answer = graph.post(
            "/me/messages", recipient=json.dumps({"comment_id": comment}), message=json.dumps({"text": text})
        )
    except SkitError as e:
        if e.details.get("meta", {}).get("code") == ALREADY_REPLIED_CODE or ALREADY_REPLIED.search(str(e)):
            return {"comment_id": comment, "already_replied": True}
        raise
    return {"comment_id": comment, "recipient_id": answer.get("recipient_id"), "message_id": answer.get("message_id")}


def _recipient(inbox: Inbox, target: str) -> tuple[str, str | None]:
    """The person's scoped id, and the conversation when one was named or looked up."""
    given = target.strip()
    if given.isdigit():
        return given, None
    conversation_id = find(inbox, given)
    person = _other(inbox.graph.get(f"/{conversation_id}", fields="participants"), assets.current())
    if not person.get("id"):
        raise NotFound(f"Conversation {conversation_id} has no one else in it to send to.")
    return person["id"], conversation_id


def _attachment_payload(inbox: Inbox, item: Media) -> dict:
    if item.path is None:
        return {"type": item.kind, "payload": {"url": item.url}}
    message = json.dumps({"attachment": {"type": item.kind, "payload": {"is_reusable": True}}})
    platform = {"platform": inbox.platform} if inbox.platform == "instagram" else {}
    # Meta refuses non-ASCII file names, so the upload goes under a neutral one.
    files = {"filedata": (f"attachment.{item.ext}", item.path.read_bytes(), item.content_type)}
    answer = inbox.graph.upload("/me/message_attachments", files=files, message=message, **platform)
    return {"type": item.kind, "payload": {"attachment_id": answer["attachment_id"]}}


def _bundled(attachments: list[dict]) -> list[dict]:
    """Message bodies in the given order: runs of images share a message, each video goes alone."""
    bodies: list[dict] = []
    images: list[dict] = []

    def flush() -> None:
        if images:
            bodies.append({"attachment": images[0]} if len(images) == 1 else {"attachments": [*images]})
            images.clear()

    for attachment in attachments:
        if attachment["type"] != "image":
            flush()
            bodies.append({"attachment": attachment})
            continue
        images.append(attachment)
        if len(images) == IMAGES_PER_MESSAGE:
            flush()
    flush()
    return bodies


def conversation(raw: dict, asset: assets.Asset) -> dict:
    """A conversation with its nested messages (newest first, as Meta gives them) normalised."""
    messages = [message(item, asset) for item in (raw.get("messages") or {}).get("data") or []]
    person = _other(raw, asset)
    last = messages[0] if messages else None
    theirs = next((item for item in messages if not item["mine"] and item["created_time"]), None)
    ends = theirs["created_time"] + WINDOW if theirs else None
    left = max(0, int((ends - datetime.now(UTC)).total_seconds())) if ends else None
    return {
        "id": raw["id"],
        "user_id": person.get("id"),
        "username": person.get("username"),
        "user_name": person.get("name"),
        "updated_time": _time(raw.get("updated_time")),
        "unread_count": raw.get("unread_count"),
        "last_message": {**last, "text": preview(last["text"])} if last else None,
        "waiting": bool(last and not last["mine"]),
        "reply_window_ends": ends,
        "reply_window_left": left,
        "messages": messages,
    }


def message(raw: dict, asset: assets.Asset) -> dict:
    sender = raw.get("from") or {}
    attachments = [_attachment(item) for item in (raw.get("attachments") or {}).get("data") or []]
    story = raw.get("story") or {}
    shares = [item for item in (raw.get("shares") or {}).get("data") or [] if item.get("link")]
    reactions = [
        {
            "reaction": item.get("reaction"),
            "users": [user.get("username") or user.get("name") or user.get("id") for user in item.get("users") or []],
        }
        for item in (raw.get("reactions") or {}).get("data") or []
    ]
    return {
        "id": raw["id"],
        "created_time": _time(raw.get("created_time")),
        "kind": _kind(raw, story, shares, attachments),
        "text": raw.get("message") or None,
        "mine": _mine(sender, asset),
        "user_id": sender.get("id"),
        "username": sender.get("username"),
        "user_name": sender.get("name"),
        "link": (story.get("mention") or story.get("reply_to") or {}).get("link")
        or (shares[0]["link"] if shares else None),
        "attachments": attachments or None,
        "reactions": reactions or None,
        "reply_to": (raw.get("reply_to") or {}).get("mid"),
    }


def _kind(raw: dict, story: dict, shares: list, attachments: list) -> str:
    if raw.get("is_unsupported"):
        return "unsupported"
    if "mention" in story:
        return "story_mention"
    if "reply_to" in story:
        return "story_reply"
    if shares:
        return "share"
    return attachments[0]["kind"] if attachments else "text"


def _attachment(raw: dict) -> dict:
    image, video = raw.get("image_data") or {}, raw.get("video_data") or {}
    family = (raw.get("mime_type") or "").partition("/")[0]
    kind = "image" if image else "video" if video else family if family in ("image", "video", "audio") else "file"
    return {
        "kind": kind,
        "url": image.get("url") or video.get("url") or raw.get("file_url"),
        "preview_url": image.get("preview_url") or video.get("preview_url"),
        "name": raw.get("name"),
        "mime_type": raw.get("mime_type"),
    }


def _mine(sender: dict, asset: assets.Asset) -> bool:
    if sender.get("id") == asset.id:
        return True
    username = sender.get("username")
    return bool(username and asset.username and username.casefold() == asset.username.casefold())


def _other(raw: dict, asset: assets.Asset) -> dict:
    """The person on the other side: the participant who isn't the asset."""
    people = (raw.get("participants") or {}).get("data") or []
    return next((person for person in people if not _mine(person, asset)), {})


def _time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value).astimezone(UTC) if value else None
