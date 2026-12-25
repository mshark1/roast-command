"""CookSession: the prediction history survives a restart."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from roastcmd.profiles import plan_for
from roastcmd.engine import CookEngine
from roastcmd.models import Phase, Prediction, ProbeRole, Reading, Roast, Status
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
    s.ingest_reading(Reading(at(20), "tp08s-1", ProbeRole.MEAT, 124.0, "rtl_433"))
    s.predict(at(20))
    alarms = [e for e in got if e["level"] == "alarm"]
    assert len(alarms) == 2 and alarms[0]["pull_alarm"] == alarms[1]["pull_alarm"]   # missed: again (#196)
    assert s.silence_alarm("another") == "that alarm is already over"
    assert s.silence_alarm(alarms[0]["pull_alarm"]) == "alarm silenced"
    s.predict(at(40))
    assert len([e for e in got if e["level"] == "alarm"]) == 2


def test_a_raised_pull_ends_a_silence_while_the_roast_is_past_it(cook):
    from roastcmd.models import PhaseEvent
    store, cid, clock = cook
    eng = CookEngine(ROAST, plan_for(None))
    s = CookSession(store, cid, eng, clock=clock)
    eng.add_event(PhaseEvent(at(0), Phase.LOW_ROAST, 250.0))
    s.set_pull_temp(125)
    got = []
    s.listeners.append(lambda ev: got.append(ev) if ev["type"] == "alarm_over" or ev.get("pull_alarm") else None)
    s.add_reading("m", 131.0, at(200))
    s.predict(at(200))
    first = got[-1]["pull_alarm"]
    s.silence_alarm(first)
    s.predict(at(206))
    assert len(got) == 1
    s.set_pull_temp(128)
    s.predict(at(207))
    assert got[1] == {"type": "alarm_over", "pull_alarm": first}   # the pages take the old one down, then ring
    assert got[2]["level"] == "alarm" and got[2]["pull_alarm"] != first and "target 128 F" in got[2]["text"]
    s.add_event(Phase.REST, at(208))
    s.predict(at(208))
    s.undo()                                                       # not pulled after all: it sounds at once
    s.predict(at(209))
    assert got[-1]["level"] == "alarm" and got[-1]["pull_alarm"] not in (first, got[2]["pull_alarm"])


def test_an_answered_check_is_reported_as_over(cook):
    from roastcmd.models import PhaseEvent
    store, cid, clock = cook
    eng = CookEngine(ROAST, plan_for(None))
    s = CookSession(store, cid, eng, clock=clock)
    eng.add_event(PhaseEvent(at(0), Phase.LOW_ROAST, 250.0))
    got = []
    s.listeners.append(lambda ev: got.append(ev) if ev["type"] in ("notice", "alarm_over") else None)
    clock.t = at(600)
    s.predict()
    check = got[-1]["pull_alarm"]
    assert "probably at about" in got[-1]["text"]
    s.add_reading("m", 150.0, at(601))
    s.predict(at(601))      # the reading is at the pull: the request is over before the real alarm sounds
    assert got[1] == {"type": "alarm_over", "pull_alarm": check}
    assert got[2]["text"].startswith("Pull the roast now.") and got[2]["pull_alarm"] != check
    s.add_event(Phase.REST, at(602))
    s.predict(at(602))
    assert {"type": "alarm_over", "pull_alarm": got[2]["pull_alarm"]} in got


def test_pulling_into_a_hot_oven_ends_the_pull_alarm_and_still_calls_for_the_sear(cook):   # #196 with #219
    from roastcmd.models import PhaseEvent
    store, cid, clock = cook
    eng = CookEngine(ROAST, plan_for(None))
    s = CookSession(store, cid, eng, clock=clock)
    eng.add_event(PhaseEvent(at(0), Phase.LOW_ROAST, 250.0))
    got = []
    s.listeners.append(lambda ev: got.append(ev) if ev["type"] in ("notice", "alarm_over") else None)
    s.add_reading("m", 150.0, at(200))
    s.predict(at(200))
    pull = got[-1]["pull_alarm"]
    s.add_event(Phase.REST, at(201))
    s.predict(at(201))
    assert got[-1] == {"type": "alarm_over", "pull_alarm": pull}
    end = 201 + eng.plan.rest_min
    s.ingest_reading(Reading(at(end), "air", ProbeRole.AMBIENT, eng.plan.sear_oven_f, "rtl_433"))
    n = len(got)
    s.predict(at(end))
    sear = [e for e in got[n:] if e["type"] == "notice" and e["level"] == "alarm"]
    assert len(sear) == 1 and "the oven is hot" in sear[0]["text"] and "pull_alarm" not in sear[0]
    s.ingest_reading(Reading(at(end + 10), "air", ProbeRole.AMBIENT, eng.plan.sear_oven_f, "rtl_433"))
    s.predict(at(end + 10))      # the sear alarm sounds once: only a pull alarm repeats
    assert len([e for e in got[n:] if e["type"] == "notice" and e["level"] == "alarm"]) == 1


@pytest.mark.scenario(177)
def test_a_probe_that_goes_quiet_is_warned_about_once(cook):
    """#177: the probe dies before the roast is done; the cook is told it has gone quiet, once, and the others are not."""
    from roastcmd.models import PhaseEvent
    store, cid, clock = cook
    eng = CookEngine(ROAST, plan_for(None))
    s = CookSession(store, cid, eng, clock=clock)
    eng.add_event(PhaseEvent(at(0), Phase.LOW_ROAST, 250.0))
    s.expect_probes({"tp08s-1": "meat", "tp08s-2": "meat"}, {}, at(0))
    got = []
    s.listeners.append(lambda ev: got.append(ev) if ev["type"] == "notice" else None)
    for m in range(0, 60, 2):
        s.ingest_reading(Reading(at(m), "tp08s-2", ProbeRole.MEAT, 50.0 + m / 3, "rtl_433"))
        if m < 20:
            s.ingest_reading(Reading(at(m), "tp08s-1", ProbeRole.MEAT, 50.0 + m / 3, "rtl_433"))
    s.check_probes(at(21))
    assert got == []                                     # not yet: under the stale limit
    s.check_probes(at(30))
    s.check_probes(at(31))
    quiet = [e for e in got if e["text"].startswith("nothing from")]
    assert len(quiet) == 1 and "tp08s-1" in quiet[0]["text"] and quiet[0]["level"] == "warn"
    assert not any("tp08s-2" in e["text"] for e in got)


