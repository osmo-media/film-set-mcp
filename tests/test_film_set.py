import socket
import time

import pytest
from fake_camera import REC_START, REC_STOP, FakeCamera

from film_set_mcp import safety
from film_set_mcp.devices.arri import ArriCamera
from film_set_mcp.devices.lights.artnet import ArtNet, Fixture, Rig, dmx_packet


@pytest.fixture
def fake():
    f = FakeCamera()
    yield f
    f.close()


def cam(fake, mode=safety.OPERATE):
    return ArriCamera("A", "127.0.0.1", mode=mode, port=fake.port)


def test_status_reads_in_common_units(fake):
    s = cam(fake).status()
    assert s["camera"]["model"] == "AMIRA" and s["camera"]["serial"] == 12345
    assert s["state"] == "standby" and s["can_record"] is True
    img = s["image"]
    assert img["ei"] == 800 and img["nd"] == 0.0 and img["shutter_angle"] == 180
    assert img["codec"] == "ProRes 422 HQ" and img["resolution"] == "UHD 16:9" and img["project_rate"] == "23.976"
    assert s["timecode"] == "01:02:03"
    b = next(m for m in s["media"] if m["slot"] == "B")
    assert b["selected"] and b["status"] == "Ready" and b["remaining_percent"] == 80


def test_clips(fake):
    clips = cam(fake).clips()
    assert clips == [{"card": "B", "name": "B001C001_260101_TEST.mov", "frames": 2400, "seconds": 100, "fps": 23.976,
                      "project_rate": "23.976", "codec": "ProRes 422 HQ", "resolution": "UHD 16:9",
                      "start_timecode": "01:00:00:00"}]


def test_set_sends_enum_index_and_confirms(fake):
    r = cam(fake).set("ei", 1280)
    assert fake.vars["ExposureIndex"]["value"] == 9            # index of EI_1280
    assert r["before"] == 800 and r["after"] == 1280 and r["confirmed"]
    r = cam(fake).set("nd", 1.2)
    assert fake.vars["NDFilterPosition"]["value"] == 2 and r["after"] == 1.2
    r = cam(fake).set("shutter_angle", 172.8)
    assert fake.vars["ShutterNominal"]["value"] == 172.8 and r["confirmed"]


def test_observe_mode_blocks_every_change(fake):
    c = cam(fake, mode=safety.OBSERVE)
    for attempt in (lambda: c.set("ei", 400), lambda: c.record("start"), lambda: c.set_variable("AudioIsOn", False)):
        with pytest.raises(safety.Refused):
            attempt()
    assert fake.vars["ExposureIndex"]["value"] == 7 and fake.calls == []


def test_out_of_range_and_unknown_are_refused(fake):
    c = cam(fake)
    with pytest.raises(safety.Refused):
        c.set("shutter_angle", 400)
    with pytest.raises(safety.Refused):
        c.set("codec", "ARRIRAW")
    assert fake.vars["ShutterNominal"]["value"] == 180


def test_record_start_and_stop(fake):
    c = cam(fake)
    assert c.record("start") == {"camera": "A", "action": "start", "state": "recording", "confirmed": True}
    assert c.record("stop")["state"] == "standby"
    assert fake.calls == [REC_START, REC_STOP]


def test_no_setting_changes_while_rolling_except_metadata(fake):
    c = cam(fake)
    c.record("start")
    with pytest.raises(safety.Refused):
        c.set("ei", 400)
    with pytest.raises(safety.Refused):
        c.set_variable("AudioIsOn", False)
    assert c.set("take", "3")["confirmed"]
    assert fake.vars["ExposureIndex"]["value"] == 7


def test_record_refused_when_card_is_not_ready(fake):
    fake.vars["CardBStatus"]["value"] = 5          # Full
    assert cam(fake).status()["can_record"] is False
    with pytest.raises(safety.Refused):
        cam(fake).record("start")
    assert fake.calls == []


def test_standby_with_ready_card_can_record_whatever_the_playback_flag_says(fake):
    fake.vars["RecordingIsPossible"]["value"] = False   # what a real AMIRA reports in standby
    assert cam(fake).status()["can_record"] is True


def test_never_write_list_holds_in_operate_mode(fake):
    c = cam(fake)
    for name in ("NetworkWLanClientPassword", "WLanIsOn_Set"):
        with pytest.raises(safety.Refused):
            c.set_variable(name, "x")
    assert fake.vars["NetworkWLanClientPassword"]["value"] == "do-not-leak"


