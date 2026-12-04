"""`skit fb post create` with a video: a reel or a long-form video, told apart by the file's shape.

Local files go to Meta as bytes (reels through rupload, long-form video in chunks); no tunnel.
"""

import itertools
import json
from email import policy
from email.parser import BytesParser
from pathlib import Path

import httpx
import pytest

from social_kit.cli import main

from .fakes import PAGE_ID, PAGE_TOKEN, fb_reel, write_login
from .test_fb_publish import JPEG, ahead

GRAPH = "graph.facebook.com/v26.0"
RUPLOAD = "rupload.facebook.com/video-upload/v26.0"
REELS = f"{GRAPH}/{PAGE_ID}/video_reels"
VIDEOS = f"{GRAPH}/{PAGE_ID}/videos"
VIDEO = "300000000000009"
FIXTURES = Path(__file__).parent / "fixtures" / "video"
PORTRAIT = FIXTURES / "rotated.mp4"
"""Shown 36x64, 5 s: a reel."""
LANDSCAPE = FIXTURES / "moov-at-end.mp4"
"""64x36, 5 s: long-form."""
LONG_PORTRAIT = FIXTURES / "fragmented-mehd.mp4"
"""Shown 36x64 but 95 s: long-form."""
CLIP_URL = "https://cdn.example/clip.mp4"


def run(capsys, *argv: str) -> tuple[int, dict]:
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, json.loads(out or err.splitlines()[-1])


def form(request: httpx.Request) -> dict[str, str]:
    return dict(httpx.QueryParams(request.content.decode()))


def calls(fake_graph, method: str, url: str) -> list[httpx.Request]:
    host, _, path = url.partition("/")
    return [c for c in fake_graph.calls if (c.method, c.url.host, c.url.path) == (method, host, f"/{path}")]


@pytest.fixture
def logged_in(config_dir):
    write_login(config_dir)
    return config_dir


def status(video_status: str = "ready", **phases) -> dict:
    return {"id": VIDEO, "status": {"video_status": video_status, **phases}}


def reel_flow(fake_graph, *statuses: dict) -> None:
    fake_graph.respond(
        "POST",
        REELS,
        httpx.Response(200, json={"video_id": VIDEO, "upload_url": f"https://{RUPLOAD}/{VIDEO}"}),
        httpx.Response(200, json={"success": True}),
    )
    fake_graph.on("POST", f"{RUPLOAD}/{VIDEO}", {"success": True})
    reads = [httpx.Response(200, json=body) for body in statuses or [status()]]
    fake_graph.respond("GET", f"{GRAPH}/{VIDEO}", *reads, httpx.Response(200, json=fb_reel(VIDEO)))


def test_a_tall_short_local_video_is_a_reel_sent_as_bytes(capsys, logged_in, fake_graph, clock):
    reel_flow(fake_graph, status("processing"), status("ready"))

    code, result = run(capsys, "fb", "post", "create", str(PORTRAIT), "--text", "Ranch reel", "--title", "Day one")

    assert code == 0
    start, finish = calls(fake_graph, "POST", REELS)
    assert form(start) == {"upload_phase": "start"}
    (upload,) = calls(fake_graph, "POST", f"{RUPLOAD}/{VIDEO}")
    assert upload.headers["authorization"] == f"OAuth {PAGE_TOKEN}"
    assert (upload.headers["offset"], upload.headers["file_size"]) == ("0", str(PORTRAIT.stat().st_size))
    assert upload.content == PORTRAIT.read_bytes()
    assert form(finish) == {
        "upload_phase": "finish",
        "video_id": VIDEO,
        "video_state": "PUBLISHED",
        "description": "Ranch reel",
        "title": "Day one",
    }
    assert (result["id"], result["kind"]) == (VIDEO, "reel")
    assert clock == [2.0]


def long_form_flow(fake_graph, chunks: list[tuple[int, int]], *statuses: dict) -> None:
    """Meta asks for the bytes in `chunks` (start, end), the last one empty, then answers the finish."""
    (first, last), *transfers = chunks
    answers = [{"upload_session_id": "S1", "video_id": VIDEO, "start_offset": str(first), "end_offset": str(last)}]
    answers += [{"start_offset": str(a), "end_offset": str(b)} for a, b in transfers]
    answers += [{"success": True}]
    fake_graph.respond("POST", VIDEOS, *(httpx.Response(200, json=body) for body in answers))
    reads = [httpx.Response(200, json=body) for body in statuses or [status()]]
    video = fb_reel(VIDEO, permalink_url=f"/{PAGE_ID}/videos/{VIDEO}/")
    fake_graph.respond("GET", f"{GRAPH}/{VIDEO}", *reads, httpx.Response(200, json=video))


def multipart(request: httpx.Request) -> dict[str, tuple[str | None, bytes]]:
    """Each multipart field: (filename, bytes)."""
    head = f"Content-Type: {request.headers['content-type']}\r\n\r\n".encode()
    message = BytesParser(policy=policy.HTTP).parsebytes(head + request.content)
    return {
        part.get_param("name", header="content-disposition"): (part.get_filename(), part.get_payload(decode=True))
        for part in message.iter_parts()
    }


