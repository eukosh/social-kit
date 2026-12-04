"""Publishing on Threads in one go: a container per media item and one for the post, wait for each, publish.

Shared by posts and replies. Containers, their 24 h expiry and the separate publish step stay hidden.
`draft` checks every option before any call; `publish` makes the calls.
"""

import json
import re
from dataclasses import dataclass
from typing import Literal

from ..core import assets, inputs
from ..core import media as media_slot
from ..core.errors import InvalidRequest, NetworkError
from ..core.media import Media
from ..core.media.tunnel import Tunnel
from ..meta import containers, polls
from . import graph, markup

CAROUSEL_MAX = 20
TOPIC_MAX = 50
TEXT_MAX_BYTES = 500
COUNTRY = re.compile(r"[A-Z]{2}")
WhoCanReply = Literal["everyone", "following", "followers", "mentioned", "author"]
REPLY_CONTROL = {
    "everyone": "everyone",
    "following": "accounts_you_follow",
    "followers": "followers_only",
    "mentioned": "mentioned_only",
    "author": "parent_post_author_only",
}


@dataclass(frozen=True)
class Published:
    id: str
    kind: Literal["text", "image", "video", "carousel"]


@dataclass(frozen=True)
class Draft:
    """A post checked and ready to send."""

    items: list[Media]
    alts: list[str | None]
    params: dict[str, str | None]
    """The parameters of the post's own container."""


def draft(
    media: list[str] | None,
    *,
    text: str | None,
    text_file: str | None,
    alt_text: list[str] | None,
    topic: str | None,
    link: str | None,
    who_can_reply: WhoCanReply | None,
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
) -> Draft:
    """Everything checked, files read and markup turned into ranges, without any call to Meta.

    `quote` is only checked against the other options: the caller resolves it to an id."""
    values, given = list(media or ()), list(alt_text or ())
    _check_options(values, given, topic, link)
    _check_extras(
        values,
        alt_text=bool(given),
        topic=topic is not None,
        link=link is not None,
        who_can_reply=who_can_reply is not None,
        quote=quote is not None,
        poll=poll is not None,
        ghost=ghost,
        spoiler=spoiler,
        long_text=long_text is not None,
        long_text_file=long_text_file is not None,
        long_text_link=long_text_link is not None,
        gif=gif is not None,
        reply_approval=reply_approval,
        countries=countries is not None,
        raw=raw,
    )
    needs_text = not values and gif is None
    body = inputs.text(text, text_file) if needs_text or text is not None or text_file is not None else None
    entities: list[dict] = []
    if body is not None and not raw:
        body, entities = markup.spoilers(body)
    if gif is not None and not gif.strip():
        raise InvalidRequest("A GIF is given by its GIPHY id; got a blank one.")
    params = {
        "text": body,
        "text_entities": _json(entities) if entities else None,
        "topic_tag": topic,
        "link_attachment": link,
        "reply_control": REPLY_CONTROL[who_can_reply] if who_can_reply else None,
        "poll_attachment": _json(polls.attachment(poll)) if poll is not None else None,
        "gif_attachment": _json({"gif_id": gif.strip(), "provider": "GIPHY"}) if gif is not None else None,
        "text_attachment": _attachment(long_text, long_text_file, long_text_link, raw),
        "is_ghost_post": "true" if ghost else None,
        "is_spoiler_media": "true" if spoiler else None,
        "enable_reply_approvals": "true" if reply_approval else None,
        "allowlisted_country_codes": _countries(countries) if countries is not None else None,
    }
    alts = [alt or None for alt in given] + [None] * (len(values) - len(given))
    return Draft(media_slot.items(values), alts, params)


def publish(ready: Draft, *, check: str, **extra: str | None) -> Published:
    """`check` is the command that shows whether it went out; `extra` are further parameters of the post's
    own container (e.g. `reply_to_id`)."""
    asset = assets.current()
    items, alts = ready.items, ready.alts
    own = {**ready.params, **extra}
    with Tunnel() as tunnel:
        urls = tunnel.urls(items)

        def container(**params: str | None) -> str:
            try:
                return containers.create(graph, f"/{asset.id}/threads", tunnel=tunnel, urls=urls, **params)
            except InvalidRequest as e:
                raise _length_hinted(e, params.get("text")) from e

        def wait(made: str, kind: Literal["image", "video"]) -> None:
            containers.wait(graph, made, kind=kind, tunnel=tunnel, urls=urls, check=check)

        if len(items) > 1:
            children = [
                container(**_media(item, url), is_carousel_item="true", alt_text=alt)
                for item, url, alt in zip(items, urls, alts, strict=True)
            ]
            for child, item in zip(children, items, strict=True):
                wait(child, item.kind)
            made, kind = container(media_type="CAROUSEL", children=",".join(children), **own), "carousel"
            wait(made, "image")  # the carousel itself gets the image limit once its children are done
        elif items:
            made, kind = container(**_media(items[0], urls[0]), alt_text=alts[0], **own), items[0].kind
            wait(made, items[0].kind)
        else:
            made, kind = container(media_type="TEXT", **own), "text"
            wait(made, "image")
        try:
            published = graph.post(f"/{asset.id}/threads_publish", creation_id=made)["id"]
        except NetworkError as e:
            raise NetworkError(str(e), reason=e.reason, details={**e.details, "check": check}) from e
    return Published(published, kind)


