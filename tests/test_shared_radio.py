"""One radio for every cook (#98): each reading goes to the cooks holding its probe."""
import io
import json
import sys
import time
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from roastcmd import archive
from roastcmd.models import Phase, ProbeRole, Reading
from roastcmd.radio import ProbeAssignments, raw_lines_between, raw_log_path
from roastcmd.server.app import Hub, create_app
from roastcmd.store import CookStore

FIX = Path(__file__).parent / "fixtures"
KEY = "k3y"
H = {"X-Roast-Key": KEY}
RIB = {"roast": {"weight_lb": 9, "length_in": 9, "girth_in": 19, "ribs": 4, "start_temp_f": 38},
       "plan": {"dinner_time": "2030-01-01T18:30:00-08:00"}, "label": "rib"}
LOIN = {"roast": {"weight_lb": 4, "length_in": 10, "girth_in": 13, "start_temp_f": 40},
        "plan": {"profile": "top-loin-low-slow", "dinner_time": "2030-01-01T19:00:00-08:00"}, "label": "loin"}
# Two ovens: a TP-08S (two meat probes) and a TP-07S (oven air) in each.
SIX = {"version": 1, "probes": [
    {"model": "Thermopro-TP12", "id": 56, "probe": 1, "probe_id": "rib-1", "role": "meat", "label": "rib center"},
    {"model": "Thermopro-TP12", "id": 56, "probe": 2, "probe_id": "rib-2", "role": "meat"},
    {"model": "Thermopro-TP12", "id": 57, "probe": 1, "probe_id": "loin-1", "role": "meat"},
    {"model": "Thermopro-TP12", "id": 57, "probe": 2, "probe_id": "loin-2", "role": "meat"},
    {"model": "Thermopro-TP11", "id": 3508, "probe": 1, "probe_id": "air-a", "role": "ambient", "label": "oven A"},
    {"model": "Thermopro-TP11", "id": 3509, "probe": 1, "probe_id": "air-b", "role": "ambient", "label": "oven B"}]}
QUIET = [sys.executable, "-c", "import time; time.sleep(60)"]   # an rtl_433 that hears nothing


def radio_hub(tmp_path, probes=SIX, argv=QUIET):
    pfile = tmp_path / "probes.json"
    pfile.write_text(json.dumps(probes), encoding="utf-8")
    cfg = {"exe": argv[0], "probes": str(pfile), "args": argv[1:], "max_restarts": 0}
    return Hub(CookStore(tmp_path / "cooks"), mode="live", key=KEY, radio=cfg)


@pytest.fixture
def two_ovens(tmp_path):
    hub = radio_hub(tmp_path)
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        yield c, hub


def start(c, body, **probes):
    r = c.post("/api/cook", json={**body, **probes}, headers=H)
    assert r.status_code == 200, r.json()
    return r.json()["cook_id"]


def hear(hub, pid, temp, t=None):
    role = ProbeRole.AMBIENT if pid.startswith("air") else ProbeRole.MEAT
    hub._on_radio_reading(Reading(t or datetime.now().astimezone(), pid, role, temp, "rtl_433"))


def temps(hub, cid):
    return {(r.probe_id, r.temp_f) for r in hub.store.load(cid)[2]}


def test_two_cooks_in_two_ovens_get_only_their_probes(two_ovens):
    c, hub = two_ovens
    a = start(c, RIB, probes=["rib-1", "rib-2", "air-a"])
    b = start(c, LOIN, probes=["loin-1", "loin-2", "air-b"])
    for pid, f in (("rib-1", 41), ("rib-2", 42), ("air-a", 240), ("loin-1", 43), ("loin-2", 44), ("air-b", 260)):
        hear(hub, pid, f)
    assert temps(hub, a) == {("rib-1", 41), ("rib-2", 42), ("air-a", 240)}
    assert temps(hub, b) == {("loin-1", 43), ("loin-2", 44), ("air-b", 260)}
    sa, sb = (c.get(f"/api/cooks/{x}/state").json() for x in (a, b))
    assert [p["probe_id"] for p in sa["probes"]] == ["rib-1", "rib-2", "air-a"]
    assert [p["label"] for p in sa["probes"]] == ["rib center", "probe 2", "oven A"]
    assert [p["probe_id"] for p in sb["probes"]] == ["loin-1", "loin-2", "air-b"]
    assert sa["radio"]["running"] and sa["radio"]["enabled"]
    ov = c.get("/api/overview").json()
    assert {p["probe_id"]: p["cook_ids"] for p in ov["probes"]} == {
        "rib-1": [a], "rib-2": [a], "loin-1": [b], "loin-2": [b], "air-a": [a], "air-b": [b]}
    assert [x["probe_ids"] for x in ov["cooks"]] == [["rib-1", "rib-2", "air-a"], ["loin-1", "loin-2", "air-b"]]


def test_a_shared_air_probe_reaches_both_cooks(two_ovens):
    c, hub = two_ovens
    a = start(c, RIB, probes=["rib-1", "air-a"])
    r = c.post("/api/cook", json={**LOIN, "probes": ["loin-1", "air-a"]}, headers=H)
    assert r.status_code == 409 and "air-a" in r.json()["message"]       # held: never taken silently
    assert len(hub.store.list_cooks()) == 1
    b = start(c, LOIN, probes=["loin-1", "air-a"], share=["air-a"])
    hear(hub, "air-a", 250)
    hear(hub, "rib-1", 50)
    assert temps(hub, a) == {("air-a", 250), ("rib-1", 50)} and temps(hub, b) == {("air-a", 250)}
    assert c.get("/api/overview").json()["probes"][4] | {"last_seen": None} == {
        "probe_id": "air-a", "role": "ambient", "label": "oven A", "cook_ids": [a, b], "last_seen": None,
        "last_temp_f": 250}
    # a meat probe can't be shared
    r = c.post("/api/cook", json={**RIB, "label": "x", "probes": ["rib-1"], "share": ["rib-1"]}, headers=H)
    assert r.status_code == 400 and "meat probe" in r.json()["message"]
    r = c.post("/api/probes/assign", json={"probe_id": "rib-1", "cook_id": b, "action": "share"}, headers=H)
    assert r.status_code == 400 and "meat probe" in r.json()["message"]


