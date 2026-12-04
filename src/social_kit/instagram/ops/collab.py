from ...core import assets, pages
from ...core.errors import InvalidRequest, SkitError
from ...core.models import ActingAsset
from ...core.operation import operation
from ...meta.pages import edge
from .. import PLATFORM, graph
from ..models import CollabAnswer, CollabInvite

PAGE_CAP = 50
"""Undocumented; Meta's default page is 10."""
SCOPES = ("instagram_basic",)


@operation(platform=PLATFORM, noun="collab", verb="list", safety="read", scopes=SCOPES, paginated=True)
def list_invites(*, limit: int = 25, cursor: str | None = None) -> pages.Listing[CollabInvite]:
    """Collaboration invites waiting for you: posts, reels and carousels (not stories).

    Meta allows 300 reads of invites per account a day. Posts you accepted are in `post list --collab`.

    Args:
        limit: How many invites, 1 to 500.
        cursor: The next_cursor of the previous page, to read on.
    """
    asset = assets.current()
    fetch = edge(graph, f"/{asset.id}/collaboration_invites", cursors=True)
    read = pages.read(fetch, listing="instagram collab list", limit=limit, cursor=cursor, cap=PAGE_CAP)
    acting = ActingAsset.of(asset)
    return pages.Listing(
        items=[CollabInvite.model_validate({**item, "asset": acting}) for item in read.items],
        next_cursor=read.next_cursor,
    )


@operation(platform=PLATFORM, noun="collab", verb="accept", safety="write", pacing="reply", scopes=SCOPES)
def accept_invite(invite: str) -> CollabAnswer:
    """Accept a collaboration invite: the post shows on your profile too, with both names on it.

    Meta allows 50 answers to invites per account a day.

    Args:
        invite: The invite's media_id, as `collab list` shows it.
    """
    return _answer(invite, True)


@operation(platform=PLATFORM, noun="collab", verb="decline", safety="write", pacing="reply", scopes=SCOPES)
def decline_invite(invite: str) -> CollabAnswer:
    """Decline a collaboration invite.

    Meta allows 50 answers to invites per account a day.

    Args:
        invite: The invite's media_id, as `collab list` shows it.
    """
    return _answer(invite, False)


def _answer(invite: str, accept: bool) -> CollabAnswer:
    media_id = invite.strip()
    if not media_id.isdigit():
        raise InvalidRequest(f"{media_id!r} is not an invite. Pass the media_id `skit ig collab list` shows.")
    asset = assets.current()
    answered = graph.post(f"/{asset.id}/collaboration_invites", media_id=media_id, accept="true" if accept else "false")
    if not answered.get("success"):
        raise SkitError(
            f"Meta did not take the answer to invite {media_id}. `skit ig collab list` shows whether it still waits."
        )
    return CollabAnswer(media_id=media_id, accepted=accept, asset=ActingAsset.of(asset))
