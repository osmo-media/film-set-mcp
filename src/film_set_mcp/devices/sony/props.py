"""Sony's property list: every setting the camera exposes, with its current value and allowed values.

One reply (operation 0x9209) carries all of them. After an 8 byte header each
entry is: code, data type, settable flag, enabled flag, default value, current
value, then a form: none, a range (min, max, step) or a list. Protocol version
300 sends two lists (values that can be set, values that can show up); version
200 sends one.
"""

from __future__ import annotations

import struct

_FMT = {1: "<b", 2: "<B", 3: "<h", 4: "<H", 5: "<i", 6: "<I", 7: "<q", 8: "<Q"}
STRING = 0xFFFF


def pack_value(dtype: int, value) -> bytes:
    if dtype == STRING:
        text = str(value) + "\0"
        return bytes([len(text)]) + text.encode("utf-16-le")
    if dtype not in _FMT:
        raise ValueError(f"cannot pack data type {dtype:#06x}")
    return struct.pack(_FMT[dtype], int(value))


def _read(buf: bytes, off: int, dtype: int):
    if dtype == STRING:
        n = buf[off]
        return buf[off + 1:off + 1 + 2 * n].decode("utf-16-le", "replace").rstrip("\0"), off + 1 + 2 * n
    if dtype & 0x4000:                                  # array: count, then elements
        base = dtype & ~0x4000
        count = struct.unpack_from("<I", buf, off)[0]
        off += 4
        items = []
        for _ in range(count):
            v, off = _read(buf, off, base)
            items.append(v)
        return items, off
    if dtype in (9, 10):                                # 128 bit
        return int.from_bytes(buf[off:off + 16], "little", signed=dtype == 9), off + 16
    fmt = _FMT.get(dtype)
    if fmt is None:
        raise ValueError(f"unknown data type {dtype:#06x}")
    return struct.unpack_from(fmt, buf, off)[0], off + struct.calcsize(fmt)


def parse_all(data: bytes, version: int = 300) -> dict[int, dict]:
    """code -> {type, writable, enabled, value, default, choices | (min, max, step)}.

    Stops quietly at the first entry it cannot read and returns what came before it.
    """
    out: dict[int, dict] = {}
    off = 8
    while off + 6 <= len(data):
        try:
            code, dtype, getset, enabled = struct.unpack_from("<HHBB", data, off)
            pos = off + 6
            default, pos = _read(data, pos, dtype)
            value, pos = _read(data, pos, dtype)
            form = data[pos]
            pos += 1
            entry = {"type": dtype, "writable": getset == 1, "enabled": enabled, "value": value, "default": default}
            if form == 1:
                lo, pos = _read(data, pos, dtype)
                hi, pos = _read(data, pos, dtype)
                step, pos = _read(data, pos, dtype)
                entry["range"] = (lo, hi, step)
            elif form == 2:
                lists = []
                for _ in range(2 if version >= 300 else 1):
                    count = struct.unpack_from("<H", data, pos)[0]
                    pos += 2
                    items = []
                    for _ in range(count):
                        v, pos = _read(data, pos, dtype)
                        items.append(v)
                    lists.append(items)
                entry["choices"] = lists[0]
                if len(lists) > 1:
                    entry["shown"] = lists[1]
            elif form != 0:
                break
        except (struct.error, IndexError, ValueError):
            break
        out[code] = entry
        off = pos
    return out