def test_moving_a_probe_mid_cook(two_ovens):
    c, hub = two_ovens
    a = start(c, RIB, probes=["rib-1", "rib-2", "air-a"])
    b = start(c, LOIN, probes=["loin-1", "air-b"])
    hear(hub, "rib-2", 60)
    r = c.post("/api/probes/assign", json={"probe_id": "rib-2", "cook_id": b, "action": "move"}, headers=H).json()
    assert r == {"ok": True, "message": f"rib-2 now in {b}", "cook_ids": [b]}
    hear(hub, "rib-2", 45)
    assert ("rib-2", 60) in temps(hub, a) and ("rib-2", 45) not in temps(hub, a)   # history stays
    assert ("rib-2", 45) in temps(hub, b) and ("rib-2", 60) not in temps(hub, b)
    assert "rib-2" not in [p["probe_id"] for p in c.get(f"/api/cooks/{a}/state").json()["probes"]]
    assert "rib-2" in [p["probe_id"] for p in c.get(f"/api/cooks/{b}/state").json()["probes"]]
    # a second cook must name its probes, and the first cook's are refused unless moved
    r = c.post("/api/cook", json={**RIB, "label": "c"}, headers=H)
    assert r.status_code == 400 and "name this cook's probes" in r.json()["message"]
    r = c.post("/api/cook", json={**RIB, "label": "c", "probes": ["rib-1"]}, headers=H)
    assert r.status_code == 409
    cid = start(c, RIB, label="c", probes=["rib-1"], move=["rib-1"])
    assert hub.assignments.holders("rib-1") == [cid]
    # remove, and the API's refusals
    r = c.post("/api/probes/assign", json={"probe_id": "air-b", "cook_id": b, "action": "remove"}, headers=H).json()
    assert r["message"] == "air-b is unassigned"
    for body, status in (({"probe_id": "nope", "cook_id": a}, 400),
                         ({"probe_id": "air-b", "cook_id": "20300101-0000-x"}, 404),
                         ({"probe_id": "air-b", "cook_id": a, "action": "steal"}, 400),
                         ({"probe_id": 5, "cook_id": a}, 400)):
        assert c.post("/api/probes/assign", json=body, headers=H).status_code == status, body
    assert c.post("/api/probes/assign", json={"probe_id": "air-b", "cook_id": a}).status_code == 403


def test_unassigned_readings_are_logged_and_never_enter_a_cook(two_ovens):
    c, hub = two_ovens
    hear(hub, "air-b", 70)                                     # before any cook
    a = start(c, RIB, probes=["rib-1", "air-a"])
    hear(hub, "loin-1", 41)
    hear(hub, "rib-1", 42)
    assert temps(hub, a) == {("rib-1", 42)}
    lines = [json.loads(x) for x in (hub.radio_dir / "unassigned.jsonl").read_text(encoding="utf-8").splitlines()]
    assert [(x["probe_id"], x["temp_f"]) for x in lines] == [("air-b", 70), ("loin-1", 41)]
    ov = {p["probe_id"]: p for p in c.get("/api/overview").json()["probes"]}
    assert ov["loin-1"]["cook_ids"] == [] and ov["loin-1"]["last_temp_f"] == 41
    assert ov["rib-2"]["cook_ids"] == [] and ov["rib-2"]["last_seen"] is None


def test_first_cook_gets_every_probe(two_ovens):
    c, hub = two_ovens
    a = start(c, RIB)
    assert sorted(hub.assignments.probes_of(a)) == sorted(p["probe_id"] for p in SIX["probes"])
    assert c.post("/api/cook", json={**RIB, "label": "x", "probes": ["nope"]}, headers=H).status_code == 400
    assert c.post("/api/cook", json={**RIB, "label": "x", "probes": "rib-1"}, headers=H).status_code == 400
    assert hub.store.list_cooks() == [a]                       # nothing left on disk by a refusal


def test_restart_restores_assignments(tmp_path):
    hub = radio_hub(tmp_path)
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        a = start(c, RIB, probes=["rib-1", "air-a"])
        b = start(c, LOIN, probes=["loin-1", "air-a"], share=["air-a"])
        c.post("/api/probes/assign", json={"probe_id": "rib-2", "cook_id": b, "action": "move"}, headers=H)
    lines = (tmp_path / "radio" / "assignments.jsonl").read_text(encoding="utf-8").splitlines()
    recs = [json.loads(x) for x in lines]
    assert [x["probes"] for x in recs if "probes" in x] == [["rib-1", "air-a"], ["loin-1", "air-a"]]
    assert sum(set(x) == {"t", "probe_id", "cook_id", "on"} for x in recs) == 5 and len(recs) == 7
    hub2 = radio_hub(tmp_path)
    with TestClient(create_app(hub2, web_dir=tmp_path / "web")) as c:
        for cid in (a, b):
            assert c.post("/api/cook/resume", json={"cook_id": cid}, headers=H).json()["ok"]
        assert sorted(hub2.assignments.probes_of(a)) == ["air-a", "rib-1"]
        assert sorted(hub2.assignments.probes_of(b)) == ["air-a", "loin-1", "rib-2"]
        assert hub2.find(b).eng.released == {}
        hear(hub2, "air-a", 255)
        hear(hub2, "rib-2", 47)
        assert temps(hub2, a) == {("air-a", 255)} and temps(hub2, b) == {("air-a", 255), ("rib-2", 47)}


def test_assignment_log_skips_a_half_written_line(tmp_path):
    p = tmp_path / "assignments.jsonl"
    t = datetime(2026, 12, 24, 13, 0).astimezone()
    pa = ProbeAssignments(p)
    pa.set("air-a", "x", True, t)
    pa.set("air-a", "y", True, t)
    pa.set("air-a", "x", False, t + timedelta(hours=1))
    pa.set("air-a", "y", True, t)                              # no change: not logged
    with open(p, "a", encoding="utf-8") as f:
        f.write('{"t": "2026-12-24T15:00')
    again = ProbeAssignments(p)
    assert again.holders("air-a") == ["y"] and len(again.records) == 3
    assert again.since("air-a", "y") == t


def test_readings_from_a_replayed_radio_session_are_routed(tmp_path):
    """rtl_433 stand-in: waits until both cooks exist, then prints tests/fixtures/rtl433_session.jsonl."""
    code = "import sys, time; time.sleep(1.0); sys.stdout.write(open(sys.argv[1], encoding='utf-8').read())"
    probes = json.loads((FIX / "probes.json").read_text(encoding="utf-8"))
    hub = radio_hub(tmp_path, probes, [sys.executable, "-c", code, str(FIX / "rtl433_session.jsonl")])
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        a = start(c, RIB, probes=["tp08s-1", "tp07s-1"])
        b = start(c, LOIN, probes=["tp07s-1"], share=["tp07s-1"])
        end = time.monotonic() + 15
        while time.monotonic() < end and not (hub.radio_dir / "unassigned.jsonl").exists():
            time.sleep(0.1)
        time.sleep(0.3)
        ra, rb = hub.store.load(a)[2], hub.store.load(b)[2]
        assert {r.probe_id for r in ra} == {"tp08s-1", "tp07s-1"} and {r.probe_id for r in rb} == {"tp07s-1"}
        assert [r.temp_f for r in ra if r.probe_id == "tp07s-1"] == [r.temp_f for r in rb]
        assert all(r.source == "rtl_433" for r in ra + rb)
        un = (hub.radio_dir / "unassigned.jsonl").read_text(encoding="utf-8")
        assert '"tp08s-2"' in un and '"201"' not in un            # a neighbor's TP12 is not a probe of ours
        raw = list(hub.radio_dir.glob("rtl433_raw-*.jsonl"))
        assert len(raw) == 1 and len(raw[0].read_text(encoding="utf-8").splitlines()) == 12
        assert not (hub.store.path(a) / archive.RAW).exists()   # the raw log is no longer in the cook folder


