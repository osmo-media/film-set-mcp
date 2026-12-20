"""Client for RCP2, the control protocol of RED's KOMODO and DSMC3 cameras.

RCP2 is JSON over a WebSocket on port 9998, with no password. RED documents it
(red.com/developers). The camera also describes itself: it lists the parameters
it supports and, for each one, sends its value, its display text and its limits.
This client leans on that, so nothing here is a copy of RED's tables.

Each call opens a connection, does its work and closes it. A camera accepts
only a handful of connections at once, and a short one cannot go stale.
"""

from __future__ import annotations

import json
import time
from contextlib import contextmanager

from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from ..base import DeviceError

PORT = 9998
_HELLO = {"type": "rcp_config", "strings_decoded": 1, "json_minified": 1, "include_cacheable_flags": 0,
          "encoding_type": "legacy", "client": {"name": "Osmo Film Set MCP", "version": "0.1"}}


class Rcp2Error(DeviceError):
    pass


class Rcp2:
    def __init__(self, host: str, port: int = PORT, timeout: float = 4.0):
        self.host, self.port, self.timeout = host, port, timeout
        self.url = f"ws://{host}:{port}"

    @contextmanager
    def _session(self):
        try:
            with connect(self.url, open_timeout=self.timeout, max_size=None) as ws:
                ws.send(json.dumps(_HELLO))
                yield ws
        except (OSError, WebSocketException, TimeoutError) as e:
            raise Rcp2Error(f"cannot talk to the camera at {self.url}: {e}") from e

    @staticmethod
    def _merge(into: dict, msg: dict) -> None:
        """Fold one message about a parameter into what is known about it."""
        kind = msg.get("type", "")
        if isinstance(msg.get("cur"), dict) and "val" in msg["cur"]:
            into["raw"] = msg["cur"]["val"]
        if isinstance(msg.get("display"), dict):
            into["text"] = msg["display"].get("str")
            into["status"] = msg["display"].get("status")
        info = msg.get("edit_info") if isinstance(msg.get("edit_info"), dict) else (msg if kind.endswith("edit_info") else None)
        if info:
            for k in ("min", "max", "divider", "step", "min_len", "max_len", "allowed_characters"):
                if k in info:
                    into[k] = info[k]
        if kind == "rcp_cur_list" and isinstance(msg.get("list"), dict):
            into["choices"] = [{"raw": d.get("num"), "text": d.get("str")} for d in msg["list"].get("data", [])]
        if kind == "rcp_cur_cam_info":
            into["info"] = {k: v for k, v in msg.items() if k not in ("type", "id", "supported_objects")}

    def get(self, ids: list[str]) -> dict[str, dict]:
        """Ask for several parameters. Each answer has raw, text and, where the camera gives them, limits."""
        out: dict[str, dict] = {i: {} for i in ids}
        with self._session() as ws:
            for i in ids:
                ws.send(json.dumps({"type": "rcp_get", "id": i}))
            deadline, last = time.time() + self.timeout, time.time()
            while time.time() < deadline:
                try:
                    msg = json.loads(ws.recv(timeout=0.25))
                except TimeoutError:
                    # Quiet for a moment: done once everything asked for has answered, or after a longer silence.
                    if all(out.values()) or time.time() - last > 1.0:
                        break
                    continue
                if msg.get("id") in out:
                    self._merge(out[msg["id"]], msg)
                    last = time.time()
        return out

    def set(self, ident: str, value) -> None:
        """Send a new value. The reply does not prove it took, so callers read it back."""
        with self._session() as ws:
            ws.send(json.dumps({"type": "rcp_set", "id": ident, "value": value}))
            try:
                ws.recv(timeout=0.3)            # let the camera take it before the connection closes
            except TimeoutError:
                pass

    def parameters(self) -> list[str]:
        """Every parameter name this camera supports, without the RCP_PARAM_ prefix."""
        with self._session() as ws:
            ws.send(json.dumps({"type": "rcp_get_parameters"}))
            deadline = time.time() + self.timeout
            while time.time() < deadline:
                try:
                    msg = json.loads(ws.recv(timeout=0.5))
                except TimeoutError:
                    continue
                if msg.get("type") == "rcp_cur_parameters":
                    return [p.removeprefix("RCP_PARAM_") for p in msg.get("parameters", [])]
        raise Rcp2Error("the camera did not list its parameters")

    def clip_list(self) -> list[dict]:
        """The clips on the media, as the camera lists them."""
        with self._session() as ws:
            ws.send(json.dumps({"type": "rcp_get_clip_list"}))
            deadline = time.time() + max(self.timeout, 8.0)
            while time.time() < deadline:
                try:
                    msg = json.loads(ws.recv(timeout=0.5))
                except TimeoutError:
                    continue
                if msg.get("type") == "rcp_cur_clip_list":
                    if msg.get("clip_list_status") == 0:      # still loading, another message follows
                        continue
                    return msg.get("clip_list") or []
        raise Rcp2Error("the camera did not send its clip list")
