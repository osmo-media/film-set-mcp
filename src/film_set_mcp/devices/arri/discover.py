"""Find ARRI cameras on the local network by looking for their Web Remote."""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import subprocess
import urllib.request
from concurrent.futures import ThreadPoolExecutor

_MODELS = {1: "AMIRA", 2: "ALEXA Mini"}
MAX_HOSTS = 4096


def local_networks() -> list[str]:
    """IPv4 networks this machine sits on, e.g. ['192.168.4.0/22']."""
    nets = []
    try:
        text = subprocess.run(["ifconfig"], capture_output=True, text=True, timeout=5).stdout
        for ip, mask in re.findall(r"inet (\d+\.\d+\.\d+\.\d+) netmask (0x[0-9a-f]{8})", text):
            if ip.startswith("127."):
                continue
            bits = bin(int(mask, 16)).count("1")
            nets.append(str(ipaddress.ip_network(f"{ip}/{bits}", strict=False)))
    except (OSError, subprocess.SubprocessError):
        pass
    if not nets:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect(("10.255.255.255", 1))
            nets.append(str(ipaddress.ip_network(s.getsockname()[0] + "/24", strict=False)))
            s.close()
        except OSError:
            pass
    return [n for n in dict.fromkeys(nets) if ipaddress.ip_network(n).num_addresses <= MAX_HOSTS]


def _probe(ip: str, timeout: float) -> dict | None:
    try:
        with socket.create_connection((ip, 80), timeout=timeout):
            pass
        with urllib.request.urlopen(f"http://{ip}/", timeout=3) as r:
            if b"ARRI Web Remote" not in r.read(4096):
                return None
        with urllib.request.urlopen(f"http://{ip}/all.cgi", timeout=6) as r:
            v = json.loads(r.read())["variables"]
        kind = v.get("SystemCameraType", {}).get("value")
        return {"host": ip, "driver": "arri-webremote", "model": _MODELS.get(kind, f"ARRI type {kind}"),
                "serial": v.get("SystemCameraSerial", {}).get("value")}
    except (OSError, ValueError, KeyError):
        return None


def discover(cidr: str | None = None, timeout: float = 0.6) -> list[dict]:
    nets = [cidr] if cidr else local_networks()
    hosts = []
    for n in nets:
        net = ipaddress.ip_network(n, strict=False)
        if net.num_addresses > MAX_HOSTS:
            raise ValueError(f"{n} is too large to scan (limit {MAX_HOSTS} addresses)")
        hosts += [str(h) for h in net.hosts()]
    with ThreadPoolExecutor(max_workers=128) as pool:
        found = [r for r in pool.map(lambda h: _probe(h, timeout), hosts) if r]
    return found