def test_raw_export_takes_the_cooks_time_span_from_the_radio_log(tmp_path):
    store = CookStore(tmp_path / "cooks")
    t0 = datetime(2026, 12, 24, 13, 0).astimezone()
    hub = Hub(store, key=KEY)
    cid = hub.new_cook(RIB)
    s = hub.find(cid)
    s.ingest_reading(Reading(t0, "rib-1", ProbeRole.MEAT, 40.0, "rtl_433"))
    s.add_event(Phase.REST, t0 + timedelta(hours=3))

    def line(t, i):
        return json.dumps({"time": t.replace(tzinfo=None).isoformat(sep=" "), "model": "Thermopro-TP12", "id": i})
    folder = tmp_path / "radio"
    folder.mkdir()
    before, inside, after = t0 - timedelta(hours=2), t0 + timedelta(hours=1), t0 + timedelta(hours=5)
    raw_log_path(folder, t0.date()).write_text("\n".join(line(x, i) for i, x in enumerate((before, inside, after)))
                                               + "\nnot json\n", encoding="utf-8")
    assert [json.loads(x)["id"] for x in raw_lines_between(folder, t0, t0 + timedelta(hours=3))] == [1]
    z = zipfile.ZipFile(io.BytesIO(archive.export_cook(store, cid, raw=True)))
    assert [json.loads(x)["id"] for x in z.read(archive.RAW).decode().splitlines()] == [1]
    assert archive.RAW not in zipfile.ZipFile(io.BytesIO(archive.export_cook(store, cid))).namelist()
    # a cook from before keeps its own raw log
    (store.path(cid) / archive.RAW).write_text(line(before, 9) + "\n", encoding="utf-8")
    z = zipfile.ZipFile(io.BytesIO(archive.export_cook(store, cid, raw=True)))
    assert [json.loads(x)["id"] for x in z.read(archive.RAW).decode().splitlines()] == [9]


def test_cli_radio_still_works(tmp_path, monkeypatch):
    """The CLI runs the same radio for its one cook, which holds every probe."""
    from roastcmd.cli import Session
    from roastcmd.engine import CookEngine
    from roastcmd.ingest import rtl433
    from roastcmd.models import Roast
    from roastcmd.profiles import plan_for
    code = ("import sys, time; sys.stdout.write(open(sys.argv[1], encoding='utf-8').read()); "
            "sys.stdout.flush(); time.sleep(30)")
    monkeypatch.setattr(rtl433, "DEFAULT_ARGS", ("-c", code, str(FIX / "rtl433_session.jsonl"), "-g", "30"))
    pfile = tmp_path / "probes.json"
    pfile.write_text((FIX / "probes.json").read_text(encoding="utf-8"), encoding="utf-8")
    store = CookStore(tmp_path / "cooks")
    roast, plan = Roast(9, 9, 19, ribs=4, start_temp_f=38), plan_for()
    s = Session(store, store.create(roast, plan, datetime.now().astimezone()), CookEngine(roast, plan))
    try:
        assert s.start_radio(sys.executable, str(pfile), refresh_min=0)
        end = time.monotonic() + 15
        while time.monotonic() < end and len({r.probe_id for r in s.eng.readings}) < 3:
            time.sleep(0.1)
        assert {r.probe_id for r in s.eng.readings} == {"tp08s-1", "tp08s-2", "tp07s-1"}
        assert s.radio.running and s.radio.gain == 30
        assert list(s.core.radio_expected) == ["tp08s-1", "tp08s-2", "tp07s-1"]
        assert list((tmp_path / "radio").glob("rtl433_raw-*.jsonl"))
    finally:
        s.stop_radio()
    assert not s.radio.running


def test_a_moved_meat_probe_stops_holding_back_the_pull(two_ovens):
    c, hub = two_ovens
    now = datetime.now().astimezone()
    t0 = now - timedelta(hours=3)
    a = start(c, RIB, probes=["rib-1", "rib-2", "air-a"])
    b = start(c, LOIN, probes=["loin-1", "air-b"])
    assert c.post(f"/api/cooks/{a}/command", json={"cmd": "in", "t": t0.isoformat()}, headers=H).json()["ok"]
    for i in range(0, 171, 2):           # rib-1 passes the 118 F pull; rib-2, a colder spot, doesn't
        t = t0 + timedelta(minutes=i)
        hear(hub, "rib-1", round(40 + 85 * i / 170, 1), t)
        hear(hub, "rib-2", round(40 + 60 * i / 170, 1), t)
        hear(hub, "air-a", 250.0, t)
    sa = hub.find(a)
    before = sa.predict(now, log=False)
    assert not any(n.startswith("PULL NOW") for n in before.notes)       # the pull waits for rib-2
    assert c.post("/api/probes/assign", json={"probe_id": "rib-2", "cook_id": b}, headers=H).json()["ok"]
    assert set(sa.eng.released) == {"rib-2"} and "rib-2" in sa.eng.meat_probe_ids()   # still in the fit
    after = sa.predict(datetime.now().astimezone() + timedelta(minutes=5), log=False)
    assert any(n.startswith("PULL NOW") for n in after.notes)
    assert not any("rib-2" in n for n in after.notes)
    assert "rib-2" not in [p["probe_id"] for p in sa.probes()]
    # an earlier moment is still judged with the probe it had then
    assert not any(n.startswith("PULL NOW") for n in sa.predict(now, log=False).notes)
    hear(hub, "rib-2", 47.0)
    assert ("rib-2", 47.0) in temps(hub, b) and ("rib-2", 47.0) not in temps(hub, a)


