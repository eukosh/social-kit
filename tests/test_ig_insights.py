"""`skit ig profile|post|story insights`: one flat `metrics` object keyed by Meta's metric names."""

import json
import time
from datetime import UTC, datetime

import httpx
import pytest

from social_kit.cli import main

from .fakes import (
    IG_ID,
    account_insight,
    graph_page,
    ig_media,
    media_insight,
    series_insight,
    write_login,
)

INSIGHTS_URL = f"graph.facebook.com/v26.0/{IG_ID}/insights"
PROFILE_DEFAULTS = (
    "reach,views,accounts_engaged,total_interactions,likes,comments,shares,saves,reposts,"
    "follows_and_unfollows,profile_links_taps"
)
DAY = 86400


def run(capsys, *argv: str) -> tuple[int, dict]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out or err)


@pytest.fixture
def logged_in(config_dir):
    write_login(config_dir)
    return config_dir


def test_profile_insights_total_the_default_set_over_the_last_30_days(capsys, logged_in, fake_graph):
    names = PROFILE_DEFAULTS.split(",")
    fake_graph.on("GET", INSIGHTS_URL, {"data": [account_insight(name, n) for n, name in enumerate(names)]})

    code, result = run(capsys, "ig", "profile", "insights")

    assert code == 0
    assert result["metrics"] == {name: n for n, name in enumerate(names)}
    assert list(result["metrics"]) == names
    assert result["asset"] == {"id": IG_ID, "username": "language_ranch"}
    assert "missing" not in result
    params = fake_graph.params
    assert (params["metric"], params["period"], params["metric_type"]) == (PROFILE_DEFAULTS, "day", "total_value")
    assert "breakdown" not in params
    assert abs(int(params["until"]) - time.time()) < 5
    assert int(params["until"]) - int(params["since"]) == 30 * DAY


def test_metric_replaces_the_default_set_and_is_sent_as_typed(capsys, logged_in, fake_graph):
    fake_graph.on("GET", INSIGHTS_URL, {"data": [account_insight("reach", 1), account_insight("brand_new", 2)]})

    code, result = run(capsys, "ig", "profile", "insights", "--metric", "reach", "--metric", "brand_new")

    assert code == 0
    assert result["metrics"] == {"reach": 1, "brand_new": 2}
    assert fake_graph.params["metric"] == "reach,brand_new"


def unix(*parts: int) -> int:
    return int(datetime(*parts, tzinfo=UTC).timestamp())


def test_the_range_is_the_one_meta_used(capsys, logged_in, fake_graph):
    start, end = unix(2026, 11, 2, 7), unix(2026, 12, 2, 8)
    link = f"https://graph.facebook.com/v26.0/{IG_ID}/insights?access_token=t"
    paging = {
        "previous": f"{link}&since={2 * start - end}&until={start}",
        "next": f"{link}&since={end}&until={2 * end - start}",
    }
    fake_graph.on("GET", INSIGHTS_URL, {"data": [account_insight("reach", 1)], "paging": paging})

    code, result = run(
        capsys, "ig", "profile", "insights", "--metric", "reach", "--since", "2026-11-02", "--until", "2026-12-02"
    )

    assert code == 0
    assert (result["since"], result["until"]) == ("2026-11-02T07:00:00Z", "2026-12-02T08:00:00Z")


def test_breakdowns_nest_under_by_breakdown(capsys, logged_in, fake_graph):
    views = account_insight("views", 5678, (["follow_type"], [(["FOLLOWER"], 900), (["NON_FOLLOWER"], 4778)]))
    fake_graph.on("GET", INSIGHTS_URL, {"data": [views, account_insight("reach", 0)]})

    code, result = run(capsys, "ig", "profile", "insights", "--breakdown", "follow_type")

    assert code == 0
    assert result["metrics"]["views"] == {"total": 5678, "by_follow_type": {"FOLLOWER": 900, "NON_FOLLOWER": 4778}}
    assert result["metrics"]["reach"] == {"total": 0, "by_follow_type": {}}
    assert "title" not in json.dumps(result)


def test_a_breakdown_narrows_the_default_set_to_the_metrics_that_take_it(capsys, logged_in, fake_graph):
    fake_graph.on("GET", INSIGHTS_URL, {"data": []})

    run(capsys, "ig", "profile", "insights", "--breakdown", "follow_type")

    assert fake_graph.params["metric"] == "reach,views,follows_and_unfollows"
    assert fake_graph.params["breakdown"] == "follow_type"


