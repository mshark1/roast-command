"""Every device the radio hears, ours or not (#114)."""
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi.testclient import TestClient

from roastcmd.heard import MAX_DEVICES, HeardRegistry, Sighting
from roastcmd.server.app import Hub, create_app
from roastcmd.store import CookStore

FIX = Path(__file__).parent / "fixtures"
T0 = datetime(2026, 12, 24, 14, 0, tzinfo=timezone(timedelta(hours=-8)))


def hear(reg, m, device="56", model="Thermopro-TP12", rssi=-12.0, transport="rtl_433", **kw):
    reg.observe(Sighting(transport, model, device, T0 + timedelta(minutes=m), rssi, kw.pop("snr", 20.0), "dbfs", "433.92M", **kw))


def test_a_device_is_listed_with_when_how_often_and_how_strong():
    reg = HeardRegistry()
    for m in range(5):
        hear(reg, m, rssi=-10.0 - m)
    d, = reg.snapshot(T0 + timedelta(minutes=5))
    assert (d["model"], d["device_id"], d["band"], d["packets"]) == ("Thermopro-TP12", "56", "433.92M", 5)
    assert (d["rssi_db"], d["rssi_weakest_db"], d["snr_db"], d["signal_scale"]) == (-14.0, -14.0, 20.0, "dbfs")
    assert d["seconds_since"] == 60.0 and d["packets_per_min"] == 1.0 and d["battery_pct"] is None


def test_packets_a_minute_counts_the_last_five_minutes_only():
    reg = HeardRegistry()
    for m in range(0, 10):
        hear(reg, m)
    assert reg.snapshot(T0 + timedelta(minutes=10))[0]["packets_per_min"] == 1.0       # 5 in the last 5 minutes
    hear(reg, 10.0)
    for s in range(1, 5):
        reg.observe(Sighting("rtl_433", "Thermopro-TP12", "56", T0 + timedelta(minutes=10, seconds=10 * s), -12.0))
    # 4 from minutes 6 to 9 and 5 since minute 10 are in the last five minutes; the ones before that are not
    assert reg.snapshot(T0 + timedelta(minutes=10, seconds=50))[0]["packets_per_min"] == 1.8


def test_a_device_that_just_appeared_is_not_divided_by_a_tiny_time():
    reg = HeardRegistry()
    hear(reg, 0)
    assert reg.snapshot(T0)[0]["packets_per_min"] == 1.0


def test_the_weakest_recent_signal_forgets_after_ten_minutes():
    reg = HeardRegistry()
    hear(reg, 0, rssi=-30.0)
    for m in range(1, 13):
        hear(reg, m, rssi=-10.0)
    assert reg.snapshot(T0 + timedelta(minutes=12))[0]["rssi_weakest_db"] == -10.0
    hear(reg, 13, rssi=-20.0)
    assert reg.snapshot(T0 + timedelta(minutes=13))[0]["rssi_weakest_db"] == -20.0


def test_a_device_without_a_signal_reading_is_still_listed():
    reg = HeardRegistry()
    reg.observe(Sighting("rtl_433", "Thermopro-TP11", "3508", T0))
    d, = reg.snapshot(T0)
    assert (d["rssi_db"], d["rssi_weakest_db"], d["snr_db"], d["battery_pct"]) == (None, None, None, None)


def test_ours_come_first_then_the_most_recently_heard_and_other_receivers_are_kept_apart():
    reg = HeardRegistry()
    hear(reg, 0, "201")
    hear(reg, 1, "202")
    hear(reg, 2, "56")
    hear(reg, 3, "AA:BB:CC:00:11:22", model="Example-BLE", transport="ble", battery_pct=81.0)
    rows = reg.snapshot(T0 + timedelta(minutes=4), lambda tr, m, i: i == "56")
    assert [r["device_id"] for r in rows] == ["56", "AA:BB:CC:00:11:22", "202", "201"]
    assert [r["ours"] for r in rows] == [True, False, False, False]
    assert (rows[1]["transport"], rows[1]["battery_pct"]) == ("ble", 81.0)
    hear(reg, 5, "56", model="Thermopro-TP11")        # the same id on another model is another device
    assert len(reg.snapshot(T0 + timedelta(minutes=6))) == 5


def test_the_list_stays_bounded_and_drops_the_one_heard_longest_ago():
    reg = HeardRegistry()
    for i in range(MAX_DEVICES + 5):
        hear(reg, i / 100, str(i))
    ids = {r["device_id"] for r in reg.snapshot(T0 + timedelta(minutes=10))}
    assert len(ids) == MAX_DEVICES and "0" not in ids and str(MAX_DEVICES + 4) in ids


# ------------------------------------------------------------------ through the radio and the API

KEY = {"x-roast-key": "k"}


