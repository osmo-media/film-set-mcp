"""ARRI AMIRA and ALEXA Mini, mapped onto the common camera shape."""

from __future__ import annotations

import re
import time

from ... import safety
from ..base import Camera, alert
from .webremote import ArriWebRemote, WebRemoteError

_MODELS = {1: "AMIRA", 2: "ALEXA Mini"}
_STATES = {
    "STBY": "standby", "REC": "recording", "PRERECORD": "prerecord", "PLAYBACK": "playback",
    "IDLE": "busy", "DELETE_CLIP": "busy", "FORMAT": "busy", "UPDATE": "busy", "SHUTDOWN": "off",
}
_ND = {"CLEAR": 0.0, "ZERO_POINT_SIX": 0.6, "ONE_POINT_TWO": 1.2, "TWO_POINT_ONE": 2.1}
_ND_BACK = {v: k for k, v in _ND.items()}

# common name -> (camera variable, kind)
_SETTINGS = {
    "fps": ("FPSNominal", "number"),
    "shutter_angle": ("ShutterNominal", "number"),
    "ei": ("ExposureIndex", "ei"),
    "white_balance": ("WBCurrentKelvin", "number"),
    "tint": ("WBCurrentColorComp", "number"),
    "nd": ("NDFilterPosition", "nd"),
    "scene": ("MetadataScene", "text"),
    "take": ("MetadataTake", "text"),
    "production": ("MetadataProduction", "text"),
    "director": ("MetadataDirector", "text"),
    "operator": ("MetadataOperator", "text"),
}
# Text that only labels clips is safe to change mid-take. Nothing else is.
_OK_WHILE_ROLLING = {"scene", "take", "production", "director", "operator"}


def _pretty(label):
    """PRORES_422_HQ -> ProRes 422 HQ, UHD_16by9 -> UHD 16:9, 23_976 -> 23.976"""
    if not isinstance(label, str):
        return label
    s = label.replace("PRORES", "ProRes").replace("ARRIRAW", "ARRIRAW")
    s = re.sub(r"(\d+)(?:by|BY)(\d+)", r"\1:\2", s)
    s = s.replace("point", ".")
    if re.fullmatch(r"\d+_\d+i?", s):
        return s.replace("_", ".")
    return s.replace("_", " ")


