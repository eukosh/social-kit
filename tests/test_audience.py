"""`profile audience` / `fb page audience`: who follows an asset, by age, gender, country or city."""

import json

import httpx
import pytest

from social_kit.cli import main

from .fakes import IG_ID, PAGE_ID, TH_ID, account_insight, meta_error, write_login, write_threads_login

GRAPH = "graph.facebook.com/v26.0"
IG_INSIGHTS = f"{GRAPH}/{IG_ID}/insights"


def run(capsys, *argv: str) -> tuple[int, dict]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out or err.splitlines()[-1])


@pytest.fixture
def logged_in(config_dir):
    write_login(config_dir)
    return config_dir


def demographics(name: str, key: str, rows: dict[str, int]) -> dict:
    """An Instagram or Threads demographics answer: one breakdown of a `total_value` entry."""
    entry = account_insight(name, 0, ([key], [([value], n) for value, n in rows.items()]))
    del entry["total_value"]["value"]
    return {"data": [entry]}


def by_breakdown(name: str, answers: dict[str, dict[str, int]]):
    def answer(request: httpx.Request) -> httpx.Response:
        key = request.url.params["breakdown"]
        return httpx.Response(200, json=demographics(name, key, answers.get(key, {})))

    return answer


def test_ig_audience_reads_every_breakdown_one_call_each(capsys, logged_in, fake_graph):
    answers = {"age": {"18-24": 120, "25-34": 80}, "gender": {"F": 150, "M": 50}, "country": {"DE": 9}, "city": {}}
    fake_graph.respond("GET", IG_INSIGHTS, by_breakdown("follower_demographics", answers))

    code, result = run(capsys, "ig", "profile", "audience")

    assert code == 0
    assert result["audience"] == answers
    assert result["kind"] == "followers"
    assert "45" in result["note"]
    sent = [dict(call.url.params) for call in fake_graph.calls]
    assert [params["breakdown"] for params in sent] == ["age", "gender", "country", "city"]
    assert {(p["metric"], p["period"], p["metric_type"]) for p in sent} == {
        ("follower_demographics", "lifetime", "total_value")
    }
    assert all("timeframe" not in params for params in sent)


def test_ig_engaged_audience_over_this_month_by_default(capsys, logged_in, fake_graph):
    fake_graph.respond("GET", IG_INSIGHTS, by_breakdown("engaged_audience_demographics", {"country": {"US": 4}}))

    code, result = run(capsys, "ig", "profile", "audience", "--engaged", "--by", "country")

    assert code == 0
    assert result["audience"] == {"country": {"US": 4}}
    assert result["kind"] == "engaged"
    assert (fake_graph.params["metric"], fake_graph.params["timeframe"]) == (
        "engaged_audience_demographics",
        "this_month",
    )


def test_ig_engaged_timeframe_this_week(capsys, logged_in, fake_graph):
    fake_graph.respond("GET", IG_INSIGHTS, by_breakdown("engaged_audience_demographics", {"age": {"18-24": 1}}))

    code, _ = run(capsys, "ig", "profile", "audience", "--engaged", "--timeframe", "this_week", "--by", "age")

    assert code == 0
    assert fake_graph.params["timeframe"] == "this_week"


def test_ig_timeframe_needs_engaged(capsys, logged_in, fake_graph):
    code, result = run(capsys, "ig", "profile", "audience", "--timeframe", "this_week")

    assert code == 2
    assert "engaged" in result["error"]["message"]
    assert fake_graph.calls == []


def test_ig_below_the_threshold_is_an_empty_audience_with_a_note(capsys, logged_in, fake_graph):
    fake_graph.on("GET", IG_INSIGHTS, {"data": []})

    code, result = run(capsys, "ig", "profile", "audience")

    assert code == 0
    assert result["audience"] == {}
    assert "100 followers" in result["note"]


FB_INSIGHTS = f"{GRAPH}/{PAGE_ID}/insights"


def page_follows(request: httpx.Request) -> httpx.Response:
    """Two days of a Page's followers by country or city; the later day is the one that counts."""
    name = request.url.params["metric"]
    days = [{"DE": 1}, {"DE": 3, "US": 2}] if name == "page_follows_country" else [{}, {"Berlin, Germany": 3}]
    values = [{"value": value, "end_time": f"2026-12-0{n + 1}T08:00:00+0000"} for n, value in enumerate(days)]
    return httpx.Response(200, json={"data": [{"name": name, "period": "day", "values": values, "id": "x"}]})


def test_fb_audience_reads_country_and_city_on_the_latest_day(capsys, logged_in, fake_graph):
    fake_graph.respond("GET", FB_INSIGHTS, page_follows)

    code, result = run(capsys, "fb", "page", "audience")

    assert code == 0
    assert result["audience"] == {"country": {"DE": 3, "US": 2}, "city": {"Berlin, Germany": 3}}
    assert result["kind"] == "followers"
    assert [(call.url.params["metric"], call.url.params["period"]) for call in fake_graph.calls] == [
        ("page_follows_country", "day"),
        ("page_follows_city", "day"),
    ]


@pytest.mark.parametrize("by", ["age", "gender"])
def test_fb_audience_has_no_age_or_gender(capsys, logged_in, fake_graph, by):
    code, result = run(capsys, "fb", "page", "audience", "--by", by)

    assert code == 2
    assert "Meta removed Page age and gender data in 2024." in result["error"]["message"]
    assert fake_graph.calls == []


def test_fb_below_the_threshold_is_an_empty_audience_with_a_note(capsys, logged_in, fake_graph):
    fake_graph.on("GET", FB_INSIGHTS, {"data": []})

    code, result = run(capsys, "fb", "page", "audience", "--by", "country")

    assert code == 0
    assert result["audience"] == {}
    assert "100" in result["note"]


TH_INSIGHTS = f"graph.threads.net/v1.0/{TH_ID}/threads_insights"


@pytest.fixture
def threads_login(config_dir):
    write_threads_login(config_dir)
    return config_dir


def test_th_audience_reads_follower_demographics_one_breakdown_at_a_time(capsys, threads_login, fake_graph):
    answers = {"age": {"18-24": 101}, "gender": {"female": 60}, "country": {"US": 90}, "city": {"Austin, TX": 12}}
    fake_graph.respond("GET", TH_INSIGHTS, by_breakdown("follower_demographics", answers))

    code, result = run(capsys, "th", "profile", "audience")

    assert code == 0
    assert result["audience"] == answers
    assert (result["kind"], result["asset"]["id"]) == ("followers", TH_ID)
    assert [(call.url.params["metric"], call.url.params["breakdown"]) for call in fake_graph.calls] == [
        ("follower_demographics", key) for key in answers
    ]


def test_th_below_100_followers_maps_metas_localised_refusal_to_an_empty_audience(capsys, threads_login, fake_graph):
    fake_graph.respond(
        "GET",
        TH_INSIGHTS,
        meta_error(
            801,
            "Invalid parameter",
            subcode=4279032,
            error_user_title="Nicht genügend Follower",
            error_user_msg="Du brauchst mindestens 100 Follower.",
        ),
    )

    code, result = run(capsys, "th", "profile", "audience", "--by", "country", "--by", "city")

    assert code == 0
    assert result["audience"] == {}
    assert result["note"] == "Meta shows the audience of profiles with at least 100 followers."
    assert len(fake_graph.calls) == 1
