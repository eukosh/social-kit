"""`post list --insights` / `--metric`: metrics on every listed post, one request per page."""

import json

import pytest

from social_kit.cli import main

from .fakes import (
    IG_ID,
    PAGE_ID,
    TH_ID,
    fb_insight,
    fb_post,
    fb_reel,
    graph_page,
    ig_media,
    media_insight,
    th_post,
    write_login,
    write_threads_login,
)

GRAPH = "graph.facebook.com/v26.0"
THREADS = "graph.threads.net/v1.0"
MEDIA = f"{GRAPH}/{IG_ID}/media"
IG_UNION = (
    "reach,views,likes,comments,shares,saved,reposts,total_interactions,follows,profile_visits,"
    "ig_reels_avg_watch_time,ig_reels_video_view_total_time,reels_skip_rate"
)


def run(capsys, *argv: str) -> tuple[int, dict]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out or err.splitlines()[-1])


@pytest.fixture
def logged_in(config_dir):
    write_login(config_dir)
    return config_dir


def with_insights(item: dict, **values: int) -> dict:
    return {**item, "insights": {"data": [media_insight(item["id"], name, n) for name, n in values.items()]}}


def test_ig_post_list_insights_puts_each_kinds_default_set_on_its_items(capsys, logged_in, fake_graph):
    photo = with_insights(ig_media("1", "A"), reach=10, follows=1, saved=2)
    reel = with_insights(
        ig_media("2", "B", media_type="VIDEO", media_product_type="REELS"), reels_skip_rate=30, reach=20
    )
    fake_graph.on("GET", MEDIA, graph_page([photo, reel]))

    code, result = run(capsys, "ig", "post", "list", "--insights")

    assert code == 0
    first, second = result["items"]
    assert first["insights"] == {"reach": 10, "saved": 2, "follows": 1}
    assert list(second["insights"]) == ["reach", "reels_skip_rate"]
    assert fake_graph.params["fields"].endswith(f",insights.metric({IG_UNION})")
    assert len(fake_graph.calls) == 1


def test_ig_metric_replaces_the_set_and_a_kind_mismatched_one_is_simply_missing(capsys, logged_in, fake_graph):
    carousel = with_insights(ig_media("1", "A", media_type="CAROUSEL_ALBUM"), reach=5)
    reel = with_insights(ig_media("2", "B", media_product_type="REELS"), ig_reels_avg_watch_time=900, reach=8)
    fake_graph.on("GET", MEDIA, graph_page([carousel, reel]))

    code, result = run(capsys, "ig", "post", "list", "--metric", "reach", "--metric", "ig_reels_avg_watch_time")

    assert code == 0
    assert [item["insights"] for item in result["items"]] == [
        {"reach": 5},
        {"reach": 8, "ig_reels_avg_watch_time": 900},
    ]
    assert fake_graph.params["fields"].endswith(",insights.metric(reach,ig_reels_avg_watch_time)")


def test_ig_post_list_without_insights_asks_for_none(capsys, logged_in, fake_graph):
    fake_graph.on("GET", MEDIA, graph_page([ig_media()]))

    code, result = run(capsys, "ig", "post", "list")

    assert code == 0
    assert "insights" not in result["items"][0]
    assert "insights" not in fake_graph.params["fields"]


def test_ig_insights_are_for_your_own_posts_only(capsys, logged_in, fake_graph):
    code, result = run(capsys, "ig", "post", "list", "--collab", "--insights")

    assert code == 2
    assert "own posts" in result["error"]["message"]
    assert fake_graph.calls == []


def test_ig_a_metric_meta_refuses_fails_the_listing_naming_what_skit_does_not_know(capsys, logged_in, fake_graph):
    fake_graph.error("GET", MEDIA, code=100, message="(#100) metric[1] must be one of the following values: reach")

    code, result = run(capsys, "ig", "post", "list", "--metric", "plays")

    assert code == 2
    assert "Not in skit's table for ig post list: plays" in result["error"]["message"]


@pytest.fixture
def threads_login(config_dir):
    write_threads_login(config_dir)
    return config_dir


def test_th_post_list_insights_reads_the_post_set_on_every_post(capsys, threads_login, fake_graph):
    post = {
        **th_post("1"),
        "insights": {"data": [fb_insight("views", 40, period="lifetime"), fb_insight("likes", 3, period="lifetime")]},
    }
    repost = {**th_post("2", media_type="REPOST_FACADE"), "insights": {"data": []}}
    fake_graph.on("GET", f"{THREADS}/{TH_ID}/threads", graph_page([post, repost], edge=f"{TH_ID}/threads"))

    code, result = run(capsys, "th", "post", "list", "--insights")

    assert code == 0
    assert [item["insights"] for item in result["items"]] == [{"views": 40, "likes": 3}, {}]
    assert fake_graph.params["fields"].endswith(",insights.metric(views,likes,replies,reposts,quotes,shares,clicks)")


def test_th_post_list_metric_is_sent_as_typed(capsys, threads_login, fake_graph):
    post = {**th_post("1"), "insights": {"data": [fb_insight("quotes", 2, period="lifetime")]}}
    fake_graph.on("GET", f"{THREADS}/{TH_ID}/threads", graph_page([post], edge=f"{TH_ID}/threads"))

    code, result = run(capsys, "th", "post", "list", "--metric", "quotes")

    assert code == 0
    assert result["items"][0]["insights"] == {"quotes": 2}
    assert fake_graph.params["fields"].endswith(",insights.metric(quotes)")