def test_two_breakdowns_nest_one_level_each(capsys, logged_in, fake_graph):
    keys = ["media_product_type", "follow_type"]
    reach = account_insight("reach", 10, (keys, [(["REEL", "FOLLOWER"], 3), (["REEL", "NON_FOLLOWER"], 7)]))
    fake_graph.on("GET", INSIGHTS_URL, {"data": [reach]})

    _, result = run(
        capsys, "ig", "profile", "insights", "--breakdown", "media_product_type", "--breakdown", "follow_type"
    )

    assert fake_graph.params["metric"] == "reach,views"
    assert result["metrics"]["reach"] == {
        "total": 10,
        "by_media_product_type": {"REEL": {"by_follow_type": {"FOLLOWER": 3, "NON_FOLLOWER": 7}}},
    }


def test_a_breakdown_with_metric_is_passed_through(capsys, logged_in, fake_graph):
    fake_graph.on("GET", INSIGHTS_URL, {"data": []})

    run(capsys, "ig", "profile", "insights", "--metric", "accounts_engaged", "--breakdown", "follow_type")

    assert (fake_graph.params["metric"], fake_graph.params["breakdown"]) == ("accounts_engaged", "follow_type")


def test_a_breakdown_no_default_metric_takes_is_exit_2_naming_the_known_ones(capsys, logged_in, fake_graph):
    code, result = run(capsys, "ig", "profile", "insights", "--breakdown", "nothing_takes_this")

    assert code == 2
    assert "Known breakdowns: contact_button_type, follow_type, media_product_type" in result["error"]["message"]
    assert not fake_graph.calls


def test_metrics_meta_withholds_are_listed_as_missing(capsys, logged_in, fake_graph):
    fake_graph.on("GET", INSIGHTS_URL, {"data": [account_insight("reach", 1)]})

    _, result = run(capsys, "ig", "profile", "insights", "--metric", "reach", "--metric", "follows_and_unfollows")

    assert result["missing"] == ["follows_and_unfollows"]
    assert "100 followers" in result["note"]


def test_a_range_meta_wont_total_is_exit_2_naming_the_cap(capsys, logged_in, fake_graph):
    fake_graph.error(
        "GET",
        INSIGHTS_URL,
        code=100,
        message="(#100) There cannot be more than 30 days (2592000 s) between since and until",
    )

    code, result = run(capsys, "ig", "profile", "insights", "--since", "60d")

    assert code == 2
    assert result["error"]["details"]["reason"] == "range_too_long"
    assert "30 days" in result["error"]["message"]
    assert len(fake_graph.calls) == 1


def test_older_than_two_years_is_out_of_retention(capsys, logged_in, fake_graph):
    code, result = run(capsys, "ig", "profile", "insights", "--since", "750d", "--until", "740d")

    assert (code, result["error"]["details"]["reason"]) == (2, "out_of_retention")
    assert not fake_graph.calls


def test_metas_retention_refusal_is_out_of_retention_too(capsys, logged_in, fake_graph):
    fake_graph.error(
        "GET",
        INSIGHTS_URL,
        code=100,
        message="(#100) since param is not valid. Metrics data is available for the last 2 years",
    )

    code, result = run(capsys, "ig", "profile", "insights", "--since", "729d", "--until", "720d")

    assert (code, result["error"]["details"]["reason"]) == (2, "out_of_retention")


def test_a_refused_metric_names_the_unknown_ones_and_the_known_ones(capsys, logged_in, fake_graph):
    fake_graph.error("GET", INSIGHTS_URL, code=100, message="(#100) metric[1] must be one of the following values: x")

    code, result = run(capsys, "ig", "profile", "insights", "--metric", "reach", "--metric", "impressions")

    assert code == 2
    message = result["error"]["message"]
    assert "metric[1] must be one of" in message
    assert "Not in skit's table for ig profile insights: impressions." in message
    assert "Known for ig profile insights: reach, views," in message


def test_help_lists_the_known_metrics_and_breakdowns(capsys):
    assert main(["ig", "profile", "insights", "--help"]) == 0

    out = " ".join(capsys.readouterr().out.split())
    assert "follows_and_unfollows" in out
    assert "contact_button_type" in out
    assert "{metrics}" not in out


def day(n: int) -> str:
    """End of day n of a fake series, as Meta writes it."""
    return time.strftime("%Y-%m-%dT08:00:00+0000", time.gmtime(1790000000 + n * DAY))


def test_daily_is_read_in_30_day_windows_and_stitched(capsys, logged_in, fake_graph):
    fake_graph.pages(
        "GET",
        INSIGHTS_URL,
        {"data": [series_insight("reach", (day(1), 1), (day(2), 2))]},
        {"data": [series_insight("reach", (day(2), 2), (day(3), 3))]},
        {"data": [series_insight("reach", (day(4), 4))]},
    )

    code, result = run(capsys, "ig", "profile", "insights", "--metric", "reach", "--daily", "--since", "70d")

    assert code == 0
    assert [point["value"] for point in result["metrics"]["reach"]] == [1, 2, 3, 4]
    assert result["metrics"]["reach"][0] == {"end_time": day(1).replace("+0000", "Z"), "value": 1}
    spans = [(int(call.url.params["since"]), int(call.url.params["until"])) for call in fake_graph.calls]
    assert [until - since for since, until in spans] == [30 * DAY, 30 * DAY, 10 * DAY]
    assert spans[0][1] == spans[1][0] and spans[1][1] == spans[2][0]
    assert {call.url.params["metric_type"] for call in fake_graph.calls} == {"time_series"}


