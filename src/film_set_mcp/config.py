"""Which devices are on this set, and whether the agent may change anything.

Read from the file named by FILM_SET_CONFIG, else ~/.config/film-set/config.toml.
See config.example.toml. FILM_SET_MODE overrides the mode in the file.

No config file is needed to get started. FILM_SET_CAMERAS names cameras in one
line (A=192.168.1.50,B=192.168.1.51, any supported brand), and with nothing configured at all the
server looks for cameras on the local network the first time it is asked.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

from . import safety
from .devices.arri import ArriCamera
from .devices.red import RedCamera
from .devices.sony import SonyCamera
from .devices.lights import ArtNet, Fixture, Rig

DEFAULT_PATH = Path("~/.config/film-set/config.toml").expanduser()
_CAMERA_DRIVERS = {"arri-webremote": ArriCamera, "red-rcp2": RedCamera, "sony-ptpip": SonyCamera}
# Per-camera keys a driver takes beyond name and host. Logins stay in the config, never in what an agent sees.
_DRIVER_OPTIONS = {"sony-ptpip": ("user", "password", "fingerprint", "direct")}


class FilmSet:
    def __init__(self, mode: str, cameras: dict, rig: Rig | None, source: str):
        self.mode, self.cameras, self.rig, self.source = mode, cameras, rig, source
        self.configured = bool(cameras)     # cameras were named by a person, so do not go looking
        self.searched = False

    def find_cameras(self) -> None:
        """With nothing configured, look for cameras on the local network once and name them A, B, C."""
        if self.cameras or self.searched or self.configured:
            return
        self.searched = True
        from .devices.discovery import discover
        for i, found in enumerate(sorted(discover(), key=lambda f: f["host"])):
            name = chr(ord("A") + i)
            self.cameras[name] = _CAMERA_DRIVERS[found["driver"]](name, found["host"], mode=self.mode)
        if self.cameras:
            self.source = "found on the network"

    def camera(self, name: str | None):
        self.find_cameras()
        if not self.cameras:
            raise LookupError("No camera was found on the network and none is configured. Check the camera's WiFi or cable, "
                              "or name it with FILM_SET_CAMERAS=A=<address>.")
        if name is None:
            if len(self.cameras) == 1:
                return next(iter(self.cameras.values()))
            raise LookupError(f"More than one camera is configured, name one of: {sorted(self.cameras)}")
        if name not in self.cameras:
            raise LookupError(f"No camera named '{name}'. Known: {sorted(self.cameras)}")
        return self.cameras[name]


def _camera_at(name: str, host: str, mode: str):
    """A camera named only by address: ask it what it is. host may be red:, arri: or sony:<address>."""
    brand, _, rest = host.partition(":")
    if brand in ("red", "arri", "sony"):
        return {"red": RedCamera, "arri": ArriCamera, "sony": SonyCamera}[brand](name, rest, mode=mode)
    from .devices.red.discover import probe
    from .devices.sony.discover import probe as sony_probe
    if probe(host):
        return RedCamera(name, host, mode=mode)
    return SonyCamera(name, host, mode=mode) if sony_probe(host) else ArriCamera(name, host, mode=mode)


def load(path: str | os.PathLike | None = None) -> FilmSet:
    path = Path(path or os.environ.get("FILM_SET_CONFIG") or DEFAULT_PATH).expanduser()
    data = tomllib.loads(path.read_text()) if path.exists() else {}
    mode = os.environ.get("FILM_SET_MODE") or data.get("mode", safety.OBSERVE)
    if mode not in safety.MODES:
        raise ValueError(f"mode must be one of {safety.MODES}, not '{mode}'")

    cameras = {}
    for c in data.get("camera", []):
        driver = c.get("driver", "arri-webremote")
        if driver not in _CAMERA_DRIVERS:
            raise ValueError(f"unknown camera driver '{driver}'. Known: {sorted(_CAMERA_DRIVERS)}")
        options = {k: c[k] for k in _DRIVER_OPTIONS.get(driver, ()) if k in c}
        cameras[c["name"]] = _CAMERA_DRIVERS[driver](c["name"], c["host"], mode=mode, **options)

    for pair in filter(None, (x.strip() for x in os.environ.get("FILM_SET_CAMERAS", "").split(","))):
        name, _, host = pair.rpartition("=")
        name = name or chr(ord("A") + len(cameras))
        cameras[name] = _camera_at(name, host, mode)

    rig = None
    if data.get("light"):
        net = data.get("artnet", {})
        fixtures = [
            Fixture(name=l["name"], address=int(l["address"]), universe=int(l.get("universe", 0)),
                    channels=dict(l.get("channels", {"intensity": 0})),
                    cct_range=tuple(l.get("cct_range", (2700, 6500))))
            for l in data["light"]
        ]
        rig = Rig(ArtNet(net.get("target", "255.255.255.255"), int(net.get("port", 6454))), fixtures)

    source = str(path) if path.exists() else ("FILM_SET_CAMERAS" if cameras else "(no config file)")
    return FilmSet(mode, cameras, rig, source)
