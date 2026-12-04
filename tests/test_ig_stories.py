"""`skit ig story list`, `story create` and `story delete`."""

import json

import httpx
import pytest

from social_kit.cli import main

from .fakes import IG_ID, graph_page, ig_story, meta_error, write_login

GRAPH = "graph.facebook.com/v26.0"
STORIES = f"{GRAPH}/{IG_ID}/stories"
CREATE = f"{GRAPH}/{IG_ID}/media"
PUBLISH = f"{GRAPH}/{IG_ID}/media_publish"
CONTAINER = "17890000000000001"
STORY = "17900000000000077"
ASSET = {"id": IG_ID, "username": "language_ranch"}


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


def test_list_shows_your_live_stories_with_kind_and_url(capsys, logged_in, fake_graph):
    fake_graph.on(
        "GET",
        STORIES,
        graph_page(
            [ig_story(), ig_story("17900000000000078", media_type="VIDEO", thumbnail_url="https://t/78.jpg")],
            edge=f"{IG_ID}/stories",
        ),
    )

    code, result = run(capsys, "ig", "story", "list")

    assert code == 0
    assert [(item["id"], item["kind"]) for item in result["items"]] == [
        (STORY, "photo"),
        ("17900000000000078", "video"),
    ]
    assert result["items"][0]["url"] == f"https://www.instagram.com/stories/language_ranch/{STORY}/"
    assert result["items"][0]["timestamp"] == "2026-12-01T08:00:00Z"
    assert result["items"][1]["thumbnail_url"] == "https://t/78.jpg"
    assert "next_cursor" not in result


def test_a_story_without_a_permalink_links_to_your_stories(capsys, logged_in, fake_graph):
    story = ig_story()
    del story["permalink"]
    fake_graph.on("GET", STORIES, graph_page([story], edge=f"{IG_ID}/stories"))

    code, result = run(capsys, "ig", "story", "list")

    assert code == 0
    assert result["items"][0]["url"] == "https://www.instagram.com/stories/language_ranch/"


@pytest.mark.parametrize(
    ("media", "sent", "kind"),
    [
        ("https://cdn.example/photo.jpg", {"image_url": "https://cdn.example/photo.jpg"}, "photo"),
        ("https://cdn.example/clip.mp4", {"video_url": "https://cdn.example/clip.mp4"}, "video"),
    ],
    ids=["photo", "video"],
)
def test_create_publishes_a_story_and_returns_it(capsys, logged_in, fake_graph, media, sent, kind):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    fake_graph.on("GET", f"{GRAPH}/{CONTAINER}", {"status_code": "FINISHED"})
    fake_graph.on("POST", PUBLISH, {"id": STORY})
    fake_graph.on("GET", f"{GRAPH}/{STORY}", ig_story(media_type="VIDEO" if kind == "video" else "IMAGE"))

    code, result = run(capsys, "ig", "story", "create", media)

    assert code == 0
    assert form(fake_graph.calls[0]) == {"media_type": "STORIES", **sent}
    assert form(fake_graph.calls[2]) == {"creation_id": CONTAINER}
    assert (result["id"], result["kind"]) == (STORY, kind)
    assert result["details"]["pacing"]["writes_last_hour"] == 0


def test_a_story_whose_read_back_fails_is_still_reported_published(capsys, logged_in, fake_graph):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    fake_graph.on("GET", f"{GRAPH}/{CONTAINER}", {"status_code": "FINISHED"})
    fake_graph.on("POST", PUBLISH, {"id": STORY})
    fake_graph.on("GET", f"{GRAPH}/{STORY}", {}, status=500)

    code, result = run(capsys, "ig", "story", "create", "https://cdn.example/photo.jpg")

    assert code == 0
    assert (result["id"], result["kind"]) == (STORY, "photo")
    assert result["url"] == "https://www.instagram.com/stories/language_ranch/"
    assert "story list" in result["note"]


def test_a_story_publish_without_an_answer_says_to_look_at_story_list(capsys, logged_in, fake_graph):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    fake_graph.on("GET", f"{GRAPH}/{CONTAINER}", {"status_code": "FINISHED"})
    fake_graph.respond("POST", PUBLISH, httpx.ConnectError("reset"))

    code, envelope = run(capsys, "ig", "story", "create", "https://cdn.example/photo.jpg")

    assert code == 7
    assert envelope["error"]["details"]["check"] == "skit ig story list"


def test_story_delete_confirms_first_then_deletes(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{STORY}", ig_story())
    fake_graph.on("DELETE", f"{GRAPH}/{STORY}", {"success": True, "deleted_id": STORY})

    code, envelope = run(capsys, "ig", "story", "delete", STORY)

    assert code == 8
    assert envelope["error"]["details"] == {
        "id": STORY,
        "kind": "story",
        "url": f"https://www.instagram.com/stories/language_ranch/{STORY}/",
        "timestamp": "2026-12-01T08:00:00Z",
        "asset": ASSET,
        "confirm": STORY,
        "rerun": f"skit ig story delete {STORY} --confirm {STORY} --as {IG_ID}",
    }
    assert not [call for call in fake_graph.calls if call.method == "DELETE"]

    code, result = run(capsys, "ig", "story", "delete", STORY, "--confirm", STORY)

    assert code == 0
    assert (result["id"], result["kind"]) == (STORY, "story")
    assert [call.url.path for call in fake_graph.calls if call.method == "DELETE"] == [f"/v26.0/{STORY}"]


def test_a_story_already_gone_is_success(capsys, logged_in, fake_graph):
    fake_graph.respond("GET", f"{GRAPH}/{STORY}", meta_error(100, "Unsupported get request.", subcode=33))

    code, result = run(capsys, "ig", "story", "delete", STORY)

    assert code == 0
    assert result["already_gone"] is True
