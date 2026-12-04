"""A video's shape (width, height and length as shown) from its MP4/MOV boxes, for a local file or a URL.

The fixtures are real files made by `tests/fixtures/video/make.sh`; ffprobe agrees with every expected shape.
"""

import re
import struct
from pathlib import Path

import httpx
import pytest

from social_kit.core import media
from social_kit.core.media import Shape

FIXTURES = Path(__file__).parent / "fixtures" / "video"


@pytest.mark.parametrize(
    ("name", "shape"),
    [
        ("rotated.mov", Shape(36, 64, 5.0)),
        ("rotated.mp4", Shape(36, 64, 5.0)),
        ("moov-at-end.mp4", Shape(64, 36, 5.0)),
        ("audio-first.mp4", Shape(36, 64, 4.0)),
        ("v1-boxes.mp4", Shape(36, 64, 5.0)),
        ("fragmented.mp4", Shape(36, 64, 6.0)),
        ("fragmented-long.mp4", Shape(36, 64, 95.0)),
        ("fragmented-mehd.mp4", Shape(36, 64, 95.0)),
    ],
)
def test_a_local_videos_shape_is_read_from_its_boxes(name, shape):
    assert media.shape(media.item(str(FIXTURES / name))) == shape


def test_a_video_whose_boxes_dont_hold_together_has_no_shape(tmp_path):
    path = tmp_path / "cut.mp4"
    path.write_bytes((FIXTURES / "rotated.mp4").read_bytes()[:300])

    assert media.shape(media.item(str(path))) is None


def test_a_video_without_a_video_track_has_no_shape(tmp_path):
    data = (FIXTURES / "moov-at-end.mp4").read_bytes()
    path = tmp_path / "sound.mp4"
    path.write_bytes(data.replace(b"vide", b"soun"))

    assert media.shape(media.item(str(path))) is None


def ranged(data: bytes, served: list[int]):
    """A host serving `data` with Range support; `served` gets each response's length."""

    def handle(request: httpx.Request) -> httpx.Response:
        start, end = map(int, re.fullmatch(r"bytes=(\d+)-(\d+)", request.headers["range"]).groups())
        end = min(end, len(data) - 1)
        served.append(end - start + 1)
        headers = {"content-range": f"bytes {start}-{end}/{len(data)}"}
        return httpx.Response(206, content=data[start : end + 1], headers=headers)

    return handle


def padded(name: str, megabytes: int) -> bytes:
    """The fixture with its mdat (which comes before moov) grown by this much."""
    data = (FIXTURES / name).read_bytes()
    at = data.index(b"mdat") - 4
    size = struct.unpack(">I", data[at : at + 4])[0]
    grown = size + megabytes * 1024 * 1024
    return data[:at] + struct.pack(">I", grown) + data[at + 4 : at + size] + bytes(grown - size) + data[at + size :]


def test_a_url_is_read_in_bounded_ranges_head_then_where_moov_sits(monkeypatch):
    data, served = padded("moov-at-end.mp4", 8), []
    monkeypatch.setattr(media, "_client", lambda: httpx.Client(transport=httpx.MockTransport(ranged(data, served))))

    found = media.shape(media.item("https://cdn.example/clip.mp4"))

    assert found == Shape(64, 36, 5.0)
    assert len(served) <= 3
    assert sum(served) < 512 * 1024


@pytest.mark.parametrize(
    "response",
    [httpx.Response(200, content=b"\x00" * 64), httpx.Response(404), httpx.ConnectError("no route")],
    ids=["no-range", "404", "unreachable"],
)
def test_a_url_that_cant_be_read_in_ranges_has_no_shape(monkeypatch, response):
    def handle(request):
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(media, "_client", lambda: httpx.Client(transport=httpx.MockTransport(handle)))

    assert media.shape(media.item("https://cdn.example/clip.mp4")) is None
