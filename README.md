# Osmo Film Set MCP

Lets AI agents see and run a film set.

One [MCP](https://modelcontextprotocol.io) server. A common shape for each kind
of device (camera, light, later sound, video village and LED walls), and a
driver per brand underneath, so an agent can read a camera's status, check the
set before the first shot, change a setting, roll every camera at once and keep
the take log, without knowing what make of camera it is talking to.

Built by [Osmo](https://osmo.inc), a production studio in San Francisco, for our
own sets.

> **Early software that controls real equipment.** It is read only until you say
> otherwise, and it tells you what has and has not been tested on hardware. Read
> the safety section before you point it at a camera on a paid shoot.

## What works today

| Area | Driver | State |
|---|---|---|
| Camera | `arri-webremote`: ARRI AMIRA and ALEXA Mini | Tested on a real AMIRA: reading, changing settings, record start and stop, roll and cut with the take log. ALEXA Mini not yet tried. |
| Lights | Art-Net: any DMX light through an Art-Net node | Packet layout unit tested. Not yet run against a real light. |
| Camera | `red-rcp2`: RED KOMODO, and by RED's account KOMODO-X and V-RAPTOR | Tested on a real KOMODO 6K: reading, changing settings, record start and stop, the clip list, and the camera's cloud upload status (seen with upload off only). Clips can be pulled over WiFi with `tools/red_pull.py`. |
| Camera | `sony-ptpip`: Sony FX3, and by the same protocol FX30 and A7 series bodies | Tested on a real FX3 (firmware 7.01, Cine EI): reading, changing exposure index and shutter angle, record start and stop, card and record time left, the clip list, and pulling clips over WiFi with `tools/sony_pull.py`. No frame rate or timecode yet. Needs the camera's login in the config. |
| Sony, Blackmagic, Canon | planned | Each is one new driver. See [CONTRIBUTING](CONTRIBUTING.md). |
| Sound, video village, LED walls, the building | planned | |

Mixed sets work: an ARRI, a RED and a Sony show up side by side, `set_check` flags
settings that differ between them, and `set_roll` rolls both.

Tested on an AMIRA over WiFi: finding the camera on the network, full status,
the clip list, alerts, and changing then restoring shutter angle, EI, white
balance, tint, ND, frame rate, scene and take, rolling and cutting, and the
refusal to change a setting while rolling.

## What an agent can do

Read (always allowed):

| Tool | What it gives |
|---|---|
| `set_overview` | what is on this set and which mode the server is in |
| `set_check` | the check before the first shot: every alert, and every setting that differs between cameras |
| `camera_discover` | cameras found on the network |
| `camera_status` | state, image settings, timecode, media, power, heat, lens, audio, clip metadata |
| `camera_settings` | what can be changed, and the allowed values |
| `camera_clips` | the clips on the cards |
| `camera_alerts` | what a crew member should know right now, including takes still uploading on cameras that send footage to the cloud themselves |
| `camera_variables` | the camera's own readings by name, for anything the above leaves out |
| `take_log`, `take_report` | every take so far, and the camera report as a table |
| `lights_list` | the lights and what each can do |

Change (only in operate mode):

| Tool | What it does |
|---|---|
| `camera_set` | fps, shutter_angle, ei, white_balance, tint, nd, scene, take, production, director, operator |
| `camera_record` | start or stop one camera |
| `set_roll`, `set_cut` | roll or cut every camera at once, write scene and take to each, confirm each is really recording, log the take |
| `take_note` | add a note to a take, or circle it |
| `camera_set_variable` | a camera-native variable the common settings do not cover |
| `light_set`, `lights_blackout` | intensity and colour temperature |

## Safety

- **Read only by default.** In `observe` mode the agent cannot change anything. A person turns on `operate` in the server's settings. The agent cannot.
- **Nothing changes while rolling**, except the text that labels the clip (scene, take and so on).
- **Some things are never reachable, in any mode:** erase, format, delete, firmware, licenses, network and WiFi settings, power. The ARRI driver does not even learn the command that wipes a card.
- **Every change is read back from the device.** Results carry `confirmed`, and the agent is told never to report a change that was not confirmed.
- **Changes are paced.** See the note on rapid changes below.
- **Passwords are redacted.** See the note on the Web Remote below.

This does not make it safe to leave unattended. Someone who knows the camera
should be in the room.

## Install

One line. Needs [uv](https://docs.astral.sh/uv/) (`brew install uv`).

Claude Code:

```sh
claude mcp add osmo-film-set --scope user -- uvx --from git+https://github.com/osmo-media/osmo-film-set-mcp osmo-film-set-mcp
```

Any other MCP client (Claude Desktop, Cursor and so on), in its MCP config:

```json
{
  "mcpServers": {
    "osmo-film-set": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/osmo-media/osmo-film-set-mcp", "osmo-film-set-mcp"]
    }
  }
}
```

That is all. There is no account and nothing to sign in to. The server runs on
your computer, because it has to be on the same network as the cameras.

With no setup it looks for cameras on your network the first time it is asked,
names them A, B, C, and starts read only. To go further:

| Setting | What it does |
|---|---|
| `FILM_SET_CAMERAS=A=192.168.1.50,B=192.168.1.51` | name the cameras yourself instead of searching |
| `FILM_SET_MODE=operate` | let the agent change settings and roll. Leave it out to stay read only. |
| `~/.config/film-set/config.toml` | the full setup, lights included. See [config.example.toml](config.example.toml). |

With Claude Code, pass settings with `-e`, for example
`claude mcp add osmo-film-set -e FILM_SET_MODE=operate -- uvx ...`.

### From source

```sh
git clone https://github.com/osmo-media/osmo-film-set-mcp && cd osmo-film-set-mcp
uv venv --python 3.12 && uv pip install -e '.[dev]'
.venv/bin/python -m pytest          # runs against a stand-in camera, no hardware needed
.venv/bin/film-set discover         # the same reads from a terminal
.venv/bin/film-set status
```

## ARRI cameras

### Getting the camera on the network

The AMIRA and ALEXA Mini have WiFi and Ethernet. On the camera:
`MENU > System > Network / WiFi`, WiFi power on.

- **Client mode** joins an existing network (2.4 GHz, WPA2). The camera's address is under `INFO > Network info`.
- **Host mode** makes the camera its own network at `192.168.153.1`. The computer running the agent then needs a second link for internet, such as a phone plugged in by USB.
- **Ethernet:** a plain RJ45 socket on the AMIRA, the KC 153-S cable on the ALEXA Mini.

The AMIRA needs the WiFi Remote license (part of the Advanced and Premium
licenses) for any of this.

### How the driver works

These cameras serve a browser app, the Web Remote, that can read and change
almost everything on the camera. The driver makes the same plain HTTP requests
that app makes. It also reads the app itself, from your camera, to learn the
names and value tables it needs, so this repository ships none of ARRI's data
and a camera on different firmware describes itself. Details are in
[docs/arri-web-remote.md](docs/arri-web-remote.md).

This is not ARRI's documented route for third parties. That is the Camera
Access Protocol (CAP), available through the ARRI Partner Program. A CAP driver
would also cover the ALEXA 35 and add frame grabs, and is the right long-term
home for ARRI support here.

### Things to know

- **The Web Remote has no login.** Anyone on the same network as the camera can change its settings.
- **It hands out WiFi passwords.** The camera's status includes, in clear text, the password of the WiFi network it joined and its own hotspot password. This server redacts them. Other software on your network will not. Prefer a network you control, and turn the camera's WiFi off when you are done.
- **No picture.** The Web Remote carries no image, live or still. An agent can read the camera but cannot see the frame. That needs SDI capture or CAP.
- **Clips do not come off over the network.** The driver lists the clips on the card, but ARRI offers no clip download: its manuals describe the network as remote control only and point to a card reader for footage, and the published CAP feature list (1.17) has a clip list, the ALE file and JPG frame grabs but no file transfer. Offload the card.
- **Do not hammer it.** In testing, about eight changes a second for a minute (frame rate among them) left an AMIRA out of standby and refusing to roll until it was power cycled. The driver now leaves at least 0.3 seconds between writes. Treat frame rate changes with care.

## RED cameras

`Menu > Communication > WiFi`, mode Infrastructure, join the same network as
the computer, IP assignment automatic. RED publishes its control protocol
(RCP2) and the camera describes its own settings and limits, so the driver
reads those from the camera. It needs no password, which also means anyone on
the network can control the camera. Details are in
[docs/red-rcp2.md](docs/red-rcp2.md).

## Sony cameras

Sony locks network control behind a login by default, so a Sony camera needs
three values from its `Network > Network Option > Access Authen. Info` screen
in the config: user, password and fingerprint. The server logs in; an agent
never sees the login. Setup, the protocol and what is still unproven are in
[docs/sony-ptpip.md](docs/sony-ptpip.md).

Tested on one FX3 so far. Other Sony bodies should work the same way but
have not been tried.

## Adding a device

A camera driver is one class that fills in `Camera` in
[`src/film_set_mcp/devices/base.py`](src/film_set_mcp/devices/base.py), using the
common names and units documented there. The server, the tools and the safety
rules do not change. See [CONTRIBUTING](CONTRIBUTING.md).

## Layout

```
src/film_set_mcp/
  server.py              the MCP tools
  config.py              devices and mode, from a TOML file
  safety.py              the rules above
  takes.py               roll, cut and the take log
  cli.py                 film-set: the same reads from a terminal
  devices/base.py        the common camera shape
  devices/arri/          Web Remote client, camera driver, discovery
  devices/red/           RCP2 client, camera driver, discovery
  devices/lights/        Art-Net
docs/arri-web-remote.md  how the ARRI driver talks to the camera
docs/red-rcp2.md         how the RED driver talks to the camera
docs/sony-ptpip.md       how the Sony driver talks to the camera
tests/                   a stand-in camera and the tests that run against it
```

## License and trademarks

MIT. See [LICENSE](LICENSE).

ARRI, ALEXA, ALEXA Mini and AMIRA are trademarks of Arnold & Richter Cine
Technik GmbH & Co. Betriebs KG. RED, KOMODO and V-RAPTOR are trademarks of RED
Digital Cinema. Sony and Alpha are trademarks of Sony Group Corporation. This
project is not affiliated with, endorsed by or supported by ARRI, RED or Sony.
Art-Net is a trademark of Artistic Licence. Other names
belong to their owners.

Use it at your own risk. Nobody here is responsible for a missed take.