def test_a_wide_local_video_is_long_form_sent_in_the_chunks_meta_asks_for(capsys, logged_in, fake_graph, clock):
    size = LANDSCAPE.stat().st_size
    long_form_flow(fake_graph, [(0, 1000), (1000, size), (size, size)])

    code, result = run(capsys, "fb", "post", "create", str(LANDSCAPE), "--text", "Barn tour", "--title", "Tour")

    assert code == 0
    start, first, second, finish = calls(fake_graph, "POST", VIDEOS)
    assert form(start) == {"upload_phase": "start", "file_size": str(size)}
    data = LANDSCAPE.read_bytes()
    assert multipart(first)["video_file_chunk"][1] == data[:1000]
    assert (multipart(first)["upload_phase"][1], multipart(first)["start_offset"][1]) == (b"transfer", b"0")
    assert multipart(second)["video_file_chunk"][1] == data[1000:]
    assert multipart(second)["upload_session_id"][1] == b"S1"
    assert form(finish) == {
        "upload_phase": "finish",
        "upload_session_id": "S1",
        "title": "Tour",
        "description": "Barn tour",
    }
    assert (result["id"], result["kind"]) == (VIDEO, "video")
    assert not calls(fake_graph, "POST", f"{RUPLOAD}/{VIDEO}")


def in_small_chunks(fake_graph) -> None:
    size = LANDSCAPE.stat().st_size
    cuts = [*range(0, size, 100), size]
    long_form_flow(fake_graph, [*itertools.pairwise(cuts), (size, size)])


