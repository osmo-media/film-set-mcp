#!/usr/bin/env python3
"""List or pull clips from a Sony camera's card over the network. Reading only: the card is not changed.

    python3 tools/sony_pull.py CAMERA_ADDRESS                      list what is on the card
    python3 tools/sony_pull.py CAMERA_ADDRESS DESTINATION          pull everything
    python3 tools/sony_pull.py CAMERA_ADDRESS DESTINATION A001C001 pull named clips
    add --open to open the first movie pulled (macOS)

The camera's login comes from FILM_SET_SONY_USER, FILM_SET_SONY_PASSWORD and
FILM_SET_SONY_FINGERPRINT (camera menu: Network > Network Option > Access
Authen. Info). Tested on an FX3. The camera stays usable while this runs.
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from film_set_mcp.devices.sony import SonyCamera  # noqa: E402


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        print(__doc__)
        return 2
    cam = SonyCamera("camera", args[0], timeout=30)
    try:
        if len(args) == 1:
            clips = cam.clips()
            for c in clips:
                print(f"slot {c['card']}  {c['name']:<24} {c['size_bytes'] / 1e6:9.1f} MB  {c['date']}  {c['resolution'] or ''}")
            print(len(clips), "on the card")
            return 0

        def show(name, got, total):
            print(f"\r{name}  {got / 1e6:.0f} of {total / 1e6:.0f} MB", end="", flush=True)

        done = cam.pull(os.path.expanduser(args[1]), names=args[2:] or None, progress=show)
        print()
        for d in done:
            print(("already here  " if d["skipped"] else f"{d['mb_per_s']:6.1f} MB/s  ") + d["file"])
        movies = [d["file"] for d in done if d["file"].lower().endswith((".mp4", ".mov", ".mxf"))]
        if "--open" in sys.argv and movies and sys.platform == "darwin":
            subprocess.run(["open", movies[0]])
        return 0
    finally:
        cam.close()


if __name__ == "__main__":
    sys.exit(main())