def _seared(cook):
    """A cook seared at minute 100 for 8 min, its app stopped at minute 100: (store, cook id, clock)."""
    store, cid, clock = cook
    s = CookSession(store, cid, CookEngine(ROAST, plan_for("prime-rib-preheated")), clock=clock)
    store.save_plan(cid, s.eng.plan)
    for m, ph in ((0, Phase.LOW_ROAST), (60, Phase.REST), (61, Phase.SEAR_PREHEAT), (100, Phase.SEAR)):
        clock.t = at(m)
        s.phase_change(ph, at(m))
    return store, cid, clock, s


def _heard(s):
    got = []
    s.add_listener(lambda ev: got.append(ev) if ev["type"] == "notice" else None)
    return got


def test_step_alerts_need_no_reading_and_no_forecast(cook):
    _, _, clock, s = _seared(cook)
    got = _heard(s)
    for m in (107.9, 108, 108.1):
        clock.t = at(m)
        s.check_steps()
    s.predict(at(108.2))
    assert [(e["level"], e["t"]) for e in got] == [("alarm", at(108))] and "Sear time is up" in got[0]["text"]


def test_resume_does_not_replay_a_step_alert(cook):
    store, cid, clock, s = _seared(cook)
    s.predict(at(109))                       # raised, and logged as the last sign of life
    clock.t = at(110)
    r = resume(store, cid, clock)
    got = _heard(r)
    for m in (110, 111, 130):
        clock.t = at(m)
        r.check_steps()
    assert got == []


@pytest.mark.parametrize("back,heard", [(112, 1), (100 + 24 * 60, 0)])
def test_resume_tells_a_step_that_came_due_while_the_app_was_down(cook, back, heard):
    store, cid, clock, _ = _seared(cook)
    clock.t = at(back)
    r = resume(store, cid, clock)
    got = _heard(r)
    r.check_steps()
    assert got == []                         # the pages are still connecting
    for m in (1, 2):
        clock.t = at(back + m)
        r.check_steps()
    assert len(got) == heard


