"""`@operation`: registers a core function as part of the public surface.

The decorator adds the keyword `asset` (CLI `--as`, MCP `asset`), resolves it once and binds the
asset for the call, so operation bodies never see tokens.
"""

import functools
import inspect
import re
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Literal

from . import assets, ledger, notices
from .errors import SkitError
from .models import WriteDetails, Written
from .platforms import Platform

Safety = Literal["read", "write", "delete"]
Pacing = ledger.Kind


@dataclass(frozen=True)
class OperationInfo:
    platform: Platform
    noun: str
    verb: str
    safety: Safety
    pacing: Pacing | None
    """Which kind of write it is for the write ledger."""
    scopes: tuple[str, ...]
    """Permissions it uses; they only enrich Meta's refusal, never refuse a call."""
    paginated: bool


OPERATIONS: list[Callable] = []
"""Every operation, in import order. Both adapters expose each one (enforced by tests)."""

ASSET = "asset"

_running: ContextVar[OperationInfo | None] = ContextVar("social_kit_operation", default=None)


def running() -> OperationInfo | None:
    """The innermost operation being run, if any."""
    return _running.get()


def operation[**P, R](
    *,
    platform: Platform,
    noun: str,
    verb: str,
    safety: Safety,
    pacing: Pacing | None = None,
    scopes: tuple[str, ...] = (),
    paginated: bool = False,
) -> Callable[[Callable[P, R]], Callable[P, R]]:
    op_info = OperationInfo(platform, noun, verb, safety, pacing, scopes, paginated)

    def decorate(fn: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(fn)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            with assets.acting_as(platform, kwargs.pop(ASSET, None)) as asset, notices.scope():  # type: ignore
                outermost = _running.get() is None
                token = _running.set(op_info)
                try:
                    if not outermost:  # the outer call keeps the ledger
                        return fn(*args, **kwargs)
                    return _ledgered(op_info, asset, lambda: fn(*args, **kwargs))
                finally:
                    _running.reset(token)

        _add_asset_parameter(wrapper, platform)
        wrapper.__operation__ = op_info  # type: ignore
        OPERATIONS.append(wrapper)
        return wrapper

    return decorate


def _ledgered[R](op_info: OperationInfo, asset: assets.Asset, call: Callable[[], R]) -> R:
    """Run the call under the write ledger: pace check before a paced write, the write or Meta's limit after."""
    pacing = ledger.before(asset, op_info.pacing) if op_info.pacing else None
    try:
        result = call()
    except SkitError as e:
        ledger.limited(asset, op_info.pacing, e)
        raise
    if op_info.pacing:
        ledger.wrote(asset, op_info.pacing)
        if isinstance(result, Written):
            result.details = (result.details or WriteDetails()).model_copy(update={"pacing": pacing})
    return result


def info(fn: Callable) -> OperationInfo:
    return fn.__operation__  # type: ignore


def _add_asset_parameter(wrapper: Callable, platform: Platform) -> None:
    """Publish the keyword-only `asset` in the signature, annotations and Args section."""
    parameter = inspect.Parameter(ASSET, inspect.Parameter.KEYWORD_ONLY, default=None, annotation=str | None)
    publish_parameters(wrapper, [*inspect.signature(wrapper).parameters.values(), parameter])
    text = (
        f"{ASSET}: Which of your {platform.asset_kind}s to act as: id, @username or exact name. Omit for the default."
    )
    doc = inspect.cleandoc(wrapper.__doc__ or "")
    if args := re.search(r"^Args:\n([ \t]+)", doc, re.MULTILINE):
        # Right under the header, indented like the other arguments, so no section or argument swallows it.
        start = args.start(1)
        wrapper.__doc__ = f"{doc[:start]}{args[1]}{text}\n{doc[start:]}"
    else:
        wrapper.__doc__ = f"{doc}\n\nArgs:\n    {text}"


def publish_parameters(fn: Callable, parameters: list[inspect.Parameter]) -> None:
    """Make `parameters` what signature and type-hint readers (cyclopts, FastMCP, pydantic) see on `fn`."""
    fn.__signature__ = inspect.signature(fn).replace(parameters=parameters)  # type: ignore
    annotations = {
        **inspect.get_annotations(fn),
        **{p.name: p.annotation for p in parameters if p.annotation is not inspect.Parameter.empty},
    }
    fn.__annotations__ = annotations
    # From Python 3.14, functools.wraps copies __annotate__ rather than __annotations__.
    fn.__annotate__ = lambda format: annotations  # type: ignore
