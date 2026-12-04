"""`skit ig post create`: a photo from a URL or a local file, the Quick Tunnel and container polling.

cloudflared is the stand-in in fake_cloudflared.py and DNS over HTTPS is faked: no tunnel is ever opened.
"""

import json
import os
import signal
import sys
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
import pytest

from social_kit.cli import main
from social_kit.core import cloudflared as cloudflared_install
from social_kit.core.media import tunnel

from .fakes import IG_ID, ig_media, meta_error, write_login

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="the fake cloudflared is a POSIX script")

GRAPH = "graph.facebook.com/v26.0"
CREATE = f"{GRAPH}/{IG_ID}/media"
PUBLISH = f"{GRAPH}/{IG_ID}/media_publish"
CONTAINER = "17890000000000001"
CAROUSEL = "17890000000000009"
POST = "17900000000000001"
JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00" + b"\x01" * 200
PNG = b"\x89PNG\r\n\x1a\n" + b"\x02" * 200
PHOTO_URL = "https://cdn.example/photo.jpg"
VIDEO_URL = "https://cdn.example/clip.mp4"


def run(capsys, *argv: str) -> tuple[int, dict, list[dict]]:
    """Exit code, the JSON document printed (result or error envelope) and the other stderr lines."""
    code = main(list(argv))
    out, err = capsys.readouterr()
    lines = [json.loads(line) for line in err.splitlines()]
    return code, json.loads(out) if out else lines[-1], lines


def form(request: httpx.Request) -> dict[str, str]:
    return dict(httpx.QueryParams(request.content.decode()))


@pytest.fixture
def logged_in(config_dir):
    write_login(config_dir)
    return config_dir


@pytest.fixture
def photo(tmp_path) -> Path:
    path = tmp_path / "photo.jpg"
    path.write_bytes(JPEG)
    return path


@dataclass
class Cloudflared:
    record_file: Path
    lookups: list[str]

    @property
    def record(self) -> dict:
        return json.loads(self.record_file.read_text())

    @property
    def origin(self) -> str:
        argv = self.record["argv"]
        return argv[argv.index("--url") + 1]

    def fetch(self, url: str) -> httpx.Response:
        """What Meta's fetcher gets: the tunnel hands the path to skit's local server."""
        path = url.removeprefix("https://fake-words.trycloudflare.com")
        return httpx.get(f"{self.origin}{path}", trust_env=False)

    def kill(self) -> None:
        os.killpg(self.record["pid"], signal.SIGKILL)
        time.sleep(0.2)


def gone(pid: int) -> bool:
    """True once the process is dead and reaped."""
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


