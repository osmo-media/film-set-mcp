# Sony cameras over the network (PTP/IP)

How the `sony-ptpip` driver talks to Sony Alpha and Cinema Line cameras that
have network remote control (FX3, FX30, A7 series and others).

Each line says where it comes from:

- **seen**: observed on a real ILME-FX3, firmware 7.01, on office WiFi
- **read**: from Sony's public help guides, the public PTP and PTP/IP
  standards, or what open projects report their cameras sending
- **guess**: inferred, not yet checked

**State: tested on a real FX3.** Finding the camera, the login, reading,
changing exposure index and shutter angle, and record start and stop were all
run on the camera and confirmed by reading back. Changing white balance,
aperture, plain ISO and shutter speed is built the same way but has not been
run on it. The driver contains no Sony code or data tables.

## Getting the camera on the network

On the camera (menu names from the FX3):

1. `Network > Wi-Fi > Wi-Fi Connect > On`, then `Access Point Set.` and join the
   same network as the computer. WiFi through an access point needs firmware
   4.00 or later on the FX3. **read**
2. `Network > Cnct./Remote Sht > Remote Shoot Function > Remote Shooting > On`. **read**
3. `Network > Network Option > Access Authen. Info` shows a user name, a
   password and a fingerprint. Put all three in the config. **seen** (the screen)

```toml
[[camera]]
name = "C"
driver = "sony-ptpip"
host = "192.168.1.52"
user = "..."
password = "..."
fingerprint = "..."
```

Or set `FILM_SET_SONY_USER`, `FILM_SET_SONY_PASSWORD` and
`FILM_SET_SONY_FINGERPRINT`, which a camera found on the network uses.

The login stays in the server's config. An agent using the server never sees it.

## What answers without a login

- SSDP search for `urn:schemas-sony-com:service:DigitalImaging:1` is answered
  with a location on port 64321. **seen**
- `http://<camera>:64321/DigitalImagingDesc.xml` gives the model, firmware,
  protocol version (3.00 on the FX3), whether pairing is needed, and whether the
  encrypted login is required. **seen**
- With the login on, the only other open port is 22 (SSH). The control port
  15740 is closed to the network. **seen**

## The login

- With Access Authen. on (the default), control runs through an SSH login with
  the camera's user name and password, forwarding a local port to the camera's
  own port 15740. **read**
- The fingerprint on the camera's screen is the SHA256 fingerprint of its SSH
  key, in base64 without padding (43 characters). **seen**: it matched the key
  the FX3 presented.
- The driver reads the camera's key, compares it with the fingerprint from the
  config, and only then starts the login. A camera presenting a different key
  gets nothing. The password goes to the system `ssh` through a helper that
  reads it from an environment variable of that one process: it is not on a
  command line and not written to disk.
- With Access Authen. off the camera asks for pairing instead. What pairing
  looks like on the wire is not known here, so that route (`direct = true`) may
  be refused. **read**

## The protocol

PTP/IP: two TCP connections to port 15740, one for commands and one for events. **read**

| Step | Operation |
|---|---|
| Open a session | `0x1002` |
| Sony handshake | `0x9201` with 1, then 2; `0x9202` with the version (300, falling back to 200), repeated while the camera says busy; `0x9201` with 3 |
| List every property | `0x9209` |
| Set a property | `0x9205`, property code as the parameter, value as data |
| Press a control | `0x9207`, control code as the parameter, 2 for down and 1 for up |

All **read**.

| Thing | Code | On the wire | |
|---|---|---|---|
| ISO | `0xD21E` | low 24 bits; `0xFFFFFF` is auto | **read**; switched off in Cine EI |
| Exposure index | `0xD022` | the number | **seen**: read, changed, read back |
| Shutter angle | `0xD00E` | thousandths of a degree | **seen**: read, changed, read back |
| Shutter speed | `0xD20D` | numerator in the high 16 bits, denominator in the low 16; all ones when the camera works in angle | **read** |
| Colour temperature | `0xD20F` | kelvin | **seen** (read only) |
| White balance mode | `0x5005` | `0x8012` is colour temperature | **seen** (read only) |
| Aperture | `0x5007` | f-number times 100; `0xFFFE` with a manual lens | **seen** (the blank value) |
| Recording | `0xD21D` | 1 while recording | **seen** |
| Battery | `0xD218` | percent | **seen** |
| Card slot 1, slot 2 | `0xD248`, `0xD256` | 1 with a card, 2 without | **seen** with one card; which slot is which is a **guess** |
| Record time left | `0xD24A` | seconds | **seen**: 3737 with a card, 0 without |
| Clip name | `0xE00B` | text | **seen**; whether it is the last or the next clip is not known |
| Movie button | `0xD2C8` | a control: 2 down, 1 up | **seen**: rolls and cuts |

Each property comes with flags. The driver changes one only when the camera
marks it settable and enabled (flag 1). In Cine EI the FX3 marks ISO and
shutter speed disabled and offers exposure index and shutter angle instead;
the driver follows that. With no card the movie button is accepted and nothing
happens, so the driver checks the card first.

## What the driver does with it

- Reads ISO or exposure index, shutter angle or speed, white balance, aperture,
  battery, the card and record time left, and whether the camera is recording.
- Changes ISO or exposure index, shutter angle, shutter speed, white balance
  and aperture, only to a value the camera itself lists as allowed right now,
  and reads it back.
- Warns when no card is ready or record time is short.
- Starts and stops recording by pressing the movie button. The button toggles,
  so it is pressed only when the camera reports the opposite state, and the
  result is confirmed by reading the state again.
- Refuses changes while the camera is recording, like the other drivers.

## Not done yet

- Frame rate, codec, timecode, clip list.
- The live picture, which these cameras can send over the same connection.
- Raw property writes. The driver only changes the settings above.
