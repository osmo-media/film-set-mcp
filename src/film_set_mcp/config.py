"""Which devices are on this set, and whether the agent may change anything.

Read from the file named by FILM_SET_CONFIG, else ~/.config/film-set/config.toml.
See config.example.toml. FILM_SET_MODE overrides the mode in the file.
"""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

from . import safety
from .devices.arri import ArriCamera
from .devices.lights import ArtNet, Fixture, Rig

DEFAULT_PATH = Path("~/.config/film-set/config.toml").expanduser()
_CAMERA_DRIVERS = {"arri-webremote": ArriCamera}


class FilmSet:
    def __init__(self, mode: str, cameras: dict, rig: Rig | None, source: str):
        self.mode, self.cameras, self.rig, self.source = mode, cameras, rig, source

    def camera(self, name: str | None):
        if not self.cameras:
            raise LookupError("No cameras are configured. Run camera_discover, then add one to the config file.")
        if name is None:
            if len(self.cameras) == 1:
                return next(iter(self.cameras.values()))
            raise LookupError(f"More than one camera is configured, name one of: {sorted(self.cameras)}")
        if name not in self.cameras:
            raise LookupError(f"No camera named '{name}'. Known: {sorted(self.cameras)}")
        return self.cameras[name]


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
        cameras[c["name"]] = _CAMERA_DRIVERS[driver](c["name"], c["host"], mode=mode)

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

    return FilmSet(mode, cameras, rig, str(path) if path.exists() else "(no config file)")
