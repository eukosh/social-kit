"""Facebook insights: the known metrics and Meta's answer read into `metrics`."""

from collections.abc import Sequence
from datetime import timedelta

from ..core.insights import Metric, Value, known

SCOPES = ("read_insights", "pages_read_engagement")
RANGE_CAP = timedelta(days=93)
"""The longest range Meta accepts (live: 93 days, documented 90)."""

_BY_SOURCE = ("is_from_ads", "is_from_followers")
PAGE = known(
    Metric("page_media_view", _BY_SOURCE, daily=True),
    *(
        Metric(name, daily=True)
        for name in (
            "page_total_media_view_unique",
            "page_post_engagements",
            "page_follows",
            "page_daily_follows",
            "page_daily_follows_unique",
            "page_daily_unfollows_unique",
            "page_views_total",
            "page_total_actions",
            "page_video_views",
            "page_actions_post_reactions_total",
        )
    ),
)
PAGE_DEFAULT = (
    "page_media_view",
    "page_total_media_view_unique",
    "page_post_engagements",
    "page_follows",
    "page_daily_follows_unique",
    "page_daily_unfollows_unique",
    "page_views_total",
    "page_total_actions",
    "page_video_views",
)
RUNNING = ("page_follows",)
"""Counts that run on rather than add up: a range shows the last day's."""

POST_DEFAULT = ("post_media_view", "post_total_media_view_unique", "post_clicks", "post_reactions_by_type_total")
"""Kept small: a 9-metric request on an album post got code 2 live."""
VIDEO_DEFAULT = ("total_video_views", "total_video_avg_time_watched", "total_video_view_total_time")
REEL_DEFAULT = ("blue_reels_play_count", "post_video_avg_time_watched")
POST = known(
    Metric("post_media_view", _BY_SOURCE),
    *(
        Metric(name)
        for name in (
            *POST_DEFAULT[1:],
            "post_clicks_by_type",
            "post_activity_by_action_type",
            "post_video_views",
            *VIDEO_DEFAULT,
            "total_video_complete_views",
            "total_video_10s_views",
            "total_video_reactions_by_type_total",
            *REEL_DEFAULT,
            "fb_reels_total_plays",
            "fb_reels_replay_count",
            "post_video_view_time",
            "post_video_followers",
            "post_video_social_actions",
        )
    ),
)
LEFT_OUT = "Meta left out metrics it has no value for, or that don't apply to this post."


def read(entries: list[dict], breakdowns: Sequence[str] = ()) -> dict[str, Value]:
    """The latest value of each entry by metric name; a lifetime entry wins over a daily one of the same metric.

    A value Meta gives as an object stays as it is (reactions by type, earnings), unless a breakdown was asked
    for: then it is that breakdown's counts.
    """
    chosen: dict[str, dict] = {}
    for entry in entries:
        if entry["name"] not in chosen or entry.get("period") == "lifetime":
            chosen[entry["name"]] = entry
    metrics: dict[str, Value] = {}
    for name, entry in chosen.items():
        values = entry.get("values") or [{}]
        value = values[-1].get("value")
        if breakdowns and isinstance(value, dict):
            # Unverified live: assumed to come keyed by the breakdown's values.
            value = {
                "total": sum(n for n in value.values() if isinstance(n, int | float)),
                f"by_{breakdowns[0]}": value,
            }
        metrics[name] = value
    return metrics
