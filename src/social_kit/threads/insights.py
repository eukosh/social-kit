"""Threads insights: the known metrics and Meta's answer read into `metrics`."""

from ..core.insights import Metric, Point, Value, known

SCOPES = ("threads_basic", "threads_manage_insights")
PROFILE = known(
    Metric("views", daily=True),
    Metric("likes"),
    Metric("replies"),
    Metric("reposts"),
    Metric("quotes"),
    Metric("clicks"),
    Metric("followers_count"),
)
PROFILE_DEFAULT = tuple(PROFILE)
POST = known(*(Metric(name) for name in ("views", "likes", "replies", "reposts", "quotes", "shares", "clicks")))
"""Posts and replies alike; post-level `clicks` is undocumented but answers live."""
POST_DEFAULT = tuple(POST)
RUNNING = ("followers_count",)
"""Counts that run on rather than add up: a range shows the last day's."""
LEFT_OUT = "Meta left out metrics it has no value for."


def read(entries: list[dict], *, daily: bool = False) -> dict[str, Value]:
    """Each entry by metric name: a daily series summed (or its last value for a running count), or listed
    with `daily`; `clicks` as `{total, by_link}`."""
    metrics: dict[str, Value] = {}
    for entry in entries:
        name = entry["name"]
        if "link_total_values" in entry:
            links = {item["link_url"]: item["value"] for item in entry["link_total_values"]}
            metrics[name] = {"total": sum(links.values()), "by_link": links}
        elif "total_value" in entry:
            metrics[name] = entry["total_value"].get("value")
        elif values := entry.get("values"):
            if daily and all("end_time" in value for value in values):
                metrics[name] = [Point.model_validate(value) for value in values]
            elif len(values) == 1 or name in RUNNING:
                metrics[name] = values[-1].get("value")
            else:
                metrics[name] = sum(value.get("value") or 0 for value in values)
    return metrics
