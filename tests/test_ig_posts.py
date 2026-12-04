"""`skit ig post list`, `post get` and `post update`: the listing contract and finding your own posts."""

import json
import time

import httpx
import pytest

from social_kit.cli import main

from .fakes import IG_ID, graph_page, ig_media, instagram, meta_error, page, write_login

GRAPH = "graph.facebook.com/v26.0"
MEDIA_URL = f"{GRAPH}/{IG_ID}/media"
POST = "17900000000000001"


def run(capsys, *argv: str) -> tuple[int, dict]:
    """Exit code and the JSON document printed: the result, or the error envelope."""
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out or err)


@pytest.fixture
def logged_in(config_dir):
    write_login(config_dir)
    return config_dir


def test_list_prints_the_posts_with_kind_and_url(capsys, logged_in, fake_graph):
    fake_graph.on(
        "GET",
        MEDIA_URL,
        graph_page(
            [
                ig_media("1", "AAA", caption=None),
                ig_media("2", "BBB", media_type="VIDEO", media_product_type="REELS", thumbnail_url="https://t/2.jpg"),
                ig_media("3", "CCC", media_type="CAROUSEL_ALBUM"),
            ]
        ),
    )

    code, result = run(capsys, "ig", "post", "list")

    assert code == 0
    assert "next_cursor" not in result
    assert [(post["id"], post["kind"], post["url"]) for post in result["items"]] == [
        ("1", "photo", "https://www.instagram.com/p/AAA/"),
        ("2", "reel", "https://www.instagram.com/p/BBB/"),
        ("3", "carousel", "https://www.instagram.com/p/CCC/"),
    ]
    assert result["items"][0] == {
        "id": "1",
        "kind": "photo",
        "media_url": "https://scontent.example/1.jpg",
        "permalink": "https://www.instagram.com/p/AAA/",
        "shortcode": "AAA",
        "timestamp": "2026-11-30T10:00:00Z",
        "like_count": 7,
        "comments_count": 2,
        "is_comment_enabled": True,
        "url": "https://www.instagram.com/p/AAA/",
        "asset": {"id": IG_ID, "username": "language_ranch"},
    }
    assert fake_graph.params["limit"] == "25"


def two_accounts() -> list[dict]:
    return [page(), instagram(), page("200"), instagram("17841400000000002", "other", via="200")]


def posts(*ids: str) -> list[dict]:
    return [ig_media(post_id, f"code{post_id}") for post_id in ids]


def test_list_asks_each_page_only_for_what_is_missing_and_resumes_after_the_last_returned(
    capsys, logged_in, fake_graph
):
    fake_graph.pages(
        "GET",
        MEDIA_URL,
        graph_page(posts("1", "2"), after="A"),
        graph_page(posts("3"), after="B"),
        graph_page(posts("4", "5"), after="C"),
    )

    code, first = run(capsys, "ig", "post", "list", "--limit", "3")

    assert code == 0
    assert [post["id"] for post in first["items"]] == ["1", "2", "3"]
    assert [(call.url.params["limit"], call.url.params.get("after")) for call in fake_graph.calls] == [
        ("3", None),
        ("1", "A"),
    ]

    code, second = run(capsys, "ig", "post", "list", "--limit", "2", "--cursor", first["next_cursor"])

    assert code == 0
    assert [post["id"] for post in second["items"]] == ["4", "5"]
    assert (fake_graph.params["limit"], fake_graph.params["after"]) == ("2", "B")


def test_list_ends_only_when_meta_gives_no_next_page(capsys, logged_in, fake_graph):
    fake_graph.pages("GET", MEDIA_URL, graph_page([], after="A"), graph_page(posts("1")))

    code, result = run(capsys, "ig", "post", "list", "--limit", "5")

    assert code == 0
    assert [post["id"] for post in result["items"]] == ["1"]
    assert "next_cursor" not in result
    assert [call.url.params["limit"] for call in fake_graph.calls] == ["5", "5"]


def test_a_full_listing_that_meta_says_goes_on_has_a_next_cursor(capsys, logged_in, fake_graph):
    fake_graph.on("GET", MEDIA_URL, graph_page(posts("1", "2"), after="A"))

    _, result = run(capsys, "ig", "post", "list", "--limit", "2")

    assert len(fake_graph.calls) == 1
    assert result["next_cursor"]