def test_passwords_are_redacted_in_reads(fake):
    found = cam(fake).variables("Password")
    assert found == {"NetworkWLanClientPassword": "[redacted]", "MessageEventWlanWrongPassword": False}


def test_alerts(fake):
    c = cam(fake)
    assert [a["code"] for a in c.alerts()] == ["no_lens_data"]
    fake.vars["CardBCapacityRemainPercent"]["value"] = 8
    fake.vars["FPSNominal"]["value"] = 48
    codes = {a["code"]: a["level"] for a in c.alerts()}
    assert codes["media_low"] == "critical" and codes["off_speed"] == "info"
    fake.vars["CardBStatus"]["value"] = 5
    assert {a["code"]: a["level"] for a in c.alerts()}["media_not_ready"] == "critical"


def test_camera_refusal_is_reported_not_swallowed(fake):
    from film_set_mcp.devices.arri import WebRemoteError
    fake.refuse_sets = True
    with pytest.raises(WebRemoteError):
        cam(fake).set("ei", 400)


def test_artnet_packet_layout():
    p = dmx_packet(universe=1, data=bytes([255, 128, 0]), sequence=7)
    assert p[:8] == b"Art-Net\x00"
    assert p[8:10] == b"\x00\x50"            # OpDmx, low byte first
    assert p[10:12] == b"\x00\x0e"           # protocol 14
    assert p[12] == 7 and p[14:16] == b"\x01\x00"
    assert p[16:18] == b"\x00\x04"           # length padded to even
    assert p[18:] == bytes([255, 128, 0, 0])


def test_light_levels_reach_the_wire():
    rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    rx.bind(("127.0.0.1", 0))
    rx.settimeout(2)
    rig = Rig(ArtNet("127.0.0.1", rx.getsockname()[1]),
              [Fixture("key", address=10, channels={"intensity": 0, "cct": 1}, cct_range=(2700, 6500))])
    rig.set("key", intensity=50, cct=4600)
    data = rx.recv(1024)[18:]
    assert data[9] == 128 and data[10] == 128    # channels 10 and 11
    rig.blackout()
    assert rx.recv(1024)[18:][9] == 0
    with pytest.raises(ValueError):
        rig.set("fill", intensity=10)


def test_driver_learns_its_tables_from_the_camera_and_never_learns_erase(fake):
    c = cam(fake)
    c.status()
    r = c.remote
    assert r.enums["ExposureIndex"][7] == "EI_800" and r.var_types["NDFilterPosition"] == "NDFilter"
    assert r.structs["ClipInfo"][3] == "ProjectRate"
    assert set(r.commands) == {"RecordingStart", "RecordingStop"}      # the app also has MediumErase


def test_writes_are_spaced_out(fake):
    c = cam(fake)
    c.status()
    t = time.time()
    for angle in (90, 120, 144):
        c.remote.set("ShutterNominal", angle)
    assert time.time() - t >= 2 * c.remote.min_write_interval
    assert [v for k, v in fake.sets if k == "ShutterNominal"] == [90, 120, 144]


def test_roll_and_cut_log_a_take(fake, tmp_path):
    from film_set_mcp.takes import TakeLog
    log = TakeLog(tmp_path / "takes.jsonl")
    cams = {"A": cam(fake)}
    r = log.roll(cams, safety.OPERATE, scene="12A", take="3")
    assert r["all_rolling"] and r["rolling"] == ["A"]
    assert fake.vars["MetadataScene"]["value"] == "12A" and fake.vars["MetadataTake"]["value"] == "3"
    with pytest.raises(safety.Refused):
        log.roll(cams, safety.OPERATE)                       # already rolling
    fake.vars["ClipTableCardB"]["value"].append(
        [72, 3, 23.976, 0, 2, False, 7, 7, 1, 0, 10, 0, 1, False, "B001C002_260101_TEST.mov"])
    c = log.cut(cams, safety.OPERATE)
    assert c["all_stopped"] and c["clips"] == {"A": "B001C002_260101_TEST.mov"}
    log.note(None, note="best one", circled=True)
    takes = TakeLog(tmp_path / "takes.jsonl").all()          # a fresh reader sees the same log
    assert len(takes) == 1 and takes[0]["circled"] and takes[0]["notes"] == ["best one"]
    assert takes[0]["cameras"]["A"]["image"]["ei"] == 800
    report = log.report()
    assert "12A" in report and "B001C002_260101_TEST.mov" in report and "best one" in report