def test_undo_then_a_new_sear_and_a_longer_rest_tell_again(cook):
    _, _, clock, s = _seared(cook)
    got = _heard(s)

    def go(m):
        clock.t = at(m)
        s.check_steps()
        out = [e["text"] for e in got]
        got.clear()
        return out
    assert "Sear time is up" in go(108)[0]
    s.undo()
    assert "Roast in for the sear now" in go(109)[0]     # never told: the sear was marked before the first check
    s.set_rest_min(60)
    assert go(110) == [] and "Roast in" in go(120)[0]
    s.phase_change(Phase.SEAR, at(121))
    assert go(121) == [] and "Sear time is up" in go(129)[0] and go(130) == []


def test_check_steps_does_not_wait_for_a_slow_forecast(cook):
    import threading
    _, _, clock, s = _seared(cook)
    got = _heard(s)
    clock.t = at(108)
    with s.lock:
        t = threading.Thread(target=lambda: s.check_steps(wait=False))
        t.start()
        t.join(5)
        assert not t.is_alive() and got == []
    s.check_steps(wait=False)
    assert len(got) == 1


# ---------------------------------------------------------------- a mark takes down the alerts before it (#242, #244)
def _stepping(cook, sear=True):
    """(session, clock, events, go) of a roast put in at 0. go(m) checks the steps at minute m and returns what was sent:
    "+kind" for an alert raised, "-kind" for one taken down."""
    from dataclasses import replace
    store, cid, clock = cook
    plan = replace(plan_for("prime-rib-preheated"), rest_min=30, sear_preheat_min=15, sear_min=8 if sear else 0)
    s = CookSession(store, cid, CookEngine(ROAST, plan), clock=clock)
    store.save_plan(cid, plan)
    s.phase_change(Phase.LOW_ROAST, at(0))
    got = []
    s.add_listener(lambda ev: got.append(("+" if ev["type"] == "notice" else "-") + ev["step_alert"]) if "step_alert" in ev else None)

    def go(m):
        clock.t = at(m)
        s.check_steps()
        out = got[:]
        got.clear()
        return out
    return s, clock, go


def _mark(s, clock, phase, m):
    clock.t = at(m)
    s.phase_change(phase, at(m))


def _hot(s, m, f=None):
    s.ingest_reading(Reading(at(m), "air", ProbeRole.AMBIENT, f or s.eng.plan.sear_oven_f, "rtl_433"))


def test_each_mark_takes_down_the_alerts_of_the_step_before(cook):
    s, clock, go = _stepping(cook)
    _mark(s, clock, Phase.REST, 100)
    assert go(115) == ["+preheat"] and go(130) == ["+preheat-missed"] and s.steps_up == {"preheat", "preheat-missed"}
    _mark(s, clock, Phase.SEAR_PREHEAT, 131)
    assert go(131) == ["-preheat", "-preheat-missed"] and not s.steps_up
    _hot(s, 150, 300)
    assert go(151) == ["+oven-late"]
    _hot(s, 151.5)
    _hot(s, 152)                                            # a lone jump is held as a possible bad reading
    assert go(152) == ["+sear-in"] and s.steps_up == {"oven-late", "sear-in"}   # only a mark takes one down
    _mark(s, clock, Phase.SEAR, 153)
    assert go(153) == ["-oven-late", "-sear-in"]
    assert go(161) == ["+sear-out"] and go(162) == []
    _mark(s, clock, Phase.DONE, 163)
    assert go(163) == ["-sear-out"] and go(164) == [] and not s.steps_up


def test_rest_over_ends_with_done(cook):
    s, clock, go = _stepping(cook, sear=False)
    _mark(s, clock, Phase.REST, 100)
    assert go(130) == ["+rest-over"]
    _mark(s, clock, Phase.DONE, 135)
    assert go(135) == ["-rest-over"]


def test_a_preheat_marked_late_leaves_the_call_for_the_sear_up(cook):
    s, clock, go = _stepping(cook)
    _mark(s, clock, Phase.REST, 100)
    _hot(s, 129)
    assert go(130) == ["+sear-in"]
    _mark(s, clock, Phase.SEAR_PREHEAT, 131)
    assert go(131) == [] and s.steps_up == {"sear-in"}      # the roast is still not in
    s.door(at(132))                                         # not a step
    assert go(132) == []
    _mark(s, clock, Phase.DONE, 133)                        # steps skipped
    assert go(133) == ["-sear-in"]


