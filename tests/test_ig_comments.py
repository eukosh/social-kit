"""`skit ig comment ...`: reading and writing comments on your posts."""

import io
import json

import httpx
import pytest

from social_kit.cli import main

from .fakes import IG_ID, graph_page, ig_comment, ig_media, write_login

POST = "17900000000000001"
COMMENT = "17950000000000001"
GRAPH = "graph.facebook.com/v26.0"


def run(capsys, *argv: str) -> tuple[int, dict]:
    """Exit code and the JSON document printed: the result, or the error envelope (stderr's last line)."""
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out or err.splitlines()[-1])


@pytest.fixture
def logged_in(config_dir):
    write_login(config_dir)
    return config_dir


def test_list_prints_a_posts_comments(capsys, logged_in, fake_graph):
    fake_graph.on(
        "GET",
        f"{GRAPH}/{POST}/comments",
        graph_page([ig_comment(), ig_comment("2", text="Nice", hidden=True)], edge=f"{POST}/comments"),
    )

    code, result = run(capsys, "ig", "comment", "list", POST)

    assert code == 0
    assert result["items"][0] == {
        "id": COMMENT,
        "text": "Love it",
        "timestamp": "2026-12-01T09:00:00Z",
        "username": "visitor",
        "user_id": "9000000000000001",
        "hidden": False,
        "like_count": 1,
        "post_id": POST,
        "url": "https://www.instagram.com/p/DA1bC2dE3fG/",
        "asset": {"id": IG_ID, "username": "language_ranch"},
    }
    assert result["items"][1]["hidden"] is True
    assert fake_graph.params["limit"] == "25"


def test_list_finds_your_post_by_link(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{IG_ID}/media", graph_page([ig_media(POST, "DA1bC2dE3fG")]))
    fake_graph.on("GET", f"{GRAPH}/{POST}/comments", graph_page([ig_comment()]))

    code, result = run(capsys, "ig", "comment", "list", "instagram.com/p/DA1bC2dE3fG")

    assert code == 0
    assert [item["id"] for item in result["items"]] == [COMMENT]


def test_list_never_asks_meta_for_more_than_50(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{POST}/comments", graph_page([]))

    run(capsys, "ig", "comment", "list", POST, "--limit", "200")

    assert fake_graph.params["limit"] == "50"


def test_replies_lists_the_replies_under_a_comment(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{COMMENT}/replies", graph_page([ig_comment("3", parent_id=COMMENT)]))

    code, result = run(capsys, "ig", "comment", "replies", COMMENT)

    assert code == 0
    assert result["items"][0]["parent_id"] == COMMENT


@pytest.mark.parametrize("comment", ["abc", "../me", "instagram.com/p/X"])
def test_comments_are_named_by_id_only(capsys, logged_in, fake_graph, comment):
    code, result = run(capsys, "ig", "comment", "replies", comment)

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert not fake_graph.calls


def form(request) -> dict[str, str]:
    return dict(httpx.QueryParams(request.content.decode()))


def test_create_comments_on_a_post_and_returns_the_comment(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/{POST}/comments", {"id": "4"})
    fake_graph.on("GET", f"{GRAPH}/4", ig_comment("4", text="Thanks!", username="language_ranch"))

    code, result = run(capsys, "ig", "comment", "create", POST, "Thanks!")

    assert code == 0
    assert form(fake_graph.calls[0]) == {"message": "Thanks!"}
    assert (result["id"], result["text"], result["username"]) == ("4", "Thanks!", "language_ranch")
    assert result["url"] == "https://www.instagram.com/p/DA1bC2dE3fG/"


def test_a_comment_whose_read_back_fails_is_still_a_success(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/{POST}/comments", {"id": "4"})
    fake_graph.on("GET", f"{GRAPH}/4", {}, status=503)

    code, result = run(capsys, "ig", "comment", "create", POST, "Thanks!")

    assert code == 0
    assert (result["id"], result["text"], result["post_id"]) == ("4", "Thanks!", POST)
    assert [call.method for call in fake_graph.calls].count("POST") == 1


def test_reply_answers_a_comment(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/{COMMENT}/replies", {"id": "5"})
    fake_graph.on("GET", f"{GRAPH}/5", ig_comment("5", parent_id=COMMENT))

    code, result = run(capsys, "ig", "comment", "reply", COMMENT, "Thank you")

    assert code == 0
    assert form(fake_graph.calls[0]) == {"message": "Thank you"}
    assert (result["id"], result["parent_id"]) == ("5", COMMENT)


def test_text_comes_from_a_file(capsys, logged_in, fake_graph, tmp_path):
    (tmp_path / "reply.txt").write_text("Line one\nLine two\n")
    fake_graph.on("POST", f"{GRAPH}/{COMMENT}/replies", {"id": "5"})
    fake_graph.on("GET", f"{GRAPH}/5", ig_comment("5"))

    code, _ = run(capsys, "ig", "comment", "reply", COMMENT, "--text-file", str(tmp_path / "reply.txt"))

    assert code == 0
    assert form(fake_graph.calls[0]) == {"message": "Line one\nLine two"}


def test_text_comes_from_stdin(capsys, logged_in, fake_graph, monkeypatch):
    monkeypatch.setattr("sys.stdin", io.StringIO("From a pipe\n"))
    fake_graph.on("POST", f"{GRAPH}/{POST}/comments", {"id": "4"})
    fake_graph.on("GET", f"{GRAPH}/4", ig_comment("4"))

    code, _ = run(capsys, "ig", "comment", "create", POST, "--text-file", "-")

    assert code == 0
    assert form(fake_graph.calls[0]) == {"message": "From a pipe"}


@pytest.mark.parametrize(
    "argv",
    [
        [POST],
        [POST, "hi", "--text-file", "-"],
        [POST, "   "],
        [POST, "--text-file", "/no/such/file.txt"],
    ],
    ids=["none", "both", "blank", "missing-file"],
)
def test_text_must_be_given_once_and_not_be_blank(capsys, logged_in, fake_graph, argv):
    code, result = run(capsys, "ig", "comment", "create", *argv)

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert not fake_graph.calls


@pytest.mark.parametrize(("verb", "value"), [("hide", "true"), ("unhide", "false")])
def test_hide_and_unhide_switch_whether_a_comment_shows(capsys, logged_in, fake_graph, verb, value):
    fake_graph.on("POST", f"{GRAPH}/{COMMENT}", {"success": True})
    fake_graph.on("GET", f"{GRAPH}/{COMMENT}", ig_comment(hidden=value == "true"))

    code, result = run(capsys, "ig", "comment", verb, COMMENT)

    assert code == 0
    assert form(fake_graph.calls[0]) == {"hide": value}
    assert result["hidden"] is (value == "true")
