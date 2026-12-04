"""Media containers: create one from media URLs, then wait for Meta to finish processing it before publishing.

A media fetch that fails because skit's own tunnel died or never served the file is `tunnel_failed`,
not Meta's `media_unreachable` or `media_rejected`.
"""

import time
from collections.abc import Callable
from typing import Any, Literal

from ..core import notices
from ..core.errors import InvalidRequest, SkitError, TimedOut
from ..core.media.tunnel import Tunnel
from .graph import THREADS_HOST, Graph

LIMIT_SECONDS = {"image": 120.0, "video": 900.0}
FIRST_WAIT_SECONDS = 2.0
LONGEST_WAIT_SECONDS = 15.0
BACKOFF = 1.5
STATUS_FIELDS = {THREADS_HOST: ("status", "error_message")}
"""Per host, the container's state field and the field explaining an ERROR; Instagram's are the default."""

_now = time.monotonic
_sleep = time.sleep


def create(graph: Graph, path: str, *, tunnel: Tunnel, urls: list[str], **params: Any) -> str:
    """The new container's id. `urls` are the media URLs among `params`."""
    tunnel.check()
    try:
        return graph.create(path, **{key: value for key, value in params.items() if value is not None})["id"]
    except InvalidRequest as e:
        raise _blamed(e, tunnel, urls) from e


def wait(
    graph: Graph,
    container: str,
    *,
    kind: Literal["image", "video"],
    tunnel: Tunnel,
    urls: list[str],
    check: str,
) -> None:
    """Return once the container is FINISHED. `check` is the command that shows whether a post went out."""
    code_field, status_field = STATUS_FIELDS.get(graph.host, ("status_code", "status"))
    notices.progress("container_processing", f"waiting for Meta to process the {kind}", container=container)

    def finished() -> bool:
        data = graph.get(f"/{container}", fields=f"{code_field},{status_field}")
        code, status = data.get(code_field), data.get(status_field)
        if code in ("ERROR", "EXPIRED"):
            raise _blamed(rejected(kind, status or code, container), tunnel, urls)
        return code == "FINISHED"

    poll(finished, kind=kind, container=container, check=check)


def poll(
    finished: Callable[[], bool],
    *,
    kind: Literal["image", "video"],
    container: str,
    check: str,
    outcome: str = "published nothing",
) -> None:
    """Ask `finished` with backoff until it says yes, for as long as Meta may take on the kind.

    `outcome` says what stopping early leaves behind.
    """
    deadline = _now() + LIMIT_SECONDS[kind]
    delay = FIRST_WAIT_SECONDS
    while not finished():
        if _now() + delay > deadline:
            minutes = f"{LIMIT_SECONDS[kind] / 60:g}"
            raise TimedOut(
                f"Meta was still processing the {kind} after {minutes} min, so skit stopped waiting and {outcome}. "
                f"Look at `{check}` before rerunning.",
                reason="container_abandoned",
                details={"container": container, "check": check},
            )
        _sleep(delay)
        delay = min(delay * BACKOFF, LONGEST_WAIT_SECONDS)


def rejected(kind: str, status: str, container: str) -> InvalidRequest:
    return InvalidRequest(
        f"Meta could not process the {kind}: {status}. Check the file meets Meta's requirements.",
        reason="media_rejected",
        details={"status": status, "container": container, "final": True},
    )


def _blamed(error: SkitError, tunnel: Tunnel, urls: list[str]) -> SkitError:
    if error.reason in ("media_unreachable", "media_rejected") and any(tunnel.lost(url) for url in urls):
        return tunnel.failure(error)
    return error
