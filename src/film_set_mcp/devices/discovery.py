"""Find every camera this project has a driver for on the local network."""

from __future__ import annotations

import ipaddress
from concurrent.futures import ThreadPoolExecutor

from .arri.discover import MAX_HOSTS, _probe as arri_probe, local_networks
from .red.discover import probe as red_probe
from .sony.discover import probe as sony_probe


def discover(cidr: str | None = None, timeout: float = 0.6) -> list[dict]:
    nets = [cidr] if cidr else local_networks()
    hosts = []
    for n in nets:
        net = ipaddress.ip_network(n, strict=False)
        if net.num_addresses > MAX_HOSTS:
            raise ValueError(f"{n} is too large to scan (limit {MAX_HOSTS} addresses)")
        hosts += [str(h) for h in net.hosts()]

    def look(ip: str) -> dict | None:
        return arri_probe(ip, timeout) or red_probe(ip, timeout) or sony_probe(ip, timeout)

    with ThreadPoolExecutor(max_workers=128) as pool:
        return [r for r in pool.map(look, hosts) if r]
