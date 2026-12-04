"""`skit th profile|post|reply insights` on graph.threads.net."""

import json
import time

import pytest

from social_kit.cli import main

from .fakes import TH_ID, graph_page, meta_error, th_reply, write_threads_login

TH = "graph.threads.net/v1.0"
PROFILE_URL = f"{TH}/{TH_ID}/threads_insights"
POST = "18000000000000009"
REPLY = "18000000000000101"
DAY = 86400


def run(capsys, *argv: str) -> tuple[int, dict]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out or err.splitlines()[-1])


@pytest.fixture
def logged_in(config_dir):
    write_threads_login(config_dir)
    return config_dir


def daily(name: str, *points: tuple[str, int]) -> dict:
    """A Threads metric Meta answers as a daily series, with the other user id it puts in `id`."""
    return {
        "name": name,
        "period": "day",
        "title": name.title(),
        "description": f"About {name}.",
        "values": [{"value": value, "end_time": end_time} for end_time, value in points],
        "id": f"17841455232351436/insights/{name}/day",
    }


def total(name: str, value: int) -> dict:
    return {"name": name, "period": "day", "title": name.title(), "total_value": {"value": value}, "id": "x"}


def clicks(*links: tuple[str, int]) -> dict:
    return {
        "name": "clicks",
        "period": "day",
        "title": "Clicks",
        "link_total_values": [{"value": value, "link_url": url} for url, value in links],
        "id": "x",
    }


def lifetime(name: str, value: int) -> dict:
    return {"name": name, "period": "lifetime", "values": [{"value": value}], "title": name.title(), "id": "x"}


def test_profile_insights_total_the_default_set_over_the_last_30_days(capsys, logged_in, fake_graph):
    entries = [
        daily("views", ("2026-11-30T08:00:00+0000", 10), ("2026-12-01T08:00:00+0000", 5)),
        total("likes", 7),
        total("replies", 3),
        total("reposts", 1),
        total("quotes", 0),
        clicks(("https://ranch.example/a", 4), ("https://ranch.example/b", 2)),
        total("followers_count", 42),
    ]
    fake_graph.on("GET", PROFILE_URL, {"data": entries})

    code, result = run(capsys, "th", "profile", "insights")

    assert code == 0
    assert result["metrics"] == {
        "views": 15,
        "likes": 7,
        "replies": 3,
        "reposts": 1,
        "quotes": 0,
        "clicks": {"total": 6, "by_link": {"https://ranch.example/a": 4, "https://ranch.example/b": 2}},
        "followers_count": 42,
    }
    assert result["asset"] == {"id": TH_ID, "username": "language_ranch"}
    assert "missing" not in result
    params = fake_graph.params
    assert params["metric"] == "views,likes,replies,reposts,quotes,clicks,followers_count"
    assert abs(int(params["until"]) - time.time()) < 5
    assert int(params["until"]) - int(params["since"]) == 30 * DAY


def test_daily_lists_views_per_day_and_names_the_totals_in_the_note(capsys, logged_in, fake_graph):
    views = daily("views", ("2026-11-30T08:00:00+0000", 10), ("2026-12-01T08:00:00+0000", 5))
    fake_graph.on("GET", PROFILE_URL, {"data": [views, total("likes", 7)]})

    code, result = run(capsys, "th", "profile", "insights", "--metric", "views", "--metric", "likes", "--daily")

    assert code == 0
    assert result["metrics"] == {
        "views": [{"end_time": "2026-11-30T08:00:00Z", "value": 10}, {"end_time": "2026-12-01T08:00:00Z", "value": 5}],
        "likes": 7,
    }
    assert "no daily series of likes" in result["note"]
    assert len(fake_graph.calls) == 1


def test_an_unknown_metric_is_exit_2_naming_it_and_not_retried(capsys, logged_in, fake_graph):
    message = "metric[1] must be one of the following values: likes, replies, followers_count"
    fake_graph.respond("GET", PROFILE_URL, meta_error(100, message, status=500))

    code, result = run(capsys, "th", "profile", "insights", "--metric", "likes", "--metric", "bogus")

    assert code == 2
    assert "Not in skit's table for th profile insights: bogus." in result["error"]["message"]
    assert len(fake_graph.calls) == 1


def test_profile_insights_older_than_two_years_are_out_of_retention(capsys, logged_in, fake_graph):
    code, result = run(capsys, "th", "profile", "insights", "--since", "750d", "--until", "740d")

    assert (code, result["error"]["details"]["reason"]) == (2, "out_of_retention")
    assert not fake_graph.calls


POST_DEFAULTS = "views,likes,replies,reposts,quotes,shares,clicks"


def test_post_insights_read_the_post_set_over_its_lifetime(capsys, logged_in, fake_graph):
    entries = [lifetime(name, n) for n, name in enumerate(POST_DEFAULTS.split(",")) if name != "clicks"]
    entries.append(clicks(("https://ranch.example/a", 3)))
    fake_graph.on("GET", f"{TH}/{POST}/insights", {"data": entries})

    code, result = run(capsys, "th", "post", "insights", POST)

    assert code == 0
    assert result["metrics"] == {
        "views": 0,
        "likes": 1,
        "replies": 2,
        "reposts": 3,
        "quotes": 4,
        "shares": 5,
        "clicks": {"total": 3, "by_link": {"https://ranch.example/a": 3}},
    }
    assert "since" not in result
    assert fake_graph.params["metric"] == POST_DEFAULTS


def test_post_insights_take_a_reply_id_too(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{TH}/{REPLY}/insights", {"data": [lifetime("likes", 2)]})

    code, result = run(capsys, "th", "post", "insights", REPLY, "--metric", "likes")

    assert (code, result["metrics"]) == (0, {"likes": 2})


def test_a_repost_has_no_insights_and_lists_them_missing(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{TH}/{POST}/insights", {"data": []})

    _, result = run(capsys, "th", "post", "insights", POST)

    assert result["metrics"] == {}
    assert result["missing"] == POST_DEFAULTS.split(",")
    assert result["note"]


def test_reply_insights_resolve_a_link_by_scanning_your_replies(capsys, logged_in, fake_graph):
    mine = th_reply("7", "MYR", username="language_ranch", permalink="https://www.threads.com/@language_ranch/post/MYR")
    fake_graph.on("GET", f"{TH}/{TH_ID}/replies", graph_page([th_reply(), mine], edge=f"{TH_ID}/replies"))
    fake_graph.on("GET", f"{TH}/7/insights", {"data": [lifetime("views", 9)]})

    code, result = run(capsys, "th", "reply", "insights", "https://www.threads.com/@language_ranch/post/MYR")

    assert (code, result["metrics"]) == (0, {"views": 9})
    assert result["missing"] == [name for name in POST_DEFAULTS.split(",") if name != "views"]
    assert fake_graph.params["metric"] == POST_DEFAULTS


@pytest.mark.parametrize("flag", [["--since", "3d"], ["--until", "1d"], ["--daily"]], ids=["since", "until", "daily"])
@pytest.mark.parametrize("noun", ["post", "reply"])
def test_range_flags_on_lifetime_insights_are_exit_2(capsys, logged_in, fake_graph, noun, flag):
    assert main(["th", noun, "insights", POST, *flag]) == 2
    assert not fake_graph.calls


def test_help_lists_the_known_metrics(capsys):
    assert main(["th", "reply", "insights", "--help"]) == 0

    out = " ".join(capsys.readouterr().out.split())
    assert "quotes, shares, clicks" in out
    assert "{metrics}" not in out
