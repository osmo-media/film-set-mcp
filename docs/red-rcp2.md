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
- Writing 1 starts and 0 stops. **read**. Not yet fired on a real camera: the
  test KOMODO had no media in it. With media removed the driver refuses to roll. **seen**
- The driver treats media as ready only when the camera's status text is
  "Ready". What a camera with a card in it reports has not been seen yet. **guess**

## Not done yet

- The clip list. RCP2 has one. It has not been read on a camera with media.
- Audio levels.
- KOMODO-X and V-RAPTOR. Same protocol by RED's account, not tried here.
- The camera can also be shut down, restarted and its media formatted over
  RCP2. The driver has no path to any of those.
