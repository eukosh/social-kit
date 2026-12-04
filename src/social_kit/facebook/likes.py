"""Likes as the Page, on a post or a comment: `/{object}/likes`."""

from typing import Literal

from ..core import assets
from ..core.errors import SkitError
from ..core.models import ActingAsset
from . import graph
from .models import Like


def like(target: str, kind: Literal["post", "comment"], liked: bool) -> Like:
    answer = (graph.post if liked else graph.delete)(f"/{target}/likes")
    if answer.get("success") is False:
        raise SkitError(f"Meta answered that it did not {'like' if liked else 'unlike'} {target}. Retry later.")
    return Like(id=target, kind=kind, liked=liked, asset=ActingAsset.of(assets.current()))