def test_roll_reports_a_camera_that_did_not_roll(fake, tmp_path):
    from film_set_mcp.takes import TakeLog
    fake.vars["CardBStatus"]["value"] = 5                    # card full
    log = TakeLog(tmp_path / "takes.jsonl")
    r = log.roll({"A": cam(fake)}, safety.OPERATE, scene="1", take="1")
    assert r["all_rolling"] is False and "A" in r["not_rolling"]
    assert "NOT RECORDED" in log.report()


def test_roll_needs_operate_mode(fake, tmp_path):
    from film_set_mcp.takes import TakeLog
    with pytest.raises(safety.Refused):
        TakeLog(tmp_path / "t.jsonl").roll({"A": cam(fake, safety.OBSERVE)}, safety.OBSERVE)
    assert fake.calls == []


def test_a_refused_roll_is_reported_as_not_confirmed(fake):
    c = cam(fake)
    c.status()
    fake.refuse_calls = True                                 # camera answers but does not roll
    assert c.record("start")["confirmed"] is False


# RED

@pytest.fixture
def red():
    from fake_red import FakeRed
    f = FakeRed()
    yield f
    f.close()


def redcam(fake, mode=safety.OPERATE):
    from film_set_mcp.devices.red import RedCamera
    return RedCamera("B", "127.0.0.1", mode=mode, port=fake.port, timeout=2)


def test_red_status_uses_the_common_names_and_units(red):
    s = redcam(red).status()
    assert s["camera"]["model"] == "KOMODO 6K" and s["state"] == "standby" and s["can_record"]
    img = s["image"]
    assert (img["fps"], img["shutter_angle"], img["ei"], img["white_balance"]) == (23.976, 180.0, 800, 5600)
    assert s["media"][0]["remaining_percent"] == 80 and s["power"]["volts"] == 14.5


def test_red_set_scales_to_the_wire_and_reads_back(red):
    c = redcam(red)
    r = c.set("shutter_angle", 172.8)
    assert r["confirmed"] and r["after"] == 172.8 and ("EXPOSURE_ANGLE", 172800) in red.sets
    assert c.set("fps", 24)["confirmed"] and ("SENSOR_FRAME_RATE", 24024) in red.sets
    assert c.set("scene", "12A")["confirmed"] and c.set("take", 3)["confirmed"]


def test_red_refuses_out_of_range_bad_text_observe_and_never_write(red):
    c = redcam(red)
    for setting, value in (("shutter_angle", 999), ("scene", "much too long"), ("scene", "a b")):
        with pytest.raises(safety.Refused):
            c.set(setting, value)
    with pytest.raises(safety.Refused):
        redcam(red, safety.OBSERVE).set("ei", 400)
    with pytest.raises(safety.Refused):
        c.set_variable("MEDIA_FORMAT", 1)
    assert red.sets == []


def test_red_record_confirms_by_state_and_blocks_changes_while_rolling(red):
    c = redcam(red)
    assert c.record("start") == {"camera": "B", "action": "start", "state": "recording", "confirmed": True}
    with pytest.raises(safety.Refused):
        c.set("ei", 400)
    with pytest.raises(safety.Refused):
        c.set("scene", "12B")                                # a real KOMODO ignores label changes while rolling
    assert c.record("stop")["confirmed"]


def test_red_will_not_roll_without_media_and_reports_a_roll_that_did_not_take(red):
    c = redcam(red)
    red.params["MEDIA_STATUS"].update(raw=0, text="Removed")
    with pytest.raises(safety.Refused):
        c.record("start")
    assert any(a["code"] == "media_not_ready" for a in c.alerts())
    red.params["MEDIA_STATUS"].update(raw=2, text="Ready")
    red.ignore_record = True
    assert c.record("start")["confirmed"] is False


def test_two_brands_roll_together(fake, red, tmp_path):
    from film_set_mcp.takes import TakeLog
    log = TakeLog(tmp_path / "takes.jsonl")
    cams = {"A": cam(fake), "B": redcam(red)}
    r = log.roll(cams, safety.OPERATE, scene="5", take="2")
    assert r["all_rolling"] and sorted(r["rolling"]) == ["A", "B"]
    assert log.cut(cams, safety.OPERATE)["all_stopped"]
    assert "| 5 | 2 | A |" in log.report() and "| 5 | 2 | B |" in log.report()


