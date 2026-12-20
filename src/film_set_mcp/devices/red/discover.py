"""Find RED cameras on the local network by their RCP2 port."""

from __future__ import annotations

import socket

from .rcp2 import PORT, Rcp2, Rcp2Error


def probe(ip: str, timeout: float = 0.6) -> dict | None:
    try:
        with socket.create_connection((ip, PORT), timeout=timeout):
            pass
        info = Rcp2(ip, timeout=3).get(["CAMERA_INFO"]).get("CAMERA_INFO", {}).get("info")
        if not info:
            return None
        return {"host": ip, "driver": "red-rcp2", "model": (info.get("camera_type") or {}).get("str"),
                "serial": info.get("serial_number")}
    except (OSError, Rcp2Error):
        return None
