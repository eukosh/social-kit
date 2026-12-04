from ...core import assets, pages
from ...core.errors import InvalidRequest
from ...core.models import ActingAsset
from ...core.operation import operation
from .. import PLATFORM, graph
from ..models import Audio

SCOPES = ("instagram_basic", "instagram_content_publish")


@operation(platform=PLATFORM, noun="audio", verb="search", safety="read", scopes=SCOPES)
def search_audio(query: str, *, music: bool = False, original: bool = False) -> pages.Listing[Audio]:
    """Music or original sounds for a reel, by keyword. Pass an audio_id to `post create --audio`.

    Args:
        query: Keywords: a title, artist or account.
        music: Licensed music (the default).
        original: Original sounds from other reels.
    """
    if music and original:
        raise InvalidRequest("Pass music or original, not both.")
    asset = assets.current()
    data = graph.get(
        "/ig_audio",
        user_id=asset.id,
        audio_type="original_sound" if original else "music",
        search_query=query,
    )
    acting = ActingAsset.of(asset)
    # Meta's sample answers under `audio`; other searches answer under `data`.
    found = data.get("audio") or data.get("data") or []
    return pages.Listing(
        items=[
            Audio.model_validate({**item, "kind": "original" if original else "music", "asset": acting})
            for item in found
        ]
    )
