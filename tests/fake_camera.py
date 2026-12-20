"""A stand-in for the camera's Web Remote, so tests run with no camera in the room.

It serves a tiny made-up app in the same layout as the real one (so the driver
learns its tables from it, as it does from a camera) and answers the same four
calls. Command ids here are invented.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

REC_START, REC_STOP = "_fakeRecStart", "_fakeRecStop"

ENUMS = {
    "BatCapacityState": ["Capacity", "NoCapacity"],
    "BatState": ["OK", "Low", "NotPresent"],
    "CardStatus": ["NotPresent", "Invalid", "EndOfLifetime", "Unformatted", "Ready", "Full"],
    "CodecType": ["PRORES_422_LT", "PRORES_422", "PRORES_422_HQ", "PRORES_4444"],
    "ExposureIndex": ["EI_160", "EI_200", "EI_250", "EI_320", "EI_400", "EI_500", "EI_640", "EI_800",
                      "EI_1000", "EI_1280", "EI_1600", "EI_2000", "EI_2560", "EI_3200"],
    "MajorState": ["DELETE_CLIP", "FORMAT", "IDLE", "PLAYBACK", "PRERECORD", "REC", "SHUTDOWN", "STBY", "UPDATE"],
    "NDFilter": ["CLEAR", "ZERO_POINT_SIX", "ONE_POINT_TWO", "TWO_POINT_ONE"],
    "ProjectRate": ["23_976", "24", "25"],
    "SensorFormat": ["HD_16by9_S16", "HD_16by9", "HD_8BY9DS", "2K_16by9", "2K_6by5DS", "2point8K_16by9",
                     "3point2K_16by9", "UHD_16by9"],
    "SensorTempState": ["UNKNOWN", "OK", "WARNING", "ERROR"],
}
STRUCTS = {
    "ClipInfo": ["Integer", "Integer", "Float", "ProjectRate", "CodecType", ["Bool", ""], "SensorFormat", "SensorFormat",
                 "Integer", "Integer", "Integer", "Integer", "Integer", ["Bool", ""], "String"],
}


def _var(value, kind, readonly=0, **extra):
    """kind is the type name the app declares for the variable."""
    return {"value": value, "kind": kind, "readonly": readonly, **extra}


def default_variables() -> dict:
    return {
        "SystemCameraType": _var(1, "Integer", 1),
        "SystemCameraSerial": _var(12345, "Integer", 1),
        "CameraIndex": _var("A", "String"),
        "MajorState": _var(7, "MajorState", 1, min=0, max=8),        # STBY
        "RecordingIsPossible": _var(True, "Bool", 1),
        "FPSNominal": _var(23.976, "Float", min=0.75, max=60),
        "FPSEffective": _var(23.976, "Float", 1),
        "ProjectRate": _var(0, "ProjectRate", min=0, max=2),
        "ProjectRateFloat": _var(23.976, "Float", 1),
        "ShutterNominal": _var(180, "Float", min=5, max=356),
        "ExposureTimeEffective": _var(47.952, "Float", 1),
        "ExposureIndex": _var(7, "ExposureIndex", min=0, max=13),    # EI_800
        "WBCurrentKelvin": _var(5600, "Float", min=2000, max=11000),
        "WBCurrentColorComp": _var(0, "Float", min=-12, max=12),
        "NDFilterPosition": _var(0, "NDFilter", min=0, max=3),
        "RecCodecType": _var(2, "CodecType", min=0, max=3),
        "SensorFormat": _var(7, "SensorFormat", min=0, max=7),
        "LookActiveSlot": _var(1, "Integer"),
        "Look1_Filename": _var("Show Look.AML", "String", 1),
        "TimecodeHours": _var(1, "Integer", 1), "TimecodeMinutes": _var(2, "Integer", 1), "TimecodeSeconds": _var(3, "Integer", 1),
        "CardBIsSelected": _var(True, "Bool"),
        "CardAStatus": _var(0, "CardStatus", 1), "CardBStatus": _var(4, "CardStatus", 1),
        "CardBModelInfo": _var("TEST CFAST 256GB", "String", 1),
        "CardBCapacityTotalGB": _var(256, "Integer", 1), "CardBCapacityRemainPercent": _var(80, "Integer", 1),
        "CardBCapacityRemain_Raw": _var(2300, "Integer", 1),
        "ClipCountCardA": _var(0, "Integer", 1), "ClipCountCardB": _var(1, "Integer", 1),
        "ReelCountCardA": _var(0, "Integer", 1), "ReelCountCardB": _var(1, "Integer", 1),
        "ClipTableCardA": _var([], "ClipInfo[]", 1),
        "ClipTableCardB": _var([[2400, 100, 23.976, 0, 2, False, 7, 7, 1, 0, 0, 0, 1, False, "B001C001_260101_TEST.mov"]], "ClipInfo[]", 1),
        "Bat1LevelVolt": _var(15.9, "Float", 1), "Bat1WarnLevelVolt": _var(12.5, "Float"),
        "Bat1State": _var(0, "BatState", 1), "Bat1CapacityState": _var(1, "BatCapacityState", 1),
        "Bat1LevelPercent": _var(0, "Integer", 1),
        "SensorTemperatureCelsius": _var(40.0, "Float", 1), "SensorTempState": _var(1, "SensorTempState", 1),
        "LensName": _var("", "String", 1), "LDSIrisValue": _var(-1, "Integer", 1),
        "AudioIsOn": _var(True, "Bool"),
        "MetadataScene": _var("", "String"), "MetadataTake": _var("", "String"),
        "NetworkWLanClientPassword": _var("do-not-leak", "String"),
        "MessageEventWlanWrongPassword": _var(False, "Bool", 1),
        "WLanIsOn_Set": _var(True, "Bool"),
    }


def app_js(variables: dict) -> str:
    """A made-up app script with the same shape the driver knows how to read."""
    c = ",".join(f'{n}:{{name:"{n}",value:null,type:"{v["kind"]}"}}' for n, v in variables.items())
    d = ",".join(
        f'\n{k}:"{" ".join(v)}".split(" ")' if k == "MajorState" else f"{k}:{json.dumps(v)}" for k, v in ENUMS.items()
    )
    e = ",".join(f"{k}:{json.dumps(v)}" for k, v in STRUCTS.items())
    return f'app.factory("DataModel",function(){{var c={{{c}}};var d={{{d}}},f={{}},e={{{e}}};return{{}}}});'


def controller_js() -> str:
    def button(name, ident):
        return f'function(){{var a=[],b=[];b.push("{ident}");a.push("Fake");c.publishSysCmd("{name}",b);return!0}}'
    return ("var x=[" + ",".join([button("RecordingStart", REC_START), button("RecordingStop", REC_STOP),
                                 button("MediumErase", "_fakeErase")]) + "];")


PAGE = ('<html><title>ARRI Web Remote</title><script src="js/all-fake.min.js"></script>'
        '<script src="js/controllers/Fake_Remote-dg.min.js"></script></html>')


class FakeCamera:
    """Starts on a free local port. .calls records every command id the client fired."""

    def __init__(self):
        self.vars = default_variables()
        self.calls: list[str] = []
        self.sets: list[tuple] = []
        self.refuse_sets = False
        self.refuse_calls = False
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, body, kind="application/json"):
                body = body.encode() if isinstance(body, str) else json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("ETag", '"fake-1"')
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                path = self.path.split("?")[0]
                if path in ("/all.cgi", "/update.cgi"):
                    wire = {n: {k: x for k, x in v.items() if k != "kind"} for n, v in fake.vars.items()}
                    self._send({"id": 0, "variables": wire})
                elif path in ("/", "/webremote.html"):
                    self._send(PAGE, "text/html")
                elif path == "/js/all-fake.min.js":
                    self._send(app_js(fake.vars), "application/javascript")
                elif path == "/js/controllers/Fake_Remote-dg.min.js":
                    self._send(controller_js(), "application/javascript")
                else:
                    self._send({"result": "Invalid request"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path == "/set.cgi":
                    if fake.refuse_sets:
                        return self._send({"result": 0})
                    for k, v in body.items():
                        fake.vars[k]["value"] = v
                        fake.sets.append((k, v))
                    self._send({"result": 1})
                elif self.path == "/call.cgi":
                    fake.calls.append(body["command"])
                    if fake.refuse_calls:
                        return self._send({"result": 7, "error": "Unknown error"})
                    if body["command"] == REC_START:
                        fake.vars["MajorState"]["value"] = 5
                    elif body["command"] == REC_STOP:
                        fake.vars["MajorState"]["value"] = 7
                    self._send({"result": 1})

        self.httpd = HTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
