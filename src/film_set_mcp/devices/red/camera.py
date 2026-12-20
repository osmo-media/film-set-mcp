"""RED KOMODO and DSMC3 cameras (KOMODO-X, V-RAPTOR), mapped onto the common camera shape."""

from __future__ import annotations

import re
import time

from ... import safety
from ..base import Camera, alert
from .rcp2 import Rcp2, Rcp2Error

# common name -> (RCP2 parameter, kind)
#   scaled  the camera sends an integer and a divider (23.976 fps travels as 24000 over 1001)
#   plain   the number as is
#   nd      thousandths of a stop on the wire, optical density in the common shape (1 stop = 0.3)
#   text    a string
#   count   a whole number
_SETTINGS = {
    "fps": ("SENSOR_FRAME_RATE", "scaled"),
    "shutter_angle": ("EXPOSURE_ANGLE", "scaled"),
    "ei": ("ISO", "plain"),
    "white_balance": ("COLOR_TEMPERATURE", "plain"),
    "tint": ("TINT", "scaled"),
    "nd": ("ND", "nd"),
    "scene": ("SLATE_SCENE", "text"),
    "take": ("SLATE_TAKE", "count"),
    "production": ("SLATE_PRODUCTION", "text"),
    "director": ("SLATE_DIRECTOR", "text"),
    "operator": ("SLATE_CAMERA_OPERATOR", "text"),
}
# On a real KOMODO a scene change sent while rolling did not take, so nothing is changed while rolling.
_OK_WHILE_ROLLING: set[str] = set()

_STATUS = ["CAMERA_INFO", "RECORD_STATE", "PROJECT_FRAME_RATE", "EXPOSURE_INTEGRATION_TIME", "RECORD_FORMAT",
           "RECORD_CODEC", "R3D_QUALITY", "CAMERA_LUT", "TIMECODE", "MEDIA_STATUS", "MEDIA_PERCENTAGE_REMAINING",
           "MEDIA_TIME_REMAINING", "MEDIA_CLIP_COUNT", "MEDIA_CAPACITY", "MEDIA_MODEL_NUMBER", "CLIP_NAME",
           "POWER_IN_ACTIVE", "POWER_IN_VOLTAGE_0", "POWER_IN_PERCENT_0", "POWER_IN_PRESENT_0",
           "POWER_IN_VOLTAGE_1", "POWER_IN_PERCENT_1", "POWER_IN_PRESENT_1", "TEMPERATURE_LEVEL",
           "LENS_BRAND", "LENS_FOCAL_LENGTH", "APERTURE", "LENS_FOCUS_DISTANCE", "CAMERA_ID", "SLATE_CAMERA_POS",
           "CLOUD_UPLOAD_ENABLE", "CLOUD_UPLOAD_SERVICE", "CLOUD_UPLOAD_STATUS", "CLOUD_UPLOAD_CLIPS_REMAINING",
           "CLOUD_UPLOAD_UPLOAD_REMAINING", "CLOUD_UPLOAD_TIME_REMAINING", "CLOUD_UPLOAD_UPLOAD_SPEED_MBPS"]

# Wire values the camera reports for itself (from its own type tables).
_REC = {0: "standby", 1: "recording", 2: "busy", 3: "prerecord", 4: "busy"}
_MEDIA_READY = "ready"