def test_red_clip_list_and_upload_warnings(red):
    c = redcam(red)
    clip = c.clips()[0]
    assert clip["name"] == "A001_C001_FAKE" and clip["frames"] == 240 and clip["seconds"] == 10.0
    assert c.status()["upload"]["enabled"] is False and c.alerts() == []
    red.params["CLOUD_UPLOAD_ENABLE"]["raw"] = 1
    assert [a["code"] for a in c.alerts()] == ["upload_not_connected"]
    red.params["CLOUD_UPLOAD_STATUS"]["text"] = "Connected"
    red.params["CLOUD_UPLOAD_CLIPS_REMAINING"]["raw"] = 3
    assert [a["code"] for a in c.alerts()] == ["upload_pending"]


# Sony

@pytest.fixture
def sony():
    from fake_sony import FakeSony
    f = FakeSony()
    yield f
    f.close()


def sonycam(fake, mode=safety.OPERATE):
    from film_set_mcp.devices.sony import SonyCamera
    c = SonyCamera("C", "127.0.0.1", mode=mode, port=fake.port, direct=True)
    c._about = {"model": "FAKE-1", "firmware": "9.99"}
    return c


def test_sony_status_and_settings_use_the_common_names(sony):
    c = sonycam(sony)
    s = c.status()
    assert s["camera"]["model"] == "FAKE-1" and s["state"] == "standby" and s["can_record"]
    assert s["image"]["ei"] == 800 and s["image"]["white_balance"] == 5600 and s["image"]["exposure_time"] == "1/50"
    assert s["lens"]["iris"] == "f/2.8" and s["power"]["percent"] == 64
    st = c.settings()
    assert st["ei"]["allowed"] == ["auto", 100, 400, 800, 1600, 12800]
    assert st["shutter_speed"]["allowed"] == ["1/25", "1/50", "1/100", "2.5s"]
    assert st["white_balance"]["min"] == 2500 and st["white_balance"]["max"] == 9900
    c.close()


def test_sony_set_picks_from_what_the_camera_offers_and_reads_back(sony):
    c = sonycam(sony)
    assert c.set("ei", 1600)["confirmed"] and sony.sets[-1] == (0xD21E, 1600)
    r = c.set("shutter_speed", "1/100")
    assert r["confirmed"] and r["after"] == "1/100" and sony.sets[-1] == (0xD20D, (1 << 16) | 100)
    assert c.set("iris", 4)["after"] == 4.0 and sony.sets[-1] == (0x5007, 400)
    assert c.set("white_balance", 4300)["confirmed"]
    for setting, value in (("ei", 640), ("shutter_speed", "1/48"), ("white_balance", 20000), ("fps", 24), ("ei", "fast")):
        with pytest.raises(safety.Refused):
            c.set(setting, value)
    with pytest.raises(safety.Refused):
        sonycam(sony, mode=safety.OBSERVE).set("ei", 400)
    c.close()


def test_sony_record_presses_the_button_only_when_needed_and_confirms_by_state(sony):
    c = sonycam(sony)
    assert c.record("stop")["note"] == "was not recording" and sony.presses == []
    r = c.record("start")
    assert r["confirmed"] and r["state"] == "recording" and sony.presses == [2, 1]
    assert c.record("start")["note"] == "already recording" and sony.presses == [2, 1]
    with pytest.raises(safety.Refused):
        c.set("ei", 400)
    assert c.record("stop")["confirmed"] and sony.presses == [2, 1, 2, 1]
    sony.ignore_movie_button = True
    assert c.record("start")["confirmed"] is False
    with pytest.raises(safety.Refused):
        sonycam(sony, mode=safety.OBSERVE).record("start")
    c.close()


def test_sony_falls_back_to_the_older_protocol_version(sony):
    sony.version = 200
    c = sonycam(sony)
    assert c.status()["image"]["ei"] == 800 and c._version == 200
    c.close()


def test_sony_without_a_login_says_what_it_needs(sony):
    from film_set_mcp.devices.base import DeviceError
    from film_set_mcp.devices.sony import SonyCamera
    c = SonyCamera("C", "127.0.0.1", port=sony.port)
    c.user = c.password = c.fingerprint = None
    with pytest.raises(DeviceError, match="Access Authen"):
        c.status()


def test_sony_refused_connection_is_reported(sony):
    from film_set_mcp.devices.base import DeviceError
    sony.refuse_init = True
    with pytest.raises(DeviceError, match="refused"):
        sonycam(sony).status()


