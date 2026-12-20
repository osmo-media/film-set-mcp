"""Sony Alpha and Cinema Line cameras with network remote control (FX3, FX30, A7 series and others),
mapped onto the common camera shape.

Built from the public PTP and PTP/IP standards and from what open projects have
seen these cameras send. It contains no Sony code. See docs/sony-ptpip.md for
what has and has not been seen on a real camera.
"""

from __future__ import annotations

import os
import re
import threading
import time
from fractions import Fraction

from ... import safety
from ..base import Camera, DeviceError, alert
from . import contents, props
from .discover import describe
from .ptpip import BUSY, OK, PORT, PtpError, PtpIp
from .tunnel import SshTunnel

# operations
_OPEN_SESSION, _CLOSE_SESSION = 0x1002, 0x1003
_CONNECT, _EXT_INFO, _SET_VALUE, _CONTROL, _ALL_PROPS = 0x9201, 0x9202, 0x9205, 0x9207, 0x9209
_DATES, _CONTENTS, _CONTENT_DATA = 0x923B, 0x923C, 0x923D
_PAGE = 100
_CHUNK = 4 * 1024 * 1024

# properties
P_APERTURE, P_WB_MODE = 0x5007, 0x5005
P_SHUTTER_ANGLE = 0xD00E      # thousandths of a degree (seen on an FX3: 180000, with 360000 down to small angles offered)
P_EI = 0xD022                 # exposure index in Cine EI modes, where plain ISO (0xD21E) is switched off (seen on an FX3)
P_SHUTTER, P_KELVIN, P_BATTERY, P_RECORDING, P_ISO = 0xD20D, 0xD20F, 0xD218, 0xD21D, 0xD21E
# Seen on an FX3 with and without a card: slot status 1 with a card, 2 without; seconds of record time left; clip name.
P_SLOT1, P_SLOT2, P_SECONDS_LEFT, P_CLIP_NAME = 0xD248, 0xD256, 0xD24A, 0xE00B
C_MOVIE_BUTTON = 0xD2C8
_DOWN, _UP = 2, 1
_WB_KELVIN_MODE = 0x8012
_ISO_AUTO = 0xFFFFFF

# common name -> property code
_SETTINGS = {"ei": P_ISO, "shutter_angle": P_SHUTTER_ANGLE, "shutter_speed": P_SHUTTER, "white_balance": P_KELVIN,
             "iris": P_APERTURE}


def _iso(raw):
    if raw is None:
        return None
    v = raw & 0xFFFFFF
    return "auto" if v == _ISO_AUTO else v


def _shutter_seconds(raw) -> Fraction | None:
    if not raw or raw == 0xFFFFFFFF:        # all ones: the camera has no shutter speed to report
        return None
    num, den = raw >> 16, raw & 0xFFFF
    return Fraction(num, den) if num and den else None


def _shutter_text(raw):
    s = _shutter_seconds(raw)
    if s is None:
        return None
    return f"1/{s.denominator}" if s.numerator == 1 and s.denominator > 1 else f"{float(s):g}s"


def _iris(raw):
    """f-number, or None when no lens reports one (the camera sends 0xFFFE or 0xFFFF)."""
    return round(raw / 100, 1) if raw and raw < 0xFFFE else None


def _show(setting: str, raw):
    if setting == "ei":
        return _iso(raw)
    if setting == "shutter_speed":
        return _shutter_text(raw)
    if setting == "iris":
        return _iris(raw)
    if setting == "shutter_angle":
        return round(raw / 1000, 1) if isinstance(raw, int) and 0 < raw <= 360000 else None
    return raw


def _parse_shutter(value) -> Fraction:
    text = str(value).strip().lower().rstrip("s").strip()
    try:
        s = Fraction(text)
    except (ValueError, ZeroDivisionError):
        raise safety.Refused(f"shutter_speed is written like 1/50 or 0.5, not {value!r}.") from None
    if s <= 0:
        raise safety.Refused("shutter_speed must be above zero.")
    return s


