"""Several cooks in one server (#21, #97): each cook's commands, state, sockets and forecasts stay its own."""
import threading
import time
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from roastcmd.models import Phase, ProbeRole, Reading
from roastcmd.server.app import Hub, create_app
from roastcmd.server.demo import demo_driver
from roastcmd.store import CookStore

KEY = "k3y"
H = {"X-Roast-Key": KEY}
RIB = {"roast": {"weight_lb": 9, "length_in": 9, "girth_in": 19, "ribs": 4, "start_temp_f": 38},
       "plan": {"dinner_time": "2030-01-01T18:30:00-08:00"}, "label": "rib"}
LOIN = {"roast": {"weight_lb": 4, "length_in": 10, "girth_in": 13, "start_temp_f": 40},
        "plan": {"profile": "top-loin-low-slow", "pull_temp_f": 125, "dinner_time": "2030-01-01T19:00:00-08:00"},
        "label": "loin"}


@pytest.fixture
def live(tmp_path):
    hub = Hub(CookStore(tmp_path / "cooks"), mode="live", key=KEY)
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        yield c, hub


def start(c, body):
    r = c.post("/api/cook", json=body, headers=H).json()
    assert r["ok"], r
    return r["cook_id"]


def cmd(c, cid, cmd, args=None, **kw):
    path = "/api/command" if cid is None else f"/api/cooks/{cid}/command"
    return c.post(path, json={"cmd": cmd, "args": args or {}, **kw}, headers=H)


def wait_for(ws, pred, n=400):
    for _ in range(n):
        m = ws.receive_json()
        if pred(m):
            return m
    raise AssertionError("message not seen")


