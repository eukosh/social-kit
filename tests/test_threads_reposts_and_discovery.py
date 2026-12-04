"""Threads tier 2: reposts, ghost posts, pending replies, search, mentions, discovery and the follow intent."""

import json
import sys

import httpx
import pytest

from social_kit.cli import main

from .fakes import TH_ID, TH_SCOPES, graph_page, th_post, th_reply, write_threads_login

TH = "graph.threads.net/v1.0"
ASSET = {"id": TH_ID, "username": "language_ranch"}
POST = "18000000000000009"
REPLY = "18000000000000101"
REPOST = "18000000000000555"
POSTS = f"{TH}/{TH_ID}/threads"


def run(capsys, *argv: str) -> tuple[int, dict]:
    """Exit code and the JSON document printed: the result, or the error envelope (stderr's last line)."""
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out or err.splitlines()[-1])


def form(request: httpx.Request) -> dict[str, str]:
    return dict(httpx.QueryParams(request.content.decode()))


@pytest.fixture
def logged_in(config_dir):
    write_threads_login(config_dir)
    return config_dir


def repost_of(post_id: str, repost_id: str = REPOST) -> dict:
    """Your repost as `/threads` lists it."""
    return {
        "id": repost_id,
        "media_type": "REPOST_FACADE",
        "permalink": "https://www.threads.com/@language_ranch/post/RP1",
        "shortcode": "RP1",
        "timestamp": "2026-12-01T10:00:00+0000",
        "username": "language_ranch",
        "reposted_post": {"id": post_id},
    }


