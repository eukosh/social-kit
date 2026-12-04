"""Rewrite a file's mvhd and tkhd boxes from version 0 to version 1 (64-bit times). moov must follow mdat."""

import struct
import sys
from pathlib import Path

CONTAINERS = {b"moov", b"trak"}


def boxes(data):
    o = 0
    while o < len(data):
        size, kind = struct.unpack(">I4s", data[o : o + 8])
        yield kind, data[o + 8 : o + size]
        o += size


def box(kind, body):
    return struct.pack(">I4s", len(body) + 8, kind) + body


def mvhd(body):
    assert body[0] == 0
    created, modified, scale, duration = struct.unpack(">IIII", body[4:20])
    return b"\x01" + body[1:4] + struct.pack(">QQIQ", created, modified, scale, duration) + body[20:]


def tkhd(body):
    assert body[0] == 0
    created, modified, track, reserved, duration = struct.unpack(">IIIII", body[4:24])
    return b"\x01" + body[1:4] + struct.pack(">QQIIQ", created, modified, track, reserved, duration) + body[24:]


def rewrite(data):
    out = b""
    for kind, body in boxes(data):
        if kind in CONTAINERS:
            body = rewrite(body)
        elif kind == b"mvhd":
            body = mvhd(body)
        elif kind == b"tkhd":
            body = tkhd(body)
        out += box(kind, body)
    return out


source, target = sys.argv[1:]
data = Path(source).read_bytes()
Path(target).write_bytes(rewrite(data))
