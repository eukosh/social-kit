"""`skit fb page|post insights`: Page and post insights on graph.facebook.com."""

import json
import time

import httpx
import pytest

from social_kit.cli import main

from .fakes import FB_POST, PAGE_ID, meta_error, write_login

GRAPH = "graph.facebook.com/v26.0"
INSIGHTS_URL = f"{GRAPH}/{PAGE_ID}/insights"
PAGE_DEFAULTS = (
    "page_media_view,page_total_media_view_unique,page_post_engagements,page_follows,page_daily_follows_unique,"
    "page_daily_unfollows_unique,page_views_total,page_total_actions,page_video_views"
)
DAY = 86400


def run(capsys, *argv: str) -> tuple[int, dict]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out or err.splitlines()[-1])


@pytest.fixture
def logged_in(config_dir):
    write_login(config_dir)
    return config_dir


def insight(name: str, *values, period: str = "day", node: str = PAGE_ID) -> dict:
    """One entry of Facebook's insights: values are numbers (lifetime) or (end_time, value) pairs."""
    return {
        "name": name,
        "period": period,
        "values": [{"end_time": v[0], "value": v[1]} if isinstance(v, tuple) else {"value": v} for v in values],
        "title": name.title(),
        "description": f"About {name}.",
        "id": f"{node}/insights/{name}/{period}",
    }


def end(n: int) -> str:
    return time.strftime("%Y-%m-%dT08:00:00+0000", time.gmtime(1790000000 + n * DAY))


def by_period(totals: dict, days: dict):
    """Answers the Page insights call by its period: one body for totals over the range, one for daily values."""

    def answer(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=totals if request.url.params["period"] == "total_over_range" else days)

    return answer


def test_page_insights_total_over_the_range_and_show_the_last_days_follows(capsys, logged_in, fake_graph):
    summed = [name for name in PAGE_DEFAULTS.split(",") if name != "page_follows"]
    totals = {"data": [insight(name, (end(30), n), period="total_over_range") for n, name in enumerate(summed)]}
    days = {"data": [insight("page_follows", (end(29), 40), (end(30), 42))]}
    fake_graph.respond("GET", INSIGHTS_URL, by_period(totals, days))

    code, result = run(capsys, "fb", "page", "insights")

    assert code == 0
    assert result["metrics"] == {**{name: n for n, name in enumerate(summed)}, "page_follows": 42}
    assert list(result["metrics"]) == PAGE_DEFAULTS.split(",")
    assert result["asset"] == {"id": PAGE_ID, "username": "languageranch"}
    assert "missing" not in result
    first, second = (dict(call.url.params) for call in fake_graph.calls)
    assert (first["metric"], first["period"]) == (",".join(summed), "total_over_range")
    assert (second["metric"], second["period"]) == ("page_follows", "day")
    assert abs(int(first["until"]) - time.time()) < 5
    assert int(first["until"]) - int(first["since"]) == 30 * DAY


def test_page_insights_breakdown_nests_under_by_breakdown(capsys, logged_in, fake_graph):
    views = insight("page_media_view", (end(30), {"0": 90, "1": 10}), period="total_over_range")
    fake_graph.on("GET", INSIGHTS_URL, {"data": [views]})

    code, result = run(capsys, "fb", "page", "insights", "--breakdown", "is_from_ads")

    assert code == 0
    assert result["metrics"] == {"page_media_view": {"total": 100, "by_is_from_ads": {"0": 90, "1": 10}}}
    assert (fake_graph.params["metric"], fake_graph.params["breakdown"]) == ("page_media_view", "is_from_ads")


def test_monetisation_metrics_pass_through_untouched(capsys, logged_in, fake_graph):
    earnings = insight(
        "content_monetization_earnings", (end(30), {"currency": "USD", "microAmount": 0}), period="total_over_range"
    )
    fake_graph.on("GET", INSIGHTS_URL, {"data": [earnings]})

    code, result = run(capsys, "fb", "page", "insights", "--metric", "content_monetization_earnings")

    assert code == 0
    assert result["metrics"] == {"content_monetization_earnings": {"currency": "USD", "microAmount": 0}}
    assert fake_graph.params["metric"] == "content_monetization_earnings"


