"""#101: the two-cook demo, a replay that must predict the same next to another cook, and
resuming several unfinished cooks from the command line. Every cook here is simulated."""
import logging
import socket
import time
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

import roastcmd.server.__main__ as server_main
from roastcmd.ingest.rtl433 import TimestampFormatter
from roastcmd.models import Phase, PhaseEvent, ProbeRole, Reading, Roast
from roastcmd.profiles import plan_for
from roastcmd.server.app import Hub, create_app
from roastcmd.server.demo import (DEMO_IDS, SHARED_AIR, MultiDemoDriver, SimRadio, demo_timeline,
                                  multi_demo_driver)
from roastcmd.server.launch import unfinished_cooks
from roastcmd.server.replay_check import compare
from roastcmd.sim import make_cook
from roastcmd.store import CookStore

KEY = "k3y"
START = datetime(2026, 12, 24, 12, 30).astimezone()


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def demo_hub(tmp_path, shared_oven=False):
    store = CookStore(tmp_path / "cooks")
    hub = Hub(store, mode="demo", key=KEY)
    hub.driver = multi_demo_driver(hub, store, seed=3, speed=600, shared_oven=shared_oven, start=START)
    return hub


def run_to(drv: MultiDemoDriver, minutes: float) -> None:
    drv.step(START + timedelta(minutes=minutes))


# ---------------------------------------------------------------------- --demo --cooks 1

def test_one_cook_demo_is_unchanged():
    roast, plan, items = demo_timeline(3, START)
    assert plan.profile == "prime-rib-cold-start" and roast.ribs == 4 and roast.bone_in
    assert {it.probe_id for _, it in items if isinstance(it, Reading)} == set(DEMO_IDS.values())
    assert demo_timeline(3, START, None, 4, DEMO_IDS) == (roast, plan, items)


# ---------------------------------------------------------------------- --demo --cooks 2

def test_two_ovens_each_cook_gets_only_its_own_probes(tmp_path):
    hub = demo_hub(tmp_path)
    drv = hub.driver
    rib, loin = drv.sessions
    assert hub.cook_ids() == [rib.cid, loin.cid]
    assert loin.eng.plan.profile == "top-loin-low-slow" and not loin.eng.roast.bone_in
    assert loin.eng.roast.cut == "top_loin" and rib.eng.roast.cut == "prime_rib"
    run_to(drv, 120)
    assert {r.probe_id for r in rib.eng.readings} == {"rib-1", "rib-2", "rib-air"}
    assert {r.probe_id for r in loin.eng.readings} == {"loin-1", "loin-2", "loin-air"}
    assert all(r.source == "sim" for s in (rib, loin) for r in s.eng.readings)
    assert {e.phase for e in rib.eng.events} >= {Phase.LOW_ROAST}
    assert {e.phase for e in loin.eng.events} >= {Phase.LOW_ROAST}
    # on disk too
    for s in (rib, loin):
        _, _, readings, _ = hub.store.load(s.cid)
        assert {r.probe_id for r in readings} == {r.probe_id for r in s.eng.readings}


def test_overview_shows_two_cooks_and_their_probes(tmp_path):
    hub = demo_hub(tmp_path)
    run_to(hub.driver, 30)
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        ov = c.get("/api/overview").json()
    rib, loin = hub.driver.sessions
    assert ov["mode"] == "demo" and ov["radio"]["enabled"] and ov["radio"]["running"]
    assert [x["cook_id"] for x in ov["cooks"]] == [rib.cid, loin.cid]
    assert sorted(ov["cooks"][0]["probe_ids"]) == ["rib-1", "rib-2", "rib-air"]
    assert sorted(ov["cooks"][1]["probe_ids"]) == ["loin-1", "loin-2", "loin-air"]
    held = {p["probe_id"]: p["cook_ids"] for p in ov["probes"]}
    assert held == {"rib-1": [rib.cid], "rib-2": [rib.cid], "rib-air": [rib.cid],
                    "loin-1": [loin.cid], "loin-2": [loin.cid], "loin-air": [loin.cid]}
    assert all(p["last_temp_f"] is not None for p in ov["probes"])
    assert all(x["meat_f"] is not None and x["oven_f"] is not None for x in ov["cooks"])


