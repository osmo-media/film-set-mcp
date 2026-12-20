"""What is on the card: Sony's contents list (operation 0x923C) and its layout.

The reply has a 0x90 byte header, a count, then one entry per content. A
content is one shot: a movie clip, or a still with its RAW and JPEG together.
Each content lists its files with path, format and size.
"""

from __future__ import annotations

import struct
from datetime import datetime, timezone

HEADER = 0x90
KINDS = {1: "still", 4: "clip"}
FORMATS = {0x3801: "JPEG", 0xB101: "RAW", 0xB110: "HEIF", 0xB982: "MP4", 0xBA82: "XML"}


class _Reader:
    def __init__(self, data: bytes, pos: int = 0):
        self.data, self.pos = data, pos

    def take(self, fmt: str):
        values = struct.unpack_from(fmt, self.data, self.pos)
        self.pos += struct.calcsize(fmt)
        return values if len(values) > 1 else values[0]

    def raw(self, n: int) -> bytes:
        if self.pos + n > len(self.data):
            raise struct.error("past the end")
        out = self.data[self.pos:self.pos + n]
        self.pos += n
        return out


def _when(ms: int):
    """The camera's wall-clock time, which it sends as if it were UTC."""
    try:
        return datetime.fromtimestamp(ms / 1000, timezone.utc).strftime("%Y-%m-%d %H:%M:%S") if ms else None
    except (OverflowError, OSError, ValueError):
        return None


def parse_contents(data: bytes) -> list[dict]:
    """Contents in the order the camera sent them. Stops at the first entry it cannot read."""
    out: list[dict] = []
    if len(data) < HEADER + 4:
        return out
    r = _Reader(data, HEADER)
    count = r.take("<I")
    for _ in range(count):
        try:
            kind, content_id, _dir, _num, _gtype, _gid, _rep = r.take("<7I")
            created_utc, _mod_utc, created_local, _mod_local = r.take("<4Q")
            _rating, protected, _dummy = r.take("<iII")
            r.raw(r.take("<I"))                                 # shot marks
            files = []
            for _ in range(r.take("<I")):
                file_id = r.take("<H")
                r.raw(2)
                path = r.raw(r.take("<I")).split(b"\0")[0].decode("utf-8", "replace")
                fmt, size = r.take("<IQ")
                r.raw(32)                                       # UMID
                f = {"file_id": file_id, "path": path, "name": path.rsplit("/", 1)[-1],
                     "format": FORMATS.get(fmt, f"{fmt:#06x}"), "size": size}
                if r.take("<I"):
                    f["width"], f["height"] = r.take("<II")
                if r.take("<I"):
                    video = r.take("<19I")
                    # Seen on an FX3 UHD clip: 3840 and 2160 sit at positions 5 and 6. The rest is not decoded.
                    if 0 < video[5] <= 16384 and 0 < video[6] <= 16384:
                        f["width"], f["height"] = video[5], video[6]
                if r.take("<I"):
                    r.raw(4 * 4)
                files.append(f)
        except struct.error:
            break
        out.append({"kind": KINDS.get(kind, str(kind)), "content_id": content_id, "created_ms": created_utc,
                    "date": _when(created_local), "protected": bool(protected), "files": files})
    return out