def test_a_range_past_93_days_is_exit_2_naming_the_cap(capsys, logged_in, fake_graph):
    fake_graph.respond(
        "GET",
        INSIGHTS_URL,
        meta_error(
            100,
            "Invalid parameter",
            subcode=1504016,
            error_user_msg="There cannot be more than 93 days (8035200 s) between since and from.",
        ),
    )

    code, result = run(capsys, "fb", "page", "insights", "--metric", "page_media_view", "--since", "120d")

    assert code == 2
    assert result["error"]["details"]["reason"] == "range_too_long"
    assert "93 days" in result["error"]["message"]


def test_an_invalid_metric_is_exit_2_naming_the_unknown_ones(capsys, logged_in, fake_graph):
    fake_graph.error("GET", INSIGHTS_URL, code=100, message="(#100) The value must be a valid insights metric")

    code, result = run(capsys, "fb", "page", "insights", "--metric", "page_media_view", "--metric", "page_impressions")

    assert code == 2
    message = result["error"]["message"]
    assert "must be a valid insights metric" in message
    assert "Not in skit's table for fb page insights: page_impressions." in message
    assert len(fake_graph.calls) == 1


def test_daily_is_read_in_93_day_windows_and_stitched(capsys, logged_in, fake_graph):
    fake_graph.pages(
        "GET",
        INSIGHTS_URL,
        {"data": [insight("page_follows", (end(1), 1), (end(2), 2))]},
        {"data": [insight("page_follows", (end(2), 2), (end(3), 3))]},
    )

    code, result = run(capsys, "fb", "page", "insights", "--metric", "page_follows", "--daily", "--since", "100d")

    assert code == 0
    assert [point["value"] for point in result["metrics"]["page_follows"]] == [1, 2, 3]
    spans = [(int(call.url.params["since"]), int(call.url.params["until"])) for call in fake_graph.calls]
    assert [until - since for since, until in spans] == [93 * DAY, 7 * DAY]
    assert {call.url.params["period"] for call in fake_graph.calls} == {"day"}


def test_daily_reads_a_metric_without_a_daily_series_as_a_total_and_names_it(capsys, logged_in, fake_graph):
    totals = {"data": [insight("monetization_approximate_earnings", (end(30), 12.5), period="total_over_range")]}
    days = {"data": [insight("page_follows", (end(29), 40), (end(30), 42))]}
    fake_graph.respond("GET", INSIGHTS_URL, by_period(totals, days))

    code, result = run(
        capsys,
        "fb",
        "page",
        "insights",
        "--metric",
        "page_follows",
        "--metric",
        "monetization_approximate_earnings",
        "--daily",
    )

    assert code == 0
    assert [point["value"] for point in result["metrics"]["page_follows"]] == [40, 42]
    assert result["metrics"]["monetization_approximate_earnings"] == 12.5
    assert "no daily series of monetization_approximate_earnings" in result["note"]
    assert [call.url.params["metric"] for call in fake_graph.calls] == [
        "page_follows",
        "monetization_approximate_earnings",
    ]


def test_older_than_two_years_is_out_of_retention(capsys, logged_in, fake_graph):
    code, result = run(capsys, "fb", "page", "insights", "--since", "750d", "--until", "740d")

    assert (code, result["error"]["details"]["reason"]) == (2, "out_of_retention")
    assert not fake_graph.calls


POST_URL = f"{GRAPH}/{FB_POST}"
POST_DEFAULTS = "post_media_view,post_total_media_view_unique,post_clicks,post_reactions_by_type_total"


