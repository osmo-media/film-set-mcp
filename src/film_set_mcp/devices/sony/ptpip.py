"""PTP/IP (CIPA DC-005): the picture transfer protocol over TCP, as Sony cameras speak it on port 15740."""

from __future__ import annotations

import socket
import struct
import uuid

from ..base import DeviceError

PORT = 15740
OK = 0x2001
BUSY = 0x2019

# packet types
_INIT_CMD, _INIT_CMD_ACK, _INIT_EVT, _INIT_EVT_ACK, _INIT_FAIL = 1, 2, 3, 4, 5
_CMD, _RESPONSE, _START_DATA, _DATA, _CANCEL, _END_DATA = 6, 7, 9, 10, 11, 12


class PtpError(DeviceError):
    """The camera could not be reached over PTP/IP, or refused an operation."""


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise PtpError("the camera closed the connection")
        buf += chunk
    return bytes(buf)


def _recv(sock: socket.socket) -> tuple[int, bytes]:
    length, kind = struct.unpack("<II", _recv_exact(sock, 8))
    if not 8 <= length <= 64 * 1024 * 1024:
        raise PtpError(f"bad packet length {length}")
    return kind, _recv_exact(sock, length - 8)


def _send(sock: socket.socket, kind: int, payload: bytes = b"") -> None:
    sock.sendall(struct.pack("<II", len(payload) + 8, kind) + payload)


class PtpIp:
    """One PTP/IP connection: a command channel, an event channel, one operation at a time."""

    def __init__(self, host: str, port: int = PORT, name: str = "Osmo Film Set", timeout: float = 8.0,
                 guid: bytes | None = None):
        self.tid = 0
        self.cmd = self.evt = None
        try:
            self.cmd = socket.create_connection((host, port), timeout=timeout)
            _send(self.cmd, _INIT_CMD, (guid or uuid.uuid4().bytes) + (name + "\0").encode("utf-16-le")
                  + struct.pack("<I", 0x00010000))
            kind, body = _recv(self.cmd)
            if kind == _INIT_FAIL:
                reason = struct.unpack("<I", body[:4])[0] if len(body) >= 4 else None
                raise PtpError(f"the camera refused the connection (reason {reason}). "
                               "With Access Authen. off it must be paired first.")
            if kind != _INIT_CMD_ACK:
                raise PtpError(f"unexpected answer to the connection request (packet {kind})")
            conn = struct.unpack("<I", body[:4])[0]
            self.camera_name = body[20:-4].decode("utf-16-le", "replace").rstrip("\0")
            self.evt = socket.create_connection((host, port), timeout=timeout)
            _send(self.evt, _INIT_EVT, struct.pack("<I", conn))
            kind, _ = _recv(self.evt)
            if kind != _INIT_EVT_ACK:
                raise PtpError("the camera refused the event channel")
        except OSError as err:
            self.close()
            raise PtpError(f"cannot reach the camera at {host}:{port}: {err}") from None
        except PtpError:
            self.close()
            raise

    def op(self, code: int, *params: int, data: bytes | None = None) -> tuple[int, list[int], bytes]:
        """Run one operation. Returns (response code, response parameters, data the camera sent)."""
        self.tid += 1
        try:
            _send(self.cmd, _CMD, struct.pack("<IHI", 2 if data is not None else 1, code, self.tid)
                  + b"".join(struct.pack("<I", p & 0xFFFFFFFF) for p in params))
            if data is not None:
                _send(self.cmd, _START_DATA, struct.pack("<IQ", self.tid, len(data)))
                _send(self.cmd, _END_DATA, struct.pack("<I", self.tid) + data)
            got = bytearray()
            while True:
                kind, body = _recv(self.cmd)
                if kind == _START_DATA:
                    continue
                if kind in (_DATA, _END_DATA):
                    got += body[4:]
                    continue
                if kind == _RESPONSE:
                    rc = struct.unpack("<H", body[:2])[0]
                    rest = body[6:]
                    return rc, [struct.unpack_from("<I", rest, i)[0] for i in range(0, len(rest) - 3, 4)], bytes(got)
                raise PtpError(f"unexpected packet {kind} during operation {code:#06x}")
        except OSError as err:
            raise PtpError(f"lost the camera during operation {code:#06x}: {err}") from None

    def close(self) -> None:
        for s in (self.evt, self.cmd):
            if s is not None:
                try:
                    s.close()
                except OSError:
                    pass
        self.cmd = self.evt = None
