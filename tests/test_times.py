"""Time inputs: ISO dates and datetimes, naive ones in local time, and spans counted back from now."""

import time
from datetime import UTC, datetime

import pytest

from social_kit.core import times
from social_kit.core.errors import InvalidRequest

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def vienna(monkeypatch):
    """Local time is Vienna, UTC+1 in December."""
    if not hasattr(time, "tzset"):
        pytest.skip("needs time.tzset to change the local zone")
    monkeypatch.setenv("TZ", "Europe/Vienna")
    time.tzset()
    yield
    monkeypatch.undo()
    time.tzset()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2026-12-01T08:30:00Z", datetime(2026, 12, 1, 8, 30, tzinfo=UTC)),
        ("2026-12-01T08:30:00+02:00", datetime(2026, 12, 1, 6, 30, tzinfo=UTC)),
        ("2026-12-01T08:30", datetime(2026, 12, 1, 7, 30, tzinfo=UTC)),
        ("2026-12-01 08:30:00", datetime(2026, 12, 1, 7, 30, tzinfo=UTC)),
        ("2026-12-01", datetime(2026, 11, 30, 23, 0, tzinfo=UTC)),
        ("12h", datetime(2026, 12, 4, 0, 0, tzinfo=UTC)),
        ("3d", datetime(2026, 12, 1, 12, 0, tzinfo=UTC)),
        ("2w", datetime(2026, 11, 20, 12, 0, tzinfo=UTC)),
        (" 3D ", datetime(2026, 12, 1, 12, 0, tzinfo=UTC)),
    ],
)
def test_a_time_comes_out_in_utc(text, expected):
    assert times.parse(text, now=NOW) == expected


@pytest.mark.parametrize("text", ["yesterday", "3m", "-2d", "2026-13-01", "", "1.5d"])
def test_anything_else_is_an_invalid_request_naming_the_forms(text):
    with pytest.raises(InvalidRequest, match="12h"):
        times.parse(text, now=NOW)


def test_a_span_without_now_counts_back_from_the_clock():
    before = datetime.now(UTC)
    parsed = times.parse("1h")
    assert 3599 <= (before - parsed).total_seconds() <= 3601
