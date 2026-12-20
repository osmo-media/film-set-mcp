# How the RED driver talks to the camera

Marked **seen** (observed on a real KOMODO 6K, firmware 1.7.5, over WiFi),
**read** (from public sources, not yet seen here) or **guess**.

RED's KOMODO and DSMC3 cameras speak RCP2. RED publishes the protocol and the
parameter lists at red.com/developers. This driver was built by talking to a
camera, which describes itself well enough that nothing from RED's documents
is stored in this repository.

## Getting the camera on the network

`Menu > Communication > WiFi`, turn WiFi on, mode Infrastructure, pick the
network, enter the password, IP assignment automatic. The address shows on the
same screen once Status reads Connected. An address starting 169.254 means it
has not joined. **seen**

Ad-Hoc mode makes the camera its own hotspot instead. **read**

## Transport

- JSON over a WebSocket on port 9998. No password. **seen**
- The first message is `rcp_config` naming the client. **seen**
- A camera accepts a limited number of connections (eight, by public accounts).
  The driver opens one per call and closes it. **read**

## Reading

- `{"type": "rcp_get", "id": "ISO"}` returns several messages for that id: the
  number (`rcp_cur_int`, in `cur.val`), the display text (`rcp_cur_str`, in
  `display.str`), and for editable ones the limits (`..._edit_info`: `min`,
  `max`, `divider`, or `max_len` and `allowed_characters` for text). **seen**
- Numbers are integers with a divider. 23.976 fps is 24000 over 1001, 180
  degrees is 180000 over 1000. **seen**
- `rcp_get_parameters` lists every parameter the camera supports (493 on the
  test KOMODO). `rcp_get_types` lists its value tables. **seen**
- ND is in thousandths of a stop. The driver reports optical density (one stop
  is 0.3). **seen** for reading. The KOMODO has no built-in ND, so this is
  whatever was entered on the camera.

## Writing

- `{"type": "rcp_set", "id": "ISO", "value": 320}`. **seen**
- Confirmed by set and read back on the KOMODO: `EXPOSURE_ANGLE`, `ISO`,
  `COLOR_TEMPERATURE`, `TINT`, `SENSOR_FRAME_RATE`, `SLATE_SCENE`,
  `SLATE_TAKE`. **seen**
- Scene is limited to 8 characters, letters, digits and a dash, and take is a
  number from 1 to 999. The camera says so itself and the driver enforces it. **seen**

## Recording

- `RECORD_STATE` reads 0 not recording, 1 recording, 2 finalizing, 3
  pre-recording, 4 encoding. **seen** (0), rest from the camera's own tables.
- Writing 1 starts and 0 stops. A short clip was rolled and cut on the KOMODO
  over WiFi, confirmed by reading `RECORD_STATE` back. **seen**
- Media status went Removed, Inserted, Mounted, Formatting, Ready as a card was
  put in and formatted on the camera. The driver rolls only on Ready. **seen**
- With media removed the driver refuses to roll. **seen**
- A scene change sent while rolling did not take. The driver therefore changes
  nothing while rolling, clip labels included. Set scene and take before the
  roll. **seen**
- `CLIP_NAME` is the clip being written while rolling. In standby it is the
  name the next clip will get. **seen**

## Clips

`{"type": "rcp_get_clip_list"}` returns `rcp_cur_clip_list` with one entry per
clip: name, date, frame count, duration, frame rates, codec, resolution, ISO,
white balance and start and end timecode. **seen**

## Files and cloud upload

- The camera can upload its own footage to Frame.io or to S3 (which also takes
  a custom endpoint, for S3-compatible storage), set up under
  `Menu > Communication > Cloud Upload`. **read**
- The `CLOUD_UPLOAD_*` parameters report whether upload is on, the service, the
  connection status and how many clips are still waiting. The driver reads
  them, puts them under `upload` in the status, and raises an alert when upload
  is on but not connected, or when clips are still going up. **seen** with
  upload off. The status text while connected and uploading has not been seen,
  so the "not connected" alert is a **guess** about which words mean healthy.

### Pulling clips over the network

The camera runs an FTPS file server on port 21. `Menu > Communication > FTPS`
shows the user name and password and has a Media Access switch. **seen** on a
KOMODO 6K, firmware 1.7.5, over WiFi:

- Explicit TLS works. The camera signs its own certificate, so a client cannot
  verify it.
- The data connection must reuse the control connection's TLS session, or the
  transfer is refused. Plain `ftplib.FTP_TLS` does not do that; see the small
  subclass in `tools/red_pull.py`.
- Without a login the server answers `530 Login incorrect`.
- Layout: `/media/<reel>.RDM/<clip>.RDC/<clip>_001.mov` (or `.R3D`), next to a
  small `.rtn` thumbnail file.
- Speed: one 1.3 GB ProRes clip came down at about 22 MB per second on office
  WiFi, and the file size matched. One measurement, one network.

`tools/red_pull.py` pulls every clip and skips what it already has:

```
python3 tools/red_pull.py 192.168.1.51 ~/Desktop/clips --open
```

This is a script, not a tool on the server, so an agent cannot start a large
copy by accident and the login never sits in the server's config.

## Not done yet

- Audio levels.
- KOMODO-X and V-RAPTOR. Same protocol by RED's account, not tried here.
- The camera can also be shut down, restarted and its media formatted over
  RCP2. The driver has no path to any of those.