def test_resume_gives_a_cook_exactly_the_probes_it_chose(tmp_path):
    hub = radio_hub(tmp_path)
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        none = start(c, RIB, probes=[])
        some = start(c, LOIN, probes=["loin-1", "air-b"])
        c.post("/api/probes/assign", json={"probe_id": "loin-1", "cook_id": none}, headers=H)
    old = hub.store.create(*hub.store.load(some)[:2], datetime.now().astimezone(), "old")   # no assignment lines
    for cid, want in ((none, ["loin-1"]), (some, ["air-b"]), (old, sorted(p["probe_id"] for p in SIX["probes"]))):
        hub2 = radio_hub(tmp_path)
        with TestClient(create_app(hub2, web_dir=tmp_path / "web")) as c:
            assert c.post("/api/cook/resume", json={"cook_id": cid}, headers=H).json()["ok"]
            assert sorted(hub2.assignments.probes_of(cid)) == want, cid
            assert sorted(p["probe_id"] for p in hub2.state(cook_id=cid)["probes"]) == want
        if cid == some:
            assert set(hub2.find(cid).eng.released) == {"loin-1"}


def test_an_empty_choice_is_remembered(tmp_path):
    hub = radio_hub(tmp_path)
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        cid = start(c, RIB, probes=[])
    hub2 = radio_hub(tmp_path)
    with TestClient(create_app(hub2, web_dir=tmp_path / "web")) as c:
        assert c.post("/api/cook/resume", json={"cook_id": cid}, headers=H).json()["ok"]
        assert hub2.assignments.probes_of(cid) == [] and hub2.state(cook_id=cid)["probes"] == []


def test_a_probe_map_with_a_name_used_twice_keeps_the_radio_off(tmp_path):
    """Two transmitters both saved as rib-1 would mix two roasts in one line: refuse the map, loudly."""
    bad = {"version": 1, "probes": [dict(p) for p in SIX["probes"]]}
    bad["probes"][2]["probe_id"] = "rib-1"
    hub = radio_hub(tmp_path, bad)
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        with c.websocket_connect("/ws") as ws:
            ws.receive_json()
            r = c.post("/api/cook", json=RIB, headers=H).json()
            n = next(m for m in iter(ws.receive_json, None) if m["type"] == "notice" and m["level"] == "alarm")
        assert "'rib-1' is used twice" in n["text"]
        assert r["ok"] and r["probe_ids"] == []
        ov = c.get("/api/overview").json()
        assert ov["radio"]["running"] is False and ov["probes"] == []


def test_a_shared_air_probe_tells_both_cooks_the_oven_is_ready(two_ovens):
    """#91's oven-ready check, with the air readings routed by the hub's radio to both cooks."""
    import math
    c, hub = two_ovens
    hot = {"profile": "prime-rib-preheated", "low_oven_f": 200, "dinner_time": "2030-01-01T18:30:00-08:00"}
    a = start(c, {**RIB, "plan": hot}, probes=["rib-1", "air-a"])
    b = start(c, {**RIB, "plan": hot, "label": "rib2"}, probes=["loin-1", "air-a"], share=["air-a"])
    now = datetime.now().astimezone()
    for k in range(201):                     # 40 min: climbs at 17 F/min, then cycles around 200 F
        m = k * 0.2
        f = 70 + 17 * m if m < 130 / 17 else 200 + 14 * math.sin(2 * math.pi * (m - 130 / 17) / 14)
        hear(hub, "air-a", round(f, 1), now - timedelta(minutes=40 - m))
    with c.websocket_connect(f"/ws?cook={a}") as ws:   # notices from every cook reach every socket
        ws.receive_json()
        for cid in (a, b):
            hub.find(cid).predict(now, log=False)
        heard = set()
        for _ in range(400):
            m = ws.receive_json()
            if m["type"] == "notice" and m["text"].startswith("Oven ready"):
                heard.add(m["cook_id"])
                if heard == {a, b}:
                    break
    assert heard == {a, b}


def wait_notice(ws, pred, n=400):
    for _ in range(n):
        m = ws.receive_json()
        if m["type"] == "notice" and pred(m):
            return m
    raise AssertionError("notice not seen")


def test_the_cook_that_loses_a_probe_is_told(two_ovens):
    c, hub = two_ovens
    a = start(c, RIB, probes=["rib-1", "rib-2", "air-a"])
    b = start(c, LOIN, probes=["loin-1", "air-b"])
    with c.websocket_connect(f"/ws?cook={a}") as ws:
        ws.receive_json()
        assert c.post("/api/probes/assign", json={"probe_id": "rib-2", "cook_id": b}, headers=H).json()["ok"]
        n = wait_notice(ws, lambda m: m["text"].startswith("rib-2 moved"))
        assert n["cook_id"] == a and n["level"] == "warn" and "check that spot by hand" in n["text"]
        assert hub.state(cook_id=b)["cook_name"] in n["text"]
        r = c.post("/api/probes/assign", json={"probe_id": "rib-1", "cook_id": a, "action": "remove"}, headers=H).json()
        assert r["ok"] and "no longer waits for that probe" in r["message"]
        n = wait_notice(ws, lambda m: m["text"].startswith("rib-1 was removed"))
        assert n["cook_id"] == a and "check that spot by hand" in n["text"]
        start(c, {**RIB, "label": "c"}, probes=["air-a"], move=["air-a"])   # taken by a new cook
        n = wait_notice(ws, lambda m: m["text"].startswith("air-a moved"))
        assert n["level"] == "info" and n["cook_id"] == a


def test_cook_and_assign_requests_that_cannot_be_right_are_400(two_ovens, tmp_path):
    c, hub = two_ovens
    a = start(c, RIB, probes=["rib-1", "air-a"])
    for extra in ({"probes": "rib-2"}, {"probes": ["nope"]}, {"probes": ["rib-2"], "move": ["air-b"]},
                  {"probes": ["air-a"], "share": "air-a"}, {"probes": ["rib-1"], "share": ["rib-1"]}, {}):
        r = c.post("/api/cook", json={**LOIN, **extra}, headers=H)
        assert r.status_code == 400 and r.json()["ok"] is False, extra
    for body in ({"probe_id": "rib-1", "cook_id": None, "action": "move"},
                 {"probe_id": "rib-2", "cook_id": a, "action": "remove"}):
        assert c.post("/api/probes/assign", json=body, headers=H).status_code == 400, body
    assert hub.store.list_cooks() == [a]
    off = Hub(CookStore(tmp_path / "off"), key=KEY)            # no --radio
    with TestClient(create_app(off, web_dir=tmp_path / "web")) as c2:
        assert c2.post("/api/cook", json={**RIB, "probes": ["rib-1"]}, headers=H).status_code == 400
        assert c2.post("/api/probes/assign", json={"probe_id": "rib-1", "cook_id": None}, headers=H).status_code == 400