class ArriCamera(Camera):
    driver = "arri-webremote"

    def __init__(self, name: str, host: str, mode: str = safety.OBSERVE, port: int = 80, timeout: float = 5.0):
        self.name = name
        self.host = host
        self.mode = mode
        self.remote = ArriWebRemote(host, port=port, timeout=timeout)

    # reading

    def _v(self, name, default=None):
        return self.remote.value(name, default)

    def _state(self) -> str:
        return _STATES.get(self._v("MajorState"), "unknown")

    def _read(self, setting: str):
        var, kind = _SETTINGS[setting]
        v = self._v(var)
        if kind == "ei" and isinstance(v, str):
            return int(v.split("_")[1])
        if kind == "nd":
            return _ND.get(v, v)
        return v

    def _can_record(self) -> bool:
        """Standby with a Ready card can roll. In playback the camera says so itself.

        RecordingIsPossible stays false in standby on a camera that is ready to roll, so it
        is only read in playback, which is how the Web Remote uses it too.
        """
        state = self._state()
        if state == "playback":
            return bool(self._v("RecordingIsPossible"))
        if state != "standby":
            return False
        slot = "B" if self._v("CardBIsSelected") else "A"
        return self._v(f"Card{slot}Status") == "Ready"

    def _media(self) -> list[dict]:
        selected = "B" if self._v("CardBIsSelected") else "A"
        out = []
        for slot in ("A", "B"):
            status = self._v(f"Card{slot}Status")
            present = status not in (None, "NotPresent")
            out.append({
                "slot": slot,
                "selected": slot == selected,
                "status": status,
                "model": self._v(f"Card{slot}ModelInfo") or None,
                "total_gb": self._v(f"Card{slot}CapacityTotalGB") if present else None,
                "remaining_percent": self._v(f"Card{slot}CapacityRemainPercent") if present else None,
                # Unit not documented. It tracks seconds of record time at the current format.
                "remaining_seconds": self._v(f"Card{slot}CapacityRemain_Raw") if present else None,
                "clips": self._v(f"ClipCountCard{slot}"),
                "reels": self._v(f"ReelCountCard{slot}"),
            })
        return out

    def status(self) -> dict:
        self.remote.refresh()
        v = self._v
        state = self._state()
        slot = v("LookActiveSlot")
        pct = v("Bat1LevelPercent")
        tc = [v("TimecodeHours"), v("TimecodeMinutes"), v("TimecodeSeconds")]
        return {
            "camera": {
                "name": self.name,
                "driver": self.driver,
                "model": _MODELS.get(v("SystemCameraType"), f"ARRI type {v('SystemCameraType')}"),
                "serial": v("SystemCameraSerial"),
                "camera_index": v("CameraIndex"),
                "host": self.host,
            },
            "state": state,
            "recording": state == "recording",
            "can_record": self._can_record(),
            "image": {
                "fps": v("FPSNominal"),
                "fps_effective": v("FPSEffective"),
                "project_rate": _pretty(v("ProjectRate")),
                "shutter_angle": v("ShutterNominal"),
                "exposure_time": f"1/{v('ExposureTimeEffective')}" if v("ExposureTimeEffective") else None,
                "ei": self._read("ei"),
                "white_balance": v("WBCurrentKelvin"),
                "tint": v("WBCurrentColorComp"),
                "nd": self._read("nd"),
                "codec": _pretty(v("RecCodecType")),
                "resolution": _pretty(v("SensorFormat")),
                "look": v(f"Look{slot}_Filename") if slot else None,
            },
            "timecode": "{:02d}:{:02d}:{:02d}".format(*tc) if all(isinstance(x, int) for x in tc) else None,
            "media": self._media(),
            "power": {
                "volts": v("Bat1LevelVolt"),
                "percent": pct if v("Bat1CapacityState") != "NoCapacity" else None,
                "state": v("Bat1State"),
                "warn_below_volts": v("Bat1WarnLevelVolt"),
            },
            "temperature": {"sensor_c": v("SensorTemperatureCelsius"), "sensor_state": v("SensorTempState")},
            "lens": {
                "name": v("LensName") or None,
                "iris": v("LDSIrisValue") if (v("LDSIrisValue") or -1) >= 0 else None,
                "focus_mm": v("LDSFocusValueMetric") or None,
                "zoom": v("LDSZoomValue") or None,
            },
            "audio": {
                "on": v("AudioIsOn"),
                "channels": [
                    {"channel": n, "input": v(f"AudioRec{n}Input"), "peak_db": v(f"AudioRec{n}LevelPeak"),
                     "clipping": v(f"AudioRec{n}IsClipping")}
                    for n in (1, 2, 3, 4)
                ],
            },
            "metadata": {k: self._read(k) for k in ("scene", "take", "production", "director", "operator")},
        }

    def settings(self) -> dict:
        self.remote.refresh()
        out = {}
        for name, (var, kind) in _SETTINGS.items():
            if self.remote.entry(var) is None:
                continue
            item = {"value": self._read(name), "writable": not self.remote.readonly(var)}
            if kind == "ei":
                item["allowed"] = [int(x.split("_")[1]) for x in self.remote.options(var) or []]
            elif kind == "nd":
                item["allowed"] = [_ND[x] for x in self.remote.options(var) or [] if x in _ND]
            elif kind == "number":
                lo, hi = self.remote.limits(var)
                item["min"], item["max"] = lo, hi
            out[name] = item
        return out

    def clips(self) -> list[dict]:
        self.remote.refresh()
        out = []
        for slot in ("A", "B"):
            for row in self._v(f"ClipTableCard{slot}") or []:
                if not isinstance(row, list) or len(row) < 15:
                    continue
                out.append({
                    "card": slot,
                    "name": row[14],
                    "frames": row[0],
                    "seconds": row[1],
                    "fps": row[2],
                    "project_rate": _pretty(row[3]),
                    "codec": _pretty(row[4]),
                    "resolution": _pretty(row[6]),
                    # Column meaning read off the numbers, not documented.
                    "start_timecode": "{:02d}:{:02d}:{:02d}:{:02d}".format(*row[8:12])
                    if all(isinstance(x, int) for x in row[8:12]) else None,
                })
        return out

    def alerts(self) -> list[dict]:
        self.remote.refresh()
        v = self._v
        out = []
        state = self._state()
        media = self._media()
        active = next((m for m in media if m["selected"]), None)
        if active is None or active["status"] != "Ready":
            out.append(alert("critical", "media_not_ready",
                             f"Card {active['slot'] if active else '?'} is {active['status'] if active else 'missing'}, not Ready."))
        elif (active["remaining_percent"] or 0) <= 10:
            out.append(alert("critical", "media_low", f"Card {active['slot']} has {active['remaining_percent']}% left."))
        elif (active["remaining_percent"] or 0) <= 25:
            out.append(alert("warning", "media_low", f"Card {active['slot']} has {active['remaining_percent']}% left."))
        if state == "busy":
            out.append(alert("warning", "busy", f"Camera is busy ({v('MajorState')})."))
        volts, warn = v("Bat1LevelVolt"), v("Bat1WarnLevelVolt")
        if v("Bat1State") == "Low" or (isinstance(volts, (int, float)) and isinstance(warn, (int, float)) and 0 < volts <= warn):
            out.append(alert("critical", "power_low", f"Power is at {volts} V (warning level {warn} V)."))
        if v("SensorTempState") in ("WARNING", "ERROR"):
            out.append(alert("critical", "sensor_temperature", f"Sensor temperature state is {v('SensorTempState')} at {v('SensorTemperatureCelsius')} C."))
        for flag, text in (("TemperatureCameraHighWarning", "Camera body is running hot."),
                           ("TemperatureMediaHighWarning", "Media is running hot."),
                           ("TemperatureSensorHighWarning", "Sensor is running hot."),
                           ("WBTrackingFailedWarning", "Auto white balance tracking failed."),
                           ("LDSInterfaceErrorWarning", "Lens data interface error.")):
            if v(flag):
                out.append(alert("warning", flag, text))
        for n in (1, 2, 3, 4):
            if v(f"AudioRec{n}IsClipping"):
                out.append(alert("warning", "audio_clipping", f"Audio channel {n} is clipping."))
        fps, rate = v("FPSNominal"), v("ProjectRateFloat")
        if isinstance(fps, (int, float)) and isinstance(rate, (int, float)) and abs(fps - rate) > 0.01:
            out.append(alert("info", "off_speed", f"Sensor runs at {fps} fps against a {rate} project rate (off speed)."))
        if not v("LensName"):
            out.append(alert("info", "no_lens_data", "No lens data is coming through."))
        return out

    def variables(self, pattern: str = "") -> dict:
        self.remote.refresh()
        rx = re.compile(pattern, re.I) if pattern else None
        return {n: safety.redact(n, self.remote.value(n)) for n in self.remote.names() if not rx or rx.search(n)}

    # writing

    def _confirm(self, var: str, want, tries: int = 8):
        """Read back until the camera shows the new value, or give up after about two seconds."""
        got = None
        for _ in range(tries):
            time.sleep(0.25)
            self.remote.refresh()
            got = self.remote.entry(var)["value"]
            if got == want or (isinstance(want, float) and isinstance(got, (int, float)) and abs(got - want) < 1e-3):
                return got, True
        return got, False

    def _no_change_while_rolling(self, what: str):
        self.remote.refresh()
        if self._state() in ("recording", "prerecord"):
            raise safety.Refused(f"{what} is blocked while the camera is {self._state()}. Cut first.")

    def set(self, setting: str, value) -> dict:
        safety.require_operate(self.mode, f"Changing {setting}")
        if setting not in _SETTINGS:
            raise safety.Refused(f"'{setting}' is not a setting this driver changes. Known: {sorted(_SETTINGS)}")
        var, kind = _SETTINGS[setting]
        if setting not in _OK_WHILE_ROLLING:
            self._no_change_while_rolling(f"Changing {setting}")
        else:
            self.remote.refresh()
        if self.remote.readonly(var):
            raise safety.Refused(f"The camera reports {setting} as read only right now.")
        before = self._read(setting)
        if kind == "ei":
            wire_value = f"EI_{int(value)}"
        elif kind == "nd":
            if float(value) not in _ND_BACK:
                raise safety.Refused(f"nd must be one of {sorted(_ND_BACK)}")
            wire_value = _ND_BACK[float(value)]
        elif kind == "number":
            wire_value = float(value)
            lo, hi = self.remote.limits(var)
            if isinstance(lo, (int, float)) and isinstance(hi, (int, float)) and not lo <= wire_value <= hi:
                raise safety.Refused(f"{setting} must be between {lo} and {hi}")
        else:
            wire_value = str(value)
        self.remote.set(var, wire_value)
        _, ok = self._confirm(var, self.remote.encode(var, wire_value))
        return {"camera": self.name, "setting": setting, "before": before, "requested": value,
                "after": self._read(setting), "confirmed": ok}

    def set_variable(self, name: str, value) -> dict:
        safety.require_operate(self.mode, f"Writing {name}")
        safety.require_writable_name(name)
        self._no_change_while_rolling(f"Writing {name}")
        if self.remote.entry(name) is None:
            raise safety.Refused(f"The camera has no variable '{name}'.")
        if self.remote.readonly(name):
            raise safety.Refused(f"The camera reports '{name}' as read only.")
        before = self.remote.value(name)
        self.remote.set(name, value)
        _, ok = self._confirm(name, self.remote.encode(name, value))
        return {"camera": self.name, "variable": name, "before": before, "after": self.remote.value(name), "confirmed": ok}

    def record(self, action: str) -> dict:
        if action not in ("start", "stop"):
            raise safety.Refused("action must be 'start' or 'stop'")
        safety.require_operate(self.mode, f"Record {action}")
        self.remote.refresh()
        before = self._state()
        if action == "start":
            if before == "recording":
                return {"camera": self.name, "action": action, "state": before, "confirmed": True, "note": "already recording"}
            if not self._can_record():
                raise safety.Refused(f"The camera cannot roll right now: it is in {before} and needs to be in standby with a Ready card.")
            self.remote.call("RecordingStart")
            want = "recording"
        else:
            if before != "recording":
                return {"camera": self.name, "action": action, "state": before, "confirmed": True, "note": "was not recording"}
            self.remote.call("RecordingStop")
            want = "standby"
        state = before
        for _ in range(16):
            time.sleep(0.25)
            self.remote.refresh()
            state = self._state()
            if state == want:
                break
        return {"camera": self.name, "action": action, "state": state, "confirmed": state == want}


__all__ = ["ArriCamera", "WebRemoteError"]
