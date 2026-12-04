"""`skit fb post create|update|delete`: text, link, photo and multi-photo posts, scheduling, edits and deletes.

Local files go to Meta as bytes: no tunnel is opened (conftest refuses the real cloudflared).
"""

import json
from datetime import UTC, datetime, timedelta
from email import policy
from email.parser import BytesParser
from pathlib import Path

import httpx
import pytest

from social_kit.cli import main

from .fakes import FB_POST, PAGE_ID, fb_post, fb_reel, write_login

GRAPH = "graph.facebook.com/v26.0"
FEED = f"{GRAPH}/{PAGE_ID}/feed"
POST_URL = f"{GRAPH}/{FB_POST}"
REEL = "300000000000001"
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x01" * 200


def run(capsys, *argv: str) -> tuple[int, dict]:
    """Exit code and the JSON document printed: the result, or the error envelope (stderr's last line)."""
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out or err.splitlines()[-1])


def form(request: httpx.Request) -> dict[str, str]:
    return dict(httpx.QueryParams(request.content.decode()))


def multipart(request: httpx.Request) -> dict[str, tuple[str | None, str | None, bytes]]:
    """Each multipart field: (filename, content type, bytes)."""
    head = f"Content-Type: {request.headers['content-type']}\r\n\r\n".encode()
    message = BytesParser(policy=policy.HTTP).parsebytes(head + request.content)
    return {
        part.get_param("name", header="content-disposition"): (
            part.get_filename(),
            part["content-type"] and part.get_content_type(),
            part.get_payload(decode=True),
        )
        for part in message.iter_parts()
    }


@pytest.fixture
def logged_in(config_dir):
    write_login(config_dir)
    return config_dir


@pytest.fixture
def photo(tmp_path) -> Path:
    path = tmp_path / "photo.jpg"
    path.write_bytes(JPEG)
    return path


def test_text_alone_is_a_text_post_on_the_feed(capsys, logged_in, fake_graph):
    fake_graph.on("POST", FEED, {"id": FB_POST})
    fake_graph.on("GET", POST_URL, fb_post(message="Hello ranch"))

    code, result = run(capsys, "fb", "post", "create", "--text", "Hello ranch")

    assert code == 0
    assert form(fake_graph.calls[0]) == {"message": "Hello ranch"}
    assert (result["id"], result["kind"], result["message"]) == (FB_POST, "text", "Hello ranch")
    assert result["details"] == {"pacing": {"writes_last_hour": 0}}


def test_link_makes_a_link_post_with_or_without_text(capsys, logged_in, fake_graph):
    fake_graph.on("POST", FEED, {"id": FB_POST})
    fake_graph.on("GET", POST_URL, fb_post(status_type="shared_story"))

    code, result = run(capsys, "fb", "post", "create", "--link", "https://languageranch.example/blog")

    assert code == 0
    assert form(fake_graph.calls[0]) == {"link": "https://languageranch.example/blog"}
    assert result["kind"] == "link"


PHOTOS = f"{GRAPH}/{PAGE_ID}/photos"
PHOTO_URL = "https://cdn.example/photo.jpg"
PHOTO_ID = "500000000000001"


def test_one_image_url_is_a_photo_post_meta_fetches_as_given(capsys, logged_in, fake_graph):
    fake_graph.on("POST", PHOTOS, {"id": PHOTO_ID, "post_id": FB_POST})
    fake_graph.on("GET", POST_URL, fb_post(status_type="added_photos", message="Barn"))

    code, result = run(capsys, "fb", "post", "create", PHOTO_URL, "--text", "Barn", "--alt-text", "A red barn")

    assert code == 0
    assert form(fake_graph.calls[0]) == {"url": PHOTO_URL, "message": "Barn", "alt_text_custom": "A red barn"}
    assert (result["id"], result["kind"]) == (FB_POST, "photo")


def test_a_local_photo_goes_to_meta_as_bytes_without_a_tunnel(capsys, logged_in, fake_graph, photo):
    fake_graph.on("POST", PHOTOS, {"id": PHOTO_ID, "post_id": FB_POST})
    fake_graph.on("GET", POST_URL, fb_post(status_type="added_photos"))

    code, result = run(capsys, "fb", "post", "create", str(photo), "--text", "Barn")

    assert code == 0
    fields = multipart(fake_graph.calls[0])
    assert fields["source"] == ("photo.jpg", "image/jpeg", JPEG)
    assert fields["message"] == (None, None, b"Barn")
    assert result["kind"] == "photo"