def test_resume_does_not_take_back_a_probe_another_cook_holds(tmp_path):
    hub = radio_hub(tmp_path)
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        a = start(c, RIB, probes=["rib-1", "rib-2", "air-a"])
        assert c.post(f"/api/cooks/{a}/close", headers=H).json()["ok"]
        b = start(c, LOIN, probes=["rib-2", "air-a"])                      # a is closed: no conflict
        r = c.post("/api/cook/resume", json={"cook_id": a}, headers=H).json()
        assert r["ok"] and r["probe_notes"] == [f"rib-2 is in cook {b} now, so this cook goes on without it.",
                                                f"air-a is in cook {b} now, so this cook goes on without it."]
        assert hub.assignments.probes_of(a) == ["rib-1"] and hub.assignments.holders("rib-2") == [b]
        # a log that says two cooks hold one meat probe (written by hand, or an old bug): never both
        c.post(f"/api/cooks/{a}/close", headers=H)
        hub.assignments.set("loin-1", b, True, datetime.now().astimezone())
        hub.assignments.set("loin-1", a, True, datetime.now().astimezone())
        r = c.post("/api/cook/resume", json={"cook_id": a}, headers=H).json()
        assert any(n.startswith(f"loin-1 is in cook {b} now") for n in r["probe_notes"])
        assert hub.assignments.holders("loin-1") == [b] and "loin-1" in r["message"]
        hear(hub, "loin-1", 51.0)
        assert ("loin-1", 51.0) in temps(hub, b) and ("loin-1", 51.0) not in temps(hub, a)


def test_a_cook_that_fails_to_build_leaves_no_probe_behind(two_ovens, monkeypatch):
    from roastcmd.server import app as app_mod
    c, hub = two_ovens
    a = start(c, RIB, probes=["rib-1", "air-a"])
    before = list(hub.assignments.records)

    def broken(*_a, **_k):
        raise ValueError("cannot build")
    monkeypatch.setattr(app_mod, "CookSession", broken)
    r = c.post("/api/cook", json={**LOIN, "probes": ["rib-1"], "move": ["rib-1"]}, headers=H)
    assert r.status_code == 400 and "cannot build" in r.json()["message"]
    assert hub.assignments.records == before and hub.assignments.holders("rib-1") == [a]
    assert hub.store.list_cooks() == [a] and hub.cook_ids() == [a]


def test_one_cook_failing_does_not_cost_the_other_a_shared_reading(two_ovens):
    c, hub = two_ovens
    a = start(c, RIB, probes=["rib-1", "air-a"])
    b = start(c, LOIN, probes=["loin-1", "air-a"], share=["air-a"])

    def broken(r):
        raise RuntimeError("disk full")
    hub.find(a).ingest_reading = broken
    hear(hub, "air-a", 233.0)
    assert ("air-a", 233.0) in temps(hub, b)


def test_two_starts_at_once_run_one_rtl_433(tmp_path, monkeypatch):
    from roastcmd.ingest import rtl433
    started, real = [], rtl433.Rtl433Source.start

    def slow_start(self, callback):
        started.append(self)
        time.sleep(0.3)                      # widen the window a second caller would slip through
        return real(self, callback)
    monkeypatch.setattr(rtl433.Rtl433Source, "start", slow_start)
    hub = radio_hub(tmp_path)
    import threading
    ths = [threading.Thread(target=hub.start_radio) for _ in range(3)]
    try:
        for th in ths:
            th.start()
        for th in ths:
            th.join(10)
        assert len(started) == 1 and hub.radio.running
    finally:
        hub.shutdown()


def test_a_radio_that_failed_to_start_starts_with_the_next_cook(tmp_path):
    hub = radio_hub(tmp_path)
    pfile = Path(hub.radio_cfg["probes"])
    pfile.unlink()                            # discover not run yet
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        assert hub.radio.running is False
        with c.websocket_connect("/ws") as ws:
            ws.receive_json()
            r = c.post("/api/cook", json=RIB, headers=H).json()
            assert r["ok"] and r["probe_ids"] == []
            assert "can't load probe map" in wait_notice(ws, lambda m: m["level"] == "alarm")["text"]
        pfile.write_text(json.dumps(SIX), encoding="utf-8")
        cid = start(c, LOIN, probes=["loin-1", "air-b"])
        assert hub.radio.running and hub.assignments.probes_of(cid) == ["loin-1", "air-b"]
        hear(hub, "loin-1", 44.0)
        assert ("loin-1", 44.0) in temps(hub, cid)


# ------------------------------------- the battery-change question on the hub's radio (#102)

def _tp11(t, dev_id, c):
    return json.dumps({"time": t.isoformat(), "model": "Thermopro-TP11", "id": dev_id,
                       "temperature_C": c, "mic": "CRC"})


def _air_battery_change(base):
    """air-a (TP11 3508) goes quiet after 48 s; a new TP11 4000 reads on from 240 s. air-b (3509)
    keeps transmitting, so only 3508 can be the one replaced. Asked at 648 s (10 min silent)."""
    lines = [(base + timedelta(seconds=s), 3508, 115.0) for s in range(0, 60, 12)]
    lines += [(base + timedelta(seconds=s), 3509, 120.0) for s in range(0, 960, 12)]
    lines += [(base + timedelta(seconds=240 + 12 * i), 4000, 116.0) for i in range(60)]
    return [_tp11(t, i, c) for t, i, c in sorted(lines)]


def _feed_hub(hub, lines):
    """Replay rtl_433 lines through the hub's radio, at their own times (live rtl_433 stamps
    packets with the time they arrive, which a test can't spread over 16 minutes)."""
    import io

    from roastcmd.ingest.rtl433 import Rtl433Source
    pm = hub.radio.probe_map
    for r in Rtl433Source(pm, input_stream=io.StringIO("\n".join(lines) + "\n"), relinker=hub.radio.relinker):
        hub._on_radio_reading(r)