def _length_hinted(error: InvalidRequest, text: str | None) -> InvalidRequest:
    """Meta's refusal, with the text's size when it is past what Threads takes: skit doesn't pre-check it."""
    size = len((text or "").encode())
    if size <= TEXT_MAX_BYTES:
        return error
    return InvalidRequest(
        f"{error} The text is {size} bytes in UTF-8; Threads takes {TEXT_MAX_BYTES}, and an emoji counts as several.",
        details=error.details,
    )


def _check_options(values: list[str], alts: list[str], topic: str | None, link: str | None) -> None:
    if len(values) > CAROUSEL_MAX:
        raise InvalidRequest(f"A carousel takes at most {CAROUSEL_MAX} items; got {len(values)}.")
    if alts and not values:
        raise InvalidRequest("An alt text describes media, and this has none. Leave out --alt-text.")
    if len(alts) > len(values):
        raise InvalidRequest(
            f"There are {len(alts)} alt texts for {len(values)} media items: give at most one alt text per item, "
            "in the items' order."
        )
    if topic is not None and not (1 <= len(topic) <= TOPIC_MAX and not {".", "&"} & set(topic)):
        raise InvalidRequest(f"A topic is 1 to {TOPIC_MAX} characters, without . or &; got {topic!r}.")
    if link is not None and values:
        raise InvalidRequest("A link card goes on text posts only. Leave out the media or --link.")


def _check_extras(values: list[str], **given: bool) -> None:
    """The option conflicts listed in the help of `post create` and `reply create`, by the options given."""
    flags = [f"--{name.replace('_', '-')}" for name, on in given.items() if on]
    if given["ghost"]:
        others = [flag for flag in flags if flag != "--ghost"] + (["media"] if values else [])
        if others:
            raise InvalidRequest(f"A ghost post is text only, with || spoilers at most. Leave out {', '.join(others)}.")
    if given["long_text"] and given["long_text_file"]:
        raise InvalidRequest("Give the long text by --long-text or --long-text-file, not both.")
    long = given["long_text"] or given["long_text_file"]
    if long and given["poll"]:
        raise InvalidRequest("Meta takes no long text on a poll. Leave out the long text or --poll.")
    if given["long_text_link"] and given["link"]:
        raise InvalidRequest("A post takes one link card. Leave out --link or --long-text-link.")
    if given["long_text_link"] and not long:
        raise InvalidRequest("--long-text-link goes at the end of the long text: give --long-text or --long-text-file.")
    if values:
        text_only = [flag for flag in ("--gif", "--poll") if flag in flags] + (["long text"] if long else [])
        if text_only:
            raise InvalidRequest(f"{' and '.join(text_only)} go on text posts only. Leave out the media or them.")
    elif given["spoiler"]:
        raise InvalidRequest("--spoiler hides the media, and this has none. Leave out --spoiler.")


def _attachment(text: str | None, text_file: str | None, link: str | None, raw: bool) -> str | None:
    """Meta's `text_attachment` for the long text, if any."""
    long = inputs.optional_text(text, text_file)
    if long is None:
        return None
    styling: list[dict] = []
    if not raw:
        long, styling = markup.styled(long)
    attachment = {"plaintext": long, "link_attachment_url": link, "text_with_styling_info": styling or None}
    return _json({key: value for key, value in attachment.items() if value is not None})


def _countries(text: str) -> str:
    codes = [code.strip().upper() for code in text.split(",")]
    if bad := [code for code in codes if not COUNTRY.fullmatch(code)]:
        raise InvalidRequest(f"Countries are two-letter ISO codes split by commas, e.g. DE,AT: {bad[0]!r} is not one.")
    return ",".join(codes)


def _media(item: Media, url: str) -> dict[str, str]:
    if item.kind == "video":
        return {"media_type": "VIDEO", "video_url": url}
    return {"media_type": "IMAGE", "image_url": url}


def _json(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