def test_two_or_more_images_are_uploaded_unpublished_then_attached_to_one_post(capsys, logged_in, fake_graph, photo):
    fake_graph.respond(
        "POST",
        PHOTOS,
        httpx.Response(200, json={"id": "501"}),
        httpx.Response(200, json={"id": "502"}),
    )
    fake_graph.on("POST", FEED, {"id": FB_POST})
    fake_graph.on("GET", POST_URL, fb_post(status_type="added_photos"))

    code, result = run(
        capsys, "fb", "post", "create", PHOTO_URL, str(photo), "--text", "Two barns", "--alt-text", "A red barn"
    )

    assert code == 0
    first, second, post = fake_graph.calls[:3]
    assert form(first) == {"url": PHOTO_URL, "published": "false", "alt_text_custom": "A red barn"}
    assert multipart(second)["published"] == (None, None, b"false")
    assert multipart(second)["source"][2] == JPEG
    assert "alt_text_custom" not in multipart(second)
    assert form(post) == {
        "message": "Two barns",
        "attached_media[0]": '{"media_fbid": "501"}',
        "attached_media[1]": '{"media_fbid": "502"}',
    }
    assert (result["id"], result["kind"]) == (FB_POST, "photo")


def test_a_post_whose_read_back_fails_is_still_a_success(capsys, logged_in, fake_graph):
    fake_graph.on("POST", PHOTOS, {"id": PHOTO_ID, "post_id": FB_POST})
    fake_graph.on("GET", POST_URL, {}, status=503)

    code, result = run(capsys, "fb", "post", "create", PHOTO_URL, "--text", "Barn")

    assert code == 0
    assert (result["id"], result["kind"], result["message"]) == (FB_POST, "photo", "Barn")
    assert result["url"] == f"https://www.facebook.com/{FB_POST}"
    assert "post get" in result["note"]
    assert [call.method for call in fake_graph.calls].count("POST") == 1


def test_a_publish_call_is_never_retried_and_says_what_to_check(capsys, logged_in, fake_graph):
    fake_graph.respond("POST", FEED, httpx.ConnectError("reset"))

    code, result = run(capsys, "fb", "post", "create", "--text", "Hello")

    assert (code, result["error"]["details"]["check"]) == (7, "skit fb post list --limit 3")
    assert len(fake_graph.calls) == 1


def ahead(**span: float) -> tuple[str, str]:
    """A time this far ahead: as --schedule takes it (ISO, UTC) and as Meta takes it (unix seconds)."""
    at = datetime.now(UTC).replace(microsecond=0) + timedelta(**span)
    return at.strftime("%Y-%m-%dT%H:%M:%SZ"), str(int(at.timestamp()))


def test_a_scheduled_text_post_goes_out_unpublished_with_its_time(capsys, logged_in, fake_graph):
    fake_graph.on("POST", FEED, {"id": FB_POST})
    fake_graph.on("GET", POST_URL, fb_post(is_published=False, scheduled_publish_time="2026-12-24T09:00:00+0000"))
    schedule, unix = ahead(days=3)

    code, result = run(capsys, "fb", "post", "create", "--text", "Soon", "--schedule", schedule)

    assert code == 0
    assert form(fake_graph.calls[0]) == {"message": "Soon", "published": "false", "scheduled_publish_time": unix}
    assert (result["is_published"], result["scheduled_publish_time"]) == (False, "2026-12-24T09:00:00Z")


@pytest.mark.parametrize("media", [1, 2])
def test_scheduled_photos_are_temporary_uploads_attached_to_a_scheduled_post(
    capsys, logged_in, fake_graph, photo, media
):
    fake_graph.on("POST", PHOTOS, {"id": "501"})
    fake_graph.on("POST", FEED, {"id": FB_POST})
    fake_graph.on("GET", POST_URL, fb_post(status_type="added_photos", is_published=False))
    schedule, unix = ahead(days=29)

    code, _ = run(capsys, "fb", "post", "create", *[PHOTO_URL] * media, "--schedule", schedule)

    assert code == 0
    *uploads, post = fake_graph.calls[: media + 1]
    assert [form(upload) for upload in uploads] == [
        {"url": PHOTO_URL, "published": "false", "temporary": "true"}
    ] * media
    assert (form(post)["published"], form(post)["scheduled_publish_time"]) == ("false", unix)
    assert form(post)["attached_media[0]"] == '{"media_fbid": "501"}'


