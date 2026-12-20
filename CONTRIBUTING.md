# Contributing

The most useful thing you can add is a driver for a camera you have in the room.

## Ground rules

1. **Say what you tested on real hardware, and what you did not.** Every driver's
   row in the README states it. "Unit tested only" is a fine thing to write.
   "Works" without a camera behind it is not.
2. **Never weaken the safety rules to make something work.** Read only by
   default, nothing changes while rolling, erase and format are unreachable,
   every change is read back. If a device cannot confirm a change, return
   `confirmed: false`. Do not guess.
3. **Keep vendor data out of the repository.** Do not commit a manufacturer's
   SDK, documentation, firmware, or tables copied out of their software. If a
   device can describe itself, read the description from the device at run time
   (the ARRI and RED drivers do this). If you built a driver from documents under an
   agreement that limits sharing, it cannot live here.
4. **Never commit a raw dump from a device.** They hold serial numbers and, in
   the ARRI case, WiFi passwords.
5. **Tests must run with no hardware.** Add a stand-in for your device next to
   `tests/fake_camera.py` that speaks the same protocol, with made-up contents.

## Adding a camera driver

1. Make `src/film_set_mcp/devices/<brand>/` with a class that subclasses
   `Camera` from `devices/base.py`.
2. Fill in `status`, `settings`, `set`, `record`, `clips` and `alerts` using the
   common names and units in `base.py`: `fps`, `shutter_angle` in degrees, `ei`
   as the ISO number, `white_balance` in kelvin, `nd` as optical density. Return
   `None` for things the camera does not have.
3. Call `safety.require_operate` before any change, refuse changes while the
   camera is recording, and read every change back.
4. Register the driver name in `_CAMERA_DRIVERS` in `config.py`.
5. Write up how the driver talks to the device in `docs/<brand>.md`, marking
   what you saw on a real device, what you only read, and what you guessed.
6. Add the row to the table in the README.

Where to start for common brands (none of this is verified here, check the
manufacturer's current terms and documents yourself):

- **RED DSMC2** (older bodies) uses an earlier protocol than the KOMODO driver here.
- **Blackmagic Design** publishes a camera control REST API.
- **Sony** offers a Camera Remote SDK.
- **Canon** documents a control protocol for its networked cameras.
- **ARRI ALEXA 35** is reachable through CAP via the ARRI Partner Program.

## Other devices

Lights live in `devices/lights/`. Sound recorders, wireless, video routers, LED
wall processors and building controls do not have a common shape yet. If you
want to add one, open an issue with the shape you propose before writing the
driver, so the second device of that kind fits too.

## Running the tests

```sh
uv venv --python 3.12 && uv pip install -e '.[dev]'
.venv/bin/python -m pytest
```
