"""CookSession: the prediction history survives a restart."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from roastcmd.profiles import plan_for
from roastcmd.engine import CookEngine
from roastcmd.models import Phase, ProbeRole, Reading, Roast
from roastcmd.server.app import Hub
from roastcmd.server.demo import replay_driver
from roastcmd.session import HISTORY_EVERY, CookSession
from roastcmd.store import CookStore

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=timezone(timedelta(hours=-8)))
ROAST = Roast(9.6, 9.5, 23, ribs=4, start_temp_f=38)


class Clock:
    speed = 1.0

    def __init__(self, t=T0):
        self.t = t

    def now(self):
        return self.t


def at(m):
    return T0 + timedelta(minutes=m)


def record(m, **kw):
    return {"computed_at": at(m).isoformat(), "pull_time": at(200).isoformat(),
            "pull_time_lo": at(180).isoformat(), "pull_time_hi": at(220).isoformat(),
            "dinner_ready_time": at(240).isoformat(), "fitted_params": {}, **kw}


@pytest.fixture
def cook(tmp_path):
    """(store, cook id, clock) of a cook with nothing logged yet."""
    store = CookStore(tmp_path / "cooks")
    return store, store.create(ROAST, plan_for(None), T0), Clock()


def write_log(store, cid, lines):
    text = "\n".join(x if isinstance(x, str) else json.dumps(x) for x in lines)
    (store.path(cid) / "predictions.jsonl").write_text(text + "\n", encoding="utf-8")


def resume(store, cid, clock):
    return CookSession(store, cid, store.load_engine(cid), clock=clock)


def test_resumed_history_matches_uninterrupted_session(cook):
    store, cid, clock = cook
    live = CookSession(store, cid, CookEngine(ROAST, plan_for(None)), clock=clock)
    assert live.prediction_history == []
    events = {6: Phase.LOW_ROAST, 60: Phase.REST, 80: Phase.SEAR, 90: Phase.DONE}
    phases = set()
    # 2 min steps: not a divisor of the 5 min spacing, so the thinning has to agree too
    for m in range(0, 92, 2):
        clock.t = at(m)
        if m in events:
            live.phase_change(events[m], clock.t)
        if m < 80:
            live.ingest_reading(Reading(clock.t, "tp08s-1", ProbeRole.MEAT, 38 + m * 0.5, "sim"))
        live.predict()
        phases.add(live.eng.phase_at(clock.t))
        if m in (30, 70):  # mid-roast, and after the pull
            assert resume(store, cid, clock).prediction_history == live.prediction_history
    assert phases == {Phase.SETUP, *events.values()}
    assert len(store.load_predictions(cid)) > len(live.prediction_history) > 10

    # days later, through the server; its first prediction must not add a point to a finished cook
    clock.t = at(3 * 24 * 60)
    hub = Hub(store, clock=clock)
    hub.resume(cid)
    assert hub.session.prediction_history == live.prediction_history
    hub.session.predict()
    assert hub.session.prediction_history == live.prediction_history
    assert len(hub.state()["prediction_history"]) == len(live.prediction_history)


def test_spacing_continues_across_a_resume(cook):
    store, cid, clock = cook
    write_log(store, cid, [record(0), record(4), record(5)])
    clock.t = at(8)
    s = resume(store, cid, clock)
    s.predict()
    assert [h["computed_at"] for h in s.prediction_history] == [at(0), at(5)]
    clock.t = at(5) + HISTORY_EVERY
    s.predict()
    assert [h["computed_at"] for h in s.prediction_history] == [at(0), at(5), at(10)]


def test_unusable_records_are_skipped(cook):
    store, cid, clock = cook
    clock.t = at(60)
    no_key = record(10)
    del no_key["dinner_ready_time"]
    write_log(store, cid, [
        record(0), no_key, record(10, pull_time=None), record(10, pull_time="soon"), record(10, pull_time=5),
        record(10, computed_at=None), record(10, computed_at="2026-12-01T12:10:00"),
        record(10, pull_time_lo="2026-12-01T15:00:00"), record(10, fitted_params=[1]),
        "5", "null", "[]", "", record(90),  # 90: later than now
        record(20, computed_at=at(20).astimezone(timezone.utc).isoformat()),
        record(30, pull_time_lo=None, pull_time_hi=None), '{"computed_at": "2026-12-'])
    s = resume(store, cid, clock)
    assert [h["computed_at"] for h in s.prediction_history] == [at(0), at(20), at(30)]
    s.predict()
    assert s.prediction_history[-1]["computed_at"] == at(60)


def test_unreadable_log_does_not_stop_a_resume(cook):
    store, cid, clock = cook
    log = store.path(cid) / "predictions.jsonl"
    log.write_bytes(b"\xff\xfe\x00")
    assert resume(store, cid, clock).prediction_history == []
    log.unlink()
    assert resume(store, cid, clock).prediction_history == []


def test_replay_starts_without_the_recorded_history(cook, tmp_path):
    store, cid, clock = cook
    store.append_reading(cid, Reading(T0, "tp08s-1", ProbeRole.MEAT, 40.0, "sim"))
    write_log(store, cid, [record(0), record(5)])
    hub = Hub(CookStore(tmp_path / "replay"), mode="replay")
    replay_driver(hub, hub.store, store, cid)
    assert hub.session.prediction_history == []


def test_signal_level_is_saved_resumed_and_shown_per_probe(cook):
    from roastcmd.models import Signal
    store, cid, clock = cook
    s = CookSession(store, cid, CookEngine(ROAST, plan_for(None)), clock=clock)
    sig = Signal(scale="dbfs", rssi_db=-9.1, snr_db=22.4, noise_db=-31.5)
    s.ingest_reading(Reading(at(1), "tp08s-1", ProbeRole.MEAT, 40.0, "rtl_433", sig))
    s.ingest_reading(Reading(at(1), "tp07s-1", ProbeRole.AMBIENT, 70.0, "rtl_433"))
    lines = (store.path(cid) / "readings.jsonl").read_text(encoding="utf-8").splitlines()
    assert json.loads(lines[0])["signal"] == {"scale": "dbfs", "rssi_db": -9.1, "snr_db": 22.4, "noise_db": -31.5}
    assert "signal" not in json.loads(lines[1])  # no level: saved as before
    probes = {p["probe_id"]: p for p in s.probes(at(2))}
    assert probes["tp08s-1"]["signal"]["rssi_db"] == -9.1
    assert probes["tp07s-1"]["signal"] is None
    again = store.load_engine(cid)
    assert [r.signal for r in again.readings] == [sig, None]


def test_a_hand_edited_signal_does_not_lose_the_reading(tmp_path):
    from roastcmd.store import reading_from_dict
    base = {"t": at(1).isoformat(), "probe_id": "tp08s-1", "role": "meat", "temp_f": 40.0, "source": "rtl_433"}
    for bad in ("loud", {"rssi_db": -9}, {"scale": "dbfs", "rssi_db": "x"}):
        r = reading_from_dict({**base, "signal": bad})
        assert r.temp_f == 40.0
    assert reading_from_dict({**base, "signal": "loud"}).signal is None
    assert reading_from_dict({**base, "signal": {"scale": "dbfs", "rssi_db": "x"}}).signal.rssi_db is None


def test_pull_alerts_reach_listeners_once(cook):
    from roastcmd.models import PhaseEvent
    store, cid, clock = cook
    eng = CookEngine(ROAST, plan_for(None))
    s = CookSession(store, cid, eng, clock=clock)
    eng.add_event(PhaseEvent(at(0), Phase.LOW_ROAST, 250.0))
    got = []
    s.listeners.append(lambda ev: got.append(ev) if ev["type"] == "notice" else None)
    for m in range(0, 5):
        s.ingest_reading(Reading(at(10 + m), "tp08s-1", ProbeRole.MEAT, 117.0 + m, "rtl_433"))
    s.predict(at(15))
    s.predict(at(16))
    alarms = [e for e in got if e["level"] == "alarm"]
    assert len(alarms) == 1 and alarms[0]["text"].startswith("Pull the roast now.")


# ------------------------------------------ radio: ask before following a new transmitter (#102)

def _tp12(t, dev_id, c1, c2):
    return json.dumps({"time": t.isoformat(), "model": "Thermopro-TP12", "id": dev_id,
                       "temperature_1_C": c1, "temperature_2_C": c2, "mic": "CRC"})


def test_radio_asks_before_following_a_new_transmitter(cook):
    import io
    from types import SimpleNamespace

    from roastcmd.ingest.rtl433 import AutoRelinker, ProbeMap, Rtl433Source
    store, cid, clock = cook
    s = CookSession(store, cid, CookEngine(ROAST, plan_for(None)), clock=clock)
    evs = []
    s.add_listener(evs.append)
    with pytest.raises(LookupError):
        s.answer_relink(True)  # radio off
    pm = ProbeMap.from_dict({"version": 1, "probes": [
        {"model": "Thermopro-TP12", "id": 53, "probe": 1, "probe_id": "tp08s-1", "role": "meat"},
        {"model": "Thermopro-TP12", "id": 53, "probe": 2, "probe_id": "tp08s-2", "role": "meat"}]})
    rl = AutoRelinker(pm, on_propose=s._relink_proposed, on_warning=lambda t: s.notice(t, "warn"))
    s.radio = SimpleNamespace(relinker=rl, stop=lambda timeout=None: None)

    def feed(lines):
        for r in Rtl433Source(pm, input_stream=io.StringIO("\n".join(lines) + "\n"), relinker=rl):
            s.ingest_reading(r)

    sec = lambda x: T0 + timedelta(seconds=x)  # noqa: E731
    feed([_tp12(sec(12 * i), 53, 40.0, 41.0) for i in range(5)]
         + [_tp12(sec(240 + 12 * i), 118, 40.5, 41.5) for i in range(60)])
    asks = [e for e in evs if e["type"] == "notice" and e.get("relink")]
    assert len(asks) == 1 and asks[0]["level"] == "alarm"
    assert asks[0]["relink"] == {"model": "Thermopro-TP12", "old_id": "53", "new_id": "118"}
    assert asks[0]["text"].startswith("tp08s-1 and tp08s-2 have been silent 10 min; a new transmitter 118 "
                                      "is reading 105 F and 107 F. Is it yours?")
    assert "relink yes" in asks[0]["text"]
    assert not any(r.temp_f == 104.9 for r in s.eng.readings)  # held, not shown
    msg = s.answer_relink(True)
    assert msg.startswith("confirmed: id 118 now reads tp08s-1 and tp08s-2") and "held readings added" in msg
    with pytest.raises(LookupError):
        s.answer_relink(False)  # answered already
    feed([_tp12(sec(960 + 12 * i), 118, 40.5, 41.5) for i in range(3)])
    new = [r for r in s.eng.readings if r.probe_id == "tp08s-1" and r.temp_f == 104.9]
    assert new[0].t == sec(648) and len(new) == len(range(648, 960, 12)) + 3


def test_radio_question_answered_no_keeps_the_old_id(cook):
    from types import SimpleNamespace

    from roastcmd.ingest.rtl433 import AutoRelinker, ProbeMap, RelinkProposal
    from collections import deque
    store, cid, clock = cook
    s = CookSession(store, cid, CookEngine(ROAST, plan_for(None)), clock=clock)
    pm = ProbeMap.from_dict({"version": 1, "probes": [
        {"model": "Thermopro-TP11", "id": 1912, "probe": 1, "probe_id": "tp07s-1", "role": "ambient"}]})
    rl = AutoRelinker(pm)
    rl.proposals[("Thermopro-TP11", "3001")] = RelinkProposal("Thermopro-TP11", "1912", "3001",
                                                              {"probe_ids": ["tp07s-1"]}, deque())
    s.radio = SimpleNamespace(relinker=rl, stop=lambda timeout=None: None)
    assert s.answer_relink(False, new_id="3001") == "id 3001 ignored as not yours; still waiting for id 1912 on tp07s-1."
    assert ("Thermopro-TP11", "3001") in rl.ignored and pm.assignments[0].id == "1912"