@pytest.mark.parametrize(
    ("schedule", "says"),
    [(ahead(days=29, minutes=30)[0], "29 days"), (ahead(minutes=-5)[0], "future"), ("3d", "ISO")],
)
def test_a_schedule_outside_the_window_is_refused_before_any_call(capsys, logged_in, fake_graph, schedule, says):
    code, result = run(capsys, "fb", "post", "create", "--text", "Soon", "--schedule", schedule)

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert says in result["error"]["message"]
    assert not fake_graph.calls


def test_help_shows_how_far_ahead_each_kind_of_post_may_be_scheduled(capsys):
    assert main(["fb", "post", "create", "--help"]) == 0

    out = " ".join(capsys.readouterr().out.split())
    assert "Text, link, photo, multi-photo 29 days" in out
    assert "Long-form video 6 months" in out


VIDEO_URL = "https://cdn.example/clip.mp4"


def test_a_byte_upload_gets_a_minute_plus_ten_seconds_per_megabyte(capsys, logged_in, fake_graph, tmp_path):
    big = tmp_path / "big.jpg"
    big.write_bytes(JPEG + bytes(3_000_000 - len(JPEG)))
    fake_graph.on("POST", PHOTOS, {"id": PHOTO_ID, "post_id": FB_POST})
    fake_graph.on("GET", POST_URL, fb_post(status_type="added_photos"))

    code, _ = run(capsys, "fb", "post", "create", str(big))

    assert code == 0
    timeout = fake_graph.calls[0].extensions["timeout"]
    assert (timeout["write"], timeout["read"]) == (90.0, 90.0)


def test_update_edits_a_posts_text(capsys, logged_in, fake_graph):
    fake_graph.on("POST", POST_URL, {"success": True})
    fake_graph.on("GET", POST_URL, fb_post(message="Edited"))

    code, result = run(capsys, "fb", "post", "update", FB_POST, "--text", "Edited")

    assert code == 0
    assert form(fake_graph.calls[0]) == {"message": "Edited"}
    assert (result["id"], result["message"]) == (FB_POST, "Edited")
    assert result["details"] == {"pacing": {"writes_last_hour": 0}}


def test_update_reschedules_a_scheduled_post(capsys, logged_in, fake_graph):
    fake_graph.on("POST", POST_URL, {"success": True})
    fake_graph.on("GET", POST_URL, fb_post(is_published=False))
    schedule, unix = ahead(days=5)

    code, _ = run(capsys, "fb", "post", "update", FB_POST, "--schedule", schedule)

    assert code == 0
    assert form(fake_graph.calls[0]) == {"scheduled_publish_time": unix}


