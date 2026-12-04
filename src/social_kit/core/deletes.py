"""The delete protocol (ADR 0005): a delete runs only with a confirmation that names its target; nothing refuses."""

import shlex
from collections.abc import Collection
from typing import Any

from . import assets
from .errors import ConfirmationRequired, InvalidRequest
from .operation import running

PREVIEW = 100
"""Characters of the text shown in a plan."""


def check(confirm: str | None, *, target: str, names: Collection[str]) -> None:
    """A wrong confirmation is refused before anything else; `names` are the spellings of the target it may use."""
    if confirm is not None and confirm.strip() not in {target, *names}:
        raise InvalidRequest(
            f"The confirmation {confirm.strip()!r} doesn't name {target}, the target of this delete. "
            f"Nothing was deleted. Confirm with {target}."
        )


def ask(confirm: str | None, *, target: str, plan: dict[str, Any]) -> None:
    """Without a confirmation, stop with the plan and the exact command that deletes it."""
    if confirm is not None:
        return
    op_info = running()
    if op_info is None:
        raise RuntimeError("Only code inside an @operation may ask to confirm a delete.")
    asset = assets.current()
    quoted = shlex.quote(target)
    # --as pins the asset the plan was read as, whatever the default is by the time it runs.
    rerun = f"skit {op_info.platform.alias} {op_info.noun} {op_info.verb} {quoted} --confirm {quoted} --as {asset.id}"
    raise ConfirmationRequired(
        "Nothing was deleted. Show the user what would be deleted (details) and ask; "
        "only if they agree, run details.rerun.",
        details={"asset": {"id": asset.id, "username": asset.username}, **plan, "confirm": target, "rerun": rerun},
    )


def preview(text: str | None) -> str | None:
    if text is None or len(text) <= PREVIEW:
        return text
    return f"{text[: PREVIEW - 1].rstrip()}…"