def test_a_shared_air_probe_s_new_transmitter_is_asked_about_once_per_cook(two_ovens):
    """The hub's radio raises the question, each cook holding the probe gets it once, nothing from
    the new id reaches a cook before Accept, and Accept through the hub releases the held readings."""
    c, hub = two_ovens
    a = start(c, RIB, probes=["rib-1", "rib-2", "air-a"])
    b = start(c, LOIN, probes=["loin-1", "loin-2", "air-a"], share=["air-a"])
    hub.radio.relinker = hub.radio.make_relinker(hub.radio.probe_map)   # the same relinker _start builds
    base = datetime.now().astimezone().replace(microsecond=0) - timedelta(minutes=30)
    with c.websocket_connect(f"/ws?cook={a}") as ws:   # notices from every cook reach every socket
        ws.receive_json()
        _feed_hub(hub, _air_battery_change(base))
        asked = []
        while {m["cook_id"] for m in asked} != {a, b}:
            asked.append(wait_notice(ws, lambda m: bool(m.get("relink"))))
        q = asked[0]
        assert q["level"] == "alarm" and q["relink"] == {"model": "Thermopro-TP11", "old_id": "3508", "new_id": "4000"}
        assert "air-a was 239 F, new id 4000 reads 241 F" in q["text"] and "Is it yours?" in q["text"]
        for cid in (a, b):   # held, not shown: nothing from the new id in either cook
            assert ("air-a", 239.0) in temps(hub, cid) and not any(f == 240.8 for _, f in temps(hub, cid))
            (sq,) = c.get(f"/api/cooks/{cid}/state").json()["radio"]["relink"]
            assert sq["new_id"] == "4000" and sq["probe_ids"] == ["air-a"] and sq["text"] == q["text"]
        assert len(c.get("/api/overview").json()["radio"]["relink"]) == 1
        body = {**q["relink"], "accept": True}
        r = c.post("/api/radio/relink", json=body, headers=H)
        assert r.status_code == 200 and "id 4000 now reads air-a" in r.json()["message"]
        assert c.post("/api/radio/relink", json=body, headers=H).status_code == 404   # answered for all
        told = set()
        while told != {a, b}:
            m = wait_notice(ws, lambda m: bool(m.get("relink")) or "now reads air-a" in m["text"])
            asked += [m] if m.get("relink") else []
            told |= {m["cook_id"]} if "now reads air-a" in m["text"] else set()
        assert sorted(m["cook_id"] for m in asked) == sorted([a, b])   # once per cook
    later = base + timedelta(seconds=960)
    _feed_hub(hub, [_tp11(later, 4000, 116.0)])   # held readings come out before the next packet
    for cid in (a, b):
        got = sorted(r.t for r in hub.store.load(cid)[2] if r.temp_f == 240.8)
        assert got[0] == base + timedelta(seconds=648) and got[-1] == later
        assert c.get(f"/api/cooks/{cid}/state").json()["radio"]["relink"] == []
    assert json.loads(Path(hub.radio_cfg["probes"]).read_text(encoding="utf-8"))["probes"][4]["id"] == 4000


def test_a_question_about_probes_no_cook_holds_is_the_overview_s(two_ovens):
    c, hub = two_ovens
    a = start(c, RIB, probes=["rib-1", "air-a"])
    with c.websocket_connect(f"/ws?cook={a}") as ws:
        ws.receive_json()
        hub._radio_notice("air-b ... Is it yours?", "alarm", probe_ids=["air-b"],
                          relink={"model": "Thermopro-TP11", "old_id": "3509", "new_id": "77"})
        m = wait_notice(ws, lambda m: bool(m.get("relink")))
    assert m["cook_id"] is None and m["cook_name"] is None


def _relinker_radio(probes, ask_s=1200.0):
    """A RadioService whose relinker is fed by hand (no rtl_433)."""
    import io

    from roastcmd.ingest.rtl433 import AutoRelinker, ProbeMap, Rtl433Source
    from roastcmd.radio import RadioService
    told = []
    rs = RadioService("rtl_433", "unused.json", notice=lambda text, level, **kw: told.append((text, level, kw)))
    pm = ProbeMap.from_dict(probes)
    rs.relinker = AutoRelinker(pm, on_propose=rs._proposed, on_warning=lambda t: rs.notice(t, "warn"), ask_s=ask_s)
    rs.running = True

    def feed(lines):
        return list(Rtl433Source(pm, input_stream=io.StringIO("\n".join(lines) + "\n"), relinker=rs.relinker))
    return rs, pm, told, feed


def test_an_unanswered_question_is_raised_again_while_the_new_id_is_on_the_air(tmp_path):
    rs, pm, told, feed = _relinker_radio(SIX)
    base = datetime(2030, 1, 1, 12, 0, tzinfo=datetime.now().astimezone().tzinfo)
    lines = [(base + timedelta(seconds=s), 3508, 115.0) for s in range(0, 60, 12)]
    lines += [(base + timedelta(seconds=s), 3509, 120.0) for s in range(0, 2400, 12)]
    lines += [(base + timedelta(seconds=240 + 12 * i), 4000, 116.0 + i / 100) for i in range(180)]
    got = feed([_tp11(t, i, c) for t, i, c in sorted(lines)])
    asks = [(text, kw) for text, level, kw in told if kw.get("relink")]
    assert len(asks) == 2 and all(level == "alarm" for _, level, kw in told if kw.get("relink"))
    assert "silent 10 min" in asks[0][0] and "silent 30 min" in asks[1][0]   # raised again at 648 + 1200 s
    assert asks[1][1]["probe_ids"] == ["air-a"]
    assert not any(r.probe_id == "air-a" and r.temp_f > 239.5 for r in got)    # still held
    (p,) = rs.pending()
    assert p["new_id"] == "4000" and "reads 243 F" in p["text"]               # its latest reading
    assert rs.answer_relink(True).startswith("confirmed: id 4000 now reads air-a; 146 held readings added")  # 648 s to 2388 s


def test_an_unanswered_question_is_withdrawn_once_the_new_id_is_quiet(tmp_path):
    """A neighbor's transmitter is asked about and nobody answers; it leaves. The question is
    withdrawn, so the real new transmitter can be asked about."""
    rs, pm, told, feed = _relinker_radio(SIX, ask_s=300)
    base = datetime(2030, 1, 1, 12, 0, tzinfo=datetime.now().astimezone().tzinfo)
    lines = [(base + timedelta(seconds=s), 3508, 115.0) for s in range(0, 60, 12)]
    lines += [(base + timedelta(seconds=s), 3509, 120.0) for s in range(0, 1500, 12)]
    lines += [(base + timedelta(seconds=240 + 12 * i), 4000, 116.0) for i in range(40)]       # until 708 s
    lines += [(base + timedelta(seconds=1150 + 12 * i), 4001, 115.5) for i in range(10)]
    feed([_tp11(t, i, c) for t, i, c in sorted(lines)])
    asks = [kw["relink"]["new_id"] for _, _, kw in told if kw.get("relink")]
    assert asks == ["4000", "4000", "4001"]   # asked at 648 s, again at 948 s, withdrawn at 1248 s
    assert any("id 4000 has gone quiet: the question is withdrawn" in text for text, _, _ in told)
    assert [p["new_id"] for p in rs.pending()] == ["4001"]


