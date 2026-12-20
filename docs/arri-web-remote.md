# How the ARRI driver talks to the camera

Worked out on 2026-12-20 from an AMIRA (camera type 1) on WiFi, by reading the
Web Remote app the camera serves at `http://<camera>/webremote.html` and then
making the same requests. Nothing here comes from ARRI documentation.

Marked **seen** where it was observed on the camera, **read** where it comes
only from the app's code, **guess** where it is inferred.

## Transport

Plain HTTP on port 80, JSON bodies, no login. (**seen**)

| Call | Purpose | Notes |
|---|---|---|
| `GET /all.cgi` | every variable | about 260 KB, 1,042 variables, under a second. **seen** |
| `GET /update.cgi?id=N` | only what changed | answers in about 0.2 s with a handful of variables. `id` came back 0 every time. The app refetches everything on an "Invalid id" error. **seen** |
| `POST /set.cgi` | write one variable | body `{"Name": value}`, reply `{"result": 1}` on success. **seen** |
| `POST /call.cgi` | fire a command | body `{"command": "<id>", "set": {}}`. **read**, not yet fired |
| `GET /wait.cgi` | wait for a command's result | **read**, unused so far |
| `GET /license.cgi` | license check the landing page makes | answered "Invalid request" to a bare GET. **seen** |

Other open ports on the camera: 22, 5055 (CAP), 9000. Not touched.

## Variables

Each entry in `all.cgi` looks like:

```json
"ExposureIndex": {"value": 9, "type": "enumint", "min": 0, "max": 13, "textid": [...], "readonly": 0}
```

- `readonly` says whether the camera accepts a write. **seen**
- `min` and `max` bound numbers, and bound the index for enums. **seen**
- Enums travel as an index. The label tables live in the app's code, not in the
  reply. The driver reads them from the camera's own app on first contact
  (`model.py`): 96 tables on the test AMIRA, along with each variable's type
  name and the column layout of table variables such as the clip list. Nothing
  of ARRI's is stored in this repository. What it learns is cached under
  `~/.cache/film-set/arri/`, keyed to the app version the camera serves. **seen**

Settings confirmed writable and read back (**seen**): `ShutterNominal`,
`ExposureIndex`, `WBCurrentKelvin`, `WBCurrentColorComp`, `NDFilterPosition`,
`FPSNominal`, `MetadataScene`, `MetadataTake`, `GuiDesignIsNightStyle`.

Things to know:

- `MajorState` is the camera's state: `STBY`, `REC`, `PRERECORD`, `PLAYBACK`,
  `IDLE`, `FORMAT`, `DELETE_CLIP`, `UPDATE`, `SHUTDOWN`. **seen** (STBY), rest **read**
- `RecordingIsPossible` was false on a camera sitting in standby with a ready
  card. The app only reads it in playback, so the driver does the same. **seen** / **read**
- `Card?CapacityRemain_Raw` tracks seconds of record time left at the current
  format (579 with 22% of a 256 GB card free at UHD ProRes 422 HQ). **guess**
- `ClipTableCard?` rows: frames, seconds, fps, project rate, codec, a flag,
  sensor format, short format, then start timecode as four numbers, one more
  number of unknown meaning, a drop-frame flag, and the file name. The timecode
  columns are a **guess** that fits both clips on the test card.
- `NetworkWLanClientPassword` holds the joined network's WiFi password in clear
  text, and `WLanPassword` the camera's own. Anyone on the network can read
  them. The server redacts both. **seen**

## Commands

The app does not send command names. Each button sends an opaque id, with
optional variable names whose current values ride along in `set`.
The app has 23 commands. The driver learns the ids of 22 from the camera:
RecordingStart, RecordingStop, AutoWB, StillCapture, PlayBackPrepare,
PlayBackGo, PlayBackStop, PlayBackSkipClip, PlayBackEnd, PlayBackQuick,
PreRecActivate, PreRecCancel, AutoIrisAct, IrisAdjust, AudioGainRel,
StopMotionFrameTrigger, PathZoomPos, UserListAction, UserMsgStateClear,
UserSwitchAssign, EiSwitchAssign, WbSwitchAssign.

The 23rd is MediumErase (wipe a card). The driver skips it while reading the
app, so nothing here can call it. The driver only uses RecordingStart and
RecordingStop.

RecordingStart and RecordingStop work on a real AMIRA: a 5 second clip was
rolled and cut over WiFi, and roll and cut through the take log were run after
it. **seen**

The reply to a command does not tell you whether it worked. Seen on the AMIRA:

| What happened | Reply |
|---|---|
| start, camera rolled | `error: "Operation started."` |
| stop, camera stopped | `result: 2, error: "Unknown error"` |
| start, camera refused (stuck out of standby) | `result: 7, error: "Unknown error"` |

So the driver ignores the reply and reads `MajorState` back until it shows
`REC` or `STBY`. If it never does, the result carries `confirmed: false`.

## Rapid changes

Around eight writes a second for about a minute (shutter, EI, white balance,
tint, ND, frame rate and the night style toggle in a loop) left the test AMIRA
with `MajorState` at `IDLE` instead of `STBY` and `MessageEventTCRestoreIsActive`
set. Every setting read back at its original value and no writable variable
differed from before, but the camera did not return to standby on its own in
the twenty minutes it was watched, and it refused to roll. A power cycle
brought it back to standby. The cause is not pinned down. Timecode was set to
regenerate from an external source that was not connected, which may be part
of it. The driver now spaces writes at least 0.3 seconds apart and reports the
state as `busy`. **seen**

## What the Web Remote does not give

- No picture. Not live, not a frame grab over the network.
- No file transfer. Clips stay on the card.

Both are things CAP is said to cover (frame grabs as JPG, per ARRI's public
feature list).

## Not yet known

- Whether the ALEXA Mini (camera type 2) answers the same way. The app is shared, so probably.
- What `call.cgi` returns for a record start on a real camera.
- Codec and resolution changes: the app goes through `...Prepare` variables and a confirm step. Not mapped.
- Look files, framelines, user buttons, playback: readable, not wired up.
