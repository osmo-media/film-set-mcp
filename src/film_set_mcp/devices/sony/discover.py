"""Find Sony cameras on the local network.

A Sony camera with Remote Shooting on serves a small description of itself on
port 64321 with no login: model, firmware, and whether it wants the encrypted
login. Nothing else is readable without the login.
"""

from __future__ import annotations

import re
import socket
import urllib.request

DESC_PORT = 64321


def describe(ip: str, timeout: float = 3.0) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://{ip}:{DESC_PORT}/DigitalImagingDesc.xml", timeout=timeout) as r:
            text = r.read(65536).decode("utf-8", "replace")
    except (OSError, ValueError):
        return None

    def tag(name: str):
        m = re.search(rf"<{name}>([^<]*)</{name}>", text)
        return m.group(1).strip() if m else None

    model = tag("X_ModelName")
    if not model:
        return None
    return {"model": model, "firmware": tag("X_FirmwareVersion"), "protocol": tag("X_PTP_Versions"),
            "needs_login": tag("X_SSH_Support") == "Enable", "needs_pairing": tag("X_PTP_PairingNecessity") == "Necessary",
            "remote_control": tag("X_PTP_RemoteControlSupport") == "Enable"}


def probe(ip: str, timeout: float = 0.6) -> dict | None:
    try:
        with socket.create_connection((ip, DESC_PORT), timeout=timeout):
            pass
    except OSError:
        return None
    about = describe(ip)
    if not about:
        return None
    return {"host": ip, "driver": "sony-ptpip", "model": about["model"], "serial": None,
            "firmware": about["firmware"], "needs_login": about["needs_login"]}
