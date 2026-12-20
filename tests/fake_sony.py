"""A stand-in for a Sony camera's PTP/IP port, with made-up values. It speaks just enough of the
protocol for the driver: connect, handshake, list properties, set one, press the movie button."""

from __future__ import annotations

import socket
import struct
import threading

from film_set_mcp.devices.sony import props

OK, BUSY, NOT_SUPPORTED = 0x2001, 0x2019, 0x2005
U8, U16, U32 = 2, 4, 6


def _recv_exact(s, n):
    buf = b""
    while len(buf) < n:
        chunk = s.recv(n - len(buf))
        if not chunk:
            raise ConnectionError
        buf += chunk
    return buf


def _recv(s):
    length, kind = struct.unpack("<II", _recv_exact(s, 8))
    return kind, _recv_exact(s, length - 8)


def _send(s, kind, payload=b""):
    s.sendall(struct.pack("<II", len(payload) + 8, kind) + payload)


class FakeSony:
    def __init__(self):
        self.version = 300
        self.busy_first = 2                 # answer "busy" this many times to the version question
        self.ignore_movie_button = False
        self.refuse_init = False
        self.sets: list[tuple[int, int]] = []
        self.presses: list[int] = []
        # code -> [type, writable, enabled, value, choices]
        self.props = {
            0xD21E: [U32, 1, 1, 800, [0xFFFFFF, 100, 400, 800, 1600, 12800]],
            0xD20D: [U32, 1, 1, (1 << 16) | 50, [(1 << 16) | 25, (1 << 16) | 50, (1 << 16) | 100, (25 << 16) | 10]],
            0xD20F: [U16, 1, 1, 5600, None],
            0x5005: [U16, 1, 1, 0x8012, [2, 0x8012]],
            0x5007: [U16, 1, 1, 280, [200, 280, 400]],
            0xD218: [1, 0, 1, 64, None],
            0xD21D: [U8, 0, 1, 0, [0, 1]],
            0xD248: [U8, 0, 2, 1, None],
            0xD256: [U8, 0, 0, 2, None],
            0xD24A: [U32, 0, 2, 3737, None],
        }
        self.srv = socket.socket()
        self.srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(8)
        self.port = self.srv.getsockname()[1]
        self.running = True
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self):
        self.running = False
        try:
            self.srv.close()
        except OSError:
            pass

    def _accept(self):
        while self.running:
            try:
                conn, _ = self.srv.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _all_props(self) -> bytes:
        out = struct.pack("<Q", len(self.props))
        for code, (dtype, writable, enabled, value, choices) in self.props.items():
            out += struct.pack("<HHBB", code, dtype, writable, enabled)
            out += props.pack_value(dtype, value) * 2
            if choices is None and code == 0xD20F:
                out += bytes([1]) + b"".join(props.pack_value(dtype, v) for v in (2500, 9900, 100))
            elif choices is None:
                out += bytes([0])
            else:
                lists = 2 if self.version >= 300 else 1
                out += bytes([2])
                for _ in range(lists):
                    out += struct.pack("<H", len(choices)) + b"".join(props.pack_value(dtype, v) for v in choices)
        return out

    def _serve(self, conn):
        try:
            kind, body = _recv(conn)
            if kind == 3:                                   # event channel
                _send(conn, 4)
                conn.recv(1)
                return
            if kind != 1:
                return
            if self.refuse_init:
                _send(conn, 5, struct.pack("<I", 1))
                return
            _send(conn, 2, struct.pack("<I", 7) + b"\0" * 16 + "FAKE-CAM\0".encode("utf-16-le") + struct.pack("<I", 0x10000))
            busy_left = self.busy_first
            while True:
                kind, body = _recv(conn)
                if kind != 6:
                    continue
                phase, code, tid = struct.unpack("<IHI", body[:10])
                params = [struct.unpack_from("<I", body, i)[0] for i in range(10, len(body) - 3, 4)]
                data = b""
                if phase == 2:
                    _recv(conn)                             # start data
                    _, chunk = _recv(conn)                  # end data
                    data = chunk[4:]
                reply, rc = None, OK
                if code == 0x9202:
                    if busy_left > 0:
                        busy_left -= 1
                        rc = BUSY
                    elif params[0] != self.version:
                        rc = NOT_SUPPORTED
                    else:
                        reply = b"\0" * 12
                elif code == 0x9209:
                    reply = self._all_props()
                elif code == 0x9205:
                    entry = self.props[params[0]]
                    value = struct.unpack(props._FMT[entry[0]], data)[0]
                    self.sets.append((params[0], value))
                    entry[3] = value
                elif code == 0x9207:
                    press = struct.unpack("<H", data)[0]
                    self.presses.append(press)
                    if params[0] == 0xD2C8 and press == 2 and not self.ignore_movie_button:
                        self.props[0xD21D][3] ^= 1
                elif code not in (0x1002, 0x1003, 0x9201):
                    rc = NOT_SUPPORTED
                if reply is not None:
                    _send(conn, 9, struct.pack("<IQ", tid, len(reply)))
                    _send(conn, 12, struct.pack("<I", tid) + reply)
                _send(conn, 7, struct.pack("<HI", rc, tid))
        except (ConnectionError, OSError, struct.error):
            pass
        finally:
            conn.close()
