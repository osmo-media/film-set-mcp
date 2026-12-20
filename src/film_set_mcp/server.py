"""Osmo Film Set MCP server.

Read tools always work. Tools that change anything are refused unless a person
has set mode = "operate" in the config. Erase, format, firmware and network
settings are not reachable at all.
"""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from . import config, safety
from .takes import TakeLog
from .devices.arri.discover import discover
from .devices.arri.webremote import WebRemoteError

mcp = MCPServer(
    "osmo-film-set",
    title="Osmo Film Set",
    instructions=(
        "Osmo Film Set MCP. Start with set_overview. Reading is always allowed. Changing a "
        "setting, rolling, or driving lights needs the server in 'operate' mode, which only a "
        "person can turn on. Nothing can be changed on a camera while it is recording except "
        "clip metadata text. Never tell the crew a change happened unless the result says "
        "confirmed: true."
    ),
)

_set: config.FilmSet | None = None
_takes = TakeLog()


def film_set() -> config.FilmSet:
    global _set
    if _set is None:
        _set = config.load()
    _set.find_cameras()
    return _set


def _guard(fn):
    """Turn expected failures into a plain answer the agent can act on."""
    try:
        return fn()
    except safety.Refused as e:
        return {"ok": False, "refused": str(e)}
    except (WebRemoteError, LookupError, ValueError) as e:
        return {"ok": False, "error": str(e)}


_COMPARE = ("fps", "project_rate", "shutter_angle", "ei", "white_balance", "tint", "codec", "resolution", "look")


@mcp.tool()
def set_overview() -> dict:
    """What is on this set: the mode (observe or operate), the cameras and the lights."""
    s = film_set()
    cams = []
    for name, cam in s.cameras.items():
        try:
            st = cam.status()
            cams.append({"name": name, "model": st["camera"]["model"], "serial": st["camera"]["serial"],
                         "host": cam.host, "state": st["state"], "reachable": True})
        except WebRemoteError as e:
            cams.append({"name": name, "host": cam.host, "reachable": False, "error": str(e)})
    return {"mode": s.mode, "config": s.source, "cameras": cams,
            "lights": s.rig.describe() if s.rig else []}


@mcp.tool()
def set_check() -> dict:
    """The check to run before the first shot and between setups.

    Lists every alert on every camera (media, power, heat, cannot record, audio
    clipping) and every image setting that differs between cameras.
    """
    s = film_set()
    alerts, images, unreachable = [], {}, []
    for name, cam in s.cameras.items():
        try:
            alerts += [{"camera": name, **a} for a in cam.alerts()]
            images[name] = cam.status()["image"]
        except WebRemoteError as e:
            unreachable.append({"camera": name, "error": str(e)})
    mismatches = []
    for key in _COMPARE:
        values = {n: img.get(key) for n, img in images.items()}
        if len({str(v) for v in values.values()}) > 1:
            mismatches.append({"setting": key, "values": values})
    order = {"critical": 0, "warning": 1, "info": 2}
    alerts.sort(key=lambda a: order.get(a["level"], 3))
    return {"ready": not unreachable and not mismatches and not any(a["level"] == "critical" for a in alerts),
            "alerts": alerts, "mismatches": mismatches, "unreachable": unreachable}


@mcp.tool()
def camera_discover(cidr: str | None = None) -> dict:
    """Scan the local network for cameras. cidr (e.g. 192.168.4.0/22) narrows or redirects the scan."""
    return _guard(lambda: {"found": discover(cidr)})


@mcp.tool()
def camera_status(camera: str | None = None) -> dict:
    """Everything about one camera right now: state, image settings, timecode, media, power, heat, lens, audio, metadata."""
    return _guard(lambda: film_set().camera(camera).status())


@mcp.tool()
def camera_settings(camera: str | None = None) -> dict:
    """The settings an agent can change on this camera, each with its current value and what is allowed."""
    return _guard(lambda: film_set().camera(camera).settings())


@mcp.tool()
def camera_clips(camera: str | None = None) -> dict:
    """The clips on the camera's cards: name, length, frame rate, codec, resolution."""
    return _guard(lambda: {"clips": film_set().camera(camera).clips()})