def test_sony_fingerprint_is_compared_the_way_the_camera_shows_it():
    import base64
    import hashlib
    from film_set_mcp.devices.sony.tunnel import key_fingerprint, normalize_fingerprint
    key = base64.b64encode(b"not a real key").decode()
    shown = base64.b64encode(hashlib.sha256(b"not a real key").digest()).decode()
    assert key_fingerprint(key) == shown.rstrip("=")
    assert normalize_fingerprint("SHA256:" + shown[:20] + "\n " + shown[20:]) == shown.rstrip("=")


def test_sony_blank_readings_are_none_not_nonsense(sony):
    sony.props[0xD20D][3] = 0xFFFFFFFF
    sony.props[0x5007][3] = 0xFFFE
    sony.props[0xD00E] = [6, 0, 1, 180000, None]
    c = sonycam(sony)
    s = c.status()
    assert s["image"]["exposure_time"] is None and s["lens"]["iris"] is None and s["image"]["shutter_angle"] == 180.0
    c.close()


def test_sony_cine_ei_mode_uses_the_exposure_index_and_shutter_angle(sony):
    sony.props[0xD21E][2] = 0                                   # ISO switched off, as in Cine EI
    sony.props[0xD022] = [4, 1, 1, 640, [400, 640, 800]]
    sony.props[0xD00E] = [6, 1, 1, 180000, [360000, 180000, 172800, 90000]]
    c = sonycam(sony)
    assert c.status()["image"]["ei"] == 640
    st = c.settings()
    assert st["ei"]["allowed"] == [400, 640, 800] and st["shutter_angle"]["allowed"] == [360.0, 180.0, 172.8, 90.0]
    assert c.set("ei", 800)["confirmed"] and sony.sets[-1] == (0xD022, 800)
    r = c.set("shutter_angle", 172.8)
    assert r["confirmed"] and r["after"] == 172.8 and sony.sets[-1] == (0xD00E, 172800)
    with pytest.raises(safety.Refused):
        c.set("shutter_angle", 200)
    c.close()


def test_sony_reports_the_card_and_will_not_roll_without_one(sony):
    c = sonycam(sony)
    assert c.status()["media"][0] == {"slot": "1", "status": "ready", "remaining_seconds": 3737, "current_clip": None}
    sony.props[0xD248][3] = 2
    s = c.status()
    assert s["can_record"] is False and s["media"][0]["status"] == "no card"
    assert [a["code"] for a in c.alerts()] == ["media_not_ready"]
    with pytest.raises(safety.Refused, match="no card"):
        c.record("start")
    assert sony.presses == []
    c.close()


def test_sony_lists_clips_and_pulls_them_whole(sony, tmp_path, monkeypatch):
    from film_set_mcp.devices.sony import camera as sony_camera
    monkeypatch.setattr(sony_camera, "_CHUNK", 4000)
    c = sonycam(sony, mode=safety.OBSERVE)
    clips = c.clips()
    assert len(clips) == 1 and clips[0]["name"] == "A001C001.MP4" and clips[0]["card"] == "1"
    assert clips[0]["kind"] == "clip" and clips[0]["codec"] == "MP4" and clips[0]["resolution"] == "3840x2160"
    assert clips[0]["files"] == ["A001C001.MP4", "A001C001M01.XML"] and clips[0]["size_bytes"] == 10244
    assert c.pull(str(tmp_path), names=["nothing"]) == []
    done = c.pull(str(tmp_path), names=["a001c001"])
    assert (tmp_path / "A001C001.MP4").read_bytes() == bytes(range(256)) * 40
    assert (tmp_path / "A001C001M01.XML").read_bytes() == b"<x/>" and len(done) == 2
    assert [r for r in sony.reads if r[0] == 1] == [(1, 0, 4000, False), (1, 4000, 4000, False), (1, 8000, 2240, True)]
    sony.reads.clear()
    assert all(d["skipped"] for d in c.pull(str(tmp_path))) and sony.reads == []
    (tmp_path / "A001C001.MP4").write_bytes((bytes(range(256)) * 40)[:5000])        # a pull that was cut off
    c.pull(str(tmp_path))
    assert (tmp_path / "A001C001.MP4").read_bytes() == bytes(range(256)) * 40 and sony.reads[0] == (1, 5000, 4000, False)
    c.close()


def test_sony_empty_card_lists_nothing(sony):
    sony.cards = {}
    c = sonycam(sony)
    assert c.clips() == []
    c.close()