def test_undoing_the_mark_brings_the_alert_back(cook):
    s, clock, go = _stepping(cook)
    _mark(s, clock, Phase.REST, 100)
    _mark(s, clock, Phase.SEAR, 131)
    assert go(139) == ["+sear-out"]
    _mark(s, clock, Phase.DONE, 140)
    assert go(140) == ["-sear-out"]
    s.undo()                                                # not done after all: the roast is still in there
    assert go(141) == ["+sear-out"] and go(142) == []
    _mark(s, clock, Phase.DONE, 143)
    assert go(143) == ["-sear-out"]


def test_correcting_a_mark_follows_the_rules_for_raising(cook):
    s, clock, go = _stepping(cook)
    _mark(s, clock, Phase.REST, 100)
    _mark(s, clock, Phase.SEAR, 131)
    assert go(139) == ["+sear-out"]
    s.undo()
    assert "-sear-out" not in go(140)
    s.phase_change(Phase.SEAR, at(130))                     # corrected to earlier: it still holds, and was said
    out = go(141)
    assert not any("sear-out" in e for e in out) and "sear-out" in s.steps_up
    s.undo()
    _mark(s, clock, Phase.SEAR, 142)                        # the real sear is later: the old alarm goes, and it is told again
    assert "-sear-out" in go(142) and "sear-out" not in s.steps_up
    assert go(150) == ["+sear-out"]


def test_a_longer_rest_takes_the_call_for_the_sear_down_until_it_is_due(cook):
    s, clock, go = _stepping(cook)
    _mark(s, clock, Phase.REST, 100)
    _hot(s, 129)
    assert go(130) == ["+sear-in"]
    s.set_rest_min(40)
    assert go(131) == ["-sear-in"]
    _hot(s, 139)
    assert go(140) == ["+sear-in"]


def test_the_warnings_before_the_pull_end_with_the_pull(cook, monkeypatch):   # #244
    from types import SimpleNamespace
    s, clock, go = _stepping(cook)
    monkeypatch.setattr(s.eng, "predict", lambda now: SimpleNamespace(
        computed_at=now, notes=[], fitted_params={}, pull_time=at(100), pull_time_lo=None, pull_time_hi=None, dinner_ready_time=None))
    for m in (86, 87, 96):
        clock.t = at(m)
        s.predict(log=False)
    assert go(97) == ["+pull-soon"] * 2 and s.steps_up == {"pull-soon"}
    _mark(s, clock, Phase.REST, 98)
    assert go(98) == ["-pull-soon"] and not s.steps_up
    s.undo()
    s.predict(log=False)
    assert go(98) == ["+pull-soon"]                          # not pulled: the warning still holds


def test_after_a_restart_the_next_mark_still_takes_the_alert_down(cook):
    store, cid, _ = cook
    s, clock, go = _stepping(cook)
    _mark(s, clock, Phase.REST, 100)
    _mark(s, clock, Phase.SEAR, 131)
    assert go(139) == ["+sear-out"]
    clock.t = at(140)
    r = resume(store, cid, clock)
    assert r.steps_up == {"sear-out"}                       # so a page that shows it keeps it
    got = []
    r.add_listener(lambda ev: got.append(ev) if ev["type"] == "alarm_over" else None)
    r.phase_change(Phase.DONE, at(140))
    r.check_steps()
    assert got == [{"type": "alarm_over", "step_alert": "sear-out"}] and not r.steps_up


def test_a_later_preheat_mark_takes_down_a_call_that_went_by_the_planned_preheat(cook):
    s, clock, go = _stepping(cook)
    _mark(s, clock, Phase.REST, 100)
    _mark(s, clock, Phase.SEAR_PREHEAT, 110)
    assert go(130) == ["+sear-in"]                          # no oven probe: rest and planned preheat are over
    s.undo()
    _mark(s, clock, Phase.SEAR_PREHEAT, 131)                # it was really marked now: not hot before 146
    assert go(131) == ["-sear-in"] and go(140) == [] and not s.steps_up
    assert go(146) == ["+sear-in"] and go(147) == []


