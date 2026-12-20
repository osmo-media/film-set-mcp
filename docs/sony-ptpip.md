# Sony cameras over the network (PTP/IP)

How the `sony-ptpip` driver talks to Sony Alpha and Cinema Line cameras that
have network remote control (FX3, FX30, A7 series and others).

Each line says where it comes from:

- **seen**: observed on a real ILME-FX3, firmware 7.01, on office WiFi
- **read**: from Sony's public help guides, the public PTP and PTP/IP
  standards, or what open projects report their cameras sending
- **guess**: inferred, not yet checked

**State: reading works on a real FX3. Changing settings and recording have not
been run on one yet.** Finding the camera, the login, the handshake (version
300) and the property list (409 properties) are **seen**. Writes are **read**
and run against a stand-in camera in the tests. The driver contains no Sony
code or data tables.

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

| Thing | Code | On the wire |
|---|---|---|
| ISO | `0xD21E` | low 24 bits; `0xFFFFFF` is auto |
| Shutter speed | `0xD20D` | numerator in the high 16 bits, denominator in the low 16 |
| Colour temperature | `0xD20F` | kelvin |
| White balance mode | `0x5005` | `0x8012` is colour temperature |
| Aperture | `0x5007` | f-number times 100 |
| Recording | `0xD21D` | 1 while recording |
| Battery | `0xD218` | percent. **seen**: 98 on a charged FX3 |
| Shutter angle | `0xD00E` | thousandths of a degree (**guess**: read as 180000 on an FX3) |
| Movie button | `0xD2C8` | a control |

All **read** unless marked. **seen** on the FX3: ISO 800 and 4700 K matched the
camera, white balance mode was `0x8012`, a manual lens with no contacts reports
aperture `0xFFFE`, and shutter speed read `0xFFFFFFFF` (nothing to report) while
ISO and shutter were marked not changeable. Why is not known yet.

## What the driver does with it

- Reads ISO, shutter speed, white balance, aperture, battery and whether the
  camera is recording.
- Changes ISO, shutter speed, white balance and aperture, only to a value the
  camera itself lists as allowed right now, and reads it back.
- Starts and stops recording by pressing the movie button. The button toggles,
  so it is pressed only when the camera reports the opposite state, and the
  result is confirmed by reading the state again.
- Refuses changes while the camera is recording, like the other drivers.

## Not done yet

- Changing a setting and rolling on a real camera.
- Frame rate, codec, timecode, card space, clip list.
- The live picture, which these cameras can send over the same connection.
- Raw property writes. The driver only changes the four settings above.
