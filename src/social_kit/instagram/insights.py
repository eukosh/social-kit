"""Instagram insights: the known metrics, Meta's answer read into `metrics`, and its refusals mapped."""

from collections.abc import Generator, Sequence
from contextlib import contextmanager
from datetime import timedelta

from ..core.errors import InvalidRequest, SkitError
from ..core.insights import Known, Metric, Value, broken_down, known
from ..meta.insights import carried, refusal

SCOPES = ("instagram_basic", "instagram_manage_insights", "pages_read_engagement")
RANGE_CAP = timedelta(days=30)
"""The longest range Meta totals account metrics over (live: "no more than 30 days")."""

_BY_KIND = ("media_product_type",)
PROFILE = known(
    Metric("reach", ("media_product_type", "follow_type"), daily=True),
    Metric("views", ("follow_type", "media_product_type")),
    Metric("accounts_engaged"),
    Metric("total_interactions", _BY_KIND),
    Metric("likes", _BY_KIND),
    Metric("comments", _BY_KIND),
    Metric("shares", _BY_KIND),
    Metric("saves", _BY_KIND),
    Metric("replies"),
    Metric("reposts"),
    Metric("follows_and_unfollows", ("follow_type",)),
    Metric("profile_links_taps", ("contact_button_type",)),
)
PROFILE_DEFAULT = (
    "reach",
    "views",
    "accounts_engaged",
    "total_interactions",
    "likes",
    "comments",
    "shares",
    "saves",
    "reposts",
    "follows_and_unfollows",
    "profile_links_taps",
)

_LIFETIME = ("reach", "views", "likes", "comments", "shares", "saved", "reposts", "total_interactions")
POST = known(
    *(Metric(name) for name in _LIFETIME),
    Metric("follows"),
    Metric("profile_visits"),
    Metric("profile_activity", ("action_type",)),
    Metric("ig_reels_avg_watch_time"),
    Metric("ig_reels_video_view_total_time"),
    Metric("reels_skip_rate"),
    Metric("facebook_views"),
    Metric("crossposted_views"),
    Metric("total_views"),
    Metric("total_likes"),
    Metric("total_comments"),
)
PHOTO_DEFAULT = (*_LIFETIME, "follows", "profile_visits")
"""Photos and carousels."""
REEL_DEFAULT = (*_LIFETIME, "ig_reels_avg_watch_time", "ig_reels_video_view_total_time", "reels_skip_rate")

STORY = known(
    Metric("reach"),
    Metric("views"),
    Metric("replies"),
    Metric("shares"),
    Metric("total_interactions"),
    Metric("follows"),
    Metric("profile_visits"),
    Metric("navigation", ("story_navigation_action_type",)),
    Metric("link_clicks"),
    Metric("profile_activity", ("action_type",)),
    Metric("reposts"),
    Metric("facebook_views"),
    Metric("total_views"),
)
STORY_DEFAULT = (
    "reach",
    "views",
    "replies",
    "shares",
    "total_interactions",
    "follows",
    "profile_visits",
    "navigation",
    "link_clicks",
)

ON_FACEBOOK_ONLY = ("facebook_views", "crossposted_views")
WITHHELD = "Meta left some metrics out; Instagram withholds some below 100 followers."


def totals(entries: list[dict], breakdowns: Sequence[str]) -> dict[str, Value]:
    """Account `total_value` entries, or a post's lifetime ones, by metric name."""
    metrics = {}
    for entry in entries:
        if "total_value" in entry:
            total = entry["total_value"]
            blocks = [
                (block["dimension_keys"], [(row["dimension_values"], row["value"]) for row in block.get("results", [])])
                for block in total.get("breakdowns") or []
            ]
            metrics[entry["name"]] = broken_down(total.get("value"), blocks, breakdowns)
        elif values := entry.get("values"):
            metrics[entry["name"]] = broken_down(values[0].get("value"), [], breakdowns)
    return metrics


@contextmanager
def refusals(requested: Sequence[str], table: Known, command: str) -> Generator[None]:
    """Meta's refusals of an insights call, as the next step to take."""
    try:
        yield
    except SkitError as e:
        if (e.details.get("meta") or {}).get("error_subcode") == 2207086:
            named = [name for name in requested if name in ON_FACEBOOK_ONLY] or list(requested)
            better = InvalidRequest(
                f"Meta has no {', '.join(named)} for this post: it was never shared to Facebook. Leave them out.",
                reason="metric_unavailable",
                details={"metrics": named},
            )
            raise carried(better, e) from e
        if (better := refusal(e, requested, table, command, RANGE_CAP.days)) is None:
            raise
        raise better from e