@pytest.fixture
def cloudflared(monkeypatch, tmp_path) -> Cloudflared:
    script = tmp_path / "bin" / "cloudflared"
    script.parent.mkdir()
    fake = Path(__file__).with_name("fake_cloudflared.py")
    script.write_text(f"#!{sys.executable}\nimport runpy\nrunpy.run_path({str(fake)!r}, run_name='__main__')\n")
    script.chmod(0o755)
    record = tmp_path / "cloudflared.json"
    monkeypatch.setenv("FAKE_CLOUDFLARED_RECORD", str(record))
    monkeypatch.setattr(tunnel, "_find", lambda: str(script))
    lookups: list[str] = []

    def doh(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "cloudflare-dns.com"
        lookups.append(request.url.params["name"])
        return httpx.Response(200, json={"Status": 0, "Answer": [{"type": 1, "data": "104.16.230.132"}]})

    monkeypatch.setattr(tunnel, "_client", lambda: httpx.Client(transport=httpx.MockTransport(doh)))
    return Cloudflared(record, lookups)


def published(fake_graph, **overrides) -> None:
    fake_graph.on("GET", f"{GRAPH}/{CONTAINER}", {"status_code": "FINISHED", "id": CONTAINER})
    fake_graph.on("POST", PUBLISH, {"id": POST})
    fake_graph.on("GET", f"{GRAPH}/{POST}", ig_media(POST, **overrides))


def test_a_url_is_published_as_given_without_a_tunnel(capsys, logged_in, fake_graph):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    published(fake_graph, caption="Ranch day")

    code, result, _ = run(capsys, "ig", "post", "create", PHOTO_URL, "--caption", "Ranch day")

    assert code == 0
    assert form(fake_graph.calls[0]) == {"image_url": PHOTO_URL, "caption": "Ranch day"}
    assert form(fake_graph.calls[2]) == {"creation_id": CONTAINER}
    assert (result["id"], result["kind"], result["caption"]) == (POST, "photo", "Ranch day")
    assert result["url"] == "https://www.instagram.com/p/DA1bC2dE3fG/"
    assert result["details"]["pacing"]["writes_last_hour"] == 0


def test_alt_text_and_the_ai_label_go_on_the_container(capsys, logged_in, fake_graph):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    published(fake_graph)

    code, _, _ = run(capsys, "ig", "post", "create", PHOTO_URL, "--alt-text", "A horse", "--ai-generated")

    assert code == 0
    assert form(fake_graph.calls[0]) == {"image_url": PHOTO_URL, "alt_text": "A horse", "is_ai_generated": "true"}


def test_the_container_create_call_waits_up_to_120_s_for_meta_to_fetch(capsys, logged_in, fake_graph):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    published(fake_graph)

    run(capsys, "ig", "post", "create", PHOTO_URL)

    assert fake_graph.calls[0].extensions["timeout"]["read"] == 120.0
    assert fake_graph.calls[-1].extensions["timeout"]["read"] == 30.0


def test_the_container_create_call_is_retried_when_meta_is_unavailable(capsys, logged_in, fake_graph):
    fake_graph.respond("POST", CREATE, httpx.ConnectError("reset"), httpx.Response(200, json={"id": CONTAINER}))
    published(fake_graph)

    code, _, _ = run(capsys, "ig", "post", "create", PHOTO_URL)

    assert code == 0
    assert [call.url.path for call in fake_graph.calls].count(f"/v26.0/{IG_ID}/media") == 2


def test_the_publish_call_is_never_retried_and_says_what_to_check(capsys, logged_in, fake_graph):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    fake_graph.on("GET", f"{GRAPH}/{CONTAINER}", {"status_code": "FINISHED"})
    fake_graph.respond("POST", PUBLISH, httpx.ConnectError("reset"))

    code, result, _ = run(capsys, "ig", "post", "create", PHOTO_URL)

    assert code == 7
    assert result["error"]["details"]["check"] == "skit ig post list --limit 3"
    assert [call.url.path for call in fake_graph.calls].count(f"/v26.0/{IG_ID}/media_publish") == 1


def test_polling_backs_off_from_2_s_to_15_s(capsys, logged_in, fake_graph, clock):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    waiting = httpx.Response(200, json={"status_code": "IN_PROGRESS"})
    done = httpx.Response(200, json={"status_code": "FINISHED"})
    fake_graph.respond("GET", f"{GRAPH}/{CONTAINER}", *[waiting] * 8, done)
    fake_graph.on("POST", PUBLISH, {"id": POST})
    fake_graph.on("GET", f"{GRAPH}/{POST}", ig_media(POST))

    code, _, _ = run(capsys, "ig", "post", "create", PHOTO_URL)

    assert code == 0
    assert clock[0] == 2.0
    assert clock == sorted(clock)
    assert clock[-1] == 15.0


def test_a_photo_still_processing_after_2_min_is_abandoned_unpublished(capsys, logged_in, fake_graph, clock):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    fake_graph.on("GET", f"{GRAPH}/{CONTAINER}", {"status_code": "IN_PROGRESS"})

    code, result, _ = run(capsys, "ig", "post", "create", PHOTO_URL)

    assert (code, result["error"]["type"], result["error"]["details"]["reason"]) == (
        10,
        "timeout",
        "container_abandoned",
    )
    assert result["error"]["details"]["check"] == "skit ig post list --limit 3"
    assert sum(clock) <= 120
    assert not [call for call in fake_graph.calls if call.url.path.endswith("media_publish")]


def test_a_container_meta_could_not_process_is_media_rejected(capsys, logged_in, fake_graph):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    fake_graph.on("GET", f"{GRAPH}/{CONTAINER}", {"status_code": "ERROR", "status": "Error: Unsupported format"})

    code, result, _ = run(capsys, "ig", "post", "create", PHOTO_URL)

    assert (code, result["error"]["details"]["reason"]) == (2, "media_rejected")
    assert result["error"]["details"]["status"] == "Error: Unsupported format"


def test_an_unreachable_url_of_your_own_stays_media_unreachable(capsys, logged_in, fake_graph):
    fake_graph.respond("POST", CREATE, meta_error(9004, "Media download has failed.", subcode=2207052))

    code, result, _ = run(capsys, "ig", "post", "create", PHOTO_URL)

    assert (code, result["error"]["details"]["reason"]) == (2, "media_unreachable")


def test_one_video_is_a_reel(capsys, logged_in, fake_graph):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    published(fake_graph, media_type="VIDEO", media_product_type="REELS")

    code, result, _ = run(capsys, "ig", "post", "create", VIDEO_URL, "--caption", "Ranch day")

    assert code == 0
    assert form(fake_graph.calls[0]) == {"media_type": "REELS", "video_url": VIDEO_URL, "caption": "Ranch day"}
    assert form(fake_graph.calls[2]) == {"creation_id": CONTAINER}
    assert (result["id"], result["kind"]) == (POST, "reel")


def test_waiting_on_processing_says_so_on_stderr(capsys, logged_in, fake_graph):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    published(fake_graph, media_type="VIDEO", media_product_type="REELS")

    _, _, lines = run(capsys, "ig", "post", "create", VIDEO_URL)

    assert {"reason": "container_processing", "message": "waiting for Meta to process the video"}.items() <= lines[0][
        "progress"
    ].items()


def test_a_reel_takes_a_cover_a_thumb_offset_and_can_stay_off_the_grid(capsys, logged_in, fake_graph):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    published(fake_graph, media_type="VIDEO", media_product_type="REELS")

    code, _, _ = run(
        capsys, "ig", "post", "create", VIDEO_URL, "--cover", PHOTO_URL, "--thumb-offset", "2500", "--no-feed"
    )

    assert code == 0
    assert form(fake_graph.calls[0]) == {
        "media_type": "REELS",
        "video_url": VIDEO_URL,
        "cover_url": PHOTO_URL,
        "thumb_offset": "2500",
        "share_to_feed": "false",
    }


def test_a_reel_still_processing_after_15_min_is_abandoned_unpublished(capsys, logged_in, fake_graph, clock):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    fake_graph.on("GET", f"{GRAPH}/{CONTAINER}", {"status_code": "IN_PROGRESS"})

    code, result, _ = run(capsys, "ig", "post", "create", VIDEO_URL)

    assert (code, result["error"]["details"]["reason"]) == (10, "container_abandoned")
    assert 120 < sum(clock) <= 900
    assert not [call for call in fake_graph.calls if call.url.path.endswith("media_publish")]


@pytest.mark.parametrize(
    "argv",
    [
        [PHOTO_URL, "--cover", PHOTO_URL],
        [PHOTO_URL, "--thumb-offset", "100"],
        [PHOTO_URL, PHOTO_URL, "--no-feed"],
        [VIDEO_URL, "--alt-text", "A horse"],
        [VIDEO_URL, "--cover", VIDEO_URL],
    ],
    ids=["cover-on-photo", "thumb-offset-on-photo", "no-feed-on-carousel", "alt-text-on-reel", "video-cover"],
)
def test_options_that_dont_fit_the_post_fail_before_any_meta_call(capsys, logged_in, fake_graph, argv):
    code, result, _ = run(capsys, "ig", "post", "create", *argv)

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert not fake_graph.calls


def carousel(fake_graph, *children: str) -> None:
    """Containers for each child, then the carousel CAROUSEL, all FINISHED, then the published carousel."""
    fake_graph.respond("POST", CREATE, *(httpx.Response(200, json={"id": child}) for child in (*children, CAROUSEL)))
    for container in (*children, CAROUSEL):
        fake_graph.on("GET", f"{GRAPH}/{container}", {"status_code": "FINISHED"})
    fake_graph.on("POST", PUBLISH, {"id": POST})
    fake_graph.on("GET", f"{GRAPH}/{POST}", ig_media(POST, media_type="CAROUSEL_ALBUM"))


def test_two_or_more_items_are_a_carousel_of_child_containers(capsys, logged_in, fake_graph):
    carousel(fake_graph, "C1", "C2")

    code, result, _ = run(
        capsys, "ig", "post", "create", PHOTO_URL, VIDEO_URL, "--caption", "Ranch day", "--ai-generated"
    )

    assert code == 0
    creates = [form(call) for call in fake_graph.calls if call.url.path == f"/v26.0/{IG_ID}/media"]
    assert creates == [
        {"image_url": PHOTO_URL, "is_carousel_item": "true"},
        {"media_type": "VIDEO", "video_url": VIDEO_URL, "is_carousel_item": "true"},
        {"media_type": "CAROUSEL", "children": "C1,C2", "caption": "Ranch day", "is_ai_generated": "true"},
    ]
    assert form(fake_graph.calls[-2]) == {"creation_id": CAROUSEL}
    assert (result["id"], result["kind"]) == (POST, "carousel")


def finished_after(clock: list[float], seconds: float):
    """Answers a container's polls IN_PROGRESS until `seconds` after its first poll, then FINISHED."""
    start: list[float] = []

    def status(request: httpx.Request) -> httpx.Response:
        start.append(sum(clock)) if not start else None
        done = sum(clock) - start[0] >= seconds
        return httpx.Response(200, json={"status_code": "FINISHED" if done else "IN_PROGRESS"})

    return status


def test_each_carousel_child_waits_its_own_limit_and_the_carousel_2_more_min(capsys, logged_in, fake_graph, clock):
    carousel(fake_graph, "C1", "C2")
    fake_graph.respond("GET", f"{GRAPH}/C2", finished_after(clock, 850))
    fake_graph.respond("GET", f"{GRAPH}/{CAROUSEL}", finished_after(clock, 110))

    code, _, _ = run(capsys, "ig", "post", "create", PHOTO_URL, VIDEO_URL)

    assert code == 0
    assert sum(clock) > 900


def test_a_carousel_still_processing_2_min_after_its_children_is_abandoned(capsys, logged_in, fake_graph, clock):
    carousel(fake_graph, "C1", "C2")
    fake_graph.respond("GET", f"{GRAPH}/C2", finished_after(clock, 300))
    fake_graph.on("GET", f"{GRAPH}/{CAROUSEL}", {"status_code": "IN_PROGRESS"})

    code, result, _ = run(capsys, "ig", "post", "create", PHOTO_URL, VIDEO_URL)

    assert (code, result["error"]["details"]["reason"]) == (10, "container_abandoned")
    assert result["error"]["details"]["container"] == CAROUSEL
    assert 300 < sum(clock) <= 300 + 15 + 120
    assert not [call for call in fake_graph.calls if call.url.path.endswith("media_publish")]


def test_a_rejected_carousel_child_publishes_nothing(capsys, logged_in, fake_graph):
    carousel(fake_graph, "C1", "C2")
    fake_graph.on("GET", f"{GRAPH}/C2", {"status_code": "ERROR", "status": "Error: video too long"})

    code, result, _ = run(capsys, "ig", "post", "create", PHOTO_URL, VIDEO_URL)

    assert (code, result["error"]["details"]["reason"]) == (2, "media_rejected")
    assert result["error"]["details"]["container"] == "C2"
    assert not [call for call in fake_graph.calls if call.url.path.endswith("media_publish")]


def test_a_missing_file_fails_before_any_meta_call(capsys, logged_in, fake_graph, tmp_path):
    code, result, _ = run(capsys, "ig", "post", "create", str(tmp_path / "nope.jpg"))

    assert (code, result["error"]["type"]) == (2, "invalid_request")
    assert not fake_graph.calls


def test_a_local_photo_is_served_to_meta_through_the_tunnel(capsys, logged_in, fake_graph, cloudflared, photo):
    fetched: list[httpx.Response] = []

    def create(request: httpx.Request) -> httpx.Response:
        fetched.append(cloudflared.fetch(form(request)["image_url"]))
        return httpx.Response(200, json={"id": CONTAINER})

    fake_graph.respond("POST", CREATE, create)
    published(fake_graph)

    code, result, notices = run(capsys, "ig", "post", "create", str(photo), "--caption", "From disk")

    assert code == 0
    assert result["id"] == POST
    image_url = form(fake_graph.calls[0])["image_url"]
    assert image_url.startswith("https://fake-words.trycloudflare.com/")
    token, name = image_url.removeprefix("https://fake-words.trycloudflare.com/").split("/")
    assert (len(token), name) == (32, "0.jpg")
    [response] = fetched
    assert response.content == JPEG
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-type"] == "image/jpeg"
    assert cloudflared.lookups == ["fake-words.trycloudflare.com"]
    assert notices[0] == {
        "progress": {
            "reason": "tunnel_opening",
            "message": "Exposing 1 file through a temporary tunnel.",
            "details": {"files": 1},
        }
    }
    assert [notice["progress"]["reason"] for notice in notices[1:]] == ["container_processing"]


def test_one_tunnel_serves_every_local_file_of_a_carousel(capsys, logged_in, fake_graph, cloudflared, photo):
    second = photo.with_name("second.png")
    second.write_bytes(PNG)
    served: list[bytes] = []
    answers = iter(["C1", "C2", CAROUSEL])

    def create(request: httpx.Request) -> httpx.Response:
        if url := form(request).get("image_url"):
            served.append(cloudflared.fetch(url).content)
        return httpx.Response(200, json={"id": next(answers)})

    carousel(fake_graph, "C1", "C2")
    fake_graph.respond("POST", CREATE, create)

    code, _, notices = run(capsys, "ig", "post", "create", str(photo), str(second))

    assert code == 0
    assert served == [JPEG, PNG]
    assert notices[0]["progress"]["details"] == {"files": 2}
    assert cloudflared.lookups == ["fake-words.trycloudflare.com"]


def test_a_local_reel_cover_goes_through_the_tunnel(capsys, logged_in, fake_graph, cloudflared, photo):
    covers: list[bytes] = []

    def create(request: httpx.Request) -> httpx.Response:
        covers.append(cloudflared.fetch(form(request)["cover_url"]).content)
        return httpx.Response(200, json={"id": CONTAINER})

    fake_graph.respond("POST", CREATE, create)
    published(fake_graph, media_type="VIDEO", media_product_type="REELS")

    code, _, _ = run(capsys, "ig", "post", "create", VIDEO_URL, "--cover", str(photo))

    assert code == 0
    assert covers == [JPEG]
    assert form(fake_graph.calls[0])["video_url"] == VIDEO_URL


def test_cloudflared_runs_with_an_empty_config_and_a_local_metrics_port(
    capsys, logged_in, fake_graph, cloudflared, photo
):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    published(fake_graph)

    run(capsys, "ig", "post", "create", str(photo))

    record = cloudflared.record
    argv = record["argv"]
    assert argv[0] == "tunnel"
    assert record["config"] == ""
    assert not Path(argv[argv.index("--config") + 1]).exists(), "skit removes its empty config"
    assert argv[argv.index("--metrics") + 1].startswith("127.0.0.1:")
    assert cloudflared.origin.startswith("http://127.0.0.1:")


def test_the_tunnel_closes_after_publishing_and_its_process_group_is_reaped(
    capsys, logged_in, fake_graph, cloudflared, photo
):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    fake_graph.on("GET", f"{GRAPH}/{CONTAINER}", {"status_code": "FINISHED"})

    def publish(request: httpx.Request) -> httpx.Response:
        os.kill(cloudflared.record["pid"], 0)  # the tunnel stays up until publish returns
        return httpx.Response(200, json={"id": POST})

    fake_graph.respond("POST", PUBLISH, publish)
    fake_graph.on("GET", f"{GRAPH}/{POST}", ig_media(POST))

    code, _, _ = run(capsys, "ig", "post", "create", str(photo))

    assert code == 0
    assert gone(cloudflared.record["pid"])
    assert gone(cloudflared.record["child"])
    with pytest.raises(httpx.ConnectError):
        cloudflared.fetch("/")


@pytest.mark.parametrize(
    "failure",
    [
        meta_error(100, "Invalid parameter"),
        KeyboardInterrupt(),
    ],
    ids=["meta-error", "ctrl-c"],
)
def test_the_tunnel_closes_on_any_error_or_ctrl_c(capsys, logged_in, fake_graph, cloudflared, photo, failure):
    fake_graph.respond("POST", CREATE, failure)

    try:
        code = main(["ig", "post", "create", str(photo)])
    except SystemExit as e:  # cyclopts turns Ctrl-C into exit 130
        code = e.code

    assert code == (130 if isinstance(failure, KeyboardInterrupt) else 2)
    assert gone(cloudflared.record["pid"])
    assert gone(cloudflared.record["child"])


def test_the_local_server_serves_only_the_commands_files(capsys, logged_in, fake_graph, cloudflared, photo):
    answers: dict[str, httpx.Response] = {}

    def create(request: httpx.Request) -> httpx.Response:
        url = form(request)["image_url"]
        token = url.split("/")[3]
        for path in ("/", "/0.jpg", f"/{token}", f"/{token}/1.jpg", f"/{token}/0.png", f"/{'0' * 32}/0.jpg"):
            answers[path] = cloudflared.fetch(path)
        answers["post"] = httpx.post(f"{cloudflared.origin}/{token}/0.jpg", trust_env=False)
        return httpx.Response(200, json={"id": CONTAINER})

    fake_graph.respond("POST", CREATE, create)
    published(fake_graph)

    run(capsys, "ig", "post", "create", str(photo))

    assert {path: response.status_code for path, response in answers.items()} == dict.fromkeys(answers, 404)
    assert {response.headers["cache-control"] for response in answers.values()} == {"no-store"}


def test_without_cloudflared_it_exits_1_with_the_install_line(capsys, logged_in, fake_graph, monkeypatch, photo):
    monkeypatch.setattr(tunnel, "_find", lambda: None)
    monkeypatch.setattr("sys.platform", "darwin")

    code, result, _ = run(capsys, "ig", "post", "create", str(photo))

    assert code == 1
    error = result["error"]
    assert (error["type"], error["details"]["reason"]) == ("error", "tunnel_unavailable")
    assert error["details"]["install"] == "brew install cloudflared"
    assert "brew install cloudflared" in error["message"]
    assert "URL you host" in error["message"]
    assert not fake_graph.calls


@pytest.mark.parametrize(
    ("platform", "line"),
    [("win32", "winget install --id Cloudflare.cloudflared"), ("linux", "pkg.cloudflare.com")],
)
def test_the_install_line_fits_the_os(monkeypatch, platform, line):
    monkeypatch.setattr("sys.platform", platform)

    assert line in cloudflared_install.install_line()


def test_cloudflared_exiting_before_the_create_call_is_tunnel_failed(
    capsys, logged_in, fake_graph, cloudflared, photo, monkeypatch
):
    monkeypatch.setenv("FAKE_CLOUDFLARED_MODE", "exit")

    code, result, _ = run(capsys, "ig", "post", "create", str(photo))

    assert (code, result["error"]["type"], result["error"]["details"]["reason"]) == (7, "network", "tunnel_failed")
    assert "429 Too Many Requests" in result["error"]["message"]
    assert not fake_graph.calls


def test_no_registered_connection_within_the_budget_is_tunnel_failed(
    capsys, logged_in, fake_graph, cloudflared, photo, monkeypatch
):
    monkeypatch.setenv("FAKE_CLOUDFLARED_MODE", "silent")
    monkeypatch.setattr(tunnel, "BUDGET_SECONDS", 1.0)

    code, result, _ = run(capsys, "ig", "post", "create", str(photo))

    assert (code, result["error"]["details"]["reason"]) == (7, "tunnel_failed")
    assert not fake_graph.calls
    assert gone(cloudflared.record["pid"])


def test_a_hostname_that_never_resolves_over_doh_is_tunnel_failed(
    capsys, logged_in, fake_graph, cloudflared, photo, monkeypatch
):
    monkeypatch.setattr(tunnel, "BUDGET_SECONDS", 1.0)
    nxdomain = httpx.MockTransport(lambda request: httpx.Response(200, json={"Status": 3}))
    monkeypatch.setattr(tunnel, "_client", lambda: httpx.Client(transport=nxdomain))

    code, result, _ = run(capsys, "ig", "post", "create", str(photo))

    assert (code, result["error"]["details"]["reason"]) == (7, "tunnel_failed")
    assert not fake_graph.calls


def test_meta_failing_to_fetch_a_file_the_tunnel_never_served_is_tunnel_failed(
    capsys, logged_in, fake_graph, cloudflared, photo
):
    fake_graph.respond("POST", CREATE, meta_error(9004, "Media download has failed.", subcode=2207052))

    code, result, _ = run(capsys, "ig", "post", "create", str(photo))

    assert (code, result["error"]["details"]["reason"]) == (7, "tunnel_failed")
    assert result["error"]["details"]["meta"]["error_subcode"] == 2207052


def test_meta_failing_to_fetch_after_the_tunnel_died_is_tunnel_failed(
    capsys, logged_in, fake_graph, cloudflared, photo
):
    def create(request: httpx.Request) -> httpx.Response:
        cloudflared.fetch(form(request)["image_url"])
        cloudflared.kill()
        return meta_error(9004, "Media download has failed.", subcode=2207052)

    fake_graph.respond("POST", CREATE, create)

    code, result, _ = run(capsys, "ig", "post", "create", str(photo))

    assert (code, result["error"]["details"]["reason"]) == (7, "tunnel_failed")
    assert "closed" in result["error"]["message"]


def test_meta_failing_to_fetch_a_file_the_live_tunnel_served_stays_media_unreachable(
    capsys, logged_in, fake_graph, cloudflared, photo
):
    def create(request: httpx.Request) -> httpx.Response:
        cloudflared.fetch(form(request)["image_url"])
        return meta_error(9004, "Media download has failed.", subcode=2207052)

    fake_graph.respond("POST", CREATE, create)

    code, result, _ = run(capsys, "ig", "post", "create", str(photo))

    assert (code, result["error"]["details"]["reason"]) == (2, "media_unreachable")


def test_a_reel_meta_rejects_stays_media_rejected_though_its_cover_was_never_fetched(
    capsys, logged_in, fake_graph, cloudflared, photo
):
    video = Path(__file__).parent / "fixtures" / "video" / "rotated.mp4"

    def create(request: httpx.Request) -> httpx.Response:
        cloudflared.fetch(form(request)["video_url"])
        return httpx.Response(200, json={"id": CONTAINER})

    fake_graph.respond("POST", CREATE, create)
    fake_graph.on("GET", f"{GRAPH}/{CONTAINER}", {"status_code": "ERROR", "status": "Error: Unsupported codec"})

    code, result, _ = run(capsys, "ig", "post", "create", str(video), "--cover", str(photo))

    assert (code, result["error"]["details"]["reason"]) == (2, "media_rejected")


def test_a_container_rejected_for_a_file_the_tunnel_never_served_is_tunnel_failed(
    capsys, logged_in, fake_graph, cloudflared, photo
):
    fake_graph.on("POST", CREATE, {"id": CONTAINER})
    fake_graph.on("GET", f"{GRAPH}/{CONTAINER}", {"status_code": "ERROR", "status": "Error: download failed"})

    code, result, _ = run(capsys, "ig", "post", "create", str(photo))

    assert (code, result["error"]["details"]["reason"]) == (7, "tunnel_failed")