def test_the_radio_answers_no_and_says_so(tmp_path):
    from collections import deque

    from roastcmd.ingest.rtl433 import RelinkProposal
    rs, pm, told, _ = _relinker_radio(SIX)
    with pytest.raises(LookupError):
        rs.answer_relink(True)   # nothing asked
    for new in ("3001", "3002"):
        rs.relinker.proposals[("Thermopro-TP11", new)] = RelinkProposal(
            "Thermopro-TP11", "3508", new, {"probe_ids": ["air-a"], "last_f": {"air-a": 240.0}}, deque())
    with pytest.raises(ValueError, match="several open questions"):
        rs.answer_relink(False)
    assert rs.answer_relink(False, new_id="3001") == "id 3001 ignored as not yours; still waiting for id 3508 on air-a."
    assert told[-1][2] == {"probe_ids": ["air-a"]}
    assert ("Thermopro-TP11", "3001") in rs.relinker.ignored and pm.assignments[4].id == "3508"
    assert "air-a was 240 F" in rs.pending()[0]["text"] and "no readings yet" not in rs.pending()[0]["text"]
    rs.running = False
    with pytest.raises(LookupError, match="radio is off"):
        rs.answer_relink(True, new_id="3002")


# ------------------------------------------------------------ the radio itself goes silent (#144)
def _silent_radio(told):
    from roastcmd.radio import RadioService
    clock = {"t": datetime(2030, 1, 1, 12, 0, tzinfo=datetime.now().astimezone().tzinfo)}

    class Clock:
        def now(self):
            return clock["t"]
    rs = RadioService("rtl_433", "unused.json", clock=Clock(), notice=lambda text, level, **kw: told.append((text, level)))
    rs.running, rs.started = True, clock["t"]
    return rs, clock


def test_the_silence_notice_leaves_out_the_switch_off_advice_while_the_receiver_has_an_error():
    told = []
    rs, clock = _silent_radio(told)
    t0 = clock["t"]
    rs.last_heard, rs.receiver_error = t0, "usb_claim_interface error -6"
    clock["t"] = t0 + timedelta(seconds=200)
    rs.check_silence(t0)
    assert len(told) == 1 and "heard nothing" in told[0][0] and "off and on" not in told[0][0]


def test_radio_with_no_line_at_all_says_so_once_then_says_it_is_back():
    told = []
    rs, clock = _silent_radio(told)
    t0 = clock["t"]
    rs.last_heard = t0                                    # the last thing heard
    clock["t"] = t0 + timedelta(seconds=100)
    rs.check_silence(t0)
    assert told == [] and rs.silent_since is None         # not long enough yet
    clock["t"] = t0 + timedelta(seconds=200)
    rs.check_silence(t0); rs.check_silence(t0)            # checked again: still one notice
    assert len(told) == 1 and told[0][1] == "warn"
    assert "heard nothing for 3 min" in told[0][0] and "USB receiver" in told[0][0] and "off and on" in told[0][0] and "restarted" not in told[0][0]
    assert rs.silent_since == t0
    rs.last_heard = t0 + timedelta(seconds=210)           # lines are back
    rs.check_silence(t0); rs.check_silence(t0)
    assert [t[0] for t in told[1:]] == ["The radio hears probes again."] and rs.silent_since is None


def test_a_probe_going_quiet_while_the_others_report_is_not_a_silent_radio():
    told = []
    rs, clock = _silent_radio(told)
    t0 = clock["t"]
    for s in range(0, 600, 30):                           # one probe keeps reporting; the radio's last line is recent
        clock["t"] = t0 + timedelta(seconds=s)
        rs.last_heard = clock["t"]
        rs.check_silence(t0)
    assert told == [] and rs.silent_since is None


def test_a_radio_nobody_waits_on_or_that_printed_nothing_this_run_stays_quiet():
    told = []
    rs, clock = _silent_radio(told)
    clock["t"] += timedelta(minutes=30)
    rs.check_silence(rs.started)                          # printed nothing this run: no probe may be on
    rs.last_heard = rs.started + timedelta(seconds=5)
    rs.check_silence(None)                                # heard something, but no cook holds a probe
    assert told == [] and rs.silent_since is None


def test_a_cook_started_long_after_the_last_line_is_not_told_about_the_time_before_it_began():
    told = []
    rs, clock = _silent_radio(told)
    t0 = clock["t"]
    rs.last_heard = t0 + timedelta(seconds=5)             # an earlier cook's last probe line
    clock["t"] = t0 + timedelta(minutes=1200)
    started = clock["t"]                                  # a new cook starts, its probes not switched on yet
    rs.check_silence(started)
    assert told == [] and rs.silent_since is None
    clock["t"] = started + timedelta(seconds=200)         # still nothing 200 s after it began
    rs.check_silence(started)
    assert len(told) == 1 and "heard nothing for 3 min" in told[0][0]
    assert rs.silent_since == started


def test_the_silence_notice_says_when_the_watchdog_restarted_rtl_433():
    told = []
    rs, clock = _silent_radio(told)
    t0 = clock["t"]
    rs.source = type("S", (), {"watchdog_restarts": 2})()
    rs.last_heard, rs._wd_at_heard = t0, 0
    clock["t"] = t0 + timedelta(seconds=200)
    rs.check_silence(t0)
    assert "restarted 2 times in case it had hung, and still hears nothing" in told[0][0]


def test_a_line_the_app_cannot_use_still_counts_as_the_radio_hearing(tmp_path):
    """A transmitter with a new id (a battery change) or a probe read as unplugged is not a silent radio."""
    from roastcmd.radio import RadioService
    line = ('{"time":"2030-01-01 12:00:01","model":"Thermopro-TP12","id":999,"channel":1,"temperature_1_C":null,'
            '"temperature_2_C":null,"battery_ok":1}')
    pfile = tmp_path / "probes.json"
    pfile.write_text(json.dumps(SIX), encoding="utf-8")
    rs = RadioService(sys.executable, str(pfile), args=["-c", f"import time; print({line!r}, flush=True); time.sleep(5)"])
    try:
        rs.start(lambda r: None)
        deadline = time.monotonic() + 5
        while rs.last_heard is None and time.monotonic() < deadline:
            time.sleep(0.05)
        assert rs.last_heard is not None and rs.last_packet is None   # heard, though no usable reading
    finally:
        rs.stop()


def test_hub_asks_the_radio_only_while_a_cook_holds_probes(tmp_path):
    """Through Hub._check_probes, not by calling the radio directly (#181 review)."""
    hub = radio_hub(tmp_path)
    seen = []
    hub.radio.check_silence = lambda waiting_since: seen.append(waiting_since)
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        hub._check_probes()
        assert seen == [None]                                       # no cook
        cid = start(c, RIB, probes=["rib-1", "air-a"])
        hub._check_probes()
        assert seen[-1] == hub.slots[cid].session.radio_started and seen[-1] is not None
        c.post(f"/api/cooks/{cid}/command", json={"cmd": "done", "args": {}}, headers=H)
        hub._check_probes()
        assert seen[-1] is None                                     # a done cook is not waiting on probes


