"""Give a fragmented file an mehd box (fragment_duration from mvhd's timescale), keeping every offset:
the udta box after mvex shrinks into a free box by the 16 bytes mehd takes."""

import struct
import sys
from pathlib import Path

source, target, seconds = sys.argv[1], sys.argv[2], float(sys.argv[3])
data = bytearray(Path(source).read_bytes())
moov = data.index(b"moov") - 4
mvhd = data.index(b"mvhd", moov) - 4
scale = struct.unpack(">I", data[mvhd + 20 : mvhd + 24])[0]
mvex = data.index(b"mvex", moov) - 4
mvex_size = struct.unpack(">I", data[mvex : mvex + 4])[0]
udta = mvex + mvex_size
assert data[udta + 4 : udta + 8] == b"udta"
udta_size = struct.unpack(">I", data[udta : udta + 4])[0]
mehd = struct.pack(">I4sII", 16, b"mehd", 0, round(seconds * scale))
new_mvex = struct.pack(">I4s", mvex_size + 16, b"mvex") + mehd + bytes(data[mvex + 8 : udta])
free = struct.pack(">I4s", udta_size - 16, b"free") + bytes(udta_size - 24)
data[mvex : udta + udta_size] = new_mvex + free
Path(target).write_bytes(bytes(data))