@mcp.tool()
def camera_alerts(camera: str | None = None) -> dict:
    """What a crew member should know about this camera right now."""
    return _guard(lambda: {"alerts": film_set().camera(camera).alerts()})


@mcp.tool()
def camera_variables(pattern: str, camera: str | None = None) -> dict:
    """Driver-native readings whose name matches a regular expression, for anything camera_status leaves out.

    Example patterns: 'Audio', '^Look', 'Frameline', 'UserButton'. Passwords are redacted.
    """
    def run():
        found = film_set().camera(camera).variables(pattern)
        if len(found) > 200:
            return {"ok": False, "error": f"{len(found)} variables match, narrow the pattern", "sample": sorted(found)[:40]}
        return {"variables": found}
    return _guard(run)


@mcp.tool()
def camera_set(setting: str, value: str | float | bool, camera: str | None = None) -> dict:
    """Change one camera setting. Needs operate mode. Refused while recording, except clip metadata text.

    setting: fps, shutter_angle, ei, white_balance, tint, nd, scene, take, production, director, operator.
    The result includes before, after and confirmed (the camera was read back).
    """
    return _guard(lambda: film_set().camera(camera).set(setting, value))


@mcp.tool()
def camera_record(action: str, camera: str | None = None) -> dict:
    """Start or stop recording (action: 'start' or 'stop'). Needs operate mode. confirmed tells you the camera's state changed."""
    return _guard(lambda: film_set().camera(camera).record(action))


@mcp.tool()
def camera_set_variable(name: str, value: str | float | bool, camera: str | None = None) -> dict:
    """Write a driver-native variable that camera_set does not cover. Needs operate mode.

    Network, password, license, erase, format, firmware and power variables are always refused.
    """
    return _guard(lambda: film_set().camera(camera).set_variable(name, value))


@mcp.tool()
def set_roll(scene: str | None = None, take: str | None = None) -> dict:
    """Roll every camera at once. Needs operate mode.

    Writes scene and take to each camera first (so the clips carry them), starts each one,
    and checks each really is recording. all_rolling is false if any camera did not confirm:
    say so out loud, never assume. Opens an entry in the take log.
    """
    s = film_set()
    return _guard(lambda: _takes.roll(s.cameras, s.mode, scene, take))


@mcp.tool()
def set_cut() -> dict:
    """Stop every camera and close the take: logs how long it ran and the clip each camera wrote. Needs operate mode."""
    s = film_set()
    return _guard(lambda: _takes.cut(s.cameras, s.mode))


@mcp.tool()
def take_note(note: str | None = None, circled: bool | None = None, take_id: str | None = None) -> dict:
    """Add a note to a take or circle it as a keeper. With no take_id it applies to the latest take."""
    return _guard(lambda: _takes.note(take_id, note, circled))


@mcp.tool()
def take_log() -> dict:
    """Every take logged so far: scene, take, times, each camera's settings and clip, notes, circled."""
    return _guard(lambda: {"takes": _takes.all()})


@mcp.tool()
def take_report() -> str:
    """The camera report so far, as a Markdown table (one row per camera per take)."""
    return _takes.report()


@mcp.tool()
def lights_list() -> dict:
    """The lights on this set and what each one can do."""
    s = film_set()
    return {"lights": s.rig.describe() if s.rig else [], "note": None if s.rig else "No lights are configured."}


@mcp.tool()
def light_set(light: str, intensity: float | None = None, cct: float | None = None) -> dict:
    """Set a light's intensity (0 to 100 percent) and/or colour temperature (kelvin). Needs operate mode."""
    def run():
        s = film_set()
        safety.require_operate(s.mode, f"Changing light {light}")
        if not s.rig:
            raise LookupError("No lights are configured.")
        return s.rig.set(light, intensity=intensity, cct=cct)
    return _guard(run)


@mcp.tool()
def lights_blackout() -> dict:
    """Take every light's intensity to zero. Needs operate mode."""
    def run():
        s = film_set()
        safety.require_operate(s.mode, "Blackout")
        if not s.rig:
            raise LookupError("No lights are configured.")
        return s.rig.blackout()
    return _guard(run)


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