def poll(fn, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        v = fn()
        if v:
            return v
        time.sleep(0.05)
    raise AssertionError("condition not reached")


@pytest.mark.scenario(167)
def test_two_cooks_both_in_state(live):
    c, hub = live
    a, b = start(c, RIB), start(c, LOIN)
    assert a != b and hub.cook_ids() == [a, b]
    assert cmd(c, a, "in").json()["ok"]
    sa = c.get(f"/api/cooks/{a}/state").json()
    sb = c.get(f"/api/cooks/{b}/state").json()
    assert (sa["cook_id"], sa["phase"], sa["plan"]["pull_temp_f"]) == (a, "low_roast", 118)
    assert (sb["cook_id"], sb["phase"], sb["plan"]["pull_temp_f"]) == (b, "setup", 125)
    assert sa["cook_name"].startswith("Prime rib") and sb["cook_name"] != sa["cook_name"]
    preds = poll(lambda: all(c.get(f"/api/cooks/{x}/state").json()["prediction"] for x in (a, b)))
    assert preds
    ov = c.get("/api/overview").json()
    assert [x["cook_id"] for x in ov["cooks"]] == [a, b]
    assert [x["phase"] for x in ov["cooks"]] == ["low_roast", "setup"]
    assert ov["can_control"] is False and ov["resumable"] == []


def test_commands_stay_with_their_cook_in_memory_and_on_disk(live):
    c, hub = live
    a, b = start(c, RIB), start(c, LOIN)
    assert cmd(c, a, "reading", {"probe": "m", "temp_f": 41}).json()["ok"]
    assert cmd(c, a, "in").json()["ok"]
    assert cmd(c, a, "pulltemp", {"temp_f": 122}).json()["ok"]
    sa, sb = hub.find(a), hub.find(b)
    assert [r.temp_f for r in sa.eng.readings] == [41] and len(sa.eng.events) == 1
    assert sb.eng.readings == [] and sb.eng.events == [] and sb.eng.plan.pull_temp_f == 125
    _, plan, readings, events = hub.store.load(b)
    assert readings == [] and events == [] and plan.pull_temp_f == 125
    _, plan, readings, events = hub.store.load(a)
    assert len(readings) == 1 and len(events) == 1 and plan.pull_temp_f == 122


def test_undo_affects_only_the_named_cook(live):
    c, hub = live
    a, b = start(c, RIB), start(c, LOIN)
    for cid in (a, b):
        assert cmd(c, cid, "reading", {"probe": "m", "temp_f": 45}).json()["ok"]
        assert cmd(c, cid, "in").json()["ok"]
    assert "removed event" in cmd(c, b, "undo").json()["message"]
    assert "removed reading" in cmd(c, b, "undo").json()["message"]
    assert hub.find(b).eng.events == [] and hub.find(b).eng.readings == []
    assert len(hub.find(a).eng.events) == 1 and len(hub.find(a).eng.readings) == 1
    assert len(hub.store.load(a)[3]) == 1 and hub.store.load(b)[3] == []


def test_no_cook_id_works_with_one_cook_and_is_409_with_two(live):
    c, hub = live
    a = start(c, RIB)
    assert cmd(c, None, "in").json()["ok"]
    assert c.get("/api/state").json()["cook_id"] == a
    with c.websocket_connect(f"/ws?key={KEY}") as ws:
        assert ws.receive_json()["state"]["cook_id"] == a
        b = start(c, LOIN)
        m = wait_for(ws, lambda m: m["type"] == "cooks")  # the bare socket no longer knows which cook
        assert m["cook_ids"] == [a, b]
        with pytest.raises(WebSocketDisconnect) as e:
            wait_for(ws, lambda m: False)
        assert e.value.code == 4409
    before = [hub.store.load(x) for x in (a, b)]
    for r in (cmd(c, None, "door"), c.get("/api/state")):
        assert r.status_code == 409 and r.json()["cook_ids"] == [a, b] and r.json()["ok"] is False
    assert [hub.store.load(x) for x in (a, b)] == before
    with c.websocket_connect("/ws") as ws:
        m = ws.receive_json()
        assert m == {"type": "cooks", "cook_ids": [a, b], "message": m["message"]}
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()
    with c.websocket_connect(f"/ws?cook={b}") as ws:
        assert ws.receive_json()["state"]["cook_id"] == b
    # back to one cook: the old requests work again
    assert c.post(f"/api/cooks/{a}/close", headers=H).json()["ok"]
    assert c.get("/api/state").json()["cook_id"] == b
    assert cmd(c, None, "in").json()["ok"]


@pytest.mark.parametrize("how", ["unknown", "closed", "done and replaced"])
def test_unknown_or_finished_cook_is_refused_and_changes_nothing(live, how):
    c, hub = live
    a, b = start(c, RIB), start(c, LOIN)
    gone = "20300101-0000-nope"
    if how == "closed":
        assert c.post(f"/api/cooks/{a}/close", headers=H).json()["message"] == f"closed {a}"
        gone = a
    elif how == "done and replaced":
        assert cmd(c, a, "in").json()["ok"] and cmd(c, a, "done").json()["ok"]
        start(c, {**RIB, "label": "third"})   # starting a cook closes the ones that are done
        gone = a
    disk = {x: hub.store.load(x) for x in hub.store.list_cooks()}
    states = {x: hub.state(cook_id=x) for x in hub.cook_ids()}
    for r in (cmd(c, gone, "reading", {"probe": "m", "temp_f": 50}), cmd(c, gone, "undo"),
              c.get(f"/api/cooks/{gone}/state"), c.post(f"/api/cooks/{gone}/close", headers=H)):
        assert r.status_code == 404 and r.json()["ok"] is False and b in r.json()["cook_ids"]
    assert {x: hub.store.load(x) for x in hub.store.list_cooks()} == disk
    # the forecast is made again in the background now and then: that is not an effect of a refused command (#191)
    background = {"now", "prediction", "prediction_history", "schedule"}
    for x, st in states.items():
        assert {k: v for k, v in hub.state(cook_id=x).items() if k not in background} == \
            {k: v for k, v in st.items() if k not in background}
    with c.websocket_connect(f"/ws?cook={gone}") as ws:
        assert ws.receive_json()["type"] == "cooks"
        with pytest.raises(WebSocketDisconnect) as e:
            ws.receive_json()
        assert e.value.code == 4404


def test_finishing_or_failing_one_cook_leaves_the_other_running(live):
    c, hub = live
    a, b = start(c, RIB), start(c, LOIN)
    assert cmd(c, a, "in").json()["ok"] and cmd(c, a, "done").json()["ok"]
    assert hub.cook_ids() == [a, b]           # a done cook stays open, so its page and undo still work
    assert c.get(f"/api/cooks/{a}/state").json()["phase"] == "done"

    def broken(*_a, **_k):
        raise RuntimeError("fit blew up")
    hub.find(a).eng.predict = broken
    with c.websocket_connect(f"/ws?cook={b}") as ws:
        ws.receive_json()
        assert cmd(c, a, "undo").json()["ok"]      # back to low_roast: a forecast is due, and fails
        n = wait_for(ws, lambda m: m["type"] == "notice" and "prediction failed" in m["text"])
        assert n["cook_id"] == a and n["level"] == "warn"
        assert cmd(c, b, "in").json()["ok"]
        m = wait_for(ws, lambda m: m["type"] == "state" and m["state"]["phase"] == "low_roast"
                     and m["state"]["prediction"] is not None)
        assert m["state"]["cook_id"] == b


@pytest.mark.scenario(176)
def test_resume_after_restart_restores_both(tmp_path):
    store = CookStore(tmp_path / "cooks")
    hub = Hub(store, mode="live", key=KEY)
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        a, b = start(c, RIB), start(c, LOIN)
        for cid, f in ((a, 44), (b, 47)):
            assert cmd(c, cid, "reading", {"probe": "m", "temp_f": f}).json()["ok"]
            assert cmd(c, cid, "in").json()["ok"]
            assert cmd(c, cid, "reading", {"probe": "o", "temp_f": 200 + f}).json()["ok"]
        before = {x: hub.state(cook_id=x) for x in (a, b)}
    hub2 = Hub(CookStore(tmp_path / "cooks"), mode="live", key=KEY)
    with TestClient(create_app(hub2, web_dir=tmp_path / "web")) as c:
        assert sorted(c.get("/api/overview").json()["resumable"]) == sorted([a, b])
        for cid in (a, b):
            assert c.post("/api/cook/resume", json={"cook_id": cid}, headers=H).json()["ok"]
        assert hub2.cook_ids() == [a, b]
        assert c.get("/api/overview").json()["resumable"] == []
        for cid in (a, b):
            st = hub2.state(cook_id=cid)
            for k in ("roast", "plan", "events", "readings", "phase"):
                assert st[k] == before[cid][k], k


def test_a_slow_forecast_for_one_cook_does_not_hold_up_the_other(live):
    c, hub = live
    a, b = start(c, RIB), start(c, LOIN)
    slow, real = threading.Event(), hub.find(a).eng.predict

    def slow_predict(now):
        slow.set()
        time.sleep(3)
        return real(now)
    hub.find(a).eng.predict = slow_predict
    with c.websocket_connect(f"/ws?cook={b}") as ws:
        ws.receive_json()
        assert cmd(c, a, "in").json()["ok"]
        assert slow.wait(5)                       # cook a is busy forecasting, holding its lock
        t0 = time.monotonic()
        assert cmd(c, b, "pulltemp", {"temp_f": 128}).json()["ok"]
        m = wait_for(ws, lambda m: m["type"] == "state" and m["state"]["plan"]["pull_temp_f"] == 128)
        assert time.monotonic() - t0 < 1.5 and m["state"]["cook_id"] == b
        ov = c.get("/api/overview").json()        # answers with a's last numbers while it is busy
        assert [x["cook_id"] for x in ov["cooks"]] == [a, b]
        assert time.monotonic() - t0 < 2.5


def test_sockets_get_their_own_cooks_readings_and_every_cooks_notices(live):
    c, hub = live
    a, b = start(c, RIB), start(c, LOIN)
    with c.websocket_connect(f"/ws?cook={a}") as wa, c.websocket_connect(f"/ws?cook={b}") as wb:
        wa.receive_json(), wb.receive_json()
        assert cmd(c, b, "reading", {"probe": "m", "temp_f": 77}).json()["ok"]
        assert cmd(c, a, "reading", {"probe": "m", "temp_f": 55}).json()["ok"]
        seen = []
        wait_for(wa, lambda m: seen.append(m) or (m["type"] == "readings" and m["readings"][-1]["temp_f"] == 55))
        assert not any(r["temp_f"] == 77 for m in seen if m["type"] == "readings" for r in m["readings"])
        assert all(m["state"]["cook_id"] == a for m in seen if m["type"] == "state")
        hub.find(b).notice("PULL NOW test", "alarm")
        for ws in (wa, wb):
            n = wait_for(ws, lambda m: m["type"] == "notice" and m["text"] == "PULL NOW test")
            assert n["cook_id"] == b and n["cook_name"] == hub.state(cook_id=b)["cook_name"]
            assert n["id"].startswith(f"{b}/")    # ids stay unique across cooks
            assert "pull_alarm" not in n


def overdue_sear(c, cook):
    """Seared long enough ago that "Sear time is up" is due now."""
    now = datetime.now().astimezone()
    for name, ago in (("in", 240), ("pull", 90), ("sear", 50)):
        assert cmd(c, cook, name, t=(now - timedelta(minutes=ago)).isoformat()).json()["ok"]


def test_done_ends_the_sear_alarm_of_that_cook_only(live):   # #242
    c, hub = live
    a, b = start(c, RIB), start(c, RIB)
    is_sear = lambda m, cook: m.get("step_alert") == "sear-out" and m["cook_id"] == cook   # noqa: E731
    with c.websocket_connect(f"/ws?cook={a}") as ws:
        for cook in (a, b):
            overdue_sear(c, cook)
            wait_for(ws, lambda m: m["type"] == "notice" and is_sear(m, cook))
        assert hub.state(cook_id=a)["step_alerts"] == hub.state(cook_id=b)["step_alerts"] == ["sear-out"]
        assert cmd(c, b, "done").json()["ok"]
        over = wait_for(ws, lambda m: m["type"] == "alarm_over" and is_sear(m, b))
        assert over == {"type": "alarm_over", "step_alert": "sear-out", "cook_id": b}
        assert hub.state(cook_id=a)["step_alerts"] == ["sear-out"] and hub.state(cook_id=b)["step_alerts"] == []
    with c.websocket_connect(f"/ws?cook={a}") as ws:   # a page that was away: told about the other cook too
        assert ws.receive_json()["state"]["step_alerts"] == ["sear-out"]
        wait_for(ws, lambda m: m["type"] == "alarm_over" and is_sear(m, b))
    with c.websocket_connect(f"/ws?cook={b}") as ws:   # and a's alarm, which holds, is not ended
        assert ws.receive_json()["state"]["step_alerts"] == []
        seen = []
        wait_for(ws, lambda m: seen.append(m) or m.get("step_alert") == "sear-in")
        assert not any(is_sear(m, a) for m in seen)


def test_the_rest_note_and_the_state_change_with_the_step_alarm(live):   # #229
    c, hub = live
    a = start(c, RIB)
    now = datetime.now().astimezone()
    with c.websocket_connect(f"/ws?cook={a}") as ws:
        for name, ago in (("in", 240), ("pull", 90)):
            assert cmd(c, a, name, t=(now - timedelta(minutes=ago)).isoformat()).json()["ok"]
        wait_for(ws, lambda m: m["type"] == "notice" and m.get("step_alert") == "preheat-missed")
        sl = hub.slots[a]
        wait_for(ws, lambda m: m["type"] == "state" and any(n.startswith("Rest is over: check") for n in m["state"]["prediction"]["notes"])
                 and m["state"]["rest_oven"]["step"] == "check")
        while sl.predict_now or sl.predicting:   # any forecast still to come from the marks
            time.sleep(0.05)
        last = sl.last_pred_real
        hub.find(a).notice("Roast in for the sear now", "alarm", step_alert="sear-in")
        t0 = time.monotonic()
        while sl.last_pred_real == last and time.monotonic() - t0 < 5:
            time.sleep(0.05)
        assert sl.last_pred_real > last, "the note waited for the next 30 s forecast"


def test_silencing_a_pull_alarm_stops_it_for_that_cook(live):
    c, hub = live
    a, b = start(c, RIB), start(c, LOIN)
    with c.websocket_connect(f"/ws?cook={a}") as ws:
        ws.receive_json()
        assert cmd(c, b, "in", {"setpoint_f": 250}).json()["ok"]
        assert cmd(c, b, "reading", {"probe": "m", "temp_f": 150}).json()["ok"]
        n = wait_for(ws, lambda m: m["type"] == "notice" and m.get("pull_alarm"))
    assert n["cook_id"] == b and n["level"] == "alarm"
    assert cmd(c, b, "silence", {"pull_alarm": n["pull_alarm"]}).json() == {"ok": True, "message": "alarm silenced"}
    assert hub.find(b).pull_alarms["pull-now"].silenced
    assert hub.state(cook_id=b)["pull_alarm"] == n["pull_alarm"] and hub.state(cook_id=a)["pull_alarm"] is None
    cooks = {x["cook_id"]: x for x in c.get("/api/overview").json()["cooks"]}
    assert cooks[b]["pull_due"]["reading"] is True and cooks[a]["pull_due"] is None
    assert cooks[b]["attention"]["id"] == n["id"] and cooks[a]["attention"] is None   # and the menu points at it
    assert not cmd(c, b, "silence").json()["ok"]   # which one?


@pytest.mark.scenario(167)
def test_each_cooks_predictions_match_the_cook_run_alone(tmp_path):
    t0 = datetime(2026, 12, 20, 13, 0).astimezone()
    now = t0 + timedelta(hours=2)

    def feed(hub, cid, k):
        s = hub.find(cid)
        s.add_event(Phase.LOW_ROAST, t0, 250.0)
        for i in range(0, 121, 2):
            t = t0 + timedelta(minutes=i)
            s.ingest_reading(Reading(t, "tp08s-1", ProbeRole.MEAT, round(40 + k * i * 0.5, 1), "sim"))
            s.ingest_reading(Reading(t, "tp07s-1", ProbeRole.AMBIENT, 250.0, "sim"))
        return s.predict(now, log=False).to_dict()

    both = Hub(CookStore(tmp_path / "both"), key=KEY)
    a, b = both.new_cook(RIB), both.new_cook(LOIN)
    together = {"a": feed(both, a, 0.55), "b": feed(both, b, 0.6)}
    for name, body, k in (("a", RIB, 0.55), ("b", LOIN, 0.6)):
        alone = Hub(CookStore(tmp_path / f"alone-{name}"), key=KEY)
        assert feed(alone, alone.new_cook(body), k) == together[name]
    assert together["a"] != together["b"]


def test_export_of_a_live_cook_uses_its_own_lock(live):
    c, hub = live
    a, b = start(c, RIB), start(c, LOIN)
    got = []
    with hub.find(b).lock:                       # cook b is busy; exporting a does not wait for it
        th = threading.Thread(target=lambda: got.append(c.get(f"/api/cooks/{a}/export", headers=H)))
        th.start()
        th.join(5)
        assert got and got[0].status_code == 200
    assert c.get(f"/api/cooks/{b}/export", headers=H).status_code == 200


def test_demo_keeps_one_cook_and_lets_another_start(tmp_path):
    store = CookStore(tmp_path)
    hub = Hub(store, mode="demo", key=KEY)
    hub.driver = demo_driver(hub, store, seed=3, speed=600)
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        demo = hub.cook_ids()
        assert len(demo) == 1 and c.get("/api/state").json()["cook_id"] == demo[0]
        other = start(c, LOIN)
        assert hub.cook_ids() == demo + [other]
        assert c.get(f"/api/cooks/{demo[0]}/state").json()["mode"] == "demo"


def test_a_done_cook_closed_by_a_new_one_tells_its_pages(live):
    c, hub = live
    a = start(c, RIB)
    assert cmd(c, a, "in").json()["ok"] and cmd(c, a, "done").json()["ok"]
    with c.websocket_connect(f"/ws?cook={a}") as ws:
        ws.receive_json()
        start(c, LOIN)
        n = wait_for(ws, lambda m: m["type"] in ("notice", "cooks") and (m["type"] == "cooks" or m["cook_id"] == a))
        assert n["type"] == "notice" and "was closed" in n["text"]
        assert wait_for(ws, lambda m: m["type"] == "cooks")["cook_ids"] == hub.cook_ids()


def test_resuming_an_active_cook_keeps_its_session(live):
    c, hub = live
    a, b = start(c, RIB), start(c, LOIN)
    s = hub.find(a)
    assert c.post("/api/cook/resume", json={"cook_id": a}, headers=H).json()["cook_id"] == a
    assert hub.find(a) is s and hub.cook_ids() == [a, b]


def test_a_command_for_a_cook_closed_meanwhile_is_404(live, monkeypatch):
    c, hub = live
    a, b = start(c, RIB), start(c, LOIN)
    monkeypatch.setattr(hub, "find", lambda cid: None)    # closed between resolve and find
    r = cmd(c, a, "door")
    assert r.status_code == 404 and r.json()["cook_ids"] == [a, b]


def test_a_stuck_socket_is_closed_when_sent_away(tmp_path):
    import asyncio
    from roastcmd.server.app import Client
    hub = Hub(CookStore(tmp_path), key=KEY)
    closed = []

    class WS:
        async def close(self, code):
            closed.append(code)

    async def go():
        cl, ws = Client(False, "gone"), WS()
        while not cl.q.full():
            cl.q.put_nowait("x")
        hub.clients[ws] = cl
        hub._send_away(cl, ws, "bye", 4404)
        await asyncio.sleep(0.01)
        return ws not in hub.clients
    assert asyncio.run(go()) and closed == [4404]


def test_overview_flags_a_cook_with_an_alarm_or_warning_until_it_expires(live):
    c, hub = live
    a, b = start(c, RIB), start(c, LOIN)
    assert [x["attention"] for x in c.get("/api/overview").json()["cooks"]] == [None, None]
    sl = hub.slots[a]
    with hub._mx:
        hub._flag(sl, "info", f"{a}/n1", hub.now())          # information does not flag a cook
        hub._flag(sl, "warn", f"{a}/n2", hub.now())
    ov = {x["cook_id"]: x for x in c.get("/api/overview").json()["cooks"]}
    assert ov[a]["attention"]["level"] == "warn" and ov[a]["attention"]["id"] == f"{a}/n2"
    assert ov[b]["attention"] is None
    with hub._mx:
        hub._flag(sl, "alarm", f"{a}/n3", hub.now())
    assert c.get("/api/overview").json()["cooks"][0]["attention"]["level"] == "alarm"
    sl.attention["t"] = hub.now() - hub.ATTENTION_FOR - timedelta(seconds=1)
    assert c.get("/api/overview").json()["cooks"][0]["attention"] is None


def test_a_cook_notice_and_its_attention_flag_share_one_id_and_time(live):
    c, hub = live
    a = start(c, RIB)
    sl = hub.slots[a]
    hub._cook_notice(sl, "Probe dropped out", "warn")
    note = hub._notices[-1]
    assert sl.attention["id"] == note["id"] and sl.attention["t"] == note["t"]


def _sear_soon(c, cid, left_s, sear_min):
    """Mark a cook's phases so that its sear time is up `left_s` seconds from now."""
    now = datetime.now().astimezone()
    end = now + timedelta(seconds=left_s)
    for name, m in (("in", 200), ("pull", 60), ("preheat", 59), ("sear", sear_min)):
        r = cmd(c, cid, name, t=(end - timedelta(minutes=m)).isoformat()).json()
        assert r["ok"], r


def test_sear_alarm_comes_on_time_for_each_of_two_same_named_roasts(live, monkeypatch):
    """No readings, and forecasts that never come: the server's tick alone raises them, one per cook."""
    c, hub = live
    a, b = start(c, RIB), start(c, {**RIB, "roast": {**RIB["roast"], "weight_lb": 7}, "label": "rib2"})
    for cid in (a, b):
        monkeypatch.setattr(hub.find(cid), "predict", lambda now=None: None)
    with c.websocket_connect("/ws?cook=" + a) as ws:
        ws.receive_json()
        for cid in (a, b):
            _sear_soon(c, cid, 3, hub.find(cid).eng.plan.sear_min)
        seen = {}
        while len(seen) < 2:
            n = wait_for(ws, lambda m: m["type"] == "notice" and "Sear time is up" in m["text"])
            assert n["level"] == "alarm" and n["cook_id"] not in seen
            seen[n["cook_id"]] = n["text"]
            eng = hub.find(n["cook_id"]).eng
            late = datetime.fromisoformat(n["t"]) - (eng.phase_start(Phase.SEAR) + timedelta(minutes=eng.plan.sear_min))
            assert timedelta(0) <= late < timedelta(seconds=5)
    assert seen[a].startswith("9 lb roast: ") and seen[b].startswith("7 lb roast: ")


def test_preheat_alert_names_another_roast_that_may_be_in_the_oven(live):
    c, hub = live
    a, b = start(c, RIB), start(c, LOIN)
    assert hub.find(a).kitchen().roasting == ()
    assert cmd(c, b, "in").json()["ok"]
    k = hub.find(a).kitchen()
    assert k.roast == "" and k.roasting == (hub.slots[b].name,)
    hub.find(a).radio_expected = {"tp07s-1": "ambient"}
    hub.find(b).radio_expected = {"tp07s-2": "ambient"}
    assert hub.find(a).kitchen().roasting == ()          # each has its own oven probe
    hub.find(b).radio_expected = {"tp07s-1": "ambient"}
    assert len(hub.find(a).kitchen().roasting) == 1


def test_a_failing_step_check_is_said_once_and_leaves_the_other_cook(live, monkeypatch):
    c, hub = live
    a, b = start(c, RIB), start(c, LOIN)

    def broken(*_a, **_k):
        raise RuntimeError("boom")
    monkeypatch.setattr(hub.find(a), "check_steps", broken)
    got = []
    hub.find(a).add_listener(lambda ev: got.append(ev["text"]) if ev["type"] == "notice" else None)
    poll(lambda: got)
    time.sleep(0.6)      # several ticks
    assert len([t for t in got if "rest and sear alerts are not working" in t]) == 1
    assert cmd(c, b, "in").json()["ok"] and poll(lambda: c.get(f"/api/cooks/{b}/state").json()["prediction"])
