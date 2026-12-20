"""A stand-in for a RED camera's RCP2 port, so tests run with no camera in the room. Contents are made up."""

from __future__ import annotations

import json
import threading

from websockets.sync.server import serve


def default_params() -> dict:
    def num(raw, text, **info):
        return {"raw": raw, "text": text, "info": info}
    def txt(text, max_len=254, chars="ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 -"):
        return {"text": text, "info": {"min_len": 0, "max_len": max_len, "allowed_characters": chars}}
    return {
        "RECORD_STATE": num(0, "Not Recording"),
        "SENSOR_FRAME_RATE": num(24000, "23.98 FPS", min=3752, max=40040, divider=1001),
        "PROJECT_FRAME_RATE": num(24000, "23.98 FPS"),
        "EXPOSURE_ANGLE": num(180000, "180", min=0, max=360000, divider=1000),
        "ISO": num(800, "ISO 800"),
        "COLOR_TEMPERATURE": num(5600, "5600K", min=1700, max=10000, divider=1),
        "TINT": num(0, "0", min=-100000, max=100000, divider=1000),
        "ND": num(0, "Clear"),
        "RECORD_FORMAT": num(3, "6K 16:9"), "RECORD_CODEC": num(0, "R3D"), "R3D_QUALITY": num(1, "MQ"),
        "TIMECODE": {"text": "01:02:03"},
        "MEDIA_STATUS": num(2, "Ready"), "MEDIA_PERCENTAGE_REMAINING": num(80, "80%"),
        "MEDIA_TIME_REMAINING": num(40, "40 min"), "MEDIA_CLIP_COUNT": num(1, "1"),
        "POWER_IN_PRESENT_0": num(1, "1"), "POWER_IN_VOLTAGE_0": num(14500, "14.5V"), "POWER_IN_PERCENT_0": num(90, "90%"),
        "TEMPERATURE_LEVEL": num(0, "Good"),
        "SLATE_SCENE": txt("", 8, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-"),
        "SLATE_TAKE": num(1, "1", min=1, max=999, divider=1),
        "SLATE_PRODUCTION": txt(""), "SLATE_DIRECTOR": txt(""), "SLATE_CAMERA_OPERATOR": txt(""),
        "MEDIA_FORMAT": num(0, ""),
    }


class FakeRed:
    """Starts on a free local port. .sets records every (parameter, value) the client wrote."""

    def __init__(self):
        self.params = default_params()
        self.sets: list[tuple] = []
        self.ignore_record = False
        fake = self

        def answer(ws, ident):
            if ident == "CAMERA_INFO":
                ws.send(json.dumps({"type": "rcp_cur_cam_info", "id": ident, "name": "FAKE", "serial_number": "FAKE0001",
                                    "camera_type": {"str": "KOMODO 6K", "num": 50}, "version": {"str": "9.9.9"}}))
                return
            p = fake.params.get(ident)
            if p is None:
                return
            info = p.get("info") or {}
            if "raw" in p:
                if "min" in info:
                    ws.send(json.dumps({"type": "rcp_cur_int_edit_info", "id": ident, **info, "cur": p["raw"]}))
                ws.send(json.dumps({"type": "rcp_cur_int", "id": ident, "cur": {"val": p["raw"]}}))
            elif info:
                ws.send(json.dumps({"type": "rcp_cur_str_edit_info", "id": ident, **info}))
            ws.send(json.dumps({"type": "rcp_cur_str", "id": ident, "display": {"str": str(p.get("text", "")), "status": "NORMAL"}}))

        def handler(ws):
            for raw in ws:
                msg = json.loads(raw)
                kind = msg.get("type")
                if kind == "rcp_config":
                    ws.send(json.dumps({"type": "rcp_config"}))
                elif kind == "rcp_get":
                    answer(ws, msg["id"])
                elif kind == "rcp_get_parameters":
                    ws.send(json.dumps({"type": "rcp_cur_parameters", "parameters": ["RCP_PARAM_" + k for k in fake.params]}))
                elif kind == "rcp_set":
                    ident, value = msg["id"], msg["value"]
                    fake.sets.append((ident, value))
                    p = fake.params.get(ident)
                    if ident == "RECORD_STATE":
                        if not fake.ignore_record:
                            p["raw"] = 1 if value == 1 else 0
                    elif p is not None and "raw" in p:
                        p["raw"] = value
                    elif p is not None:
                        p["text"] = value
                    answer(ws, ident)

        self.server = serve(handler, "127.0.0.1", 0)
        self.port = self.server.socket.getsockname()[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
