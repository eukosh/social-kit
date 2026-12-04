"""`post create` extras: collaborators, tags, location, audio, trial, poll, comment prompt and sponsors,
checked before any call and turned into container parameters."""

import json
from dataclasses import dataclass, field
from typing import Literal

from ..core import links
from ..core.errors import InvalidRequest
from ..meta import polls
from . import SITES, discovery

MAX_COLLABORATORS = 3
MAX_SPONSORS = 2
TRIAL_STRATEGIES = {"manual": "MANUAL", "auto": "SS_PERFORMANCE"}
CENTRE = 0.5

Trial = Literal["manual", "auto"]


@dataclass(frozen=True)
class Tag:
    username: str
    x: float | None = None
    y: float | None = None

    def param(self, *, image: bool) -> dict:
        """Meta needs a position on images; on videos it is sent only when given."""
        if self.x is None or self.y is None:
            return {"username": self.username, "x": CENTRE, "y": CENTRE} if image else {"username": self.username}
        return {"username": self.username, "x": self.x, "y": self.y}


@dataclass(frozen=True)
class Extras:
    post: dict[str, str] = field(default_factory=dict)
    """On the photo or reel container, or the carousel container."""
    tags: list[Tag] = field(default_factory=list)
    """On the photo or reel container, or a carousel's first item."""
    sponsors: list[str] = field(default_factory=list)
    """Usernames, turned into ids by `resolved()`."""

    def tags_param(self, *, image: bool) -> str | None:
        return _json([tag.param(image=image) for tag in self.tags]) if self.tags else None

    def resolved(self) -> dict[str, str]:
        """`post` with the sponsors looked up by business discovery (exit 3 for one Meta can't find)."""
        if not self.sponsors:
            return self.post
        ids = [discovery.discover(name, "id")["id"] for name in self.sponsors]
        return {**self.post, "branded_content_sponsor_ids": _json(ids)}


def checked(
    kind: str,
    *,
    caption: str | None,
    collaborator: list[str] | None,
    tag: list[str] | None,
    location: str | None,
    audio: str | None,
    trial: Trial | None,
    poll: str | None,
    comment_prompt: bool,
    sponsor: list[str] | None,
) -> Extras:
    """The extras for a post of `kind`, refused before any call when they can't apply."""
    collaborators = [links.username(name, sites=SITES) for name in collaborator or ()]
    if len(collaborators) > MAX_COLLABORATORS:
        raise InvalidRequest(f"At most {MAX_COLLABORATORS} collaborators; {len(collaborators)} given.")
    sponsors = [links.username(name, sites=SITES) for name in sponsor or ()]
    if len(sponsors) > MAX_SPONSORS:
        raise InvalidRequest(f"At most {MAX_SPONSORS} sponsors; {len(sponsors)} given.")
    reel_only = {"audio": audio is not None, "trial": trial is not None}
    if kind != "reel" and (given := [name for name, on in reel_only.items() if on]):
        raise InvalidRequest(f"{', '.join(given)} applies to a reel only: publish a single video.")
    if location is not None and not location.strip().isdigit():
        raise InvalidRequest(f"{location!r} is not a Page id. Pass the location's Facebook Page id.")
    if poll is not None and comment_prompt:
        raise InvalidRequest("Pass poll or comment_prompt, not both.")
    if (poll is not None or comment_prompt) and not (caption or "").strip():
        what = "the poll's question" if poll is not None else "the prompt"
        raise InvalidRequest(f"{'poll' if poll is not None else 'comment_prompt'} needs a caption: it becomes {what}.")
    post = {
        "collaborators": _json(collaborators) if collaborators else None,
        "location_id": location.strip() if location is not None else None,
        "audio_configuration": _json({"audio_id": audio.strip()}) if audio is not None else None,
        "trial_params": _json({"graduation_strategy": TRIAL_STRATEGIES[trial]}) if trial is not None else None,
        "poll_attachment": _json(polls.attachment(poll)) if poll is not None else None,
        "is_comment_prompt_used": "true" if comment_prompt else None,
    }
    return Extras(
        post={key: value for key, value in post.items() if value is not None},
        tags=[_tag(text) for text in tag or ()],
        sponsors=sponsors,
    )


def _tag(text: str) -> Tag:
    """`@user`, a profile link, or either with `:x,y`."""
    user, colon, at = text.strip().rpartition(":")
    if not colon or at.startswith("//"):  # no position, or the colon of https://
        return Tag(links.username(text, sites=SITES))
    try:
        x, y = (float(part) for part in at.split(","))
    except ValueError:
        raise InvalidRequest(f"{text!r}: give the tag's position as @user:x,y, e.g. @rider:0.5,0.3.") from None
    if not (0 <= x <= 1 and 0 <= y <= 1):
        raise InvalidRequest(f"{text!r}: x and y go from 0 to 1, from the photo's left and top edges.")
    return Tag(links.username(user, sites=SITES), x, y)


def _json(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)
