"""Insights: one flat `metrics` object keyed by the provider's metric names, and what every platform's use.

Each command has a default set; names passed by the caller replace it and are sent as typed, so a metric
the provider adds works without a release. A table of known metrics feeds help text, narrows the default
set to a breakdown, and names what skit doesn't know when the provider refuses.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field

from . import times
from .errors import InvalidRequest
from .models import ActingAsset, Time

DEFAULT_SINCE = "30d"
RETENTION = timedelta(days=730)
"""How far back every platform keeps insights (2 years, live on all three)."""


@dataclass(frozen=True)
class Metric:
    name: str
    breakdowns: tuple[str, ...] = ()
    daily: bool = False
    """The provider has a daily series of it, not only a total."""


Known = Mapping[str, Metric]


def known(*metrics: Metric) -> dict[str, Metric]:
    return {metric.name: metric for metric in metrics}


class Point(BaseModel):
    end_time: Time = Field(description="End of the day this value covers.")
    value: int | float | dict[str, Any]


Value = int | float | list[Point] | dict[str, Any]
Lifetime = int | float | dict[str, Any]
"""A post's value over its lifetime: no daily series."""


LISTED_INSIGHTS = (
    "`post list` with insights or metric: lifetime values by Meta's metric names. Metrics that don't apply to"
    " the post, or that Meta has no value for, are left out."
)


class Insights(BaseModel):
    asset: ActingAsset
    since: Time | None = Field(None, description="Start of the range Meta used. Absent for lifetime metrics.")
    until: Time | None = Field(None, description="End of the range Meta used. Absent for lifetime metrics.")
    metrics: dict[str, Value] = Field(
        description="Meta's metric names as keys. A number; with breakdowns {total, by_<breakdown>: {value: n}};"
        " with daily a list of {end_time, value}."
    )
    missing: list[str] | None = Field(None, description="Metrics asked for that Meta left out of its answer.")
    note: str | None = None


def documented(table: Known) -> Callable[[Callable], Callable]:
    """Fill `{metrics}` and `{breakdowns}` in the docstring from `table`, for --help and the MCP schema."""
    breakdowns = sorted({name for metric in table.values() for name in metric.breakdowns})

    def decorate(fn: Callable) -> Callable:
        fn.__doc__ = (
            (fn.__doc__ or "")
            .replace("{metrics}", ", ".join(table))
            .replace("{breakdowns}", ", ".join(breakdowns) or "none known")
        )
        return fn

    return decorate


def choose(given: Sequence[str] | None, default: Sequence[str], breakdowns: Sequence[str], table: Known) -> list[str]:
    """The metrics to ask for: `given` as typed, else the default set narrowed to those taking `breakdowns`."""
    if names := list(dict.fromkeys(name.strip() for name in given or () if name.strip())):
        return names
    if not breakdowns:
        return list(default)
    wanted = set(breakdowns)
    narrowed = [name for name in default if name in table and wanted <= set(table[name].breakdowns)]
    if narrowed:
        return narrowed
    taking = [metric.name for metric in table.values() if wanted <= set(metric.breakdowns)]
    fix = (
        f"Metrics that take it: {', '.join(taking)}; pass them with --metric (MCP: metric)."
        if taking
        else f"Known breakdowns: {', '.join(sorted({b for m in table.values() for b in m.breakdowns}))}."
    )
    raise InvalidRequest(f"None of the default metrics takes the breakdown {', '.join(breakdowns)}. {fix}")


def span(since: str | None, until: str | None, *, now: datetime | None = None) -> tuple[datetime, datetime]:
    """The range asked for: by default the last 30 days."""
    now = now or datetime.now(UTC)
    start = times.parse(since or DEFAULT_SINCE, now=now)
    end = times.parse(until, now=now) if until else now
    if start >= end:
        raise InvalidRequest("since must be before until.")
    if start < now - RETENTION:
        raise out_of_retention()
    return start, end


def windows(start: datetime, end: datetime, cap: timedelta) -> list[tuple[datetime, datetime]]:
    """`start` to `end` cut into consecutive windows no longer than `cap`."""
    cuts = []
    while start < end:
        cuts.append((start, min(start + cap, end)))
        start = cuts[-1][1]
    return cuts


def stitch(parts: Iterable[list[Point]]) -> list[Point]:
    """One series from the series of consecutive windows; a day two windows both report counts once."""
    days = {point.end_time: point for part in parts for point in part}
    return [days[day] for day in sorted(days)]


Breakdown = tuple[Sequence[str], Sequence[tuple[Sequence[str], Any]]]
"""The breakdown names and, per combination of their values, the count."""


def broken_down(total: Any, blocks: Sequence[Breakdown], asked: Sequence[str]) -> Value:
    """`total` alone, or `{total, by_<breakdown>: {value: n}}`, nested one level per extra breakdown."""
    if not asked and not blocks:
        return total
    value: dict[str, Any] = {"total": total}
    for keys, rows in blocks:
        for values, count in rows:
            level = value
            for key, item in zip(keys[:-1], values[:-1], strict=True):
                level = level.setdefault(f"by_{key}", {}).setdefault(item, {})
            level.setdefault(f"by_{keys[-1]}", {})[values[-1]] = count
    if not blocks:
        # Meta leaves the breakdown out when the total is 0; keep the shape the caller asked for.
        value[f"by_{asked[0]}"] = {}
    return value


def unix(moment: datetime) -> int:
    return int(moment.timestamp())


def out_of_retention() -> InvalidRequest:
    return InvalidRequest("Insights go back 2 years only. Move since within them.", reason="out_of_retention")
