"""`skit fb comment ...`: comments on your Page's posts and reels, as the Page."""

import json

import httpx
import pytest

from social_kit.cli import main

from .fakes import FB_COMMENT, FB_POST, PAGE_ID, fb_comment, graph_page, write_login

GRAPH = "graph.facebook.com/v26.0"
REEL = "300000000000001"


def run(capsys, *argv: str) -> tuple[int, dict]:
    """Exit code and the JSON document printed: the result, or the error envelope (stderr's last line)."""
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out or err.splitlines()[-1])


def form(request: httpx.Request) -> dict[str, str]:
    return dict(httpx.QueryParams(request.content.decode()))


@pytest.fixture
def logged_in(config_dir):
    write_login(config_dir)
    return config_dir


def test_list_prints_a_posts_top_level_comments(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{FB_POST}/comments", graph_page([fb_comment(), fb_comment("2_3", is_hidden=True)]))

    code, result = run(capsys, "fb", "comment", "list", FB_POST)

    assert code == 0
    assert result["items"][0] == {
        "id": FB_COMMENT,
        "message": "Love it",
        "created_time": "2026-12-01T09:00:00Z",
        "user_id": "9000000000000001",
        "user_name": "Visitor",
        "is_hidden": False,
        "like_count": 1,
        "comment_count": 0,
        "permalink_url": f"https://www.facebook.com/{PAGE_ID}/posts/200000000000001?comment_id=400000000000001",
        "post_id": FB_POST,
        "url": f"https://www.facebook.com/{PAGE_ID}/posts/200000000000001?comment_id=400000000000001",
        "asset": {"id": PAGE_ID, "username": "languageranch"},
    }
    assert result["items"][1]["is_hidden"] is True
    assert fake_graph.params["limit"] == "25"


def test_list_reads_a_reels_comments_by_its_video_id(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{REEL}", {"id": REEL, "metadata": {"type": "video"}})
    fake_graph.on("GET", f"{GRAPH}/{REEL}/comments", graph_page([fb_comment()]))

    code, result = run(capsys, "fb", "comment", "list", f"facebook.com/reel/{REEL}")

    assert code == 0
    assert result["items"][0]["post_id"] == REEL


def test_replies_lists_the_replies_under_a_comment(capsys, logged_in, fake_graph):
    reply = fb_comment("200000000000001_5", parent={"id": FB_COMMENT})
    fake_graph.on("GET", f"{GRAPH}/{FB_COMMENT}/comments", graph_page([reply]))

    code, result = run(capsys, "fb", "comment", "replies", FB_COMMENT)

    assert code == 0
    assert result["items"][0]["parent_id"] == FB_COMMENT


@pytest.mark.parametrize("comment", ["abc", "../me", "1_2/comments", "facebook.com/x"])
def test_comments_are_named_by_id_only(capsys, logged_in, fake_graph, comment):
    code, result = run(capsys, "fb", "comment", "replies", comment)

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert not fake_graph.calls


def test_create_comments_as_the_page_and_returns_the_comment(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/{FB_POST}/comments", {"id": "200000000000001_6"})
    page = {"id": PAGE_ID, "name": "Language Ranch"}
    fake_graph.on(
        "GET", f"{GRAPH}/200000000000001_6", fb_comment("200000000000001_6", message="Thanks!", **{"from": page})
    )

    code, result = run(capsys, "fb", "comment", "create", FB_POST, "Thanks!")

    assert code == 0
    assert form(fake_graph.calls[0]) == {"message": "Thanks!"}
    assert (result["id"], result["message"], result["user_id"]) == ("200000000000001_6", "Thanks!", PAGE_ID)
    assert result["post_id"] == FB_POST
    assert result["details"] == {"pacing": {"writes_last_hour": 0}}


def test_a_comment_whose_read_back_fails_is_still_a_success(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/{FB_POST}/comments", {"id": "200000000000001_6"})
    fake_graph.on("GET", f"{GRAPH}/200000000000001_6", {}, status=503)

    code, result = run(capsys, "fb", "comment", "create", FB_POST, "Thanks!")

    assert code == 0
    assert (result["id"], result["message"], result["post_id"]) == ("200000000000001_6", "Thanks!", FB_POST)
    assert [call.method for call in fake_graph.calls].count("POST") == 1


def test_reply_answers_a_comment(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/{FB_COMMENT}/comments", {"id": "200000000000001_7"})
    fake_graph.on("GET", f"{GRAPH}/200000000000001_7", fb_comment("200000000000001_7", parent={"id": FB_COMMENT}))

    code, result = run(capsys, "fb", "comment", "reply", FB_COMMENT, "Thank you")

    assert code == 0
    assert form(fake_graph.calls[0]) == {"message": "Thank you"}
    assert (result["id"], result["parent_id"]) == ("200000000000001_7", FB_COMMENT)


@pytest.mark.parametrize(("verb", "hidden"), [("hide", "true"), ("unhide", "false")])
def test_hide_and_unhide_set_is_hidden(capsys, logged_in, fake_graph, verb, hidden):
    fake_graph.on("POST", f"{GRAPH}/{FB_COMMENT}", {"success": True})
    fake_graph.on("GET", f"{GRAPH}/{FB_COMMENT}", fb_comment(is_hidden=hidden == "true"))

    code, result = run(capsys, "fb", "comment", verb, FB_COMMENT)

    assert code == 0
    assert form(fake_graph.calls[0]) == {"is_hidden": hidden}
    assert result["is_hidden"] is (hidden == "true")


COMMENT_URL = f"{GRAPH}/{FB_COMMENT}"
COMMENT_LINK = f"https://www.facebook.com/{PAGE_ID}/posts/200000000000001?comment_id=400000000000001"
ASSET = {"id": PAGE_ID, "username": "languageranch"}


def test_delete_without_confirm_answers_with_the_plan_and_the_rerun(capsys, logged_in, fake_graph):
    fake_graph.on("GET", COMMENT_URL, fb_comment(message="x" * 120))

    code, result = run(capsys, "fb", "comment", "delete", FB_COMMENT)

    assert code == 8
    error = result["error"]
    assert error["type"] == "confirmation_required"
    assert error["details"] == {
        "id": FB_COMMENT,
        "kind": "comment",
        "text": "x" * 99 + "…",
        "url": COMMENT_LINK,
        "created_time": "2026-12-01T09:00:00Z",
        "asset": ASSET,
        "confirm": FB_COMMENT,
        "rerun": f"skit fb comment delete {FB_COMMENT} --confirm {FB_COMMENT} --as {PAGE_ID}",
    }
    assert [call.method for call in fake_graph.calls] == ["GET"]


def test_delete_with_confirm_checks_the_comment_then_deletes_it(capsys, logged_in, fake_graph):
    fake_graph.on("GET", COMMENT_URL, fb_comment())
    fake_graph.on("DELETE", COMMENT_URL, {"success": True})

    code, result = run(capsys, "fb", "comment", "delete", FB_COMMENT, "--confirm", FB_COMMENT)

    assert code == 0
    assert result == {
        "id": FB_COMMENT,
        "kind": "comment",
        "text": "Love it",
        "url": COMMENT_LINK,
        "created_time": "2026-12-01T09:00:00Z",
        "asset": ASSET,
    }
    assert [call.method for call in fake_graph.calls] == ["GET", "DELETE"]


def test_delete_with_a_confirm_naming_something_else_is_refused_before_any_call(capsys, logged_in, fake_graph):
    code, result = run(capsys, "fb", "comment", "delete", FB_COMMENT, "--confirm", "200000000000001_9")

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert not fake_graph.calls


@pytest.mark.parametrize("gone_at", ["check", "delete"])
def test_deleting_a_comment_already_gone_is_success(capsys, logged_in, fake_graph, gone_at):
    if gone_at == "check":
        fake_graph.error("GET", COMMENT_URL, code=100, subcode=33)
    else:
        fake_graph.on("GET", COMMENT_URL, fb_comment())
        fake_graph.error("DELETE", COMMENT_URL, code=100, subcode=33)

    code, result = run(capsys, "fb", "comment", "delete", FB_COMMENT, "--confirm", FB_COMMENT)

    assert code == 0
    assert (result["id"], result["already_gone"]) == (FB_COMMENT, True)


def test_delete_that_meta_declines_is_an_error(capsys, logged_in, fake_graph):
    fake_graph.on("GET", COMMENT_URL, fb_comment())
    fake_graph.on("DELETE", COMMENT_URL, {"success": False})

    code, result = run(capsys, "fb", "comment", "delete", FB_COMMENT, "--confirm", FB_COMMENT)

    assert code == 1
    # Without --confirm it shows whether the comment is still there, and deletes nothing.
    assert result["error"]["details"]["check"] == f"skit fb comment delete {FB_COMMENT} --as {PAGE_ID}"
