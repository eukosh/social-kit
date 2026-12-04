"""The MEDIA slot: each item is a URL when it starts with http:// or https://, else a local path.

Items are known as an image or a video before any Meta call: files by magic bytes, URLs by extension,
else their first 64 bytes, else their Content-Type. A video's shape comes from its boxes (`shape`).
"""

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import httpx

from ..errors import InvalidRequest
from . import boxes, sniff
from .boxes import Shape as Shape

_TIMEOUT_SECONDS = 15
WINDOW = 64 * 1024
"""The least a URL's Range read asks for, so box headers next to each other come in one read."""
MAX_READS = 8
MAX_BOX = 16 * 1024 * 1024
"""The largest box a URL's probe reads; a longer moov (hours of video) is left unread."""


@dataclass(frozen=True)
class Media:
    given: str
    kind: Literal["image", "video"]
    ext: str
    """The format, as its usual extension: jpg, png, webp, gif, mp4, mov or m4v."""
    url: str | None = None
    path: Path | None = None

    @property
    def content_type(self) -> str:
        return sniff.MIME_TYPES[self.ext]


def items(values: list[str]) -> list[Media]:
    """Every path is checked before any URL is read."""
    for value in values:
        if not is_url(value):
            _path(value)
    return [item(value) for value in values]


def item(value: str) -> Media:
    if is_url(value):
        ext = _url_format(value)
        return Media(value, sniff.kind(ext), ext, url=value)  # type: ignore[arg-type]
    path = _path(value)
    with path.open("rb") as file:
        found = sniff.head(file.read(sniff.HEAD))
    ext = _known(found, value, local=True)
    return Media(value, sniff.kind(ext), ext, path=path)  # type: ignore[arg-type]


def shape(item: Media) -> Shape | None:
    """A video's width, height and length as shown, from its MP4/MOV boxes; None when they can't be read.

    A URL is read in a few bounded Range requests: its head, then wherever moov sits.
    """
    try:
        if item.path:
            with item.path.open("rb") as file:

                def read(offset: int, length: int) -> bytes:
                    file.seek(offset)
                    return file.read(length)

                return boxes.shape(read, item.path.stat().st_size)
        assert item.url is not None
        with _client() as client:
            ranges = _Ranges(client, item.url)
            return boxes.shape(ranges.read, ranges.size)
    except (boxes.Unreadable, httpx.HTTPError, OSError):
        return None


class _Ranges:
    """A URL read in bounded Range requests, the last window kept."""

    def __init__(self, client: httpx.Client, url: str) -> None:
        self.client, self.url = client, url
        self.reads = 0
        self.window = (0, b"")
        self.size: int | None = None
        self._fetch(0, WINDOW)

    def read(self, offset: int, length: int) -> bytes:
        start, data = self.window
        if not (start <= offset and offset + length <= start + len(data)):
            if self.size is not None and offset >= self.size:
                return b""
            self._fetch(offset, max(length, WINDOW))
            start, data = self.window
        return data[offset - start : offset - start + length]

    def _fetch(self, offset: int, length: int) -> None:
        if length > MAX_BOX or self.reads >= MAX_READS:
            raise boxes.Unreadable("past the read bounds")
        self.reads += 1
        end = offset + length - 1 if self.size is None else min(offset + length, self.size) - 1
        with self.client.stream("GET", self.url, headers={"Range": f"bytes={offset}-{end}"}) as response:
            found = re.fullmatch(r"bytes (\d+)-\d+/(\d+|\*)", response.headers.get("content-range", ""))
            if response.status_code != 206 or not found or int(found[1]) != offset:
                raise boxes.Unreadable("no Range support")
            self.size = None if found[2] == "*" else int(found[2])
            data = bytearray()
            for chunk in response.iter_bytes():
                data += chunk
                if len(data) > length:
                    raise boxes.Unreadable("more than asked for")
        self.window = (offset, bytes(data))


def is_url(value: str) -> bool:
    return value.lower().startswith(("http://", "https://"))


def _path(value: str) -> Path:
    path = Path(value).expanduser()
    if not path.exists():
        raise InvalidRequest(f"No file at {value}. Give a local path, or a URL starting with http:// or https://.")
    if not path.is_file():
        raise InvalidRequest(f"{value} is not a regular file. Give a photo or video file, or its URL.")
    return path


def _url_format(url: str) -> str:
    if found := sniff.extension(urlsplit(url).path):
        return _known(found, url, local=False)
    try:
        with _client() as client, client.stream("GET", url, headers={"Range": f"bytes=0-{sniff.HEAD - 1}"}) as response:
            data = b""
            if response.is_success:
                # A host that ignores Range sends the whole file; stop after the head.
                for chunk in response.iter_bytes():
                    data += chunk
                    if len(data) >= sniff.HEAD:
                        break
            found = sniff.head(data) or (sniff.content_type(response.headers.get("content-type")) if data else None)
    except httpx.HTTPError as e:
        raise InvalidRequest(
            f"Could not read {url} to tell whether it is an image or a video ({type(e).__name__}). "
            "Check it is public, or give a URL ending in its extension (.jpg, .mp4…)."
        ) from e
    return _known(found, url, local=False)


def _known(found: str | None, given: str, *, local: bool) -> str:
    if found == sniff.HEIC:
        raise InvalidRequest(f"{given} is HEIC. {sniff.heic_hint(local)}", reason="heic")
    if found is None:
        how = (
            "" if local else " Give a URL ending in its extension (.jpg, .png, .mp4…) or one serving its Content-Type."
        )
        raise InvalidRequest(
            f"{given} is neither a known image (JPEG, PNG, WebP, GIF) nor a video (MP4, MOV) file, "
            f"so skit can't tell whether it is an image or a video.{how}"
        )
    return found


def _client() -> httpx.Client:
    return httpx.Client(timeout=_TIMEOUT_SECONDS, follow_redirects=True)