def test_a_call_from_a_hot_oven_outlasts_a_late_preheat_mark_and_a_silent_probe(cook):
    s, clock, go = _stepping(cook)
    _mark(s, clock, Phase.REST, 100)
    _hot(s, 129)
    assert go(130) == ["+sear-in"]
    _mark(s, clock, Phase.SEAR_PREHEAT, 131)
    assert go(131) == [] and go(145) == [] and s.steps_up == {"sear-in"}
    assert go(146) == ["-sear-in", "+sear-in"]              # told again by the clock: the new one replaces the old
    assert s.steps_up == {"sear-in"} and go(147) == []


def test_undoing_the_pull_ends_the_alerts_after_it_and_not_those_before_it(cook):
    s, clock, go = _stepping(cook)
    pulls = []
    s.add_listener(lambda ev: pulls.append(ev) if ev.get("pull_alarm") else None)
    _mark(s, clock, Phase.REST, 100)
    assert go(115) == ["+preheat"] and go(130) == ["+preheat-missed"]
    s.undo()                                                # never pulled: do not heat an oven with the roast in it
    assert go(131) == ["-preheat", "-preheat-missed"] and go(140) == [] and not s.steps_up
    s.add_reading("m", 150.0, at(141))
    clock.t = at(141)
    s.predict()
    assert pulls[-1]["type"] == "notice" and pulls[-1]["level"] == "alarm"   # the pull alarm still works
    s.phase_change(Phase.REST, at(100))                     # pulled at 100 after all
    assert go(142) == ["+preheat-missed"]
    s.predict()
    assert pulls[-1]["type"] == "alarm_over"


def test_pull_warnings_still_come_and_go_after_an_undone_pull(cook, monkeypatch):
    from types import SimpleNamespace
    s, clock, go = _stepping(cook)
    monkeypatch.setattr(s.eng, "predict", lambda now: SimpleNamespace(
        computed_at=now, notes=[], fitted_params={}, pull_time=at(150), pull_time_lo=None, pull_time_hi=None, dinner_ready_time=None))
    _mark(s, clock, Phase.REST, 100)
    assert go(130) == ["+preheat-missed"]
    s.undo()
    assert go(131) == ["-preheat-missed"]
    clock.t = at(136)
    s.predict(log=False)
    assert go(136) == ["+pull-soon"] and go(137) == [] and s.steps_up == {"pull-soon"}
    _mark(s, clock, Phase.REST, 149)
    assert go(149) == ["-pull-soon"]


def test_a_late_oven_alarm_in_the_rest_survives_a_restart(cook):
    store, cid, _ = cook
    s, clock, go = _stepping(cook)
    _mark(s, clock, Phase.SEAR_PREHEAT, 95)                 # before the pull, so the phase is "rest"
    _mark(s, clock, Phase.REST, 100)
    _hot(s, 134, 300)
    assert go(135) == ["+oven-late"]
    clock.t = at(136)
    r = resume(store, cid, clock)
    assert "oven-late" in r.steps_up and r.eng.phase_at(at(136)) == Phase.REST
    r.check_steps()
    assert "oven-late" in r.steps_up


ASK = "No meat temperature has been entered since the roast went in"


def _asked(s, clock, minutes, heard):
    """Predict at each minute; the minutes at which a first meat reading was asked for."""
    out = []
    for m in minutes:
        clock.t = at(m)
        n = len(heard)
        s.predict()
        out += [m for text in heard[n:] if text.startswith(ASK)]
    return out


def _listen(s):
    heard = []
    s.add_listener(lambda ev: heard.append(ev["text"]) if ev["type"] == "notice" else None)
    return heard


def _forecast(s, monkeypatch, pull=100, lo=80):
    """Give this session a fixed forecast, so that only the requests are tested."""
    def predict(now):
        return Prediction(computed_at=now, status=Status.INSUFFICIENT_DATA, pull_time=at(pull), pull_time_lo=at(lo),
                          pull_time_hi=at(pull + 20), dinner_ready_time=at(pull + 40), minutes_vs_target=None,
                          recommendation=None)
    monkeypatch.setattr(s.eng, "predict", predict)


@pytest.fixture
def unread(cook, monkeypatch):   # #231
    store, cid, clock = cook
    s = CookSession(store, cid, CookEngine(ROAST, plan_for(None)), clock=clock)
    _forecast(s, monkeypatch)
    s.phase_change(Phase.LOW_ROAST, at(0))
    return s, clock, _listen(s)


