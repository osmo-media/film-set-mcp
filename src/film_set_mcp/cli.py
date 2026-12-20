"""film-set: the same reads the MCP server offers, from a terminal. Handy on set and for testing.

  film-set discover [cidr]
  film-set status [camera]
  film-set check
  film-set clips [camera]
  film-set vars <pattern> [camera]
"""

from __future__ import annotations

import argparse
import json

from . import config, server
from .devices.arri.discover import discover


def main() -> None:
    p = argparse.ArgumentParser(prog="film-set", description="Osmo Film Set: read the set from a terminal.")
    sub = p.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("discover"); d.add_argument("cidr", nargs="?")
    for name in ("status", "clips"):
        s = sub.add_parser(name); s.add_argument("camera", nargs="?")
    sub.add_parser("check")
    v = sub.add_parser("vars"); v.add_argument("pattern"); v.add_argument("camera", nargs="?")
    a = p.parse_args()

    if a.cmd == "discover":
        out = discover(a.cidr)
    elif a.cmd == "check":
        out = server.set_check()
    else:
        cam = config.load().camera(a.camera)
        out = {"status": cam.status, "clips": cam.clips}[a.cmd]() if a.cmd != "vars" else cam.variables(a.pattern)
    print(json.dumps(out, indent=2, default=str))


if __name__ == "__main__":
    main()
