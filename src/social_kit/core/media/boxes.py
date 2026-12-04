"""A video's shape from its MP4/MOV (ISO base media) boxes: the `vide` track's size as shown and the length.

Only the boxes that hold the answer are read: the top-level box headers, `moov`, and for a fragmented
file without `mehd`, each `moof`.
"""

import struct
from collections.abc import Callable, Iterator
from dataclasses import dataclass

Read = Callable[[int, int], bytes]
"""Reads up to `length` bytes at `offset`; fewer only at the end of the file."""


class Unreadable(Exception):
    """The boxes don't hold together, or reading them would go past the bounds."""


@dataclass(frozen=True)
class Shape:
    width: int
    height: int
    seconds: float


@dataclass
class _Track:
    id: int = 0
    handler: bytes = b""
    width: int = 0
    height: int = 0
    turned: bool = False
    timescale: int = 0
    duration: int = 0


def shape(read: Read, size: int | None) -> Shape:
    """`size` is the file's length when known."""
    moov, moofs = None, []
    for kind, start, end in _top(read, size):
        if kind == b"moov":
            moov = _body(read, start, end)
            if b"mvex" not in _kinds(moov) or b"mehd" in _nested(moov, b"mvex"):
                break
        elif kind == b"moof":
            moofs.append(_body(read, start, end))
    if moov is None:
        raise Unreadable("no moov box")
    return _shape(moov, moofs)


def _shape(moov: bytes, moofs: list[bytes]) -> Shape:
    boxes = dict(_children(moov))
    mvhd = boxes.get(b"mvhd") or _missing("mvhd")
    timescale, duration = _times(mvhd)
    video = next((track for track in map(_track, _all(moov, b"trak")) if track.handler == b"vide"), None)
    if video is None or not video.width or not video.height:
        raise Unreadable("no video track")
    if b"mvex" in boxes:
        mvex = dict(_children(boxes[b"mvex"]))
        if b"mehd" in mvex:
            mehd = mvex[b"mehd"]
            duration = _uint(mehd, 4, 8 if mehd[0] == 1 else 4)
        else:
            defaults = {_uint(trex, 4, 4): _uint(trex, 12, 4) for trex in _all(boxes[b"mvex"], b"trex")}
            ticks = video.duration + sum(_fragment(moof, video.id, defaults.get(video.id, 0)) for moof in moofs)
            timescale, duration = video.timescale, ticks
    if not timescale or not duration:
        raise Unreadable("no length")
    width, height = (video.height, video.width) if video.turned else (video.width, video.height)
    return Shape(width, height, round(duration / timescale, 3))


def _track(trak: bytes) -> _Track:
    track = _Track()
    boxes = dict(_children(trak))
    if tkhd := boxes.get(b"tkhd"):
        v1 = tkhd[0] == 1
        track.id = _uint(tkhd, 20 if v1 else 12, 4)
        matrix = 52 if v1 else 40
        a, b = struct.unpack(">ii", tkhd[matrix : matrix + 8])
        # A 90 or 270 degree turn puts the matrix's weight off the diagonal.
        track.turned = abs(b) > abs(a)
        track.width = _uint(tkhd, matrix + 36, 4) >> 16
        track.height = _uint(tkhd, matrix + 40, 4) >> 16
    mdia = dict(_children(boxes.get(b"mdia", b"")))
    if hdlr := mdia.get(b"hdlr"):
        track.handler = hdlr[8:12]
    if mdhd := mdia.get(b"mdhd"):
        track.timescale, track.duration = _times(mdhd)
    return track


def _fragment(moof: bytes, track: int, default: int) -> int:
    """The ticks of `track` this fragment holds."""
    total = 0
    for traf in _all(moof, b"traf"):
        boxes = dict(_children(traf))
        tfhd = boxes.get(b"tfhd") or _missing("tfhd")
        if _uint(tfhd, 4, 4) != track:
            continue
        flags = _uint(tfhd, 0, 4) & 0xFFFFFF
        at = 8 + (8 if flags & 0x01 else 0) + (4 if flags & 0x02 else 0)
        each = _uint(tfhd, at, 4) if flags & 0x08 else default
        for trun in _all(traf, b"trun"):
            flags = _uint(trun, 0, 4) & 0xFFFFFF
            count = _uint(trun, 4, 4)
            if not flags & 0x100:
                total += count * each
                continue
            at = 8 + (4 if flags & 0x01 else 0) + (4 if flags & 0x04 else 0)
            step = 4 * (flags & 0xF00).bit_count()
            total += sum(_uint(trun, at + n * step, 4) for n in range(count))
    return total


def _times(header: bytes) -> tuple[int, int]:
    """Timescale and duration of an mvhd or mdhd box."""
    if header[0] == 1:
        return _uint(header, 20, 4), _uint(header, 24, 8)
    return _uint(header, 12, 4), _uint(header, 16, 4)


def _top(read: Read, size: int | None) -> Iterator[tuple[bytes, int, int]]:
    """Each top-level box: its type and where its body starts and ends."""
    offset = 0
    while size is None or offset + 8 <= size:
        head = read(offset, 16)
        if len(head) < 8:
            return
        length, kind = struct.unpack(">I4s", head[:8])
        start = offset + 8
        if length == 1:
            if len(head) < 16:
                raise Unreadable("cut box header")
            length, start = struct.unpack(">Q", head[8:16])[0], offset + 16
        elif length == 0:
            if size is None:
                return
            length = size - offset
        if length < start - offset or (size is not None and offset + length > size):
            raise Unreadable("bad box size")
        yield kind, start, offset + length
        offset += length


def _body(read: Read, start: int, end: int) -> bytes:
    data = read(start, end - start)
    if len(data) < end - start:
        raise Unreadable("cut box")
    return data


def _children(data: bytes) -> Iterator[tuple[bytes, bytes]]:
    offset = 0
    while offset + 8 <= len(data):
        length, kind = struct.unpack(">I4s", data[offset : offset + 8])
        start = offset + 8
        if length == 1:
            length, start = _uint(data, offset + 8, 8), offset + 16
        elif length == 0:
            length = len(data) - offset
        if length < start - offset or offset + length > len(data):
            raise Unreadable("bad box size")
        yield kind, data[start : offset + length]
        offset += length


def _kinds(data: bytes) -> set[bytes]:
    return {kind for kind, _ in _children(data)}


def _all(data: bytes, kind: bytes) -> list[bytes]:
    return [body for found, body in _children(data) if found == kind]


def _nested(data: bytes, kind: bytes) -> set[bytes]:
    return {inner for body in _all(data, kind) for inner in _kinds(body)}


def _uint(data: bytes, offset: int, size: int) -> int:
    if offset + size > len(data):
        raise Unreadable("cut box")
    return int.from_bytes(data[offset : offset + size])


def _missing(kind: str) -> bytes:
    raise Unreadable(f"no {kind} box")
