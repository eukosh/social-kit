"""The MEDIA slot: URL or path, and image or video, sniffed by magic bytes for files and by extension,
a 64-byte read or Content-Type for URLs."""

import os

import httpx
import pytest

from social_kit.core import media
from social_kit.core.errors import InvalidRequest

JPEG = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00"
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"


def ftyp(brand: bytes) -> bytes:
    return b"\x00\x00\x00\x20ftyp" + brand + b"\x00\x00\x02\x00isomiso2"


HEADS = [
    (JPEG, "jpg", "image"),
    (PNG, "png", "image"),
    (b"GIF89a\x01\x00", "gif", "image"),
    (b"GIF87a\x01\x00", "gif", "image"),
    (b"RIFF\x24\x00\x00\x00WEBPVP8 ", "webp", "image"),
    (ftyp(b"isom"), "mp4", "video"),
    (ftyp(b"mp42"), "mp4", "video"),
    (ftyp(b"qt  "), "mov", "video"),
    (ftyp(b"M4V "), "m4v", "video"),
    (b"\x00\x00\x00\x08wide\x00\x00\x00\x00mdat", "mov", "video"),
]


@pytest.mark.parametrize(("head", "ext", "kind"), HEADS, ids=[ext + str(i) for i, (_, ext, _) in enumerate(HEADS)])
def test_a_local_file_is_known_by_its_magic_bytes_never_its_name(tmp_path, head, ext, kind):
    path = tmp_path / "misnamed.txt"
    path.write_bytes(head + b"\x00" * 100)

    item = media.item(str(path))

    assert (item.path, item.url, item.ext, item.kind) == (path, None, ext, kind)


@pytest.mark.parametrize("brand", [b"heic", b"heix", b"mif1", b"hevc"])
def test_heic_is_refused_with_how_to_convert_it(tmp_path, brand):
    path = tmp_path / "photo.heic"
    path.write_bytes(ftyp(brand))

    with pytest.raises(InvalidRequest) as raised:
        media.item(str(path))

    assert raised.value.reason == "heic"
    assert "sips -s format jpeg" in str(raised.value) or "magick" in str(raised.value)


@pytest.mark.parametrize("head", [b"%PDF-1.7\n", b"hello world", b""], ids=["pdf", "text", "empty"])
def test_a_file_neither_image_nor_video_is_refused(tmp_path, head):
    path = tmp_path / "x.jpg"
    path.write_bytes(head)

    with pytest.raises(InvalidRequest, match="image or a video"):
        media.item(str(path))


def test_a_missing_path_is_refused(tmp_path):
    with pytest.raises(InvalidRequest, match="No file"):
        media.item(str(tmp_path / "gone.jpg"))


def test_a_directory_is_refused(tmp_path):
    with pytest.raises(InvalidRequest, match="not a regular file"):
        media.item(str(tmp_path))


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no named pipes")
def test_a_named_pipe_is_refused_without_reading_it(tmp_path):
    os.mkfifo(tmp_path / "pipe")

    with pytest.raises(InvalidRequest, match="not a regular file"):
        media.item(str(tmp_path / "pipe"))


def test_a_path_starts_from_the_home_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    (tmp_path / "a.jpg").write_bytes(JPEG)

    assert media.item("~/a.jpg").path == tmp_path / "a.jpg"


@pytest.fixture
def web(monkeypatch):
    """Answers the URL reads of the sniff; records each request."""
    seen: list[httpx.Request] = []
    answers: dict[str, httpx.Response] = {}

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answers[str(request.url)]

    monkeypatch.setattr(media, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handle)))
    web = type("Web", (), {"seen": seen, "answers": answers})
    return web


@pytest.mark.parametrize(
    ("url", "ext", "kind"),
    [
        ("https://cdn.example/a/photo.JPG", "jpg", "image"),
        ("https://cdn.example/photo.jpeg?sig=abc&exp=1", "jpg", "image"),
        ("http://cdn.example/p.png", "png", "image"),
        ("https://cdn.example/p.webp", "webp", "image"),
        ("https://cdn.example/p.gif", "gif", "image"),
        ("https://cdn.example/v.mp4", "mp4", "video"),
        ("https://cdn.example/v.mov", "mov", "video"),
        ("https://cdn.example/v.m4v", "m4v", "video"),
    ],
)
def test_a_url_with_a_known_extension_is_not_fetched(web, url, ext, kind):
    item = media.item(url)

    assert (item.url, item.path, item.ext, item.kind) == (url, None, ext, kind)
    assert not web.seen


def test_a_heic_url_is_refused_without_fetching(web):
    with pytest.raises(InvalidRequest, match="host a JPEG") as raised:
        media.item("https://cdn.example/p.heic")

    assert raised.value.reason == "heic"
    assert not web.seen


def test_a_url_without_a_known_extension_is_sniffed_from_its_first_64_bytes(web):
    url = "https://cdn.example/media/123"
    web.answers[url] = httpx.Response(206, content=ftyp(b"isom") + b"\x00" * 30)

    item = media.item(url)

    assert (item.ext, item.kind) == ("mp4", "video")
    assert web.seen[0].headers["range"] == "bytes=0-63"


def test_a_host_ignoring_range_is_still_read_only_for_its_head(web):
    url = "https://cdn.example/big"
    web.answers[url] = httpx.Response(200, content=JPEG + b"\x00" * 1_000_000)

    assert media.item(url).ext == "jpg"


def test_unrecognised_bytes_fall_back_to_the_content_type(web):
    url = "https://cdn.example/photo"
    web.answers[url] = httpx.Response(200, content=b"\x00" * 64, headers={"content-type": "image/png; charset=x"})

    assert (media.item(url).ext, media.item(url).kind) == ("png", "image")


def test_a_heic_content_type_is_refused(web):
    url = "https://cdn.example/photo"
    web.answers[url] = httpx.Response(200, content=b"\x00" * 64, headers={"content-type": "image/heic"})

    with pytest.raises(InvalidRequest) as raised:
        media.item(url)

    assert raised.value.reason == "heic"


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, content=b"<html>", headers={"content-type": "text/html"}),
        httpx.Response(404, content=b"not found"),
    ],
    ids=["html", "404"],
)
def test_a_url_that_tells_nothing_is_refused(web, response):
    url = "https://cdn.example/thing"
    web.answers[url] = response

    with pytest.raises(InvalidRequest, match="image or a video"):
        media.item(url)


def test_an_unreachable_url_is_refused(monkeypatch):
    def refuse(request):
        raise httpx.ConnectError("no route")

    monkeypatch.setattr(media, "_client", lambda: httpx.Client(transport=httpx.MockTransport(refuse)))

    with pytest.raises(InvalidRequest, match="Could not read"):
        media.item("https://cdn.example/thing")


@pytest.mark.parametrize("value", ["file:///tmp/a.jpg", "-", "ftp://x/a.jpg"])
def test_only_http_and_https_are_urls(value):
    with pytest.raises(InvalidRequest, match="No file"):
        media.item(value)