def test_th_insights_are_for_your_own_posts_only(capsys, threads_login, fake_graph):
    code, result = run(capsys, "th", "post", "list", "@zuck", "--insights")

    assert code == 2
    assert "own posts" in result["error"]["message"]
    assert fake_graph.calls == []


POSTS = f"{GRAPH}/{PAGE_ID}/published_posts"
REELS = f"{GRAPH}/{PAGE_ID}/video_reels"
FB_POST_SET = "post_media_view,post_total_media_view_unique,post_clicks,post_reactions_by_type_total"


def fields_sent(fake_graph, edge: str) -> str:
    return next(call.url.params["fields"] for call in fake_graph.calls if call.url.path.endswith(edge))


def test_fb_post_list_insights_gives_each_edge_its_own_set(capsys, logged_in, fake_graph):
    post = {
        **fb_post(),
        "insights": {
            "data": [
                fb_insight("post_total_media_view_unique", 9, period="lifetime"),
                fb_insight("post_total_media_view_unique", 2, period="day"),
                fb_insight("post_reactions_by_type_total", {"like": 3}, period="lifetime"),
            ]
        },
    }
    reel = {**fb_reel(), "video_insights": {"data": [fb_insight("blue_reels_play_count", 50, period="lifetime")]}}
    fake_graph.on("GET", POSTS, graph_page([post]))
    fake_graph.on("GET", REELS, graph_page([reel]))

    code, result = run(capsys, "fb", "post", "list", "--insights")

    assert code == 0
    assert [item["insights"] for item in result["items"]] == [
        {"post_total_media_view_unique": 9, "post_reactions_by_type_total": {"like": 3}},
        {"blue_reels_play_count": 50},
    ]
    assert "note" not in result
    assert fields_sent(fake_graph, "published_posts").endswith(f",insights.metric({FB_POST_SET})")
    assert fields_sent(fake_graph, "video_reels").endswith(
        ",video_insights.metric(blue_reels_play_count,post_video_avg_time_watched)"
    )


def test_fb_metric_goes_to_posts_only_and_reels_carry_none_with_a_note(capsys, logged_in, fake_graph):
    post = {**fb_post(), "insights": {"data": [fb_insight("post_clicks", 4, period="lifetime")]}}
    fake_graph.on("GET", POSTS, graph_page([post]))
    fake_graph.on("GET", REELS, graph_page([fb_reel()]))

    code, result = run(capsys, "fb", "post", "list", "--metric", "post_clicks")

    assert code == 0
    first, second = result["items"]
    assert first["insights"] == {"post_clicks": 4}
    assert "insights" not in second
    assert "fb post insights" in result["note"]
    assert fields_sent(fake_graph, "published_posts").endswith(",insights.metric(post_clicks)")
    assert "insights" not in fields_sent(fake_graph, "video_reels")


def test_ig_listing_stops_at_the_first_post_older_than_since(capsys, logged_in, fake_graph):
    newer = ig_media("1", "A", timestamp="2026-11-30T10:00:00+0000")
    older = ig_media("2", "B", timestamp="2026-11-20T10:00:00+0000")
    fake_graph.on("GET", MEDIA, graph_page([newer, older], after="A"))

    code, result = run(capsys, "ig", "post", "list", "--since", "2026-11-25T00:00:00Z")

    assert code == 0
    assert [item["id"] for item in result["items"]] == ["1"]
    assert "next_cursor" not in result
    assert len(fake_graph.calls) == 1


def test_fb_listing_stops_at_a_reel_older_than_since(capsys, logged_in, fake_graph):
    fake_graph.on("GET", POSTS, graph_page([fb_post(created="2026-11-30T10:00:00+0000")]))
    fake_graph.on("GET", REELS, graph_page([fb_reel(created="2026-11-01T10:00:00+0000")], after="R"))

    code, result = run(capsys, "fb", "post", "list", "--since", "2026-11-25T00:00:00Z")

    assert code == 0
    assert [item["kind"] for item in result["items"]] == ["text"]
    assert "next_cursor" not in result


def test_th_listing_stops_at_the_first_post_older_than_since(capsys, threads_login, fake_graph):
    posts = [th_post("1", timestamp="2026-11-30T10:00:00+0000"), th_post("2", timestamp="2026-11-01T10:00:00+0000")]
    fake_graph.on("GET", f"{THREADS}/{TH_ID}/threads", graph_page(posts, after="A", edge=f"{TH_ID}/threads"))

    code, result = run(capsys, "th", "post", "list", "--since", "2026-11-25T00:00:00Z")

    assert code == 0
    assert [item["id"] for item in result["items"]] == ["1"]
    assert "next_cursor" not in result


def test_fb_insights_are_not_read_on_scheduled_posts(capsys, logged_in, fake_graph):
    code, result = run(capsys, "fb", "post", "list", "--scheduled", "--insights")

    assert code == 2
    assert "no insights" in result["error"]["message"]
    assert fake_graph.calls == []