def test_an_upload_reports_its_progress_every_10_percent_to_an_agent(capsys, logged_in, fake_graph, clock):
    in_small_chunks(fake_graph)

    code = main(["fb", "post", "create", str(LANDSCAPE), "--text", "Barn tour"])

    _, err = capsys.readouterr()
    assert code == 0
    lines = [json.loads(line)["progress"] for line in err.splitlines() if "video_uploading" in line]
    assert [line["details"]["percent"] // 10 for line in lines] == list(range(11))
    assert lines[-1]["details"]["percent"] == 100


def test_a_person_sees_one_upload_line_rewritten_in_place(capsys, logged_in, fake_graph, clock, monkeypatch):
    in_small_chunks(fake_graph)
    monkeypatch.setattr("sys.stderr.isatty", lambda: True)

    main(["fb", "post", "create", str(LANDSCAPE), "--text", "Barn tour"])

    _, err = capsys.readouterr()
    assert "\ruploading the video (0.0 MB) 6%" in err
    assert "\ruploading the video (0.0 MB) 100%\n" in err


def test_an_error_mid_upload_starts_on_its_own_line(capsys, logged_in, fake_graph, clock, monkeypatch):
    fake_graph.respond(
        "POST",
        VIDEOS,
        httpx.Response(
            200, json={"upload_session_id": "S1", "video_id": VIDEO, "start_offset": "0", "end_offset": "100"}
        ),
        httpx.Response(500, json={"error": {"message": "Down.", "code": 2}}),
    )
    monkeypatch.setattr("sys.stderr.isatty", lambda: True)

    code = main(["fb", "post", "create", str(LANDSCAPE), "--text", "Barn tour"])

    _, err = capsys.readouterr()
    assert code == 7
    assert json.loads(err.splitlines()[-1])["error"]["details"]["reason"] == "meta_unavailable"


def test_a_tall_video_longer_than_90_seconds_is_long_form(capsys, logged_in, fake_graph, clock):
    size = LONG_PORTRAIT.stat().st_size
    long_form_flow(fake_graph, [(0, size), (size, size)])

    code, result = run(capsys, "fb", "post", "create", str(LONG_PORTRAIT))

    assert (code, result["kind"]) == (0, "video")


def test_a_long_form_video_takes_a_local_thumbnail_at_the_finish(capsys, logged_in, fake_graph, clock, tmp_path):
    thumb = tmp_path / "thumb.jpg"
    thumb.write_bytes(JPEG)
    size = LANDSCAPE.stat().st_size
    long_form_flow(fake_graph, [(0, size), (size, size)])

    code, _ = run(capsys, "fb", "post", "create", str(LANDSCAPE), "--thumb", str(thumb))

    assert code == 0
    finish = multipart(calls(fake_graph, "POST", VIDEOS)[-1])
    assert finish["thumb"] == ("thumb.jpg", JPEG)
    assert finish["upload_phase"] == (None, b"finish")


def test_reel_forces_a_reel_without_reading_the_url(capsys, logged_in, fake_graph, clock):
    reel_flow(fake_graph)  # conftest refuses any read of the URL by skit

    code, result = run(capsys, "fb", "post", "create", CLIP_URL, "--reel")

    assert (code, result["kind"]) == (0, "reel")
    (upload,) = calls(fake_graph, "POST", f"{RUPLOAD}/{VIDEO}")
    assert (upload.headers["file_url"], upload.content) == (CLIP_URL, b"")


def test_no_reel_forces_a_long_form_video_meta_fetches_itself(capsys, logged_in, fake_graph, clock):
    fake_graph.on("POST", VIDEOS, {"id": VIDEO})
    fake_graph.respond(
        "GET", f"{GRAPH}/{VIDEO}", httpx.Response(200, json=status()), httpx.Response(200, json=fb_reel(VIDEO))
    )

    code, result = run(capsys, "fb", "post", "create", CLIP_URL, "--no-reel", "--text", "Tour")

    assert (code, result["kind"]) == (0, "video")
    assert form(calls(fake_graph, "POST", VIDEOS)[0]) == {"file_url": CLIP_URL, "description": "Tour"}


def test_a_video_skit_cant_read_is_refused_asking_for_reel_or_no_reel(capsys, logged_in, fake_graph, tmp_path):
    path = tmp_path / "cut.mp4"
    path.write_bytes(PORTRAIT.read_bytes()[:300])

    code, result = run(capsys, "fb", "post", "create", str(path))

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert "--reel or --no-reel" in result["error"]["message"]
    assert not fake_graph.calls


def test_the_ai_label_goes_on_a_reels_finish(capsys, logged_in, fake_graph, clock):
    reel_flow(fake_graph)

    code, _ = run(capsys, "fb", "post", "create", str(PORTRAIT), "--ai-generated")

    assert code == 0
    assert form(calls(fake_graph, "POST", REELS)[-1])["is_ai_generated"] == "true"


def test_a_scheduled_reel_is_finished_as_scheduled(capsys, logged_in, fake_graph, clock):
    reel_flow(fake_graph, status("ready", publishing_phase={"status": "not_started", "publish_status": "scheduled"}))
    schedule, unix = ahead(days=20)

    code, _ = run(capsys, "fb", "post", "create", str(PORTRAIT), "--schedule", schedule)

    assert code == 0
    finish = form(calls(fake_graph, "POST", REELS)[-1])
    assert (finish["video_state"], finish["scheduled_publish_time"]) == ("SCHEDULED", unix)


def test_a_long_form_video_schedules_months_ahead(capsys, logged_in, fake_graph, clock):
    size = LANDSCAPE.stat().st_size
    long_form_flow(fake_graph, [(0, size), (size, size)])
    schedule, unix = ahead(days=120)

    code, _ = run(capsys, "fb", "post", "create", str(LANDSCAPE), "--schedule", schedule)

    assert code == 0
    finish = form(calls(fake_graph, "POST", VIDEOS)[-1])
    assert (finish["published"], finish["scheduled_publish_time"]) == ("false", unix)


@pytest.mark.parametrize(
    ("argv", "says"),
    [
        ((str(PORTRAIT), "--schedule", ahead(days=40)[0]), "reels up to 29 days"),
        ((str(LANDSCAPE), "--schedule", ahead(days=200)[0]), "6 months"),
        ((str(LANDSCAPE), "--ai-generated"), "AI label"),
        ((str(LANDSCAPE), "--thumb", str(LANDSCAPE)), "image file"),
        ((str(LANDSCAPE), "--thumb", "https://cdn.example/t.jpg"), "local image"),
    ],
    ids=["reel-too-far", "video-too-far", "ai-on-long-form", "video-thumb", "url-thumb"],
)
def test_video_posts_meta_would_not_take_are_refused_before_any_call(capsys, logged_in, fake_graph, argv, says):
    code, result = run(capsys, "fb", "post", "create", *argv)

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert says in result["error"]["message"]
    assert not fake_graph.calls


def test_a_thumbnail_on_a_reel_is_refused_before_any_call(capsys, logged_in, fake_graph, tmp_path):
    thumb = tmp_path / "thumb.jpg"
    thumb.write_bytes(JPEG)

    code, result = run(capsys, "fb", "post", "create", str(PORTRAIT), "--thumb", str(thumb))

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert "long-form" in result["error"]["message"]
    assert not fake_graph.calls


def test_a_video_meta_fails_to_process_is_media_rejected(capsys, logged_in, fake_graph, clock):
    reel_flow(fake_graph, status("error", processing_phase={"status": "error", "error": {"message": "Bad codec"}}))

    code, result = run(capsys, "fb", "post", "create", str(PORTRAIT))

    assert (code, result["error"]["details"]["reason"]) == (2, "media_rejected")
    assert "Bad codec" in result["error"]["message"]


def test_a_video_still_processing_after_15_minutes_is_abandoned_with_what_to_check(
    capsys, logged_in, fake_graph, clock
):
    reel_flow(fake_graph)
    fake_graph.on("GET", f"{GRAPH}/{VIDEO}", status("processing"))

    code, result = run(capsys, "fb", "post", "create", str(PORTRAIT))

    assert (code, result["error"]["details"]["reason"]) == (10, "container_abandoned")
    assert result["error"]["details"]["check"] == "skit fb post list --limit 3"
    assert "may still go out" in result["error"]["message"]
    assert sum(clock) <= 900