def test_list_never_asks_one_request_for_more_than_meta_allows(capsys, logged_in, fake_graph):
    fake_graph.on("GET", MEDIA_URL, graph_page(posts("1")))

    run(capsys, "ig", "post", "list", "--limit", "500")

    assert fake_graph.params["limit"] == "100"


@pytest.mark.parametrize("limit", ["0", "501", "-1"])
def test_a_limit_outside_1_to_500_is_exit_2(capsys, logged_in, fake_graph, limit):
    code, _ = run(capsys, "ig", "post", "list", "--limit", limit)

    assert code == 2
    assert not fake_graph.calls


def test_a_cursor_skit_never_gave_is_exit_2(capsys, logged_in, fake_graph):
    code, result = run(capsys, "ig", "post", "list", "--cursor", "QVFIUnotours")

    assert (code, result["error"]["details"]["reason"]) == (2, "invalid_cursor")
    assert not fake_graph.calls


def test_a_cursor_from_another_asset_is_exit_2(capsys, config_dir, fake_graph):
    write_login(config_dir, *two_accounts())
    fake_graph.on("GET", MEDIA_URL, graph_page(posts("1"), after="A"))
    _, first = run(capsys, "ig", "post", "list", "--limit", "1", "--as", "@language_ranch")
    fake_graph.calls.clear()

    code, result = run(capsys, "ig", "post", "list", "--cursor", first["next_cursor"], "--as", "@other")

    assert (code, result["error"]["details"]["reason"]) == (2, "invalid_cursor")
    assert not fake_graph.calls


def test_a_cursor_meta_rejects_as_stale_is_exit_2(capsys, logged_in, fake_graph):
    fake_graph.on("GET", MEDIA_URL, graph_page(posts("1"), after="A"))
    _, first = run(capsys, "ig", "post", "list", "--limit", "1")
    fake_graph.error("GET", MEDIA_URL, code=100, message="Invalid cursor.")

    code, result = run(capsys, "ig", "post", "list", "--cursor", first["next_cursor"])

    assert (code, result["error"]["details"]["reason"]) == (2, "invalid_cursor")


def test_since_and_until_go_to_meta_as_unix_times(capsys, logged_in, fake_graph):
    fake_graph.on("GET", MEDIA_URL, graph_page([]))

    code, _ = run(capsys, "ig", "post", "list", "--since", "2026-11-01T00:00:00Z", "--until", "2026-11-08T00:00:00Z")

    assert code == 0
    assert (fake_graph.params["since"], fake_graph.params["until"]) == ("1793491200", "1794096000")


def test_a_span_counts_back_from_now(capsys, logged_in, fake_graph):
    fake_graph.on("GET", MEDIA_URL, graph_page([]))

    run(capsys, "ig", "post", "list", "--since", "2d")

    assert abs(time.time() - 2 * 86400 - int(fake_graph.params["since"])) < 5
    assert "until" not in fake_graph.params


@pytest.mark.parametrize(
    "argv", [["--since", "last week"], ["--since", "1d", "--until", "2d"]], ids=["unreadable", "since-after-until"]
)
def test_bad_times_are_exit_2(capsys, logged_in, fake_graph, argv):
    code, _ = run(capsys, "ig", "post", "list", *argv)

    assert code == 2
    assert not fake_graph.calls


def test_get_by_id_reads_the_post(capsys, logged_in, fake_graph):
    fake_graph.on("GET", "graph.facebook.com/v26.0/17900000000000009", ig_media("17900000000000009"))

    code, result = run(capsys, "ig", "post", "get", "17900000000000009")

    assert code == 0
    assert (result["id"], result["kind"], result["url"]) == (
        "17900000000000009",
        "photo",
        "https://www.instagram.com/p/DA1bC2dE3fG/",
    )
    assert len(fake_graph.calls) == 1


@pytest.mark.parametrize(
    "post",
    [
        "code3",
        "https://www.instagram.com/p/code3/",
        "instagram.com/reel/code3?igsh=abc",
        "m.instagram.com/tv/code3",
    ],
)
def test_get_by_link_or_shortcode_scans_your_posts(capsys, logged_in, fake_graph, post):
    fake_graph.pages("GET", MEDIA_URL, graph_page(posts("1", "2"), after="A"), graph_page(posts("3", "4"), after="B"))

    code, result = run(capsys, "ig", "post", "get", post)

    assert (code, result["id"]) == (0, "3")
    assert [call.url.params["limit"] for call in fake_graph.calls] == ["100", "100"]