def test_each_demo_cook_is_told_its_own_oven_set_point():
    rib, loin = (demo_timeline(3, START, pid, ribs) for pid, ribs in
                 (("prime-rib-cold-start", 4), ("top-loin-low-slow", 2)))
    for _, plan, items in (rib, loin):
        first = next(it for _, it in items if isinstance(it, PhaseEvent) and it.phase == Phase.LOW_ROAST)
        assert first.oven_setpoint_f == plan.low_oven_f
    assert loin[1].low_oven_f == 200.0 and rib[1].low_oven_f == 250.0


def test_two_ovens_demo_loin_runs_at_200(tmp_path):
    hub = demo_hub(tmp_path)
    run_to(hub.driver, 10)
    rib, loin = hub.driver.sessions
    for s, f in ((rib, 250.0), (loin, 200.0)):
        assert [e.oven_setpoint_f for e in s.eng.events if e.phase == Phase.LOW_ROAST] == [f]


def test_shared_oven_air_probe_reaches_both_cooks(tmp_path):
    hub = demo_hub(tmp_path, shared_oven=True)
    rib, loin = hub.driver.sessions
    assert loin.eng.plan.low_oven_f == rib.eng.plan.low_oven_f and loin.eng.plan.cold_start
    run_to(hub.driver, 60)
    assert sorted(hub.assignments.holders(SHARED_AIR)) == sorted([rib.cid, loin.cid])
    air = [[r for r in s.eng.readings if r.probe_id == SHARED_AIR] for s in (rib, loin)]
    assert air[0] and air[0] == air[1]
    assert {r.probe_id for r in loin.eng.readings} == {"loin-1", "loin-2", SHARED_AIR}


def test_two_cook_demo_runs_on_one_clock(tmp_path):
    hub = demo_hub(tmp_path)
    with TestClient(create_app(hub, web_dir=tmp_path / "web")) as c:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not all(s.eng.readings for s in hub.driver.sessions):
            time.sleep(0.05)
        rib, loin = hub.driver.sessions
        assert rib.clock is loin.clock is hub.clock
        assert rib.eng.readings and loin.eng.readings
        for s in (rib, loin):
            assert c.get(f"/api/cooks/{s.cid}/state").json()["mode"] == "demo"
        assert c.get("/api/state").status_code == 409  # two cooks: the old route names them


def test_sim_radio_drops_readings_until_started():
    got = []
    radio = SimRadio({"p": "meat"}, {})
    r = Reading(START, "p", ProbeRole.MEAT, 40.0, "sim")
    assert not radio.deliver(r)
    radio.start(got.append)
    assert radio.deliver(r) and got == [r] and radio.last_packet == START
    radio.stop()
    assert not radio.deliver(r)


# ---------------------------------------------------------------------- replay check

def synthetic_radio_cook():
    syn = make_cook(5, oven_sp_f=225.0, ribs=3, two_probes=True, ambient=True, radio=True, t_in=START)
    items = [(r.t, r) for r in syn.readings[::5]] + [(e.t, e) for e in syn.events]
    pull = syn.truth_pull or START + timedelta(hours=3)
    return syn.roast, syn.plan, items + [(pull, PhaseEvent(pull, Phase.REST))]


def test_replay_predicts_the_same_next_to_another_cook(tmp_path):
    """A simulated radio cook through the one-cook path and through the multi-cook radio
    routing next to a second simulated cook: same inputs, same predictions."""
    roast, plan, items = synthetic_radio_cook()
    results, diffs = compare(roast, plan, items, every_min=20, folder=tmp_path)
    assert diffs == []
    alone, beside = results["replay"]
    assert alone.predictions == beside.predictions and len(alone.predictions) > 5
    assert any(p["pull_time"] for p in alone.predictions)
    assert alone.readings == beside.readings > 100


def test_companion_predicts_the_same_next_to_the_replayed_cook(tmp_path):
    """The other direction: the live-like companion cook must not notice the recorded one."""
    roast, plan, items = synthetic_radio_cook()
    results, diffs = compare(roast, plan, items, every_min=20, folder=tmp_path)
    assert diffs == []
    alone, beside = results["companion"]
    assert alone.predictions == beside.predictions and len(alone.predictions) > 5
    assert any(p["pull_time"] for p in alone.predictions)
    assert alone.readings == beside.readings > 100
    assert alone.predictions != results["replay"][0].predictions  # really a different cook


