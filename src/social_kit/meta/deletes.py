"""Deleting a post, story, comment or reply under the delete protocol: read it for the plan, confirm, delete; gone is
success."""

from collections.abc import Callable, Collection
from dataclasses import dataclass

from pydantic import BaseModel

from ..core import assets, deletes
from ..core.errors import NotFound, SkitError
from ..core.models import ActingAsset
from ..core.operation import running
from .graph import Graph


@dataclass(frozen=True)
class Deletes[D: BaseModel]:
    graph: Graph
    model: type[D]
    """The platform's `Deleted` result."""
    others: str
    """What else of the user's might own a target this asset can't see, e.g. "Pages"."""
    refusal_answered: bool = True
    """Meta may answer a delete it didn't do with {"success": false}."""

    def delete(
        self, target: str, confirm: str | None, *, names: Collection[str] = (), fields: str, plan: Callable[[dict], D]
    ) -> D:
        """`plan` turns the target as Graph returns it (`fields`) into what the result shows; `names` also confirm
        it."""
        deletes.check(confirm, target=target, names=names)
        try:
            found = plan(self.graph.get(f"/{target}", fields=fields))
        except NotFound:
            return self.gone(target)
        deletes.ask(confirm, target=target, plan=found.model_dump(mode="json", exclude_none=True))
        try:
            answer = self.graph.delete(f"/{target}")
        except NotFound:  # deleted meanwhile
            return self.gone(target)
        if self.refusal_answered and answer.get("success") is False:
            op_info, asset = running(), assets.current()
            # Without --confirm it only shows whether the target is still there.
            check = f"skit {op_info.platform.alias} {op_info.noun} delete {target} --as {asset.id}" if op_info else None
            raise SkitError(
                f"Meta answered that it did not delete {target}. Check whether it is still there before retrying.",
                details={"check": check} if check else None,
            )
        return found

    def gone(self, target: str) -> D:
        asset = assets.current()
        return self.model.model_validate(
            {
                "id": target,
                "already_gone": True,
                "note": f"Meta has no {target}: it was deleted already, or {asset.label()} can't see it. "
                f"If another of your {self.others} owns it, act as that one.",
                "asset": ActingAsset.of(asset),
            }
        )