def test_a_post_without_a_shortcode_is_matched_by_its_permalink(capsys, logged_in, fake_graph):
    reel = ig_media("7", permalink="https://www.instagram.com/reel/Cx/")
    del reel["shortcode"]
    fake_graph.on("GET", MEDIA_URL, graph_page([reel]))

    code, result = run(capsys, "ig", "post", "get", "https://www.instagram.com/p/Cx/")

    assert (code, result["id"]) == (0, "7")


def test_a_shortcode_none_of_your_posts_has_is_exit_3(capsys, logged_in, fake_graph):
    fake_graph.pages("GET", MEDIA_URL, graph_page(posts("1"), after="A"), graph_page(posts("2")))

    code, result = run(capsys, "ig", "post", "get", "nothere")

    assert (code, result["error"]["type"]) == (3, "not_found")
    assert "2 posts" in result["error"]["message"]


@pytest.mark.parametrize(
    "post", ["https://www.instagram.com/language_ranch/", "not a post", "https://example.com/p/code3/"]
)
def test_anything_else_is_exit_2(capsys, logged_in, fake_graph, post):
    code, _ = run(capsys, "ig", "post", "get", post)

    assert code == 2
    assert not fake_graph.calls


@pytest.mark.parametrize(("switch", "sent"), [("off", "false"), ("on", "true")])
def test_update_switches_comments_and_returns_the_post_as_it_now_stands(capsys, logged_in, fake_graph, switch, sent):
    fake_graph.on("POST", f"{GRAPH}/{POST}", {"success": True})
    fake_graph.on("GET", f"{GRAPH}/{POST}", ig_media(POST, is_comment_enabled=switch == "on"))

    code, result = run(capsys, "ig", "post", "update", POST, "--comments", switch)

    assert code == 0
    assert dict(httpx.QueryParams(fake_graph.calls[0].content.decode())) == {"comment_enabled": sent}
    assert (result["id"], result["is_comment_enabled"]) == (POST, switch == "on")


def test_update_finds_your_post_by_link(capsys, logged_in, fake_graph):
    fake_graph.on("GET", MEDIA_URL, graph_page([ig_media("17900000000000005", "XYZ")]))
    fake_graph.on("POST", f"{GRAPH}/17900000000000005", {"success": True})
    fake_graph.on("GET", f"{GRAPH}/17900000000000005", ig_media("17900000000000005", "XYZ", is_comment_enabled=False))

    code, result = run(capsys, "ig", "post", "update", "https://www.instagram.com/p/XYZ/", "--comments", "off")

    assert code == 0
    assert result["id"] == "17900000000000005"


def test_quota_reads_the_limit_meta_sets_now_and_what_is_left(capsys, logged_in, fake_graph):
    fake_graph.on(
        "GET",
        f"{GRAPH}/{IG_ID}/content_publishing_limit",
        {"data": [{"quota_usage": 7, "config": {"quota_total": 100, "quota_duration": 86400}}]},
    )

    code, result = run(capsys, "ig", "post", "quota")

    assert code == 0
    assert fake_graph.params["fields"] == "quota_usage,config"
    assert result == {
        "quota_usage": 7,
        "quota_total": 100,
        "quota_duration": 86400,
        "left": 93,
        "asset": {"id": IG_ID, "username": "language_ranch"},
    }


def test_a_publish_past_the_limit_is_exit_5_publish_limit_pointing_at_quota(capsys, logged_in, fake_graph):
    fake_graph.respond(
        "POST", MEDIA_URL, meta_error(9, "Application request limit reached", subcode=2207042, status=400)
    )

    code, envelope = run(capsys, "ig", "post", "create", "https://cdn.example/photo.jpg")

    assert code == 5
    error = envelope["error"]
    assert (error["type"], error["details"]["reason"]) == ("rate_limited", "publish_limit")
    assert "skit ig post quota" in error["message"]


def test_update_without_a_switch_changes_nothing(capsys, logged_in, fake_graph):
    code = main(["ig", "post", "update", POST])

    assert code != 0
    assert not fake_graph.calls
