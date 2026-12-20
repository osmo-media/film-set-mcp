"""Roll and cut every camera at once, and keep the take log a camera report is made from.

A take records what was true when the cameras rolled: scene and take, each
camera's settings, whether each one confirmed it was recording, and once cut,
the clip each one wrote. Takes are appended to a JSON Lines file so the log
survives a restart.
"""

from __future__ import annotations

import json
import os
import time
from datetime import datetime
from pathlib import Path

from . import safety
from .devices.arri.webremote import WebRemoteError


def _log_path() -> Path:
    return Path(os.environ.get("FILM_SET_STATE", "~/.local/state/film-set")).expanduser() / "takes.jsonl"


class TakeLog:
    def __init__(self, path: Path | None = None):
        self.path = path or _log_path()
        self.open_take: dict | None = None

    def all(self) -> list[dict]:
        if not self.path.exists():
            return []
        latest: dict[str, dict] = {}
        for line in self.path.read_text().splitlines():
            if line.strip():
                t = json.loads(line)
                latest[t["id"]] = t          # a later line for the same take replaces the earlier one
        return list(latest.values())

    def _write(self, take: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a") as f:
            f.write(json.dumps(take) + "\n")

    def roll(self, cameras: dict, mode: str, scene: str | None = None, take: str | None = None) -> dict:
        safety.require_operate(mode, "Rolling")
        if not cameras:
            raise LookupError("No cameras are configured.")
        if self.open_take:
            raise safety.Refused(f"Take {self.open_take['id']} is still rolling. Cut first.")
        entry = {"id": datetime.now().strftime("%Y%m%d-%H%M%S"), "scene": scene, "take": take,
                 "rolled_at": datetime.now().isoformat(timespec="seconds"), "cut_at": None,
                 "circled": False, "notes": [], "cameras": {}}
        started = time.time()
        for name, cam in cameras.items():
            rec = {"rolling": False, "error": None, "image": None, "clip": None, "clips_before": []}
            try:
                for key, val in (("scene", scene), ("take", take)):
                    if val is not None:
                        cam.set(key, val)
                rec["image"] = cam.status()["image"]
                rec["clips_before"] = [c["name"] for c in cam.clips()]
                rec["rolling"] = bool(cam.record("start")["confirmed"])
            except (safety.Refused, WebRemoteError) as e:
                rec["error"] = str(e)
            entry["cameras"][name] = rec
        entry["_started"] = started
        self.open_take = entry
        self._write(entry)
        rolling = [n for n, r in entry["cameras"].items() if r["rolling"]]
        return {"take_id": entry["id"], "scene": scene, "take": take, "rolling": rolling,
                "not_rolling": {n: r["error"] or "did not confirm" for n, r in entry["cameras"].items() if not r["rolling"]},
                "all_rolling": len(rolling) == len(cameras)}

    def cut(self, cameras: dict, mode: str) -> dict:
        safety.require_operate(mode, "Cutting")
        entry = self.open_take
        if not entry:      # the server may have restarted mid-take: pick the take back up from the log
            takes = self.all()
            entry = takes[-1] if takes and takes[-1].get("cut_at") is None else None
        if not entry:
            raise safety.Refused("Nothing is rolling that this server started.")
        stopped = {}
        for name, cam in cameras.items():
            rec = entry["cameras"].setdefault(name, {"rolling": False, "error": None, "image": None, "clip": None, "clips_before": []})
            try:
                stopped[name] = bool(cam.record("stop")["confirmed"])
                new = [c for c in cam.clips() if c["name"] not in rec["clips_before"]]
                rec["clip"] = new[-1] if new else None
            except (safety.Refused, WebRemoteError) as e:
                stopped[name] = False
                rec["error"] = str(e)
        entry["cut_at"] = datetime.now().isoformat(timespec="seconds")
        entry["seconds"] = round(time.time() - entry.pop("_started", time.time()), 1)
        for rec in entry["cameras"].values():
            rec.pop("clips_before", None)
        self.open_take = None
        self._write(entry)
        return {"take_id": entry["id"], "seconds": entry["seconds"], "stopped": stopped,
                "clips": {n: (r["clip"] or {}).get("name") for n, r in entry["cameras"].items()},
                "all_stopped": all(stopped.values())}

    def note(self, take_id: str | None, note: str | None = None, circled: bool | None = None) -> dict:
        takes = self.all()
        if not takes:
            raise LookupError("There are no takes yet.")
        entry = takes[-1] if take_id is None else next((t for t in takes if t["id"] == take_id), None)
        if entry is None:
            raise LookupError(f"No take with id '{take_id}'.")
        if note:
            entry["notes"].append(note)
        if circled is not None:
            entry["circled"] = bool(circled)
        self._write(entry)
        return {"take_id": entry["id"], "circled": entry["circled"], "notes": entry["notes"]}

    def report(self) -> str:
        """A camera report in Markdown: one row per camera per take."""
        rows = ["| Scene | Take | Cam | Clip | Length | FPS | Shutter | EI | WB | ND | Circled | Notes |",
                "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for t in self.all():
            for name, r in t["cameras"].items():
                img = r.get("image") or {}
                clip = r.get("clip") or {}
                length = f"{clip['seconds']}s" if clip.get("seconds") is not None else (f"{t['seconds']}s" if t.get("seconds") else "")
                rows.append("| " + " | ".join(str(x if x is not None else "") for x in (
                    t.get("scene"), t.get("take"), name, clip.get("name") or ("NOT RECORDED" if not r.get("rolling") else ""),
                    length, img.get("fps"), img.get("shutter_angle"), img.get("ei"), img.get("white_balance"), img.get("nd"),
                    "yes" if t.get("circled") else "", "; ".join(t.get("notes", [])))) + " |")
        return "\n".join(rows) if len(rows) > 2 else "No takes logged yet."
