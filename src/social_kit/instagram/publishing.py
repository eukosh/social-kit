"""The last step of a post or story: publishing a finished container."""

from ..core import assets
from ..core.errors import NetworkError
from . import graph


def publish(container: str, *, check: str) -> str:
    """The published media's id. Never retried: a failure without an answer carries `check`, what to look at."""
    try:
        return graph.post(f"/{assets.current().id}/media_publish", creation_id=container)["id"]
    except NetworkError as e:
        raise NetworkError(str(e), reason=e.reason, details={**e.details, "check": check}) from e
