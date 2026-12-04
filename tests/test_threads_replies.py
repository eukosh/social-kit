"""`skit th reply list|create|hide|unhide|delete` on graph.threads.net."""

import json

import httpx
import pytest

from social_kit.cli import main

from .fakes import TH_ID, graph_page, meta_error, th_post, th_reply, write_threads_login

TH = "graph.threads.net/v1.0"
ASSET = {"id": TH_ID, "username": "language_ranch"}
POST = "18000000000000009"
REPLY = "18000000000000101"
MINE = f"{TH}/{TH_ID}/replies"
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


def my_reply(reply_id: str = "7", shortcode: str = "MYR", **overrides) -> dict:
    return th_reply(
        reply_id,
        shortcode,
        username="language_ranch",
        permalink=f"https://www.threads.com/@language_ranch/post/{shortcode}",
        is_reply_owned_by_me=True,
        **overrides,
    )


def test_reply_list_bare_lists_the_replies_you_wrote(capsys, logged_in, fake_graph):
    fake_graph.on(
        "GET", MINE, graph_page([my_reply("2", "BBB", replied_to={"id": REPLY})], after="A", edge=f"{TH_ID}/replies")
    )

    code, result = run(capsys, "th", "reply", "list", "--limit", "1")

    assert code == 0
    assert result["items"] == [
        {
            "id": "2",
            "kind": "text",
            "text": "Love the ranch",
            "username": "language_ranch",
            "permalink": "https://www.threads.com/@language_ranch/post/BBB",
            "shortcode": "BBB",
            "timestamp": "2026-11-30T10:00:00Z",
            "is_quote_post": False,
            "root_post": POST,
            "replied_to": REPLY,
            "is_reply_owned_by_me": True,
            "hide_status": "NOT_HUSHED",
            "has_replies": False,
            "url": "https://www.threads.com/@language_ranch/post/BBB",
            "asset": ASSET,
        }
    ]
    assert result["next_cursor"]
    assert {"root_post", "replied_to", "hide_status"} <= set(fake_graph.params["fields"].split(","))