def test_daily_metrics_without_a_series_stay_totals_named_in_the_note(capsys, logged_in, fake_graph):
    fake_graph.pages(
        "GET",
        INSIGHTS_URL,
        {"data": [series_insight("reach", (day(1), 1))]},
        {"data": [account_insight("views", 50)]},
    )

    _, result = run(capsys, "ig", "profile", "insights", "--metric", "reach", "--metric", "views", "--daily")

    assert result["metrics"] == {"reach": [{"end_time": day(1).replace("+0000", "Z"), "value": 1}], "views": 50}
    assert "no daily series of views" in result["note"]
    assert [call.url.params["metric_type"] for call in fake_graph.calls] == ["time_series", "total_value"]
    assert fake_graph.calls[1].url.params["metric"] == "views"


def test_daily_past_the_cap_leaves_out_the_totals_with_a_note(capsys, logged_in, fake_graph):
    fake_graph.respond(
        "GET",
        INSIGHTS_URL,
        httpx.Response(200, json={"data": [series_insight("reach", (day(1), 1))]}),
        httpx.Response(200, json={"data": [series_insight("reach", (day(2), 2))]}),
        httpx.Response(400, json={"error": {"code": 100, "message": "There cannot be more than 30 days"}}),
    )

    code, result = run(
        capsys, "ig", "profile", "insights", "--metric", "reach", "--metric", "views", "--daily", "--since", "45d"
    )

    assert code == 0
    assert list(result["metrics"]) == ["reach"]
    assert "missing" not in result
    assert "at most 30 days" in result["note"]


def test_daily_with_a_breakdown_is_exit_2(capsys, logged_in, fake_graph):
    code, _ = run(capsys, "ig", "profile", "insights", "--daily", "--breakdown", "follow_type")

    assert code == 2
    assert not fake_graph.calls


POST_ID = "17900000000000009"
POST_URL = f"graph.facebook.com/v26.0/{POST_ID}"
PHOTO_DEFAULTS = "reach,views,likes,comments,shares,saved,reposts,total_interactions,follows,profile_visits"
REEL_DEFAULTS = (
    "reach,views,likes,comments,shares,saved,reposts,total_interactions,"
    "ig_reels_avg_watch_time,ig_reels_video_view_total_time,reels_skip_rate"
)


def expanded(media_id: str, kind: str, *entries: dict, media_type: str = "IMAGE") -> dict:
    """A post read with `insights.metric(...)` expanded, as Graph returns it."""
    return {"media_product_type": kind, "media_type": media_type, "insights": {"data": list(entries)}, "id": media_id}


def test_post_insights_read_the_union_of_kind_sets_in_one_expanded_call(capsys, logged_in, fake_graph):
    entries = [media_insight(POST_ID, name, n) for n, name in enumerate(REEL_DEFAULTS.split(","))]
    fake_graph.on("GET", POST_URL, expanded(POST_ID, "REELS", *entries, media_type="VIDEO"))

    code, result = run(capsys, "ig", "post", "insights", POST_ID)

    assert code == 0
    assert result["metrics"] == {name: n for n, name in enumerate(REEL_DEFAULTS.split(","))}
    assert "missing" not in result
    assert "since" not in result
    assert len(fake_graph.calls) == 1
    union = ",".join(dict.fromkeys([*PHOTO_DEFAULTS.split(","), *REEL_DEFAULTS.split(",")]))
    assert fake_graph.params["fields"] == f"media_product_type,media_type,insights.metric({union})"


def test_post_insights_list_what_the_kind_set_lacks_as_missing(capsys, logged_in, fake_graph):
    entries = [media_insight(POST_ID, name, 1) for name in PHOTO_DEFAULTS.split(",") if name != "follows"]
    fake_graph.on("GET", POST_URL, expanded(POST_ID, "FEED", *entries, media_type="CAROUSEL_ALBUM"))

    _, result = run(capsys, "ig", "post", "insights", POST_ID)

    assert result["missing"] == ["follows"]
    assert result["note"]


