"""People blocked from a Page: `/{page}/blocked`, by user id.

Unverified live: whether Meta takes the id a comment's `from` gives (there was no second account to block).
"""

import re

from ..core import assets
from ..core.errors import InvalidRequest, SkitError
from ..core.models import ActingAsset
from . import graph
from .models import Block

USER_ID = re.compile(r"\d+")


def block(user: str) -> Block:
    asset = assets.current()
    answer = graph.post(f"/{asset.id}/blocked", user=user)
    if answer.get(user) is False:
        raise SkitError(
            f"Meta answered that it did not block {user}.", details={"check": f"skit fb page blocked --as {asset.id}"}
        )
    return Block(user_id=user, blocked=True, asset=ActingAsset.of(asset))


def unblock(user: str) -> Block:
    asset = assets.current()
    given = user.strip()
    if not USER_ID.fullmatch(given):
        raise InvalidRequest(f"{given!r} is not a user id. Take it from `skit fb page blocked`.")
    answer = graph.delete(f"/{asset.id}/blocked", user=given)
    if answer.get("success") is False:
        raise SkitError(
            f"Meta answered that it did not unblock {given}.",
            details={"check": f"skit fb page blocked --as {asset.id}"},
        )
    return Block(user_id=given, blocked=False, asset=ActingAsset.of(asset))
