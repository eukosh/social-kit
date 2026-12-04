"""Meta's rate-limit usage headers: `X-App-Usage` and `X-Business-Use-Case-Usage`, in percent of each bucket."""

import json
from collections.abc import Iterator, Mapping
from typing import Any

HEADERS = {"x-app-usage": "app", "x-business-use-case-usage": "business_use_case"}
BUCKETS = ("call_count", "total_cputime", "total_time")
WARN_ABOVE = 75


def parse(headers: Mapping[str, str]) -> dict[str, Any]:
    """The headers present, parsed and keyed `app` / `business_use_case`; unreadable ones are skipped."""
    usage = {}
    for header, key in HEADERS.items():
        try:
            usage[key] = json.loads(headers[header])
        except (KeyError, ValueError):
            continue
    return usage


def peak(usage: dict[str, Any]) -> float:
    """The fullest bucket, in percent."""
    return max((value for entry in _entries(usage) for value in _percents(entry)), default=0)


def retry_after(usage: dict[str, Any]) -> int | None:
    """Seconds until Meta lets calls through again, from `estimated_time_to_regain_access` (minutes)."""
    minutes = [
        entry.get("estimated_time_to_regain_access")
        for entry in _entries(usage)
        if isinstance(entry.get("estimated_time_to_regain_access"), int | float)
    ]
    longest = max(minutes, default=0)
    return round(longest * 60) if longest > 0 else None


def _entries(usage: dict[str, Any]) -> Iterator[dict]:
    if isinstance(app := usage.get("app"), dict):
        yield app
    if isinstance(business := usage.get("business_use_case"), dict):
        for entries in business.values():
            yield from (entry for entry in entries if isinstance(entry, dict)) if isinstance(entries, list) else ()


def _percents(entry: dict) -> Iterator[float]:
    for bucket in BUCKETS:
        if isinstance(value := entry.get(bucket), int | float):
            yield value
