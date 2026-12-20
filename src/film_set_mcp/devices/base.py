"""The common shape every camera driver fills in.

An agent should be able to work a set without knowing the brand. Each driver
maps its camera onto these names and units:

  fps             frames per second the sensor runs at
  shutter_angle   degrees
  ei              exposure index (ISO number)
  white_balance   kelvin
  tint            green/magenta correction, driver units
  nd              optical density (0, 0.6, 1.2 ...)
  scene, take, production, director, operator   clip metadata text

status() returns a dict with these top-level keys (None where a camera has
no such thing): camera, state, recording, can_record, image, timecode, media,
power, temperature, lens, audio, metadata. A camera that uploads its own
footage adds upload (enabled, service, status, clips_waiting).
"""

from __future__ import annotations

from abc import ABC, abstractmethod

STATES = ("standby", "recording", "prerecord", "playback", "busy", "off", "unknown")


class DeviceError(Exception):
    """A device could not be reached or did not do what was asked."""


class Camera(ABC):
    name: str
    driver: str

    @abstractmethod
    def status(self) -> dict: ...

    @abstractmethod
    def settings(self) -> dict:
        """Every setting an agent may change, with current value and allowed values."""

    @abstractmethod
    def set(self, setting: str, value) -> dict: ...

    @abstractmethod
    def record(self, action: str) -> dict:
        """action is 'start' or 'stop'."""

    @abstractmethod
    def clips(self) -> list[dict]: ...

    @abstractmethod
    def alerts(self) -> list[dict]:
        """Things a crew member would want to know now. Each has level, code, message."""

    def variables(self, pattern: str = "") -> dict:
        """Driver-native readings, for anything the common shape does not cover."""
        return {}

    def set_variable(self, name: str, value) -> dict:
        raise NotImplementedError(f"{self.driver} has no raw write")


def alert(level: str, code: str, message: str) -> dict:
    return {"level": level, "code": code, "message": message}