class SonyCamera(Camera):
    driver = "sony-ptpip"

    def __init__(self, name: str, host: str, mode: str = safety.OBSERVE, user: str | None = None,
                 password: str | None = None, fingerprint: str | None = None, port: int = PORT,
                 direct: bool = False, timeout: float = 8.0):
        self.name, self.host, self.mode = name, host, mode
        self.user = user or os.environ.get("FILM_SET_SONY_USER")
        self.password = password or os.environ.get("FILM_SET_SONY_PASSWORD")
        self.fingerprint = fingerprint or os.environ.get("FILM_SET_SONY_FINGERPRINT")
        self.port, self.direct, self.timeout = port, direct, timeout
        self._lock = threading.RLock()
        self._ptp: PtpIp | None = None
        self._tunnel: SshTunnel | None = None
        self._version = 300
        self._about: dict | None = None

    # connection

    def _connect(self) -> PtpIp:
        if self._ptp is not None and (self._tunnel is None or self._tunnel.alive()):
            return self._ptp
        self.close()
        if self.direct:
            host, port = self.host, self.port
        else:
            if not (self.user and self.password and self.fingerprint):
                raise DeviceError(
                    f"Camera {self.name} is a Sony with its login on. Put its user, password and fingerprint in the "
                    "config (camera menu: Network > Network Option > Access Authen. Info), or set "
                    "FILM_SET_SONY_USER, FILM_SET_SONY_PASSWORD and FILM_SET_SONY_FINGERPRINT.")
            self._tunnel = SshTunnel(self.host, self.user, self.password, self.fingerprint, remote_port=self.port)
            host, port = "127.0.0.1", self._tunnel.port
        try:
            ptp = PtpIp(host, port, timeout=self.timeout)
            self._expect(ptp.op(_OPEN_SESSION, 1), "open a session")
            self._expect(ptp.op(_CONNECT, 1, 0, 0), "start the remote handshake")
            self._expect(ptp.op(_CONNECT, 2, 0, 0), "continue the remote handshake")
            for version, extra in ((300, (1,)), (200, ())):
                rc = BUSY
                for _ in range(30):
                    rc = ptp.op(_EXT_INFO, version, *extra)[0]
                    if rc != BUSY:
                        break
                    time.sleep(0.2)
                if rc == OK:
                    self._version = version
                    break
            else:
                raise PtpError("the camera did not accept protocol version 300 or 200")
            self._expect(ptp.op(_CONNECT, 3, 0, 0), "finish the remote handshake")
        except DeviceError:
            self.close()
            raise
        self._ptp = ptp
        return ptp

    @staticmethod
    def _expect(result, what: str):
        if result[0] != OK:
            raise PtpError(f"the camera would not {what} (code {result[0]:#06x})")
        return result

    def _op(self, code: int, *params: int, data: bytes | None = None):
        """One operation, reconnecting once if the link had dropped."""
        with self._lock:
            for attempt in (0, 1):
                try:
                    return self._connect().op(code, *params, data=data)
                except PtpError:
                    self.close()
                    if attempt:
                        raise

    def close(self) -> None:
        with self._lock:
            if self._ptp is not None:
                try:
                    self._ptp.op(_CLOSE_SESSION)
                except DeviceError:
                    pass
                self._ptp.close()
                self._ptp = None
            if self._tunnel is not None:
                self._tunnel.close()
                self._tunnel = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    # reading

    def _props(self) -> dict[int, dict]:
        params = (0, 1) if self._version >= 300 else ()
        with self._lock:
            self._connect()
            params = (0, 1) if self._version >= 300 else ()
            rc, _, data = self._op(_ALL_PROPS, *params)
        if rc != OK:
            raise PtpError(f"the camera would not list its settings (code {rc:#06x})")
        return props.parse_all(data, self._version)

    def _identity(self) -> dict:
        if self._about is None:
            self._about = describe(self.host) or {}
        return self._about

    @staticmethod
    def _code(p: dict, setting: str) -> int:
        """The property behind a setting. In Cine EI modes the camera switches ISO off and uses an exposure index."""
        if setting == "ei" and (p.get(P_ISO) or {}).get("enabled") != 1 and (p.get(P_EI) or {}).get("enabled") == 1:
            return P_EI
        return _SETTINGS[setting]

    @staticmethod
    def _val(p: dict, code: int):
        return (p.get(code) or {}).get("value")

    def _state(self, p: dict) -> str:
        rec = self._val(p, P_RECORDING)
        if rec is None:
            return "unknown"
        return "recording" if rec == 1 else "standby"

    def _card_ready(self, p: dict):
        """True or False when the camera reports its card slots, None when it does not."""
        slots = [self._val(p, c) for c in (P_SLOT1, P_SLOT2) if c in p]
        return any(v == 1 for v in slots) if slots else None

    def _media(self, p: dict) -> list[dict]:
        left = self._val(p, P_SECONDS_LEFT)
        out = []
        for n, code in (("1", P_SLOT1), ("2", P_SLOT2)):
            if code not in p:
                continue
            ok = self._val(p, code) == 1
            out.append({"slot": n, "status": "ready" if ok else "no card",
                        # The camera gives one figure for record time left; it is shown on slot 1.
                        "remaining_seconds": left if ok and n == "1" and isinstance(left, int) else None,
                        "current_clip": (self._val(p, P_CLIP_NAME) or None) if n == "1" else None})
        return out

    def status(self) -> dict:
        about = self._identity()
        p = self._props()
        state = self._state(p)
        battery = self._val(p, P_BATTERY)
        iris = _iris(self._val(p, P_APERTURE))
        return {
            "camera": {"name": self.name, "driver": self.driver, "model": about.get("model"), "serial": None,
                       "camera_name": None, "firmware": about.get("firmware"), "camera_index": None, "host": self.host},
            "state": state,
            "recording": state == "recording",
            "can_record": state == "standby" and self._card_ready(p) is not False,
            "image": {"fps": None, "fps_effective": None, "project_rate": None, "shutter_angle": _show("shutter_angle", self._val(p, P_SHUTTER_ANGLE)),
                      "exposure_time": _shutter_text(self._val(p, P_SHUTTER)),
                      "ei": _iso(self._val(p, self._code(p, "ei"))),
                      "white_balance": self._val(p, P_KELVIN),
                      "white_balance_mode": "kelvin" if self._val(p, P_WB_MODE) == _WB_KELVIN_MODE else "preset or auto",
                      "tint": None, "nd": None, "codec": None, "resolution": None, "look": None},
            "timecode": None,
            "media": self._media(p),
            "power": {"volts": None, "percent": battery if isinstance(battery, int) and 0 <= battery <= 100 else None,
                      "inputs": []},
            "temperature": None,
            "lens": {"name": None, "iris": f"f/{iris:g}" if iris else None, "focus": None, "zoom": None},
            "audio": None,
            "metadata": {},
        }

    def settings(self) -> dict:
        p = self._props()
        out = {}
        for name in _SETTINGS:
            e = p.get(self._code(p, name))
            if not e:
                continue
            item = {"value": _show(name, e["value"]), "writable": bool(e["writable"] and e["enabled"] == 1)}
            if e.get("choices"):
                item["allowed"] = [_show(name, v) for v in e["choices"]]
            elif e.get("range"):
                item["min"], item["max"] = _show(name, e["range"][0]), _show(name, e["range"][1])
            out[name] = item
        return out

    def _contents(self) -> list[dict]:
        """Everything on the cards, as the camera lists it, each tagged with its slot."""
        found = []
        with self._lock:
            for slot in (1, 2):
                rc, _, data = self._op(_DATES, slot)
                # A slot with nothing on it is not asked for its list: that is where these cameras stall.
                if rc != OK or len(data) < 4 or not int.from_bytes(data[:4], "little"):
                    continue
                cursor, seen = 0, set()
                for _ in range(200):
                    rc, _, data = self._op(_CONTENTS, cursor & 0xFFFFFFFF, cursor >> 32, _PAGE, slot, 0)
                    if rc != OK:
                        raise PtpError(f"the camera would not list slot {slot} (code {rc:#06x})")
                    if os.environ.get("FILM_SET_DEBUG_DIR"):       # keep the raw reply, for working out a new body
                        with open(os.path.join(os.environ["FILM_SET_DEBUG_DIR"], f"sony-contents-slot{slot}.bin"), "wb") as fh:
                            fh.write(data)
                    page = contents.parse_contents(data)
                    fresh = [c for c in page if c["content_id"] not in seen]
                    for c in fresh:
                        seen.add(c["content_id"])
                        found.append({**c, "slot": slot})
                    if len(page) < _PAGE or not fresh:
                        break
                    cursor = page[-1]["created_ms"]
        return found

    def clips(self) -> list[dict]:
        out = []
        for c in self._contents():
            main = max(c["files"], key=lambda f: f["size"], default=None)
            if main is None:
                continue
            out.append({"card": str(c["slot"]), "name": main["name"], "kind": c["kind"], "date": c["date"],
                        "codec": main["format"], "size_bytes": sum(f["size"] for f in c["files"]),
                        "resolution": f"{main['width']}x{main['height']}" if "width" in main else None,
                        "files": [f["name"] for f in c["files"]]})
        return out

    def pull(self, dest: str, names: list[str] | None = None, progress=None) -> list[dict]:
        """Copy files off the card into dest. names picks clips or files by name; none means everything.

        Reading only: nothing on the card changes. A file already in dest at full size is skipped,
        and a partial one is continued.
        """
        os.makedirs(dest, exist_ok=True)
        want = {n.lower() for n in names} if names else None
        done = []
        for c in self._contents():
            stems = {f["name"].lower() for f in c["files"]} | {f["name"].rsplit(".", 1)[0].lower() for f in c["files"]}
            if want is not None and not (want & stems):
                continue
            for f in c["files"]:
                path = os.path.join(dest, os.path.basename(f["name"]))
                have = os.path.getsize(path) if os.path.exists(path) else 0
                if have > f["size"]:
                    have = 0
                started = time.time()
                with open(path, "r+b" if have else "wb") as fh:
                    fh.seek(have)
                    offset = have
                    while offset < f["size"]:
                        n = min(_CHUNK, f["size"] - offset)
                        last = offset + n >= f["size"]
                        rc, _, data = self._op(_CONTENT_DATA, c["content_id"], (c["slot"] << 24) | f["file_id"],
                                               offset & 0xFFFFFFFF, offset >> 32, n | (0x80000000 if last else 0))
                        if rc != OK or not data:
                            raise PtpError(f"the camera stopped sending {f['name']} at byte {offset} (code {rc:#06x})")
                        fh.write(data)
                        offset += len(data)
                        if progress:
                            progress(f["name"], offset, f["size"])
                secs = max(time.time() - started, 0.001)
                done.append({"file": path, "bytes": f["size"], "skipped": have == f["size"],
                             "mb_per_s": round((f["size"] - have) / 1e6 / secs, 1)})
        return done

    def alerts(self) -> list[dict]:
        p = self._props()
        out = []
        if self._card_ready(p) is False:
            out.append(alert("critical", "media_not_ready", "No card is ready, the camera cannot record."))
        else:
            left = self._val(p, P_SECONDS_LEFT)
            if isinstance(left, int) and P_SLOT1 in p and left <= 300:
                out.append(alert("critical" if left <= 60 else "warning", "media_low",
                                 f"About {left // 60} min of record time left."))
        battery = self._val(p, P_BATTERY)
        if isinstance(battery, int) and 0 <= battery <= 15:
            out.append(alert("critical" if battery <= 5 else "warning", "power_low", f"Battery is at {battery}%."))
        if self._state(p) == "unknown":
            out.append(alert("warning", "busy", "The camera does not report whether it is recording."))
        return out

    def raw_properties(self) -> dict:
        """Every property with its type, flags and allowed values, for working out what a code means."""
        return {f"{code:#06x}": e for code, e in sorted(self._props().items())}

    def variables(self, pattern: str = "") -> dict:
        """Every property the camera lists, by its code in hex."""
        rx = re.compile(pattern or ".", re.I)
        return {f"{code:#06x}": e["value"] for code, e in sorted(self._props().items()) if rx.search(f"{code:#06x}")}

    # writing

    def _wire(self, setting: str, entry: dict, value) -> int:
        choices = entry.get("choices") or []
        if setting == "shutter_speed":
            want = _parse_shutter(value)
            hit = [c for c in choices if _shutter_seconds(c) == want]
        elif setting == "ei":
            if str(value).strip().lower() == "auto":
                hit = [c for c in choices if c & 0xFFFFFF == _ISO_AUTO]
            else:
                try:
                    number = int(float(value))
                except (TypeError, ValueError):
                    raise safety.Refused(f"ei needs a number or 'auto', not {value!r}.") from None
                hit = [c for c in choices if c == number] or [c for c in choices if c & 0xFFFFFF == number]
        else:
            try:
                number = float(value)
            except (TypeError, ValueError):
                raise safety.Refused(f"{setting} needs a number, not {value!r}.") from None
            wire = round(number * {"iris": 100, "shutter_angle": 1000}.get(setting, 1))
            if choices:
                hit = [c for c in choices if c == wire]
            else:
                lo, hi, _step = entry.get("range") or (None, None, None)
                if lo is not None and not lo <= wire <= hi:
                    raise safety.Refused(f"{setting} must be between {_show(setting, lo)} and {_show(setting, hi)}.")
                hit = [wire]
        if not hit:
            raise safety.Refused(f"{setting} cannot be {value!r} right now. The camera offers: "
                                 f"{[_show(setting, c) for c in choices]}")
        return hit[0]

    def set(self, setting: str, value) -> dict:
        safety.require_operate(self.mode, f"Changing {setting}")
        if setting not in _SETTINGS:
            raise safety.Refused(f"'{setting}' is not a setting this driver changes. Known: {sorted(_SETTINGS)}")
        with self._lock:
            p = self._props()
            code = self._code(p, setting)
            if self._state(p) != "standby":
                raise safety.Refused(f"Changing {setting} is blocked while the camera is {self._state(p)}.")
            entry = p.get(code)
            if not entry:
                raise safety.Refused(f"This camera does not report {setting}.")
            if not entry["writable"] or entry["enabled"] != 1:
                raise safety.Refused(f"The camera says {setting} cannot be changed in its current mode.")
            wire = self._wire(setting, entry, value)
            rc = self._op(_SET_VALUE, code, data=props.pack_value(entry["type"], wire))[0]
            if rc != OK:
                raise DeviceError(f"the camera refused {setting} = {value} (code {rc:#06x})")
            after = entry["value"]
            for _ in range(10):
                time.sleep(0.25)
                after = self._val(self._props(), code)
                if after == wire:
                    break
        return {"camera": self.name, "setting": setting, "before": _show(setting, entry["value"]), "asked": value,
                "after": _show(setting, after), "confirmed": after == wire}

    def record(self, action: str) -> dict:
        if action not in ("start", "stop"):
            raise safety.Refused("action must be 'start' or 'stop'")
        safety.require_operate(self.mode, f"Record {action}")
        with self._lock:
            p = self._props()
            before = self._state(p)
            want = "recording" if action == "start" else "standby"
            if before == want:
                note = "already recording" if action == "start" else "was not recording"
                return {"camera": self.name, "action": action, "state": before, "confirmed": True, "note": note}
            if before == "unknown":
                raise safety.Refused("The camera does not report whether it is recording, so the movie button "
                                     "is not pressed blind.")
            if action == "start" and self._card_ready(p) is False:
                raise safety.Refused("The camera cannot roll: no card is ready.")
            # The movie button toggles, so it is only pressed when the state is known to be the other one.
            for press in (_DOWN, _UP):
                rc = self._op(_CONTROL, C_MOVIE_BUTTON, data=props.pack_value(4, press))[0]
                if rc != OK:
                    raise DeviceError(f"the camera refused the movie button (code {rc:#06x})")
            state = before
            for _ in range(24):
                time.sleep(0.25)
                state = self._state(self._props())
                if state == want:
                    break
        return {"camera": self.name, "action": action, "state": state, "confirmed": state == want}
