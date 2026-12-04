"""What Meta's insights answers and refusals look like on all three platforms."""

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime

import httpx

from ..core.errors import InvalidRequest, SkitError
from ..core.insights import Known, Point, out_of_retention
from .errors import FINAL_HINT

RANGE_SUBCODE = 1504016
"""Facebook's "Time range too long"."""


def bounds(data: dict) -> tuple[datetime | None, datetime | None]:
    """The range Meta used, read off its paging links: the previous page ends where this one starts."""
    paging = data.get("paging") or {}

    def edge(link_name: str, param: str) -> datetime | None:
        value = httpx.URL(paging.get(link_name) or "").params.get(param)
        return datetime.fromtimestamp(int(value), UTC) if value and value.isdigit() else None

    return edge("previous", "until"), edge("next", "since")


def expanded(names: Sequence[str], edge: str = "insights") -> str:
    """The field expansion that reads `names` on every item of a list call, within its one request."""
    return f"{edge}.metric({','.join(names)})"


def demographics(entries: list[dict]) -> dict[str, int]:
    """One breakdown's counts by value from a demographics answer (Instagram and Threads); empty when Meta gave none."""
    counts: dict[str, int] = {}
    for entry in entries:
        for block in (entry.get("total_value") or {}).get("breakdowns") or []:
            for row in block.get("results") or []:
                counts[row["dimension_values"][-1]] = row["value"]
    return counts


def series(entries: list[dict]) -> dict[str, list[Point]]:
    """Each daily entry's values by metric name."""
    return {entry["name"]: [Point.model_validate(value) for value in entry.get("values") or []] for entry in entries}


def meta_code(error: SkitError) -> int | None:
    return (error.details.get("meta") or {}).get("code")


def text(error: SkitError) -> str:
    """Meta's message, without the general table's closing hint."""
    return str(error).replace(FINAL_HINT, "").strip()


def refusal(
    error: SkitError, requested: Sequence[str], table: Known, command: str, cap_days: int | None
) -> InvalidRequest | None:
    """A code 100 refusal of an insights call as the next step to take; None for any other error."""
    if meta_code(error) != 100:
        return None
    said = text(error)
    if cap_days and ("cannot be more than" in said or error.details["meta"].get("error_subcode") == RANGE_SUBCODE):
        better = range_too_long(cap_days)
    elif "last 2 years" in said:
        better = out_of_retention()
    else:
        better = refused(said, requested, table, command)
    return carried(better, error)


def range_too_long(cap_days: int) -> InvalidRequest:
    return InvalidRequest(
        f"Meta totals these insights over at most {cap_days} days. Narrow since/until to {cap_days} days,"
        " or ask for daily values, which skit reads in windows.",
        reason="range_too_long",
        details={"cap_days": cap_days},
    )


def refused(text: str, requested: Sequence[str], table: Known, command: str) -> InvalidRequest:
    """Meta refused the metrics asked for; the hint names those skit doesn't know and the ones it does."""
    unknown = [name for name in requested if name not in table]
    hint = f" Not in skit's table for {command}: {', '.join(unknown)}." if unknown else ""
    return InvalidRequest(
        f"Meta refused the metrics: {text}{hint} Known for {command}: {', '.join(table)}.",
        details={"metrics": list(requested)},
    )


def carried(better: InvalidRequest, error: SkitError) -> InvalidRequest:
    """`better` keeping Meta's codes and `final` from the general table."""
    better.details = {**{key: value for key, value in error.details.items() if key != "reason"}, **better.details}
    return better


@contextmanager
def refusals(requested: Sequence[str], table: Known, command: str, cap_days: int | None = None) -> Generator[None]:
    try:
        yield
    except SkitError as e:
        if (better := refusal(e, requested, table, command, cap_days)) is None:
            raise
        raise better from e
