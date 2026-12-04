from collections.abc import Sequence
from datetime import datetime
from typing import Literal

from ...core import assets, audience, insights, links
from ...core.audience import Audience, By
from ...core.errors import InvalidRequest
from ...core.insights import Insights, Point, unix
from ...core.models import ActingAsset
from ...core.operation import operation
from ...meta import insights as meta_insights
from .. import PLATFORM, SITES, graph
from .. import insights as ig_insights
from ..discovery import discover
from ..models import Profile

FIELDS = "id,username,name,biography,website,profile_picture_url,followers_count,follows_count,media_count"


@operation(
    platform=PLATFORM,
    noun="profile",
    verb="get",
    safety="read",
    scopes=("instagram_basic", "pages_read_engagement"),
)
def get_profile(user: str | None = None) -> Profile:
    """An Instagram profile: name, bio, website, picture, and follower, following and post counts.

    Yours, or with a user, another Business or Creator account's (business discovery).

    Args:
        user: Another account's @username or profile link. Omit for your own.
    """
    asset = assets.current()
    if user is None:
        data = graph.get(f"/{asset.id}", fields=FIELDS)
    else:
        data = discover(links.username(user, sites=SITES), FIELDS)
    return Profile.model_validate(
        {**data, "url": f"https://www.instagram.com/{data['username']}/", "asset": ActingAsset.of(asset)}
    )


@operation(platform=PLATFORM, noun="profile", verb="insights", safety="read", scopes=ig_insights.SCOPES)
@insights.documented(ig_insights.PROFILE)
def profile_insights(
    *,
    metric: list[str] | None = None,
    breakdown: list[str] | None = None,
    since: str | None = None,
    until: str | None = None,
    daily: bool = False,
) -> Insights:
    """Your account's insights, totalled over the last 30 days unless since and until say otherwise.

    Meta totals over at most 30 days. Daily values are read in 30-day windows and stitched; metrics Meta
    has no daily series of stay totals, named in the note. Metrics Meta withholds are listed in missing.

    Args:
        metric: A metric to read instead of the default set; repeat for several. Sent as typed. Known: {metrics}.
        breakdown: Split each total by this; repeat for several. With the default set, only the metrics that take it are read. Known: {breakdowns}.
        since: Start of the range: ISO date or datetime (naive is local time), or a span back like 12h, 3d, 2w. Default: 30d.
        until: End of the range, in the same forms as since. Default: now.
        daily: One value per day instead of totals.
    """
    asset = assets.current()
    breakdowns = list(breakdown or ())
    if daily and breakdowns:
        raise InvalidRequest("Breakdowns apply to totals only. Leave out daily or breakdown.")
    names = insights.choose(metric, ig_insights.PROFILE_DEFAULT, breakdowns, ig_insights.PROFILE)
    start, end = insights.span(since, until)
    if daily:
        metrics, used, notes, dropped = _daily(asset.id, names, start, end)
    else:
        data = _read(asset.id, names, start, end, "total_value", breakdowns)
        metrics, used = ig_insights.totals(data.get("data") or [], breakdowns), meta_insights.bounds(data)
        notes, dropped = [], []
    missing = [name for name in names if name not in metrics and name not in dropped]
    if missing:
        notes.append(ig_insights.WITHHELD)
    return Insights(
        asset=ActingAsset.of(asset),
        since=used[0] or start,
        until=used[1] or end,
        metrics={name: metrics[name] for name in names if name in metrics},
        missing=missing or None,
        note=" ".join(notes) or None,
    )


@operation(platform=PLATFORM, noun="profile", verb="audience", safety="read", scopes=ig_insights.SCOPES)
def profile_audience(
    *, by: list[By] | None = None, engaged: bool = False, timeframe: Literal["this_week", "this_month"] | None = None
) -> Audience:
    """Who follows your account, or with engaged who engaged with it, by age, gender, country and city.

    One request per breakdown. Meta gives only the top 45 values of each, and nothing below 100 followers
    (or 100 engaged accounts in the timeframe).

    Args:
        by: A breakdown to read: age, gender, country or city; repeat for several. Default: all four.
        engaged: The accounts that engaged with your posts in the timeframe, instead of your followers.
        timeframe: With engaged: this_week or this_month (default). Meta refuses the others since v20.
    """
    asset = assets.current()
    if timeframe and not engaged:
        raise InvalidRequest("timeframe applies to the engaged audience only. Add engaged or leave timeframe out.")
    metric = "engaged_audience_demographics" if engaged else "follower_demographics"
    extra = {"timeframe": timeframe or "this_month"} if engaged else {}
    found = {}
    for key in audience.chosen(by):
        with ig_insights.refusals([metric], ig_insights.PROFILE, "ig profile audience"):
            data = graph.get(
                f"/{asset.id}/insights",
                metric=metric,
                period="lifetime",
                metric_type="total_value",
                breakdown=key,
                **extra,
            )
        found[key] = meta_insights.demographics(data.get("data") or [])
    threshold = (
        "Meta shows the engaged audience once at least 100 accounts engaged in the timeframe."
        if engaged
        else "Meta shows the audience of accounts with at least 100 followers."
    )
    return audience.audience(ActingAsset.of(asset), found, "engaged" if engaged else "followers", threshold)


Bounds = tuple[datetime | None, datetime | None]


def _daily(
    asset_id: str, names: list[str], start: datetime, end: datetime
) -> tuple[dict, Bounds, list[str], list[str]]:
    """Daily series read in windows Meta accepts; metrics without one as totals when Meta totals the range."""
    in_series = [name for name in names if name in ig_insights.PROFILE and ig_insights.PROFILE[name].daily]
    as_totals = [name for name in names if name not in in_series]
    parts: dict[str, list[list[Point]]] = {}
    spans: list[Bounds] = []
    for first, last in insights.windows(start, end, ig_insights.RANGE_CAP) if in_series else ():
        data = _read(asset_id, in_series, first, last, "time_series", ())
        for name, points in meta_insights.series(data.get("data") or []).items():
            parts.setdefault(name, []).append(points)
        spans.append(meta_insights.bounds(data))
    used: Bounds = (spans[0][0], spans[-1][1]) if spans else (None, None)
    metrics: dict = {name: insights.stitch(found) for name, found in parts.items()}
    if not as_totals:
        return metrics, used, [], []
    try:
        data = _read(asset_id, as_totals, start, end, "total_value", ())
    except InvalidRequest as e:
        if e.reason != "range_too_long":
            raise
        note = (
            f"Meta has no daily series of {', '.join(as_totals)} and totals them over at most"
            f" {ig_insights.RANGE_CAP.days} days, so they are left out; narrow since/until to read them."
        )
        return metrics, used, [note], as_totals
    metrics.update(ig_insights.totals(data.get("data") or [], ()))
    if not in_series:
        used = meta_insights.bounds(data)
    return metrics, used, [f"Meta has no daily series of {', '.join(as_totals)}; they are totals over the range."], []


def _read(
    asset_id: str, names: list[str], first: datetime, last: datetime, metric_type: str, breakdowns: Sequence[str]
) -> dict:
    with ig_insights.refusals(names, ig_insights.PROFILE, "ig profile insights"):
        return graph.get(
            f"/{asset_id}/insights",
            metric=",".join(names),
            period="day",
            metric_type=metric_type,
            since=unix(first),
            until=unix(last),
            **({"breakdown": ",".join(breakdowns)} if breakdowns else {}),
        )