class RedCamera(Camera):
    driver = "red-rcp2"

    def __init__(self, name: str, host: str, mode: str = safety.OBSERVE, port: int = 9998, timeout: float = 4.0):
        self.name, self.host, self.mode = name, host, mode
        self.remote = Rcp2(host, port, timeout)
        self._names: list[str] | None = None

    # reading

    @staticmethod
    def _value(entry: dict, kind: str):
        raw = entry.get("raw")
        if kind in ("text",):
            return entry.get("text") or ""
        if raw is None:
            return None
        if kind == "scaled":
            return round(raw / (entry.get("divider") or 1), 3)
        if kind == "nd":
            return round(raw / 1000 * 0.3, 2)
        return raw

    def _read_all(self, extra: list[str] | None = None) -> dict:
        ids = list(dict.fromkeys(_STATUS + [p for p, _ in _SETTINGS.values()] + (extra or [])))
        return self.remote.get(ids)

    def _common(self, got: dict) -> dict:
        return {name: self._value(got.get(param, {}), kind) for name, (param, kind) in _SETTINGS.items()}

    @staticmethod
    def _text(got: dict, ident: str):
        t = got.get(ident, {}).get("text")
        return t if t not in ("", "N/A", None) else None

    @staticmethod
    def _raw(got: dict, ident: str):
        return got.get(ident, {}).get("raw")

    def _state(self, got: dict) -> str:
        return _REC.get(self._raw(got, "RECORD_STATE"), "unknown")

    def _media_ready(self, got: dict) -> bool:
        return (self._text(got, "MEDIA_STATUS") or "").lower() == _MEDIA_READY

    def _power(self, got: dict) -> list[dict]:
        out = []
        for n in (0, 1):
            if not self._raw(got, f"POWER_IN_PRESENT_{n}"):
                continue
            mv, pct = self._raw(got, f"POWER_IN_VOLTAGE_{n}"), self._raw(got, f"POWER_IN_PERCENT_{n}")
            out.append({"input": n, "volts": round(mv / 1000, 2) if mv else None,
                        "percent": pct if pct is not None and pct >= 0 else None})
        return out

    def status(self) -> dict:
        got = self._read_all()
        info = got.get("CAMERA_INFO", {}).get("info", {})
        c = self._common(got)
        state = self._state(got)
        pct, secs = self._raw(got, "MEDIA_PERCENTAGE_REMAINING"), self._raw(got, "MEDIA_TIME_REMAINING")
        power = self._power(got)
        return {
            "camera": {
                "name": self.name, "driver": self.driver,
                "model": (info.get("camera_type") or {}).get("str"),
                "serial": info.get("serial_number"),
                "camera_name": info.get("name"),
                "firmware": (info.get("version") or {}).get("str"),
                "camera_index": self._text(got, "SLATE_CAMERA_POS"),
                "host": self.host,
            },
            "state": state,
            "recording": state == "recording",
            "can_record": state == "standby" and self._media_ready(got),
            "image": {
                "fps": c["fps"],
                "fps_effective": c["fps"],
                "project_rate": self._text(got, "PROJECT_FRAME_RATE"),
                "shutter_angle": c["shutter_angle"],
                "exposure_time": self._text(got, "EXPOSURE_INTEGRATION_TIME"),
                "ei": c["ei"], "white_balance": c["white_balance"], "tint": c["tint"], "nd": c["nd"],
                "codec": " ".join(x for x in (self._text(got, "RECORD_CODEC"), self._text(got, "R3D_QUALITY")) if x) or None,
                "resolution": self._text(got, "RECORD_FORMAT"),
                "look": self._text(got, "CAMERA_LUT"),
            },
            "timecode": self._text(got, "TIMECODE"),
            "media": [{
                "slot": "1", "selected": True,
                "status": self._text(got, "MEDIA_STATUS"),
                "model": self._text(got, "MEDIA_MODEL_NUMBER"),
                "capacity": self._text(got, "MEDIA_CAPACITY"),
                "remaining_percent": pct if pct is not None and pct >= 0 else None,
                # Hours and minutes of record time left at the current format, as the camera shows it.
                "remaining_time": self._text(got, "MEDIA_TIME_REMAINING") if secs is not None and secs >= 0 else None,
                "clips": self._raw(got, "MEDIA_CLIP_COUNT"),
                # While rolling this is the clip being written. In standby it is the name the next clip will get.
                "current_clip": self._text(got, "CLIP_NAME"),
            }],
            "power": {"volts": power[0]["volts"] if power else None, "percent": power[0]["percent"] if power else None,
                      "inputs": power},
            "temperature": {"sensor_c": None, "sensor_state": self._text(got, "TEMPERATURE_LEVEL")},
            "lens": {"name": self._text(got, "LENS_BRAND"), "iris": self._text(got, "APERTURE"),
                     "focus": self._text(got, "LENS_FOCUS_DISTANCE"), "zoom": self._text(got, "LENS_FOCAL_LENGTH")},
            "audio": None,
            "upload": self._upload(got),
            "metadata": {k: c[k] for k in ("scene", "take", "production", "director", "operator")},
        }

    def settings(self) -> dict:
        got = self.remote.get([p for p, _ in _SETTINGS.values()])
        out = {}
        for name, (param, kind) in _SETTINGS.items():
            e = got.get(param) or {}
            if not e:
                continue
            item = {"value": self._value(e, kind), "writable": True}
            div = e.get("divider") or 1
            if kind in ("scaled", "plain", "count") and "min" in e:
                item["min"], item["max"] = round(e["min"] / div, 3), round(e["max"] / div, 3)
            if kind == "text":
                if "max_len" in e:
                    item["max_length"] = e["max_len"]
                if e.get("allowed_characters"):
                    item["allowed_characters"] = e["allowed_characters"]
            if e.get("choices"):
                item["allowed"] = [ch["text"] for ch in e["choices"]]
            out[name] = item
        return out

    @staticmethod
    def _seconds(row: dict):
        try:
            return round(int(row["num_frames"]) / (row["project_fps_num"] / 1001), 1)
        except (KeyError, TypeError, ValueError, ZeroDivisionError):
            return None

    def clips(self) -> list[dict]:
        def clean(text):
            return re.sub(r"&\w+;", "", str(text)).strip() if text is not None else None
        out = []
        for row in self.remote.clip_list():
            out.append({
                "card": "1",
                "name": row.get("clip_name"),
                "short_name": row.get("display_clip_name"),
                "date": row.get("clip_date"),
                "frames": int(row["num_frames"]) if str(row.get("num_frames", "")).isdigit() else None,
                "seconds": self._seconds(row),
                "duration": row.get("duration"),
                "fps": clean(row.get("sensor_fps_str_abbr")),
                "project_rate": clean(row.get("project_fps_abbr")),
                "codec": row.get("compression"),
                "resolution": row.get("format"),
                "ei": clean(row.get("iso_abbr")),
                "white_balance": clean(row.get("kelvin_abbr")),
                "start_timecode": row.get("tod_start_timecode"),
                "end_timecode": row.get("tod_end_timecode"),
            })
        return out

    def _upload(self, got: dict) -> dict:
        """The camera's own cloud upload (Frame.io or S3): whether it is on and how much is still waiting."""
        on = bool(self._raw(got, "CLOUD_UPLOAD_ENABLE"))
        waiting = self._raw(got, "CLOUD_UPLOAD_CLIPS_REMAINING")
        return {
            "enabled": on,
            "service": self._text(got, "CLOUD_UPLOAD_SERVICE"),
            "status": self._text(got, "CLOUD_UPLOAD_STATUS"),
            "clips_waiting": waiting if isinstance(waiting, int) else None,
            "size_waiting": self._text(got, "CLOUD_UPLOAD_UPLOAD_REMAINING"),
            "time_remaining": self._text(got, "CLOUD_UPLOAD_TIME_REMAINING"),
            "speed": self._text(got, "CLOUD_UPLOAD_UPLOAD_SPEED_MBPS"),
        }

    def alerts(self) -> list[dict]:
        got = self._read_all()
        out = []
        media = self._text(got, "MEDIA_STATUS")
        state = self._state(got)
        if not self._media_ready(got):
            out.append(alert("critical", "media_not_ready", f"Media is '{media}', the camera cannot record."))
        else:
            pct = self._raw(got, "MEDIA_PERCENTAGE_REMAINING")
            if pct is not None and 0 <= pct <= 10:
                out.append(alert("critical", "media_low", f"Media has {pct}% left."))
            elif pct is not None and 0 <= pct <= 25:
                out.append(alert("warning", "media_low", f"Media has {pct}% left."))
        if state in ("busy", "unknown"):
            out.append(alert("warning", "busy", "The camera is not in standby (finalizing, encoding or unknown)."))
        temp = got.get("TEMPERATURE_LEVEL", {})
        if temp.get("raw"):
            out.append(alert("critical" if temp["raw"] >= 2 else "warning", "temperature",
                             f"Temperature level is '{temp.get('text')}'."))
        for p in self._power(got):
            if p["percent"] is not None and p["percent"] <= 15:
                out.append(alert("warning", "power_low", f"Power input {p['input']} is at {p['percent']}%."))
        up = self._upload(got)
        if up["enabled"]:
            if (up["status"] or "").lower() not in ("connected", "uploading", "idle", "ready"):
                out.append(alert("warning", "upload_not_connected",
                                 f"Cloud upload is on but {up['service']} is '{up['status']}'. Takes are not going up."))
            if up["clips_waiting"]:
                out.append(alert("info", "upload_pending",
                                 f"{up['clips_waiting']} clip(s) ({up['size_waiting']}) still uploading to {up['service']}. "
                                 "Do not pull or format the card yet."))
        c = self._common(got)
        rate = self._raw(got, "PROJECT_FRAME_RATE")
        fps_raw = self._raw(got, "SENSOR_FRAME_RATE")
        if rate and fps_raw and rate != fps_raw:
            out.append(alert("info", "off_speed", f"Sensor runs at {c['fps']} fps, project rate is {self._text(got, 'PROJECT_FRAME_RATE')}."))
        return out

    def variables(self, pattern: str = "") -> dict:
        if self._names is None:
            self._names = self.remote.parameters()
        rx = re.compile(pattern or ".", re.I)
        names = [n for n in self._names if rx.search(n)]
        if len(names) > 60:
            return {"matches": len(names), "names": names, "note": "Narrow the pattern to read values (60 at a time)."}
        got = self.remote.get(names)
        return {n: safety.redact(n, e.get("text") if e.get("text") not in (None, "") else e.get("raw"))
                for n, e in got.items() if e}

    # writing

    def _encode(self, setting: str, entry: dict, kind: str, value):
        if kind == "text":
            text = str(value)
            if "max_len" in entry and len(text) > entry["max_len"]:
                raise safety.Refused(f"{setting} takes at most {entry['max_len']} characters on this camera.")
            allowed = entry.get("allowed_characters")
            bad = sorted({ch for ch in text if allowed and ch not in allowed})
            if bad:
                raise safety.Refused(f"{setting} cannot contain {''.join(bad)!r} on this camera.")
            return text
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise safety.Refused(f"{setting} needs a number, not {value!r}.") from None
        if kind == "nd":
            wire = round(number / 0.3 * 1000)
        elif kind == "scaled":
            wire = round(number * (entry.get("divider") or 1))
        else:
            wire = round(number)
        if "min" in entry and not entry["min"] <= wire <= entry["max"]:
            div = entry.get("divider") or 1
            raise safety.Refused(f"{setting} must be between {round(entry['min'] / div, 3)} and {round(entry['max'] / div, 3)}.")
        return wire

    def _settle(self, param: str, kind: str, want) -> dict:
        """Read a parameter back until it shows the value asked for, or give up."""
        entry: dict = {}
        for _ in range(8):
            time.sleep(0.25)
            entry = self.remote.get([param]).get(param, {})
            now = self._value(entry, kind)
            if now == want or (kind == "text" and now == str(want)):
                break
        return entry

    def set(self, setting: str, value) -> dict:
        safety.require_operate(self.mode, f"Changing {setting}")
        if setting not in _SETTINGS:
            raise safety.Refused(f"'{setting}' is not a setting this driver changes. Known: {sorted(_SETTINGS)}")
        param, kind = _SETTINGS[setting]
        got = self.remote.get([param, "RECORD_STATE"])
        if setting not in _OK_WHILE_ROLLING and self._state(got) != "standby":
            raise safety.Refused(f"Changing {setting} is blocked while the camera is {self._state(got)}.")
        entry = got.get(param) or {}
        if not entry:
            raise safety.Refused(f"This camera does not report {setting}.")
        before = self._value(entry, kind)
        wire = self._encode(setting, entry, kind, value)
        self.remote.set(param, wire)
        want = self._value({**entry, "raw": wire, "text": wire if kind == "text" else entry.get("text")}, kind)
        after = self._value(self._settle(param, kind, want), kind)
        return {"camera": self.name, "setting": setting, "before": before, "asked": value, "after": after,
                "confirmed": after == want}

    def set_variable(self, name: str, value) -> dict:
        safety.require_operate(self.mode, f"Writing {name}")
        safety.require_writable_name(name)
        got = self.remote.get([name, "RECORD_STATE"])
        if self._state(got) != "standby":
            raise safety.Refused(f"Writing {name} is blocked while the camera is {self._state(got)}.")
        entry = got.get(name) or {}
        if not entry:
            raise safety.Refused(f"This camera does not report '{name}'.")
        before = entry.get("raw", entry.get("text"))
        self.remote.set(name, value)
        time.sleep(0.4)
        e = self.remote.get([name]).get(name, {})
        after = e.get("raw", e.get("text"))
        return {"camera": self.name, "variable": name, "before": before, "asked": value, "after": after,
                "confirmed": after == value}

    def record(self, action: str) -> dict:
        if action not in ("start", "stop"):
            raise safety.Refused("action must be 'start' or 'stop'")
        safety.require_operate(self.mode, f"Record {action}")
        got = self.remote.get(["RECORD_STATE", "MEDIA_STATUS"])
        before = self._state(got)
        if action == "start":
            if before == "recording":
                return {"camera": self.name, "action": action, "state": before, "confirmed": True, "note": "already recording"}
            if before != "standby" or not self._media_ready(got):
                raise safety.Refused(f"The camera cannot roll right now: it is {before} and media is "
                                     f"'{self._text(got, 'MEDIA_STATUS')}'.")
            self.remote.set("RECORD_STATE", 1)
            want = "recording"
        else:
            if before not in ("recording", "prerecord"):
                return {"camera": self.name, "action": action, "state": before, "confirmed": True, "note": "was not recording"}
            self.remote.set("RECORD_STATE", 0)
            want = "standby"
        state = before
        for _ in range(20):
            time.sleep(0.25)
            state = self._state(self.remote.get(["RECORD_STATE"]))
            if state == want:
                break
        return {"camera": self.name, "action": action, "state": state, "confirmed": state == want}


__all__ = ["RedCamera", "Rcp2Error"]