def run_hub(tmp_path, lines):
    probes = json.loads((FIX / "probes.json").read_text(encoding="utf-8"))
    (tmp_path / "probes.json").write_text(json.dumps(probes), encoding="utf-8")
    code = "import sys, time; time.sleep(0.5); sys.stdout.write(sys.argv[1] + '\\n'); sys.stdout.flush(); time.sleep(60)"
    cfg = {"exe": sys.executable, "probes": str(tmp_path / "probes.json"), "max_restarts": 0,
           "args": ["-c", code, "\n".join(lines)]}
    return Hub(CookStore(tmp_path / "cooks"), mode="live", key="k", radio=cfg)


def line(model, dev, temp=21.5, **extra):
    return json.dumps({"time": "2026-12-24 14:00:01", "model": model, "id": dev, "temperature_C": temp, **extra})


def test_the_api_lists_ours_and_a_neighbors_with_the_signal(tmp_path):
    hub = run_hub(tmp_path, [line("Thermopro-TP11", 3508, rssi=-9.5, snr=24.0, noise=-34.0),
                             line("Thermopro-TP11", 777, rssi=-21.0, snr=8.0, noise=-29.0),
                             line("Thermopro-TP11", 777, rssi=-23.0, snr=6.0, noise=-29.0), "not json at all"])
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        end = time.monotonic() + 15
        body = c.get("/api/radio/heard", headers=KEY).json()
        while time.monotonic() < end and len(body["devices"]) < 2:
            time.sleep(0.1)
            body = c.get("/api/radio/heard", headers=KEY).json()
        view_only = c.get("/api/radio/heard").json()
    assert body["radio"] is True and body["full"] is True and body["others"] == 1
    # without the control key: our own devices and how many others, never the neighbors' ids
    assert view_only["full"] is False and view_only["others"] == 1
    assert [d["device_id"] for d in view_only["devices"]] == ["3508"] and "777" not in json.dumps(view_only)
    ours, other = body["devices"]
    assert (ours["device_id"], ours["ours"], ours["rssi_db"], ours["snr_db"], ours["packets"]) == ("3508", True, -9.5, 24.0, 1)
    assert (other["device_id"], other["ours"], other["rssi_db"], other["rssi_weakest_db"], other["packets"]) == ("777", False, -23.0, -23.0, 2)
    assert other["band"] is None and ours["transport"] == "rtl_433"      # these test args name no band


def test_without_a_radio_the_list_is_empty_and_says_so(tmp_path):
    hub = Hub(CookStore(tmp_path / "cooks"), mode="live", key="k")
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        assert c.get("/api/radio/heard").json() == {"radio": False, "running": False, "full": False, "others": 0,
                                                    "devices": []}


def test_the_two_cook_demo_answers_instead_of_failing(tmp_path):
    """The simulated radio of `--demo --cooks 2` hears nothing, but the route must not be a 500."""
    from roastcmd.server.demo import SimRadio
    hub = Hub(CookStore(tmp_path / "cooks"), mode="live", key="k")
    hub.radio = SimRadio({}, {})
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        r = c.get("/api/radio/heard", headers=KEY)
        assert r.status_code == 200 and r.json()["devices"] == [] and r.json()["radio"] is True


def test_ours_moves_to_the_new_id_after_a_battery_change(tmp_path):
    import io
    from types import SimpleNamespace

    from roastcmd.ingest.rtl433 import AutoRelinker, ProbeMap, Rtl433Source
    from roastcmd.radio import RadioService
    pm = ProbeMap.from_dict({"version": 1, "probes": [
        {"model": "Thermopro-TP12", "id": 53, "probe": 1, "probe_id": "tp08s-1", "role": "meat"},
        {"model": "Thermopro-TP12", "id": 53, "probe": 2, "probe_id": "tp08s-2", "role": "meat"}]})
    ours = lambda dev: RadioService.is_ours(SimpleNamespace(probe_map=pm), "rtl_433", "Thermopro-TP12", dev)  # noqa: E731
    assert ours("53") and not ours("118")

    def tp12(t, dev, a, b):
        return json.dumps({"time": t.strftime("%Y-%m-%dT%H:%M:%S.000000"), "model": "Thermopro-TP12", "id": dev,
                           "temperature_1_C": a, "temperature_2_C": b, "mic": "CRC"})
    t0 = datetime(2026, 12, 13, 14, 0, 0)
    lines = [tp12(t0 + timedelta(seconds=12 * i), 53, 40.0, 41.0) for i in range(5)]
    lines += [tp12(t0 + timedelta(minutes=4, seconds=12 * i), 118, 40.5, 41.5) for i in range(60)]

    def propose(m, o, n, detail):
        rl.accept(m, o, n)
    rl = AutoRelinker(pm, save_path=tmp_path / "probes.json", on_propose=propose)
    list(Rtl433Source(pm, input_stream=io.StringIO("\n".join(lines) + "\n"), relinker=rl))
    assert ours("118") and not ours("53")
