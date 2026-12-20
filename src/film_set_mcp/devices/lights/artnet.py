"""Lights over Art-Net (DMX carried on the network).

Art-Net is an open standard, so this needs no vendor cooperation: any light
that takes DMX can be driven through an Art-Net node. A fixture is described
by where its channels start and what each channel does.

Not yet tested against real hardware. The packet layout is unit tested.
"""

from __future__ import annotations

import socket
from dataclasses import dataclass, field

PORT = 6454
_HEADER = b"Art-Net\x00"
_OP_DMX = 0x5000


def dmx_packet(universe: int, data: bytes, sequence: int = 0) -> bytes:
    """One ArtDmx packet. universe is the 15-bit port address."""
    if not 0 <= universe <= 0x7FFF:
        raise ValueError("universe must be 0 to 32767")
    if len(data) > 512:
        raise ValueError("a DMX universe holds 512 channels")
    if len(data) % 2:
        data += b"\x00"
    return (
        _HEADER
        + _OP_DMX.to_bytes(2, "little")
        + (14).to_bytes(2, "big")          # protocol version
        + bytes([sequence & 0xFF, 0])      # sequence, physical port
        + universe.to_bytes(2, "little")   # SubUni then Net
        + len(data).to_bytes(2, "big")
        + data
    )


class ArtNet:
    def __init__(self, target: str = "255.255.255.255", port: int = PORT):
        self.target, self.port = target, port
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        self._seq = 0
        self.universes: dict[int, bytearray] = {}

    def universe(self, n: int) -> bytearray:
        return self.universes.setdefault(n, bytearray(512))

    def send(self, n: int) -> None:
        self._seq = self._seq % 255 + 1
        self._sock.sendto(dmx_packet(n, bytes(self.universe(n)), self._seq), (self.target, self.port))


@dataclass
class Fixture:
    """channels maps a function to its offset from the start address (0 based).

    Known functions: intensity, cct, red, green, blue, white. Anything else can
    still be set by name with a raw 0 to 255 value.
    """
    name: str
    address: int                       # 1 to 512, as written on the light
    universe: int = 0
    channels: dict = field(default_factory=lambda: {"intensity": 0})
    cct_range: tuple = (2700, 6500)    # kelvin at DMX 0 and at DMX 255

    def levels(self, intensity=None, cct=None, **raw) -> dict[int, int]:
        """Channel number (1 based) -> 0..255 for the values given."""
        out = {}

        def put(function, level):
            if function not in self.channels:
                raise ValueError(f"{self.name} has no '{function}' channel (it has {sorted(self.channels)})")
            out[self.address + self.channels[function]] = max(0, min(255, int(round(level))))

        if intensity is not None:
            put("intensity", float(intensity) * 255 / 100)
        if cct is not None:
            lo, hi = self.cct_range
            put("cct", (float(cct) - lo) * 255 / (hi - lo))
        for function, level in raw.items():
            put(function, level)
        return out


class Rig:
    """The lights on this set."""

    def __init__(self, artnet: ArtNet, fixtures: list[Fixture]):
        self.artnet = artnet
        self.fixtures = {f.name: f for f in fixtures}
        self.state: dict[str, dict] = {f.name: {} for f in fixtures}

    def set(self, name: str, intensity=None, cct=None, **raw) -> dict:
        if name not in self.fixtures:
            raise ValueError(f"no light named '{name}'. Known: {sorted(self.fixtures)}")
        f = self.fixtures[name]
        levels = f.levels(intensity=intensity, cct=cct, **raw)
        uni = self.artnet.universe(f.universe)
        for channel, level in levels.items():
            uni[channel - 1] = level
        self.artnet.send(f.universe)
        for key, val in (("intensity", intensity), ("cct", cct), *raw.items()):
            if val is not None:
                self.state[name][key] = val
        return {"light": name, "sent": levels, "state": self.state[name]}

    def blackout(self) -> dict:
        for f in self.fixtures.values():
            if "intensity" in f.channels:
                self.artnet.universe(f.universe)[f.address + f.channels["intensity"] - 1] = 0
                self.state[f.name]["intensity"] = 0
        for n in {f.universe for f in self.fixtures.values()}:
            self.artnet.send(n)
        return {"blackout": sorted(self.fixtures)}

    def describe(self) -> list[dict]:
        return [{"name": f.name, "universe": f.universe, "address": f.address,
                 "functions": sorted(f.channels), "state": self.state[f.name]} for f in self.fixtures.values()]