def test_post_insights_read_the_four_metric_set_in_one_call(capsys, logged_in, fake_graph):
    entries = [
        insight("post_media_view", 120, period="lifetime", node=FB_POST),
        insight("post_total_media_view_unique", 80, period="lifetime", node=FB_POST),
        insight("post_total_media_view_unique", (end(29), 1), (end(30), 2), node=FB_POST),
        insight("post_clicks", 5, period="lifetime", node=FB_POST),
        insight("post_reactions_by_type_total", {"like": 3, "love": 1}, period="lifetime", node=FB_POST),
    ]
    fake_graph.on("GET", POST_URL, {"id": FB_POST, "status_type": "added_photos", "insights": {"data": entries}})

    code, result = run(capsys, "fb", "post", "insights", FB_POST)

    assert code == 0
    assert result["metrics"] == {
        "post_media_view": 120,
        "post_total_media_view_unique": 80,
        "post_clicks": 5,
        "post_reactions_by_type_total": {"like": 3, "love": 1},
    }
    assert "since" not in result
    assert len(fake_graph.calls) == 1
    assert fake_graph.params["fields"].endswith(f",insights.metric({POST_DEFAULTS})")


def test_a_video_post_adds_the_video_set(capsys, logged_in, fake_graph):
    video = "300000000000009"
    fake_graph.on(
        "GET",
        POST_URL,
        {
            "id": FB_POST,
            "status_type": "added_video",
            "permalink_url": f"https://www.facebook.com/{PAGE_ID}/videos/{video}/",
            "attachments": {"data": [{"media_type": "video", "target": {"id": video}}]},
            "insights": {"data": [insight("post_clicks", 5, period="lifetime", node=FB_POST)]},
        },
    )
    fake_graph.on(
        "GET", f"{GRAPH}/{video}/video_insights", {"data": [insight("total_video_views", 70, period="lifetime")]}
    )

    _, result = run(capsys, "fb", "post", "insights", FB_POST)

    assert result["metrics"] == {"post_clicks": 5, "total_video_views": 70}
    assert fake_graph.params["metric"] == "total_video_views,total_video_avg_time_watched,total_video_view_total_time"


def test_a_reel_reads_the_reel_set_from_video_insights(capsys, logged_in, fake_graph):
    reel = "300000000000001"
    fake_graph.on("GET", f"{GRAPH}/{reel}", {"id": reel, "permalink_url": f"/reel/{reel}/"})
    fake_graph.on(
        "GET",
        f"{GRAPH}/{reel}/video_insights",
        {"data": [insight("blue_reels_play_count", 9, period="lifetime", node=reel)]},
    )

    code, result = run(capsys, "fb", "post", "insights", f"https://www.facebook.com/reel/{reel}")

    assert code == 0
    assert result["metrics"] == {"blue_reels_play_count": 9}
    assert result["missing"] == ["post_video_avg_time_watched"]
    assert fake_graph.params["metric"] == "blue_reels_play_count,post_video_avg_time_watched"


def test_a_refused_video_set_leaves_the_post_metrics_and_lists_them_missing(capsys, logged_in, fake_graph):
    video = "300000000000009"
    fake_graph.on(
        "GET",
        POST_URL,
        {
            "id": FB_POST,
            "status_type": "added_video",
            "attachments": {"data": [{"target": {"id": video}}]},
            "insights": {"data": [insight("post_clicks", 5, period="lifetime", node=FB_POST)]},
        },
    )
    fake_graph.error(
        "GET", f"{GRAPH}/{video}/video_insights", code=100, message="(#100) The value must be a valid insights metric"
    )

    code, result = run(capsys, "fb", "post", "insights", FB_POST)

    assert code == 0
    assert result["metrics"] == {"post_clicks": 5}
    assert "total_video_views" in result["missing"]
    assert "valid insights metric" in result["note"]


@pytest.mark.parametrize("flag", [["--since", "3d"], ["--until", "1d"], ["--daily"]], ids=["since", "until", "daily"])
def test_range_flags_on_post_insights_are_exit_2(capsys, logged_in, fake_graph, flag):
    assert main(["fb", "post", "insights", FB_POST, *flag]) == 2
    assert not fake_graph.calls


def test_help_lists_the_known_metrics(capsys):
    assert main(["fb", "page", "insights", "--help"]) == 0

    out = " ".join(capsys.readouterr().out.split())
    assert "page_daily_unfollows_unique" in out
    assert "is_from_followers" in out