def test_replay_check_catches_a_reading_leaking_into_the_companion(tmp_path, monkeypatch):
    """If the hub sent the recorded cook's readings to every cook, the companion direction fails."""
    roast, plan, items = synthetic_radio_cook()

    def leak(self, r):
        for s in self.sessions:
            s.ingest_reading(r)

    monkeypatch.setattr(Hub, "_on_radio_reading", leak)
    _, diffs = compare(roast, plan, items, every_min=20, folder=tmp_path)
    assert any(d.startswith("companion") for d in diffs)


# ---------------------------------------------------------------------- command line

@pytest.fixture
def no_serve(monkeypatch):
    """Run server main() up to uvicorn and hand back the hub."""
    import uvicorn
    seen = {}
    real = server_main.create_app

    def capture(hub, *a, **kw):
        seen["hub"] = hub
        return real(hub, *a, **kw)

    monkeypatch.setattr(server_main, "create_app", capture)
    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: None)
    return seen


def test_cli_demo_two_cooks(tmp_path, no_serve):
    assert server_main.main(["--demo", "--cooks", "2", "--port", str(free_port()), "--data",
                             str(tmp_path / "cooks"), "--key", KEY]) == 0
    hub = no_serve["hub"]
    assert isinstance(hub.driver, MultiDemoDriver) and len(hub.cook_ids()) == 2


def test_cli_demo_one_cook_is_the_default(tmp_path, no_serve):
    assert server_main.main(["--demo", "--port", str(free_port()), "--data", str(tmp_path / "cooks")]) == 0
    hub = no_serve["hub"]
    assert not isinstance(hub.driver, MultiDemoDriver) and hub.radio is None and len(hub.cook_ids()) == 1


def test_cli_server_timestamps_roastcmd_log_lines(tmp_path, no_serve):
    # #143: radio warnings (rtl_433 restarts) printed by the server carry the time.
    assert server_main.main(["--demo", "--port", str(free_port()), "--data", str(tmp_path / "cooks")]) == 0
    lg = logging.getLogger("roastcmd")
    marked = [h for h in lg.handlers if getattr(h, "_roastcmd_timestamped", False)]
    assert len(marked) == 1 and isinstance(marked[0].formatter, TimestampFormatter)
    assert lg.getEffectiveLevel() == logging.INFO


@pytest.mark.parametrize("argv", [["--cooks", "2"], ["--demo", "--shared-oven"], ["--demo", "--cooks", "3"]])
def test_cli_refuses_bad_demo_flags(argv):
    with pytest.raises(SystemExit) as e:
        server_main.main([*argv, "--port", str(free_port())])
    assert e.value.code == 2


def two_unfinished(tmp_path):
    store = CookStore(tmp_path / "cooks")
    now = datetime.now().astimezone()
    cids = []
    for label in ("rib", "loin"):
        cid = store.create(Roast(9, 8, 22), plan_for(), now, label)
        store.append_event(cid, PhaseEvent(now - timedelta(hours=1), Phase.LOW_ROAST, 250))
        cids.append(cid)
    return store, cids


def test_unfinished_cooks_lists_every_one(tmp_path):
    store, cids = two_unfinished(tmp_path)
    assert sorted(unfinished_cooks(store)) == sorted(cids)


def test_cli_resume_takes_several_ids(tmp_path, no_serve):
    store, cids = two_unfinished(tmp_path)
    assert server_main.main(["--resume", *cids, "--port", str(free_port()), "--data", str(store.root),
                             "--allow-sleep"]) == 0
    assert no_serve["hub"].cook_ids() == cids


def test_cli_ask_resume_offers_every_unfinished_cook(tmp_path, no_serve, monkeypatch):
    store, cids = two_unfinished(tmp_path)
    asked = []
    monkeypatch.setattr("builtins.input", lambda prompt: asked.append(prompt) or "")
    assert server_main.main(["--ask-resume", "--port", str(free_port()), "--data", str(store.root),
                             "--allow-sleep"]) == 0
    assert all(cid in asked[0] for cid in cids)
    assert sorted(no_serve["hub"].cook_ids()) == sorted(cids)