def test_post_repost_reposts_and_reads_the_repost_back(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{TH}/{POST}/repost", {"id": REPOST})
    fake_graph.on("GET", f"{TH}/{REPOST}", repost_of(POST))

    code, result = run(capsys, "th", "post", "repost", POST)

    assert code == 0, result
    assert fake_graph.calls[0].url.path == f"/v1.0/{POST}/repost"
    assert result["id"] == REPOST
    assert result["kind"] == "repost"
    assert result["reposted_post"] == POST
    assert result["url"] == "https://www.threads.com/@language_ranch/post/RP1"


def test_post_repost_refused_on_another_accounts_post_says_development_mode_may_be_why(capsys, logged_in, fake_graph):
    fake_graph.error("POST", f"{TH}/99/repost", code=100, subcode=33, message="Object does not exist.")

    code, result = run(capsys, "th", "post", "repost", "99")

    assert code == 3
    assert "development mode" in result["error"]["message"]


def test_post_unrepost_finds_your_repost_of_the_post_and_deletes_it_without_confirm(capsys, logged_in, fake_graph):
    fake_graph.on(
        "GET", POSTS, graph_page([th_post("1"), repost_of("77", "2"), repost_of(POST)], edge=f"{TH_ID}/threads")
    )
    fake_graph.on("DELETE", f"{TH}/{REPOST}", {"success": True, "deleted_id": REPOST})

    code, result = run(capsys, "th", "post", "unrepost", POST)

    assert code == 0, result
    assert fake_graph.calls[-1].method == "DELETE"
    assert fake_graph.calls[-1].url.path == f"/v1.0/{REPOST}"
    assert (result["id"], result["reposted_post"], result["asset"]) == (REPOST, POST, ASSET)
    assert "already_gone" not in result


def test_post_unrepost_without_a_repost_of_the_post_is_success_already_gone(capsys, logged_in, fake_graph):
    fake_graph.on("GET", POSTS, graph_page([th_post("1")], edge=f"{TH_ID}/threads"))

    code, result = run(capsys, "th", "post", "unrepost", POST)

    assert code == 0, result
    assert all(call.method == "GET" for call in fake_graph.calls)
    assert result["already_gone"] is True
    assert "1 posts" in result["note"]


def test_post_unrepost_that_meta_refuses_to_delete_says_what_to_check(capsys, logged_in, fake_graph):
    fake_graph.on("GET", POSTS, graph_page([repost_of(POST)], edge=f"{TH_ID}/threads"))
    fake_graph.on("DELETE", f"{TH}/{REPOST}", {"success": False})

    code, result = run(capsys, "th", "post", "unrepost", POST)

    assert code == 1
    assert result["error"]["details"]["check"].startswith("skit th post list")


def test_post_list_ghost_lists_your_ghost_posts_with_status_and_expiry(capsys, logged_in, fake_graph):
    ghost = th_post(
        "5", "GH5", ghost_post_status="ARCHIVED", ghost_post_expiration_timestamp="2026-12-02T10:00:00+0000"
    )
    fake_graph.on("GET", f"{TH}/{TH_ID}/ghost_posts", graph_page([ghost], edge=f"{TH_ID}/ghost_posts"))

    code, result = run(capsys, "th", "post", "list", "--ghost", "--since", "2026-11-01")

    assert code == 0, result
    [item] = result["items"]
    assert (item["id"], item["ghost_post_status"], item["ghost_post_expiration_timestamp"]) == (
        "5",
        "ARCHIVED",
        "2026-12-02T10:00:00Z",
    )
    assert "ghost_post_status" in fake_graph.params["fields"].split(",")
    assert "since" in fake_graph.params


def test_post_list_of_another_user_reads_their_public_posts_through_discovery(capsys, logged_in, fake_graph):
    theirs = th_post("6", "TH6", username="threads", permalink="https://www.threads.com/@threads/post/TH6")
    fake_graph.on("GET", f"{TH}/profile_posts", graph_page([theirs], edge="profile_posts"))

    code, result = run(capsys, "th", "post", "list", "https://www.threads.com/@Threads", "--limit", "5")

    assert code == 0, result
    assert [(item["id"], item["username"]) for item in result["items"]] == [("6", "threads")]
    assert (fake_graph.params["username"], fake_graph.params["limit"]) == ("threads", "5")


def test_post_list_of_another_user_refused_names_who_discovery_reaches(capsys, config_dir, fake_graph):
    write_threads_login(config_dir, scopes=[*TH_SCOPES, "threads_profile_discovery"])
    fake_graph.error("GET", f"{TH}/profile_posts", code=10, message="Application does not have permission.")

    code, result = run(capsys, "th", "post", "list", "@zuck")

    assert code == 6
    assert "@threads" in result["error"]["message"]


def test_post_list_ghost_of_another_user_is_refused_before_calling(capsys, logged_in, fake_graph):
    code, result = run(capsys, "th", "post", "list", "@threads", "--ghost")

    assert code == 2, result
    assert fake_graph.calls == []


def test_profile_get_of_another_user_looks_them_up_with_their_counts(capsys, logged_in, fake_graph):
    fake_graph.on(
        "GET",
        f"{TH}/profile_lookup",
        {
            "username": "threads",
            "name": "Threads",
            "profile_picture_url": "https://cdn.example/threads.jpg",
            "biography": "Say more.",
            "is_verified": True,
            "follower_count": 1200,
            "likes_count": 30,
            "quotes_count": 4,
            "replies_count": 5,
            "reposts_count": 6,
            "views_count": 7000,
        },
    )

    code, result = run(capsys, "th", "profile", "get", "@Threads")

    assert code == 0, result
    assert fake_graph.params["username"] == "threads"
    assert result == {
        "username": "threads",
        "name": "Threads",
        "threads_biography": "Say more.",
        "threads_profile_picture_url": "https://cdn.example/threads.jpg",
        "is_verified": True,
        "follower_count": 1200,
        "likes_count": 30,
        "quotes_count": 4,
        "replies_count": 5,
        "reposts_count": 6,
        "views_count": 7000,
        "url": "https://www.threads.com/@threads",
        "asset": ASSET,
    }


def test_profile_get_of_another_user_refused_names_who_discovery_reaches(capsys, config_dir, fake_graph):
    write_threads_login(config_dir, scopes=[*TH_SCOPES, "threads_profile_discovery"])
    fake_graph.error("GET", f"{TH}/profile_lookup", code=100, message="Invalid username.")

    code, result = run(capsys, "th", "profile", "get", "zuck")

    assert code == 2
    assert "@threads, @meta, @instagram and @facebook" in result["error"]["message"]


FOLLOW = "https://www.threads.com/intent/follow?username=threads"


@pytest.fixture
def terminal(monkeypatch, at_terminal):
    """At a terminal; stderr is swapped by capture after fixture setup, so a test calls this before running."""
    return lambda: monkeypatch.setattr(sys.stderr, "isatty", lambda: True, raising=False)


def test_profile_follow_opens_the_follow_intent_at_a_terminal(capsys, logged_in, fake_graph, browser, terminal):
    terminal()
    code, result = run(capsys, "th", "profile", "follow", "https://threads.net/@threads")

    assert code == 0, result
    assert browser.opened == [FOLLOW]
    assert result["url"] == FOLLOW
    assert result["opened"] is True
    assert fake_graph.calls == []


def test_profile_follow_no_browser_prints_the_intent_without_opening_it(capsys, logged_in, browser, terminal):
    terminal()
    code, result = run(capsys, "th", "profile", "follow", "@threads", "--no-browser")

    assert code == 0, result
    assert browser.opened == []
    assert (result["url"], result["opened"]) == (FOLLOW, False)
    assert "Follow" in result["note"]


def test_profile_follow_away_from_a_terminal_only_gives_the_intent(capsys, logged_in, browser):
    code, result = run(capsys, "th", "profile", "follow", "@threads")

    assert (code, browser.opened, result["opened"]) == (0, [], False)


def test_reply_pending_lists_replies_awaiting_approval(capsys, logged_in, fake_graph):
    waiting = th_reply(reply_approval_status="pending")
    fake_graph.on("GET", f"{TH}/{POST}/pending_replies", graph_page([waiting], edge=f"{POST}/pending_replies"))

    code, result = run(capsys, "th", "reply", "pending", POST)

    assert code == 0, result
    assert [(item["id"], item["reply_approval_status"]) for item in result["items"]] == [(REPLY, "pending")]
    assert fake_graph.params["approval_status"] == "pending"
    assert "reply_approval_status" in fake_graph.params["fields"].split(",")


def test_reply_pending_ignored_lists_the_ignored_ones(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{TH}/{POST}/pending_replies", graph_page([], edge=f"{POST}/pending_replies"))

    code, result = run(capsys, "th", "reply", "pending", POST, "--ignored")

    assert (code, result["items"]) == (0, [])
    assert fake_graph.params["approval_status"] == "ignored"


@pytest.mark.parametrize(("verb", "approve"), [("approve", "true"), ("ignore", "false")])
def test_reply_approve_and_ignore_manage_the_pending_reply(capsys, logged_in, fake_graph, verb, approve):
    fake_graph.on("POST", f"{TH}/{REPLY}/manage_pending_reply", {"success": True})
    status = "ignored" if verb == "ignore" else None
    fake_graph.on("GET", f"{TH}/{REPLY}", th_reply(**({"reply_approval_status": status} if status else {})))

    code, result = run(capsys, "th", "reply", verb, REPLY)

    assert code == 0, result
    assert form(fake_graph.calls[0]) == {"approve": approve}
    assert result["id"] == REPLY
    assert result.get("reply_approval_status") == status
    assert result["details"]["pacing"]


def test_mention_list_lists_posts_mentioning_you_newest_first(capsys, logged_in, fake_graph):
    mention = th_post("9", "MN9", username="tester", permalink="https://www.threads.com/@tester/post/MN9")
    fake_graph.on("GET", f"{TH}/{TH_ID}/mentions", graph_page([mention], after="A", edge=f"{TH_ID}/mentions"))

    code, result = run(capsys, "th", "mention", "list", "--limit", "1", "--since", "3d")

    assert code == 0, result
    assert [(item["id"], item["username"]) for item in result["items"]] == [("9", "tester")]
    assert result["next_cursor"]
    assert "since" in fake_graph.params


SEARCH = f"{TH}/keyword_search"


def test_post_search_searches_by_keyword_with_every_option(capsys, logged_in, fake_graph):
    fake_graph.on("GET", SEARCH, graph_page([th_post("8", "SR8")], edge="keyword_search"))

    code, result = run(
        capsys,
        *("th", "post", "search", "ranch", "--recent", "--author", "@Language_Ranch", "--type", "image"),
        *("--since", "2026-11-01T00:00:00Z", "--until", "2026-11-02T00:00:00Z", "--limit", "10"),
    )

    assert code == 0, result
    assert [item["id"] for item in result["items"]] == ["8"]
    params = fake_graph.params
    assert {key: params[key] for key in ("q", "search_type", "search_mode", "author_username", "media_type")} == {
        "q": "ranch",
        "search_type": "RECENT",
        "search_mode": "KEYWORD",
        "author_username": "language_ranch",
        "media_type": "IMAGE",
    }
    assert (params["since"], params["until"], params["limit"]) == ("1793491200", "1793577600", "10")


def test_post_search_topic_searches_the_query_as_a_topic_tag_top_first(capsys, logged_in, fake_graph):
    fake_graph.on("GET", SEARCH, graph_page([], edge="keyword_search"))

    code, result = run(capsys, "th", "post", "search", "ranch life", "--topic")

    assert (code, result) == (0, {"items": []})
    assert (fake_graph.params["search_mode"], fake_graph.params["search_type"]) == ("TAG", "TOP")


def test_post_search_history_lists_recently_searched_keywords(capsys, logged_in, fake_graph):
    searched = {"id": TH_ID, "recently_searched_keywords": [{"query": "ranch", "timestamp": 1796000000}]}
    fake_graph.on("GET", f"{TH}/{TH_ID}", searched)

    code, result = run(capsys, "th", "post", "search", "--history")

    assert code == 0, result
    assert result == {"items": [{"query": "ranch", "timestamp": "2026-11-30T00:53:20Z"}]}
    assert fake_graph.params["fields"] == "recently_searched_keywords"


@pytest.mark.parametrize(
    "argv",
    [
        ("th", "post", "search"),
        ("th", "post", "search", "ranch", "--history"),
        ("th", "post", "search", "--history", "--recent"),
        ("th", "post", "search", "ranch", "--type", "gif"),
    ],
)
def test_post_search_refuses_a_missing_query_or_options_that_dont_go_together(capsys, logged_in, fake_graph, argv):
    code, result = run(capsys, *argv)

    assert code == 2, result
    assert fake_graph.calls == []