def test_a_failing_cook_check_does_not_stop_the_radio_notice(tmp_path):
    hub = radio_hub(tmp_path)
    seen = []
    hub.radio.check_silence = lambda waiting_since: seen.append(waiting_since)
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        start(c, RIB, probes=["rib-1"])
        hub.sessions[0].check_probes = lambda now=None: (_ for _ in ()).throw(RuntimeError("boom"))
        with pytest.raises(RuntimeError):
            hub._check_probes()
        assert seen                                                 # the radio was asked first


# ------------------------------------------------------------ another program holds the USB receiver (#274)
def _stand_in(code):
    return [sys.executable, "-c", code]


# what a Windows rtl_433 prints when another program holds the receiver: the USB error is not the last line
BUSY = ["Found Rafael Micro R820T tuner", "usb_open error -3",
        "Please fix the device permissions, e.g. by installing the udev rules file rtl-sdr.rules",
        'Use "-F log" if you want any messages, warnings, and errors in the console.']


def _source(cmd, **kw):
    from roastcmd.ingest.rtl433 import ProbeMap, Rtl433Source
    return Rtl433Source(ProbeMap([]), exe=cmd[0], args=cmd[1:], restart_delay_s=0.01, silence_timeout_s=None, **kw)


def _says(lines, code=1):
    return _stand_in("import sys\n" + "".join(f"print({x!r}, file=sys.stderr)\n" for x in lines) + f"sys.exit({code})")


def test_an_rtl433_that_ends_at_once_without_a_line_counts_as_a_receiver_that_cannot_be_used():
    src = _source(_says(BUSY), max_restarts=2)
    assert list(src.iter_lines()) == []
    assert src.failed_starts == 3 and src.error_kind == "busy"       # one run, and two restarts
    assert src.last_error == "usb_open error -3"                      # the USB line, not the last line it printed
    ok = _stand_in("print('{}', flush=True)")
    src = _source(ok, max_restarts=2)
    assert len(list(src.iter_lines())) == 3 and src.failed_starts == 0   # a run that printed is not a failed start


@pytest.mark.parametrize("lines,code,kind,text", [
    (["usb_claim_interface error -6", "Failed to open rtlsdr device #0."], 1, "busy", "usb_claim_interface error -6"),
    (["No supported devices found.", 'Use "-F log" if you want any messages, warnings, and errors in the console.'], 1, "missing",
     "No supported devices found."),
    (['Use "-F log" if you want any messages, warnings, and errors in the console.'], 3, "other", "rtl_433 exited with code 3"),
    ([], 2, "other", "rtl_433 exited with code 2"),
])
def test_the_receiver_error_names_the_usb_line_or_else_the_exit_code(lines, code, kind, text):
    src = _source(_says(lines, code), max_restarts=0)
    assert list(src.iter_lines()) == []
    assert (src.error_kind, src.last_error) == (kind, text)


def test_a_run_that_stays_alive_has_the_receiver_and_ends_the_streak(monkeypatch):
    from roastcmd.ingest import rtl433
    monkeypatch.setattr(rtl433, "FAILED_START_S", 0.3)
    src = _source(_stand_in("import time; time.sleep(0.6)"), max_restarts=0)   # alive past the limit, then quiet exit
    src.failed_starts = 1                                               # an earlier failure
    assert list(src.iter_lines()) == []
    assert src.failed_starts == 0                                       # fail, a run that opened, fail: not two in a row


def _radio_with(told, kind="busy", fails=2, error="usb_open error -3"):
    rs, _ = _silent_radio(told)
    rs.source = type("S", (), {"failed_starts": fails, "last_error": error, "error_kind": kind})()
    return rs


def test_the_radio_says_once_that_the_receiver_cannot_be_opened_and_once_when_it_can_again():
    told = []
    rs = _radio_with(told, fails=1)
    rs.check_receiver()
    assert told == [] and rs.receiver_error is None                    # one failed start can be a hiccup
    rs.source.failed_starts = 2
    rs.check_receiver()
    rs.check_receiver()
    assert len(told) == 1 and told[0][1] == "warn"
    assert "could not be opened" in told[0][0] and "usb_open error -3" in told[0][0] and "another program" in told[0][0].lower()
    assert "battery" not in told[0][0].lower()
    assert rs.receiver_error == "usb_open error -3"
    rs.source.failed_starts = 0                                       # a run stayed alive or printed: the receiver is ours
    rs.check_receiver()
    rs.check_receiver()
    assert len(told) == 2 and told[1] == ("The USB receiver is open again.", "info") and rs.receiver_error is None


@pytest.mark.parametrize("kind,error,words", [
    ("missing", "No supported devices found.", "plugged in"),
    ("other", "rtl_433 exited with code 3", "keeps stopping"),
])
def test_only_a_usb_error_blames_another_program(kind, error, words):
    told = []
    rs = _radio_with(told, kind=kind, error=error)
    rs.check_receiver()
    assert words in told[0][0] and "another program" not in told[0][0].lower() and error in told[0][0]


def test_a_started_radio_forgets_an_old_receiver_error(tmp_path):
    """A restart must not say "open again" for a receiver nothing has opened."""
    from roastcmd.radio import RadioService
    pfile = tmp_path / "probes.json"
    pfile.write_text(json.dumps(SIX), encoding="utf-8")
    told = []
    rs = RadioService(sys.executable, str(pfile), args=["-c", "import time; time.sleep(3)"],
                      notice=lambda text, level, **kw: told.append(text))
    rs.receiver_error, rs.receiver_kind = "usb_open error -3", "busy"
    try:
        rs.start(lambda r: None)
        assert rs.receiver_error is None
        rs.check_receiver()
        assert not any("open again" in t for t in told)
    finally:
        rs.stop()


@pytest.mark.parametrize("kind,words", [("busy", "could not be opened"), ("missing", "plugged in"), ("other", "keeps stopping")])
def test_a_transmitter_nothing_was_heard_from_is_not_blamed_on_its_battery_while_the_receiver_is_unusable(tmp_path, kind, words):
    from roastcmd.ingest.rtl433 import ProbeMap
    from roastcmd.radio import RadioService
    pfile = tmp_path / "probes.json"
    pfile.write_text(json.dumps(SIX), encoding="utf-8")
    rs = RadioService("rtl_433", str(pfile))
    rs.probe_map = ProbeMap.load(str(pfile))
    before = rs.not_heard([])
    assert before and all("battery" in d["hint"] for d in before)
    rs.receiver_error, rs.receiver_kind = "x", kind
    after = rs.not_heard([])
    assert after and all(words in d["hint"] and "battery" not in d["hint"] for d in after)