def test_a_first_reading_is_asked_for_twice_at_most(unread):
    s, clock, heard = unread
    assert _asked(s, clock, range(0, 90), heard) == [50, 65]


def test_a_working_probe_or_a_typed_reading_gets_no_request(unread):
    s, clock, heard = unread
    clock.t = at(45)
    s.add_reading("m", 90, at(45))
    assert _asked(s, clock, range(45, 90), heard) == []
    assert any("min to the pull" in t for t in heard) and not any("No meat temperature" in t for t in heard)


def test_a_reading_that_is_removed_does_not_bring_a_request_at_once(unread):
    s, clock, heard = unread
    clock.t = at(45)
    s.add_reading("m", 90, at(45))
    assert _asked(s, clock, range(45, 55), heard) == []
    s.undo()
    assert _asked(s, clock, range(55, 75), heard) == [65]


@pytest.mark.parametrize("stop, after", [(40, [51]), (55, [65]), (70, [])])
def test_a_resume_does_not_repeat_a_request_and_still_makes_a_missed_one(unread, cook, monkeypatch, stop, after):
    s, clock, heard = unread
    before = _asked(s, clock, range(0, stop + 1), heard)
    store, cid, _ = cook
    clock.t = at(50 if stop == 40 else stop + 2)
    r = resume(store, cid, clock)
    _forecast(r, monkeypatch)
    heard = _listen(r)
    start = int((clock.t - T0).total_seconds() // 60)
    assert _asked(r, clock, range(start, 75), heard)[:1] == after   # not in the first seconds, before a page is back
    assert len(before) + len(after) <= 2


def test_going_in_again_after_an_undo_starts_the_requests_afresh(unread, monkeypatch):
    s, clock, heard = unread
    assert _asked(s, clock, range(0, 60), heard) == [50]
    s.undo()                                   # it was not in yet
    s.phase_change(Phase.LOW_ROAST, at(59))    # pressed again before any forecast ran
    _forecast(s, monkeypatch, pull=200, lo=180)
    assert _asked(s, clock, range(60, 190), heard) == [130, 165]


def test_a_start_temperature_typed_just_after_in_does_not_count(unread):
    s, clock, heard = unread
    s.add_reading("m", 38, at(1))
    out = []
    for m in range(0, 90):
        clock.t = at(m)
        n = len(heard)
        s.predict()
        out += [m for t in heard[n:] if t.startswith("A meat temperature has been entered only in the first 20 min")]
    assert out == [50, 65] and not any(t.startswith(ASK) for t in heard)


def test_a_request_is_taken_down_by_a_reading_by_the_next_one_and_by_the_pull(unread):
    s, clock, _ = unread
    seen = []
    s.add_listener(lambda ev: seen.append(("+" if ev["type"] == "notice" else "-") + ev["step_alert"])
                   if ev["type"] in ("notice", "alarm_over") and ev.get("step_alert") == "first-reading" else None)

    def go(m):
        clock.t = at(m)
        s.predict()
        out = seen[:]
        seen.clear()
        return out
    assert go(50) == ["+first-reading"] and "first-reading" in s.steps_up
    s.add_reading("m", 38, at(1))              # only the start temperature: still asked for
    assert go(60) == [] and go(65) == ["-first-reading", "+first-reading"]
    s.add_reading("m", 90, at(66))
    assert go(66) == ["-first-reading"] and "first-reading" not in s.steps_up
    s.undo()
    assert go(67) == []
    s.steps_up |= {"first-reading"}
    s.phase_change(Phase.REST, at(68))
    assert go(68) == ["-first-reading"]


def test_two_cooks_are_asked_apart(unread, cook, monkeypatch):
    s, clock, heard = unread
    store = cook[0]
    other = CookSession(store, store.create(ROAST, plan_for(None), T0), CookEngine(ROAST, plan_for(None)), clock=clock)
    _forecast(other, monkeypatch)
    other.phase_change(Phase.LOW_ROAST, at(0))
    other.add_reading("m", 60, at(5))
    theirs = _listen(other)
    assert _asked(s, clock, range(40, 60), heard) == [50]
    assert _asked(other, clock, range(40, 90), theirs) == []
