"""A single bad radio reading must not reach the engine, the log or the pages."""
from datetime import datetime, timedelta, timezone

import pytest

from roastcmd.engine import CookEngine
from roastcmd.ingest.rtl433 import UNPLUGGED_C, c_to_f
from roastcmd.models import Phase, PhaseEvent, ProbeRole, Reading, Roast
from roastcmd.profiles import plan_for
from roastcmd.session import CookSession
from roastcmd.spikes import UNPLUGGED_F, SpikeFilter, drop_spikes
from roastcmd.store import CookStore

T0 = datetime(2026, 12, 19, 15, 12, tzinfo=timezone(timedelta(hours=-8)))
ROAST = Roast(4.8, 7.5, 18.5, start_temp_f=38, bone_in=False, cut="top_loin")


def reads(temps, role=ProbeRole.MEAT, pid="tp08s-2", source="rtl_433", step_s=12):
    return [Reading(T0 + timedelta(seconds=step_s * i), pid, role, f, source) for i, f in enumerate(temps)]


def kept(temps, **kw):
    return [r.temp_f for r in drop_spikes(reads(temps, **kw))]


def test_the_spike_from_the_first_real_cook():
    assert kept([117.5, 117.7, 608.0, 117.9, 118.0]) == [117.5, 117.7, 117.9, 118.0]


@pytest.mark.parametrize("temps", [
    [100.0, 4.0, 100.2],              # low
    [100.0, 608.0, 300.0, 100.2],     # two in a row that disagree
    [100.0, 608.0, 2.0, 100.2],       # one each way
])
@pytest.mark.scenario(168)
def test_spikes_are_dropped(temps):
    assert kept(temps) == [100.0, 100.2]


@pytest.mark.parametrize("role,temps", [
    (ProbeRole.MEAT, [124.0, 180.0, 181.0]),                 # step that stays
    (ProbeRole.MEAT, [127.0, 95.0, 80.0, 72.0]),             # probe pulled out
    (ProbeRole.AMBIENT, [101.0, 250.0, 380.0, 440.0, 456.0]),  # clipped into a hot oven
    (ProbeRole.AMBIENT, [190.0, 175.0, 150.0, 185.0]),       # door
])
def test_real_changes_are_kept(role, temps):
    assert kept(temps, role=role) == temps


def test_long_silence_does_not_let_a_spike_through():
    assert kept([100.0, 608.0, 110.0], step_s=1800) == [100.0, 110.0]


def test_typed_in_readings_are_never_held():
    assert kept([40.0, 90.0], source="manual") == [40.0, 90.0]


def test_unplugged_probes_in_an_old_log_are_dropped():
    """All three jacks sent 608.0 F for as long as the probes were out."""
    assert kept([71.2, 608.0, 608.0, 608.0]) == [71.2]


def test_unplugged_code_matches_the_radio_reader():
    assert UNPLUGGED_F == c_to_f(UNPLUGGED_C)


def test_probes_do_not_affect_each_other():
    f = SpikeFilter()
    a, b = reads([100.0, 608.0]), reads([60.0, 61.0], pid="tp08s-1")
    assert f.push(a[0])[0] and f.push(b[0])[0]
    assert f.push(a[1]) == ([], None)
    assert f.push(b[1]) == ([b[1]], None)


def session(tmp_path):
    store = CookStore(tmp_path / "cooks")
    plan = plan_for(None, pull_temp_f=118.0)
    cid = store.create(ROAST, plan, T0)
    s = CookSession(store, cid, CookEngine(ROAST, plan))
    return store, cid, s


@pytest.mark.scenario(168)
def test_spike_never_says_pull_now(tmp_path):
    store, cid, s = session(tmp_path)
    s.add_event(Phase.LOW_ROAST, T0 - timedelta(minutes=160), 200.0)
    sent = []
    s.add_listener(sent.append)
    good, bad, after = reads([117.0, 608.0, 117.2])
    s.ingest_reading(good)
    s.ingest_reading(bad)
    assert not any("PULL NOW" in n for n in s.predict(bad.t).notes)
    assert s.radio_last_packet == bad.t     # the radio itself is fine
    s.ingest_reading(after)
    assert [r.temp_f for r in s.eng.readings] == [117.0, 117.2]
    assert [r.temp_f for e in sent if e["type"] == "readings" for r in e["readings"]] == [117.0, 117.2]
    # only the spike notice: the pull alerts from #58 may also be raised by predict()
    assert [e["text"] for e in sent if e["type"] == "notice" and "bad reading" in e["text"]] == [
        "Ignored a bad reading from tp08s-2: 608 F at 15:12:12. The next one didn't back it up."]
    assert "608" not in (store.path(cid) / "readings.jsonl").read_text(encoding="utf-8")


def test_real_pull_temperature_still_alarms(tmp_path):
    _, _, s = session(tmp_path)
    s.add_event(Phase.LOW_ROAST, T0 - timedelta(minutes=160), 200.0)
    for r in reads([117.7, 117.9, 118.1]):
        s.ingest_reading(r)
    assert any("PULL NOW" in n for n in s.predict(r.t).notes)


def test_spike_in_an_old_log_is_dropped_on_load_and_resume(tmp_path):
    store, cid, _ = session(tmp_path)
    store.append_event(cid, PhaseEvent(T0, Phase.LOW_ROAST, 200.0))
    for r in reads([117.0, 608.0, 117.2]):
        store.append_reading(cid, r)
    eng = store.load_engine(cid)
    assert [r.temp_f for r in eng.readings] == [117.0, 117.2]
    # the resumed session carries on from the last good reading
    s = CookSession(store, cid, eng)
    s.ingest_reading(Reading(T0 + timedelta(seconds=36), "tp08s-2", ProbeRole.MEAT, 500.0, "rtl_433"))
    assert [r.temp_f for r in s.eng.readings] == [117.0, 117.2]
