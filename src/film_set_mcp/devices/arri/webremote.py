"""Client for the Web Remote built into the ARRI AMIRA and ALEXA Mini.

The camera serves a browser app on port 80. That app talks to the camera with
four plain HTTP calls, and this client makes the same calls:

  GET  /all.cgi            every variable: {"id": n, "variables": {name: {...}}}
  GET  /update.cgi?id=n    only what changed since the last call
  POST /set.cgi            {"Name": value}            -> {"result": 1} on success
  POST /call.cgi           {"command": id, "set": {}} -> {"result": n}

Enum variables travel as an index into a table. The tables, and the id each
command button sends, live in the app the camera serves, so the driver reads
them from the camera on first contact (see model.py and docs/arri-web-remote.md).

No password is involved: anyone who can reach the camera can make these calls.
"""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from ..base import DeviceError
from . import model as _model

_PRIMITIVES = {"Integer", "Long", "Float", "Bool", "String"}


class WebRemoteError(DeviceError):
    pass


class ArriWebRemote:
    def __init__(self, host: str, port: int = 80, timeout: float = 5.0, min_write_interval: float = 0.3):
        self.base = f"http://{host}:{port}"
        self.timeout = timeout
        # A real AMIRA hit with about eight changes a second (frame rate among them) dropped
        # out of standby and sat idle with a timecode message. So writes are spaced out.
        self.min_write_interval = min_write_interval
        self._last_write = 0.0
        self.var_types: dict[str, str] = {}
        self.enums: dict[str, list] = {}
        self.structs: dict[str, list] = {}
        self.commands: dict[str, list] = {}
        self._learned = False
        self._vars: dict[str, dict] = {}
        self._id = None
        self._full_at = 0.0
        self._lock = threading.Lock()

    # transport

    def _request(self, path: str, body: dict | None = None) -> dict:
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json;charset=utf-8"} if data else {}
        req = urllib.request.Request(self.base + path, data=data, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                raw = r.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError) as e:
            raise WebRemoteError(f"camera at {self.base} did not answer {path}: {e}") from e
        try:
            return json.loads(raw)
        except json.JSONDecodeError as e:
            raise WebRemoteError(f"camera sent something that is not JSON for {path}: {raw[:120]!r}") from e

    # reading

    def _learn(self) -> None:
        """Read this camera's variable types, value tables and command ids from its own app."""
        try:
            data = _model.learn(self.base, timeout=max(self.timeout, 20.0))
        except (OSError, ValueError) as e:
            raise WebRemoteError(f"could not read the Web Remote app from {self.base}: {e}") from e
        self.var_types, self.enums = data["variables"], data["types"]
        self.structs, self.commands = data["structs"], data["commands"]
        self._learned = True

    def refresh(self, full: bool = False) -> None:
        """Bring the local copy up to date. Cheap: one small request most of the time."""
        with self._lock:
            if not self._learned:
                self._learn()
            stale = time.time() - self._full_at > 60
            if not (full or self._id is None or stale):
                data = self._request("/update.cgi?" + urllib.parse.urlencode({"id": self._id}))
                changed = data.get("variables")
                if isinstance(changed, dict):
                    self._vars.update(changed)
                    self._id = data.get("id", self._id)
                    return
                # "Invalid id" or anything unexpected: fall through to a full read
            data = self._request("/all.cgi")
            if not isinstance(data.get("variables"), dict):
                raise WebRemoteError(f"unexpected reply from /all.cgi: {str(data)[:120]}")
            self._vars = data["variables"]
            self._id = data.get("id")
            self._full_at = time.time()

    def names(self) -> list[str]:
        return sorted(self._vars)

    def entry(self, name: str) -> dict | None:
        return self._vars.get(name)

    def readonly(self, name: str) -> bool:
        e = self._vars.get(name)
        return True if e is None else bool(e.get("readonly", 1))

    def limits(self, name: str) -> tuple:
        e = self._vars.get(name) or {}
        return e.get("min"), e.get("max")

    def options(self, name: str) -> list | None:
        """Allowed labels for an enum variable, trimmed to what this camera reports."""
        table = self.enums.get(self.var_types.get(name, ""))
        if not isinstance(table, list):
            return None
        lo, hi = self.limits(name)
        if isinstance(lo, int) and isinstance(hi, int):
            return table[lo : hi + 1]
        return list(table)

    def value(self, name: str, default=None):
        """A variable in readable form: enum indexes become their labels."""
        e = self._vars.get(name)
        if e is None:
            return default
        return self._decode(self.var_types.get(name, ""), e.get("value"))

    def _decode(self, type_name: str, v):
        if type_name.endswith("[]"):
            fields = self.structs.get(type_name[:-2])
            if not fields or not isinstance(v, list):
                return v
            return [[self._decode_field(f, c) for f, c in zip(fields, row)] + row[len(fields):]
                    if isinstance(row, list) else row for row in v]
        return self._decode_field(type_name, v)

    def _decode_field(self, field, v):
        if isinstance(field, list):  # ["Bool", ...]
            return v
        table = self.enums.get(field)
        if isinstance(table, list) and isinstance(v, int) and not isinstance(v, bool) and 0 <= v < len(table):
            return table[v]
        return v

    # writing

    def _pace(self) -> None:
        wait = self._last_write + self.min_write_interval - time.time()
        if wait > 0:
            time.sleep(wait)
        self._last_write = time.time()

    def encode(self, name: str, value):
        type_name = self.var_types.get(name)
        if type_name is None:
            raise WebRemoteError(f"unknown variable '{name}'")
        if type_name.endswith("[]"):
            raise WebRemoteError(f"'{name}' is a table and cannot be written from here")
        table = self.enums.get(type_name)
        if isinstance(table, list) and type_name not in _PRIMITIVES:
            if isinstance(value, str):
                if value not in table:
                    raise WebRemoteError(f"'{value}' is not one of {self.options(name)} for {name}")
                return table.index(value)
            return int(value)
        if type_name == "Bool":
            if isinstance(value, str):
                return value.strip().lower() in ("1", "true", "on", "yes")
            return bool(value)
        if type_name in ("Integer", "Long"):
            return int(value)
        if type_name == "Float":
            return float(value)
        return str(value)

    def set(self, name: str, value) -> None:
        """Write one variable. Raises if the camera says no."""
        wire = self.encode(name, value)
        self._pace()
        reply = self._request("/set.cgi", {name: wire})
        if reply.get("result") != 1:
            raise WebRemoteError(f"camera refused {name} = {value!r}: {reply}")

    def call(self, command: str, variant: int = 0) -> dict:
        """Fire a named command, the way a button in the Web Remote does."""
        entries = self.commands.get(command)
        if not entries:
            raise WebRemoteError(f"unknown command '{command}'")
        entry = entries[variant]
        if entry["params"]:
            raise WebRemoteError(f"'{command}' needs parameters, which this client does not send yet")
        self._pace()
        reply = self._request("/call.cgi", {"command": entry["id"], "set": {}})
        result = reply.get("result")
        # The reply does not say whether a command worked. A real AMIRA answered a start that
        # worked with error "Operation started.", a stop that worked with result 2 and
        # "Unknown error", and a start it refused with result 7 and "Unknown error".
        # Callers must read the camera's state back to know what happened.
        if isinstance(result, (int, float)) and -1000 < result < 0:
            raise WebRemoteError(f"camera rejected {command}: {reply}")
        return reply