def test_update_reschedules_a_scheduled_video_months_ahead(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/{REEL}", {"success": True})
    fake_graph.on("GET", f"{GRAPH}/{REEL}", fb_reel())
    schedule, unix = ahead(days=90)

    code, _ = run(capsys, "fb", "post", "update", f"https://www.facebook.com/videos/{REEL}", "--schedule", schedule)

    assert code == 0
    assert form(fake_graph.calls[0]) == {"scheduled_publish_time": unix}


def test_update_edits_a_reels_description(capsys, logged_in, fake_graph):
    fake_graph.on("POST", f"{GRAPH}/{REEL}", {"success": True})
    fake_graph.on("GET", f"{GRAPH}/{REEL}", fb_reel(description="Edited"))

    code, result = run(capsys, "fb", "post", "update", f"https://www.facebook.com/reel/{REEL}", "--text", "Edited")

    assert code == 0
    assert form(fake_graph.calls[0]) == {"description": "Edited"}
    assert (result["id"], result["kind"], result["message"]) == (REEL, "reel", "Edited")


def test_update_with_nothing_to_change_is_refused_before_any_call(capsys, logged_in, fake_graph):
    code, result = run(capsys, "fb", "post", "update", FB_POST)

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert not fake_graph.calls


def test_an_edit_whose_read_back_fails_is_still_a_success(capsys, logged_in, fake_graph):
    fake_graph.on("POST", POST_URL, {"success": True})
    fake_graph.on("GET", POST_URL, {}, status=503)

    code, result = run(capsys, "fb", "post", "update", FB_POST, "--text", "Edited")

    assert code == 0
    assert (result["id"], result["message"]) == (FB_POST, "Edited")
    assert "kind" not in result
    assert "note" in result


@pytest.mark.parametrize(
    ("argv", "says"),
    [
        ((), "text, a link, or media"),
        ((PHOTO_URL, VIDEO_URL), "mix"),
        ((VIDEO_URL, VIDEO_URL), "one video"),
        ((VIDEO_URL, "--alt-text", "A barn"), "alt text"),
        ((PHOTO_URL, "--title", "Barn"), "title"),
        (("--text", "Hi", "--no-reel"), "reel"),
        ((PHOTO_URL, "--thumb", "https://cdn.example/t.jpg"), "local image"),
        ((PHOTO_URL, "--link", "https://languageranch.example"), "link"),
        (("--text", "Hi", "--alt-text", "A barn"), "alt"),
        ((PHOTO_URL, "--alt-text", "A", "--alt-text", "B"), "alt"),
        ((PHOTO_URL, "--ai-generated"), "AI"),
    ],
)
def test_posts_meta_would_not_take_are_refused_before_any_call(capsys, logged_in, fake_graph, argv, says):
    code, result = run(capsys, "fb", "post", "create", *argv)

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert says in result["error"]["message"]
    assert not fake_graph.calls


ASSET = {"id": PAGE_ID, "username": "languageranch"}
PERMALINK = f"https://www.facebook.com/{PAGE_ID}/posts/200000000000001"


def test_delete_without_confirm_answers_with_the_plan_and_the_rerun(capsys, logged_in, fake_graph):
    fake_graph.on("GET", POST_URL, fb_post(message="x" * 120))

    code, result = run(capsys, "fb", "post", "delete", FB_POST)

    assert code == 8
    assert result["error"]["details"] == {
        "id": FB_POST,
        "kind": "text",
        "text": "x" * 99 + "…",
        "url": PERMALINK,
        "created_time": "2026-11-30T10:00:00Z",
        "asset": ASSET,
        "confirm": FB_POST,
        "rerun": f"skit fb post delete {FB_POST} --confirm {FB_POST} --as {PAGE_ID}",
    }
    assert [call.method for call in fake_graph.calls] == ["GET"]


def test_delete_with_confirm_cancels_a_scheduled_post(capsys, logged_in, fake_graph):
    fake_graph.on("GET", POST_URL, fb_post(is_published=False, scheduled_publish_time="2026-12-24T09:00:00+0000"))
    fake_graph.on("DELETE", POST_URL, {"success": True})

    code, result = run(capsys, "fb", "post", "delete", PERMALINK, "--confirm", FB_POST)

    assert code == 0
    assert (result["id"], result["scheduled_publish_time"]) == (FB_POST, "2026-12-24T09:00:00Z")
    assert (fake_graph.calls[-1].method, fake_graph.calls[-1].url.path) == ("DELETE", f"/v26.0/{FB_POST}")


def test_delete_takes_a_reel_by_its_video_id(capsys, logged_in, fake_graph):
    fake_graph.on("GET", f"{GRAPH}/{REEL}", fb_reel())
    fake_graph.on("DELETE", f"{GRAPH}/{REEL}", {"success": True})

    code, result = run(capsys, "fb", "post", "delete", f"facebook.com/reel/{REEL}", "--confirm", REEL)

    assert code == 0
    assert (result["id"], result["kind"], result["text"]) == (REEL, "reel", "Reel day")


def test_delete_with_a_confirm_naming_something_else_is_refused_before_any_call(capsys, logged_in, fake_graph):
    code, result = run(capsys, "fb", "post", "delete", FB_POST, "--confirm", f"{PAGE_ID}_9")

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert not fake_graph.calls


def test_deleting_a_post_already_gone_is_success(capsys, logged_in, fake_graph):
    fake_graph.error("GET", POST_URL, code=100, subcode=33)

    code, result = run(capsys, "fb", "post", "delete", FB_POST, "--confirm", FB_POST)

    assert code == 0
    assert (result["id"], result["already_gone"]) == (FB_POST, True)