def test_reply_list_on_a_post_lists_its_top_level_replies(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{TH}/{POST}/replies", graph_page([th_reply()], edge=f"{POST}/replies"))

    code, result = run(capsys, "th", "reply", "list", POST)

    assert code == 0
    assert [(reply["id"], reply["username"]) for reply in result["items"]] == [(REPLY, "justadev.show")]


def test_reply_list_all_on_a_root_post_lists_the_whole_conversation_flattened(capsys, logged_in, fake_graph):
    nested = th_reply("3", "CCC", replied_to={"id": REPLY})
    fake_graph.on("GET", f"{TH}/{POST}/conversation", graph_page([th_reply(), nested], edge=f"{POST}/conversation"))

    code, result = run(capsys, "th", "reply", "list", POST, "--all")

    assert code == 0
    assert [(reply["id"], reply["replied_to"]) for reply in result["items"]] == [(REPLY, POST), ("3", REPLY)]


def test_reply_list_finds_your_post_by_link_scanning_your_posts(capsys, logged_in, fake_graph):
    fake_graph.on("GET", POSTS, graph_page([th_post(POST, "AAA")], edge=f"{TH_ID}/threads"))
    fake_graph.on("GET", f"{TH}/{POST}/replies", graph_page([th_reply()], edge=f"{POST}/replies"))

    code, result = run(capsys, "th", "reply", "list", "https://www.threads.com/@language_ranch/post/AAA")

    assert code == 0, result
    assert [reply["id"] for reply in result["items"]] == [REPLY]


def test_reply_list_finds_your_reply_by_shortcode_scanning_your_replies_after_your_posts(capsys, logged_in, fake_graph):
    fake_graph.on("GET", POSTS, graph_page([th_post(POST, "AAA")], edge=f"{TH_ID}/threads"))
    fake_graph.on("GET", MINE, graph_page([my_reply()], edge=f"{TH_ID}/replies"))
    fake_graph.on("GET", f"{TH}/7/replies", graph_page([th_reply("8", "DDD")], edge="7/replies"))

    code, result = run(capsys, "th", "reply", "list", "MYR")

    assert code == 0, result
    assert [reply["id"] for reply in result["items"]] == ["8"]


def test_reply_list_all_needs_a_post(capsys, logged_in, fake_graph):
    code, envelope = run(capsys, "th", "reply", "list", "--all")

    assert code == 2
    assert "--all" in envelope["error"]["message"]
    assert not fake_graph.calls


CREATE = f"{TH}/{TH_ID}/threads"
PUBLISH = f"{TH}/{TH_ID}/threads_publish"
CONTAINER = "18100000000000001"
NEW = "18000000000000202"
IMAGE_URL = "https://cdn.example/photo.jpg"


def published(fake_graph, reply: dict | None = None) -> None:
    """The container FINISHED, the publish call answers NEW, and reading it back gives `reply`."""
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    fake_graph.on("GET", f"{TH}/{CONTAINER}", {"status": "FINISHED"})
    fake_graph.on("POST", PUBLISH, {"id": NEW})
    fake_graph.on("GET", f"{TH}/{NEW}", reply or my_reply(NEW, "NEW"))


def creates(fake_graph) -> list[dict[str, str]]:
    return [form(call) for call in fake_graph.calls if call.method == "POST" and call.url.path.endswith("/threads")]


def test_reply_create_publishes_a_text_reply_to_a_post_and_reads_it_back(capsys, logged_in, fake_graph):
    published(fake_graph)

    code, result = run(capsys, "th", "reply", "create", POST, "--text", "Thanks!", "--who-can-reply", "author")

    assert code == 0, result
    assert creates(fake_graph) == [
        {"media_type": "TEXT", "text": "Thanks!", "reply_control": "parent_post_author_only", "reply_to_id": POST}
    ]
    assert (result["id"], result["kind"], result["root_post"], result["is_reply_owned_by_me"]) == (
        NEW,
        "text",
        POST,
        True,
    )
    assert "hide_status" in fake_graph.params["fields"].split(",")
    assert result["details"]["pacing"]["writes_last_hour"] == 0


def test_reply_create_takes_media_alt_text_and_topic_like_a_post(capsys, logged_in, fake_graph):
    published(fake_graph, my_reply(NEW, "NEW", media_type="IMAGE"))

    code, result = run(
        capsys, "th", "reply", "create", REPLY, IMAGE_URL, "--text", "Look", "--alt-text", "A horse", "--topic", "Ranch"
    )

    assert code == 0, result
    assert creates(fake_graph) == [
        {
            "media_type": "IMAGE",
            "image_url": IMAGE_URL,
            "alt_text": "A horse",
            "text": "Look",
            "topic_tag": "Ranch",
            "reply_to_id": REPLY,
        }
    ]
    assert result["kind"] == "image"


def test_reply_create_to_your_reply_by_link_finds_it_among_your_replies(capsys, logged_in, fake_graph):
    fake_graph.on("GET", POSTS, graph_page([th_post(POST, "AAA")], edge=f"{TH_ID}/threads"))
    fake_graph.on("GET", MINE, graph_page([my_reply()], edge=f"{TH_ID}/replies"))
    published(fake_graph)

    code, result = run(capsys, "th", "reply", "create", "threads.net/@language_ranch/post/MYR", "--text", "And more")

    assert code == 0, result
    assert creates(fake_graph)[0]["reply_to_id"] == "7"


def test_reply_create_refused_on_another_accounts_post_says_development_mode_may_be_why(capsys, logged_in, fake_graph):
    fake_graph.respond(
        "POST",
        CREATE,
        meta_error(100, "Object with ID does not exist, cannot be loaded due to missing permissions.", subcode=33),
    )

    code, envelope = run(capsys, "th", "reply", "create", "18000000000000777", "--text", "Hi")

    assert code == 3
    assert "development mode" in envelope["error"]["message"]
    assert not [call for call in fake_graph.calls if call.url.path.endswith("/threads_publish")]


def test_reply_create_to_a_link_to_someone_elses_reply_is_refused_with_where_to_find_its_id(
    capsys, logged_in, fake_graph
):
    code, envelope = run(
        capsys, "th", "reply", "create", "https://www.threads.com/@justadev.show/post/DDD", "--text", "Hi"
    )

    assert code == 2
    assert "skit th reply list POST" in envelope["error"]["message"]
    assert not fake_graph.calls


def test_a_reply_publish_that_fails_unclearly_says_what_to_check(capsys, logged_in, fake_graph):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    fake_graph.on("GET", f"{TH}/{CONTAINER}", {"status": "FINISHED"})
    fake_graph.respond("POST", PUBLISH, httpx.ConnectError("reset"))

    code, envelope = run(capsys, "th", "reply", "create", POST, "--text", "Hi")

    assert code == 7
    assert envelope["error"]["details"]["check"] == "skit th reply list --limit 3"


def test_a_reply_published_but_not_read_back_says_so(capsys, logged_in, fake_graph):
    published(fake_graph)
    fake_graph.on("GET", f"{TH}/{NEW}", {}, status=500)

    code, result = run(capsys, "th", "reply", "create", POST, "--text", "Hi")

    assert code == 0
    assert (result["id"], result["kind"], result["replied_to"]) == (NEW, "text", POST)
    assert "reply list" in result["note"]


@pytest.mark.parametrize(("verb", "sent", "status"), [("hide", "true", "HIDDEN"), ("unhide", "false", "UNHUSHED")])
def test_reply_hide_and_unhide_manage_the_reply_and_read_it_back(capsys, logged_in, fake_graph, verb, sent, status):
    fake_graph.on("POST", f"{TH}/{REPLY}/manage_reply", {"success": True})
    fake_graph.on("GET", f"{TH}/{REPLY}", th_reply(hide_status=status))

    code, result = run(capsys, "th", "reply", verb, REPLY)

    assert code == 0, result
    [call] = [call for call in fake_graph.calls if call.method == "POST"]
    assert form(call) == {"hide": sent}
    assert (result["id"], result["hide_status"]) == (REPLY, status)
    assert "pacing" in result["details"]


def test_reply_hide_on_a_nested_reply_says_meta_hides_top_level_replies_only(capsys, logged_in, fake_graph):
    fake_graph.respond("POST", f"{TH}/{REPLY}/manage_reply", meta_error(2, "An unexpected error has occurred."))

    code, envelope = run(capsys, "th", "reply", "hide", REPLY)

    assert code == 2
    assert envelope["error"]["message"].startswith("Meta can only hide top-level replies.")
    details = envelope["error"]["details"]
    assert (details["reason"], details["final"], details["meta"]["code"]) == ("not_top_level", True, 2)
    assert len(fake_graph.calls) == 1


def deletes(fake_graph) -> list[str]:
    return [call.url.path for call in fake_graph.calls if call.method == "DELETE"]


def test_reply_delete_without_confirm_is_exit_8_with_the_plan_and_the_rerun(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{TH}/7", my_reply())

    code, envelope = run(capsys, "th", "reply", "delete", "7")

    assert code == 8
    assert envelope["error"]["details"] == {
        "id": "7",
        "kind": "text",
        "text": "Love the ranch",
        "url": "https://www.threads.com/@language_ranch/post/MYR",
        "timestamp": "2026-11-30T10:00:00Z",
        "asset": ASSET,
        "confirm": "7",
        "rerun": f"skit th reply delete 7 --confirm 7 --as {TH_ID}",
    }
    assert not deletes(fake_graph)


def test_reply_delete_by_link_finds_your_reply_and_takes_the_link_as_confirmation(capsys, logged_in, fake_graph):
    link = "https://www.threads.com/@language_ranch/post/MYR"
    fake_graph.on("GET", MINE, graph_page([my_reply()], edge=f"{TH_ID}/replies"))
    fake_graph.on("GET", f"{TH}/7", my_reply())
    fake_graph.on("DELETE", f"{TH}/7", {"success": True, "deleted_id": "7"})

    code, result = run(capsys, "th", "reply", "delete", link, "--confirm", link)

    assert code == 0, result
    assert (result["id"], result["kind"]) == ("7", "text")
    assert deletes(fake_graph) == ["/v1.0/7"]


def test_reply_delete_of_a_link_to_someone_elses_reply_is_refused_with_where_to_find_it(capsys, logged_in, fake_graph):
    code, envelope = run(capsys, "th", "reply", "delete", "https://www.threads.com/@justadev.show/post/DDD")

    assert code == 2
    assert "skit th reply list POST" in envelope["error"]["message"]
    assert not fake_graph.calls


def test_reply_delete_meta_answers_it_did_not_do_names_the_reply_check(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{TH}/7", my_reply())
    fake_graph.on("DELETE", f"{TH}/7", {"success": False})

    code, envelope = run(capsys, "th", "reply", "delete", "7", "--confirm", "7")

    assert code == 1
    assert envelope["error"]["details"]["check"] == f"skit th reply delete 7 --as {TH_ID}"