def test_post_insights_resolve_a_link_by_scanning_your_posts(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"graph.facebook.com/v26.0/{IG_ID}/media", graph_page([ig_media(POST_ID, "Abc")]))
    fake_graph.on("GET", POST_URL, expanded(POST_ID, "FEED", media_insight(POST_ID, "reach", 3)))

    code, result = run(capsys, "ig", "post", "insights", "instagram.com/p/Abc/", "--metric", "reach")

    assert (code, result["metrics"]) == (0, {"reach": 3})
    assert fake_graph.params["fields"] == "media_product_type,media_type,insights.metric(reach)"


def test_post_insights_fall_back_to_reading_the_kind_when_expansion_refuses(capsys, logged_in, fake_graph):
    message = (
        "(#100) The Media Insights API does not support the follows, profile_visits metric for this media product type."
    )
    fake_graph.respond(
        "GET",
        POST_URL,
        httpx.Response(400, json={"error": {"code": 100, "message": message}}),
        httpx.Response(200, json={"media_product_type": "REELS", "media_type": "VIDEO", "id": POST_ID}),
    )
    fake_graph.on("GET", f"{POST_URL}/insights", {"data": [media_insight(POST_ID, "reach", 5)]})

    code, result = run(capsys, "ig", "post", "insights", POST_ID)

    assert code == 0
    assert result["metrics"]["reach"] == 5
    assert fake_graph.calls[1].url.params["fields"] == "media_product_type,media_type"
    assert fake_graph.params["metric"] == REEL_DEFAULTS


def test_post_insights_breakdown_goes_into_the_expansion(capsys, logged_in, fake_graph):
    activity = media_insight(POST_ID, "profile_activity", 4)
    activity["total_value"] = {
        "value": 4,
        "breakdowns": [{"dimension_keys": ["action_type"], "results": [{"dimension_values": ["EMAIL"], "value": 4}]}],
    }
    fake_graph.on("GET", POST_URL, expanded(POST_ID, "FEED", activity))

    _, result = run(
        capsys, "ig", "post", "insights", POST_ID, "--metric", "profile_activity", "--breakdown", "action_type"
    )

    assert fake_graph.params["fields"] == (
        "media_product_type,media_type,insights.metric(profile_activity).breakdown(action_type)"
    )
    assert result["metrics"] == {"profile_activity": {"total": 4, "by_action_type": {"EMAIL": 4}}}


def test_a_post_never_shared_to_facebook_has_no_facebook_views(capsys, logged_in, fake_graph):
    fake_graph.error("GET", POST_URL, code=-1, subcode=2207086, message="Fatal")

    code, result = run(capsys, "ig", "post", "insights", POST_ID, "--metric", "reach", "--metric", "facebook_views")

    assert code == 2
    assert result["error"]["details"]["reason"] == "metric_unavailable"
    assert result["error"]["details"]["metrics"] == ["facebook_views"]
    assert "facebook_views" in result["error"]["message"]


@pytest.mark.parametrize("flag", [["--since", "3d"], ["--until", "1d"], ["--daily"]], ids=["since", "until", "daily"])
@pytest.mark.parametrize("noun", ["post", "story"])
def test_range_flags_on_lifetime_insights_are_exit_2(capsys, logged_in, fake_graph, noun, flag):
    code = main(["ig", noun, "insights", POST_ID, *flag])

    assert code == 2
    assert not fake_graph.calls


STORY_ID = "17900000000000077"
STORY_URL = f"graph.facebook.com/v26.0/{STORY_ID}/insights"
STORY_DEFAULTS = "reach,views,replies,shares,total_interactions,follows,profile_visits,navigation,link_clicks"


def test_story_insights_read_the_story_set(capsys, logged_in, fake_graph):
    fake_graph.on("GET", STORY_URL, {"data": [media_insight(STORY_ID, name, 2) for name in STORY_DEFAULTS.split(",")]})

    code, result = run(capsys, "ig", "story", "insights", STORY_ID)

    assert code == 0
    assert result["metrics"] == dict.fromkeys(STORY_DEFAULTS.split(","), 2)
    assert fake_graph.params["metric"] == STORY_DEFAULTS


def test_a_story_under_5_viewers_is_success_with_empty_metrics_and_a_note(capsys, logged_in, fake_graph):
    fake_graph.error("GET", STORY_URL, code=10, message="(#10) Not enough viewers for the media to show insights")

    code, result = run(capsys, "ig", "story", "insights", STORY_ID)

    assert code == 0
    assert result["metrics"] == {}
    assert "5 viewers" in result["note"]


def test_a_story_breakdown_narrows_to_navigation(capsys, logged_in, fake_graph):
    fake_graph.on("GET", STORY_URL, {"data": []})

    run(capsys, "ig", "story", "insights", STORY_ID, "--breakdown", "story_navigation_action_type")

    assert fake_graph.params["metric"] == "navigation"
    assert fake_graph.params["breakdown"] == "story_navigation_action_type"
