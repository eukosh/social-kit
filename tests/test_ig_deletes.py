"""The delete protocol: `skit ig post delete`, `skit ig comment delete`; confirm, never refuse."""

import io
import json
import sys

import pytest

from social_kit.cli import main

from .fakes import IG_ID, graph_page, ig_comment, ig_media, meta_error, write_login

POST = "17900000000000001"
COMMENT = "17950000000000001"
GRAPH = "graph.facebook.com/v26.0"
ASSET = {"id": IG_ID, "username": "language_ranch"}


def run(capsys, *argv: str) -> tuple[int, dict]:
    """Exit code and the JSON document printed: the result, or the error envelope (stderr's last line)."""
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out or err.splitlines()[-1])


@pytest.fixture
def logged_in(config_dir):
    write_login(config_dir)
    return config_dir


def deletes(fake_graph) -> list[str]:
    return [call.url.path for call in fake_graph.calls if call.method == "DELETE"]


def test_post_delete_without_confirm_is_exit_8_with_the_plan_and_the_rerun(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{POST}", ig_media())

    code, envelope = run(capsys, "ig", "post", "delete", POST)

    assert code == 8
    error = envelope["error"]
    assert error["type"] == "confirmation_required"
    assert error["details"] == {
        "id": POST,
        "kind": "photo",
        "text": "Ranch day",
        "url": "https://www.instagram.com/p/DA1bC2dE3fG/",
        "timestamp": "2026-11-30T10:00:00Z",
        "asset": ASSET,
        "confirm": POST,
        "rerun": f"skit ig post delete {POST} --confirm {POST} --as {IG_ID}",
    }
    assert not deletes(fake_graph)


def test_post_delete_with_confirm_deletes_and_returns_what_it_deleted(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{POST}", ig_media(media_type="VIDEO", media_product_type="REELS"))
    fake_graph.on("DELETE", f"{GRAPH}/{POST}", {"success": True, "deleted_id": POST})

    code, result = run(capsys, "ig", "post", "delete", POST, "--confirm", POST)

    assert code == 0
    assert result == {
        "id": POST,
        "kind": "reel",
        "text": "Ranch day",
        "url": "https://www.instagram.com/p/DA1bC2dE3fG/",
        "timestamp": "2026-11-30T10:00:00Z",
        "asset": ASSET,
    }
    assert deletes(fake_graph) == [f"/v26.0/{POST}"]


def test_a_confirmation_naming_another_target_is_exit_2_before_any_call(capsys, logged_in, fake_graph):
    code, envelope = run(capsys, "ig", "post", "delete", POST, "--confirm", "17900000000000002")

    assert code == 2
    assert envelope["error"]["type"] == "invalid_request"
    assert not fake_graph.calls


def test_a_post_already_gone_is_success_without_asking(capsys, logged_in, fake_graph):
    fake_graph.respond("GET", f"{GRAPH}/{POST}", meta_error(100, "Unsupported get request.", subcode=33))

    code, result = run(capsys, "ig", "post", "delete", POST)

    assert code == 0
    assert result["already_gone"] is True
    assert result["id"] == POST
    assert "can't see it" in result["note"]
    assert not deletes(fake_graph)


def test_a_post_gone_between_the_check_and_the_delete_is_success(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{POST}", ig_media())
    fake_graph.respond("DELETE", f"{GRAPH}/{POST}", meta_error(100, "Unsupported delete request.", subcode=33))

    code, result = run(capsys, "ig", "post", "delete", POST, "--confirm", POST)

    assert (code, result["already_gone"]) == (0, True)


def test_a_refused_delete_is_an_error(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{POST}", ig_media())
    fake_graph.respond("DELETE", f"{GRAPH}/{POST}", meta_error(10, "Application does not have permission."))

    code, envelope = run(capsys, "ig", "post", "delete", POST, "--confirm", POST)

    assert (code, envelope["error"]["type"]) == (6, "forbidden")


@pytest.mark.parametrize("confirm", [POST, "DA1bC2dE3fG"])
def test_a_post_named_by_link_is_confirmed_by_id_or_shortcode(capsys, logged_in, fake_graph, confirm):
    fake_graph.on("GET", f"{GRAPH}/{IG_ID}/media", graph_page([ig_media(POST, "DA1bC2dE3fG")]))
    fake_graph.on("GET", f"{GRAPH}/{POST}", ig_media())
    fake_graph.on("DELETE", f"{GRAPH}/{POST}", {"success": True})

    code, result = run(capsys, "ig", "post", "delete", "https://www.instagram.com/p/DA1bC2dE3fG/", "--confirm", confirm)

    assert (code, result["id"]) == (0, POST)
    assert deletes(fake_graph) == [f"/v26.0/{POST}"]


def test_the_rerun_of_a_post_named_by_link_names_its_id(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{IG_ID}/media", graph_page([ig_media(POST, "DA1bC2dE3fG")]))
    fake_graph.on("GET", f"{GRAPH}/{POST}", ig_media())

    code, envelope = run(capsys, "ig", "post", "delete", "instagram.com/p/DA1bC2dE3fG")

    assert code == 8
    assert envelope["error"]["details"]["rerun"] == f"skit ig post delete {POST} --confirm {POST} --as {IG_ID}"


def test_comment_delete_without_confirm_is_exit_8_with_the_plan(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{COMMENT}", ig_comment(parent_id="17950000000000000"))

    code, envelope = run(capsys, "ig", "comment", "delete", COMMENT)

    assert code == 8
    assert envelope["error"]["details"] == {
        "id": COMMENT,
        "kind": "reply",
        "text": "Love it",
        "url": "https://www.instagram.com/p/DA1bC2dE3fG/",
        "timestamp": "2026-12-01T09:00:00Z",
        "asset": ASSET,
        "confirm": COMMENT,
        "rerun": f"skit ig comment delete {COMMENT} --confirm {COMMENT} --as {IG_ID}",
    }
    assert not deletes(fake_graph)


def test_comment_delete_with_confirm_deletes_it(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{COMMENT}", ig_comment())
    fake_graph.on("DELETE", f"{GRAPH}/{COMMENT}", {"success": True})

    code, result = run(capsys, "ig", "comment", "delete", COMMENT, "--confirm", f" {COMMENT} ")

    assert (code, result["kind"], result["id"]) == (0, "comment", COMMENT)
    assert deletes(fake_graph) == [f"/v26.0/{COMMENT}"]


def test_a_comment_already_gone_is_success(capsys, logged_in, fake_graph):
    fake_graph.respond("GET", f"{GRAPH}/{COMMENT}", meta_error(100, "Unsupported get request.", subcode=33))

    code, result = run(capsys, "ig", "comment", "delete", COMMENT, "--confirm", COMMENT)

    assert (code, result["already_gone"]) == (0, True)
    assert not deletes(fake_graph)


@pytest.fixture
def person(monkeypatch):
    """Call it in the test, once capsys holds stderr: a person at a terminal who gives these answers."""

    def at_terminal(*answers: str) -> None:
        given = list(answers)
        monkeypatch.setattr(sys, "stdin", io.StringIO())
        monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
        monkeypatch.setattr(sys.stderr, "isatty", lambda: True)
        monkeypatch.setattr("builtins.input", lambda prompt="": given.pop(0))

    return at_terminal


def test_at_a_terminal_a_yes_rechecks_and_deletes(capsys, logged_in, fake_graph, person):
    person("y")
    fake_graph.on("GET", f"{GRAPH}/{POST}", ig_media())
    fake_graph.on("DELETE", f"{GRAPH}/{POST}", {"success": True})

    code = main(["ig", "post", "delete", POST])

    out, err = capsys.readouterr()
    assert code == 0
    assert json.loads(out)["id"] == POST
    assert "Ranch day" in err and "Delete it? [y/N]" in err
    assert [call.method for call in fake_graph.calls] == ["GET", "GET", "DELETE"]


@pytest.mark.parametrize("answer", ["", "n", "no thanks"])
def test_at_a_terminal_anything_but_yes_declines_with_exit_1(capsys, logged_in, fake_graph, person, answer):
    person(answer)
    fake_graph.on("GET", f"{GRAPH}/{POST}", ig_media())

    code = main(["ig", "post", "delete", POST])

    # The person's Enter would end the prompt's line; the stubbed input doesn't echo one.
    last = capsys.readouterr().err.splitlines()[-1].rpartition("[y/N] ")[2]
    error = json.loads(last)["error"]
    assert (code, error["type"], error["details"]["reason"]) == (1, "error", "delete_declined")
    assert not deletes(fake_graph)


def test_a_long_caption_is_cut_in_the_plan(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{POST}", ig_media(caption="word " * 60))

    code, envelope = run(capsys, "ig", "post", "delete", POST)

    text = envelope["error"]["details"]["text"]
    assert (code, len(text), text[-1]) == (8, 100, "…")
