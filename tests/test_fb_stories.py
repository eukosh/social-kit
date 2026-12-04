"""`skit fb story list|create|delete`: Page stories, a photo or a video, as bytes; only video stories delete."""

import httpx
import pytest

from .fakes import FB_STORY as STORY
from .fakes import PAGE_ID, PAGE_TOKEN, fb_reel, fb_story, graph_page, write_login
from .test_fb_publish import JPEG
from .test_fb_video import GRAPH, PORTRAIT, RUPLOAD, VIDEO, calls, form, run, status

STORIES = f"{GRAPH}/{PAGE_ID}/stories"
VIDEO_STORIES = f"{GRAPH}/{PAGE_ID}/video_stories"
PHOTO = "500000000000007"


@pytest.fixture
def logged_in(config_dir):
    write_login(config_dir)
    return config_dir


def test_list_shows_each_story_with_its_kind_and_media(capsys, logged_in, fake_graph):
    fake_graph.on("GET", STORIES, graph_page([fb_story(), fb_story("2", PHOTO, "photo")], edge=f"{PAGE_ID}/stories"))

    code, result = run(capsys, "fb", "story", "list")

    assert code == 0
    first, second = result["items"]
    assert first == {
        "id": STORY,
        "kind": "video",
        "media_id": VIDEO,
        "status": "PUBLISHED",
        "created_time": "2026-11-30T00:53:20Z",
        "url": f"https://www.facebook.com/stories/{PAGE_ID}/{STORY}/",
        "asset": {"id": PAGE_ID, "username": "languageranch"},
    }
    assert (second["kind"], second["media_id"]) == ("photo", PHOTO)


def test_a_photo_story_is_an_unpublished_photo_then_a_photo_story(capsys, logged_in, fake_graph, tmp_path):
    path = tmp_path / "barn.jpg"
    path.write_bytes(JPEG)
    fake_graph.on("POST", f"{GRAPH}/{PAGE_ID}/photos", {"id": PHOTO})
    fake_graph.on("POST", f"{GRAPH}/{PAGE_ID}/photo_stories", {"success": True, "post_id": STORY})
    fake_graph.on("GET", STORIES, graph_page([fb_story(media_id=PHOTO, media_type="photo")]))

    code, result = run(capsys, "fb", "story", "create", str(path))

    assert code == 0
    upload, story = calls(fake_graph, "POST", f"{GRAPH}/{PAGE_ID}/photos")[0], fake_graph.calls[1]
    assert b'name="published"\r\n\r\nfalse' in upload.content
    assert JPEG in upload.content
    assert form(story) == {"photo_id": PHOTO}
    assert (result["id"], result["kind"], result["media_id"]) == (STORY, "photo", PHOTO)


def test_a_video_story_is_processed_then_finished_with_the_ai_label(capsys, logged_in, fake_graph, clock):
    fake_graph.respond(
        "POST",
        VIDEO_STORIES,
        httpx.Response(200, json={"video_id": VIDEO, "upload_url": f"https://{RUPLOAD}/{VIDEO}"}),
        httpx.Response(200, json={"success": True, "post_id": 700000000000001}),
    )
    fake_graph.on("POST", f"{RUPLOAD}/{VIDEO}", {"success": True})
    fake_graph.respond(
        "GET", f"{GRAPH}/{VIDEO}", httpx.Response(200, json=status("processing")), httpx.Response(200, json=status())
    )
    fake_graph.on("GET", STORIES, graph_page([]))

    code, result = run(capsys, "fb", "story", "create", str(PORTRAIT), "--ai-generated")

    assert code == 0
    start, finish = calls(fake_graph, "POST", VIDEO_STORIES)
    assert form(start) == {"upload_phase": "start"}
    (upload,) = calls(fake_graph, "POST", f"{RUPLOAD}/{VIDEO}")
    assert (upload.headers["authorization"], upload.content) == (f"OAuth {PAGE_TOKEN}", PORTRAIT.read_bytes())
    assert fake_graph.calls.index(finish) > fake_graph.calls.index(calls(fake_graph, "GET", f"{GRAPH}/{VIDEO}")[-1])
    assert form(finish) == {"upload_phase": "finish", "video_id": VIDEO, "is_ai_generated": "true"}
    assert (result["id"], result["kind"], result["media_id"]) == ("700000000000001", "video", VIDEO)
    assert "story list" in result["note"]


def test_the_ai_label_on_a_photo_story_is_refused_before_any_call(capsys, logged_in, fake_graph):
    code, result = run(capsys, "fb", "story", "create", "https://cdn.example/barn.jpg", "--ai-generated")

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert not fake_graph.calls


def test_delete_without_confirm_answers_with_the_plan(capsys, logged_in, fake_graph):
    fake_graph.on("GET", STORIES, graph_page([fb_story()]))
    fake_graph.on("GET", f"{GRAPH}/{VIDEO}", fb_reel(VIDEO))

    code, result = run(capsys, "fb", "story", "delete", STORY)

    assert code == 8
    details = result["error"]["details"]
    assert (details["id"], details["kind"], details["confirm"]) == (STORY, "story", VIDEO)
    assert details["rerun"] == f"skit fb story delete {VIDEO} --confirm {VIDEO} --as {PAGE_ID}"
    assert not calls(fake_graph, "DELETE", f"{GRAPH}/{VIDEO}")


def test_delete_with_confirm_deletes_the_stories_video(capsys, logged_in, fake_graph):
    fake_graph.on("GET", STORIES, graph_page([fb_story()]))
    fake_graph.on("GET", f"{GRAPH}/{VIDEO}", fb_reel(VIDEO))
    fake_graph.on("DELETE", f"{GRAPH}/{VIDEO}", {"success": True})

    code, result = run(capsys, "fb", "story", "delete", STORY, "--confirm", STORY)

    assert code == 0
    assert (result["id"], result["kind"]) == (STORY, "story")
    assert len(calls(fake_graph, "DELETE", f"{GRAPH}/{VIDEO}")) == 1


def test_deleting_a_photo_story_is_refused_before_any_delete(capsys, logged_in, fake_graph):
    fake_graph.on("GET", STORIES, graph_page([fb_story(media_id=PHOTO, media_type="photo")]))

    code, result = run(capsys, "fb", "story", "delete", STORY, "--confirm", STORY)

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert "expires 24 h after posting" in result["error"]["message"]
    assert [call.method for call in fake_graph.calls] == ["GET"]


def test_deleting_a_story_no_longer_listed_is_success(capsys, logged_in, fake_graph):
    fake_graph.on("GET", STORIES, graph_page([]))

    code, result = run(capsys, "fb", "story", "delete", STORY, "--confirm", STORY)

    assert (code, result["id"], result["already_gone"]) == (0, STORY, True)
