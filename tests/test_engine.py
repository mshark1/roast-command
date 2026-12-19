"""Engine-area tests: physics, fit, planner, engine, store, CLI parsing."""
from __future__ import annotations

from datetime import datetime, timedelta

import numpy as np
import pytest

from roastcmd import planner
from roastcmd.cli import Session, parse_clock, split_when
from roastcmd.engine import CookEngine
from roastcmd.models import CookPlan, Phase, PhaseEvent, ProbeRole, Reading, Roast, Status
from roastcmd.oven import OvenSchedule, nominal_air
from roastcmd.physics import (c2f, default_params, estimate_cook_minutes, f2c, first_crossing,
                              simulate, simulate_cn, temp_at, with_fit)
from roastcmd.session import CookSession
from roastcmd.sim import make_cook
from roastcmd.store import CookStore

T0 = datetime(2026, 12, 13, 12, 0).astimezone()
ROAST = Roast(weight_lb=9, length_in=8, girth_in=22, ribs=4, start_temp_f=40)


# ---------------------------------------------------------------- physics

def test_modal_matches_crank_nicolson():
    p = default_params(ROAST)
    air = np.full(300, f2c(200.0))
    a = simulate(p, f2c(40.0), air)
    b = simulate_cn(p, f2c(40.0), air)
    # CN has a small start-up transient; after 30 min both agree closely
    assert np.abs(a[30:] - b[30:]).max() < 0.3


def test_prior_cook_time_plausible_alton_brown_anchor():
    # 4-rib, ~9 lb, fridge cold, 200 F oven to 118 F: "3-4+ hours"
    m = estimate_cook_minutes(ROAST, 200.0, 118.0, start_f=38.0)
    assert 3.0 * 60 <= m <= 4.8 * 60
    # hotter oven is faster, bigger roast not faster
    assert estimate_cook_minutes(ROAST, 250.0, 118.0, 38.0) < m


def test_center_monotone_and_profile_hotter_outside():
    p = default_params(ROAST)
    fld = simulate(p, f2c(40.0), np.full(200, f2c(200.0)))
    c = fld[:, 0]
    assert np.all(np.diff(c[5:]) >= -1e-6)
    assert fld[-1, -1] > fld[-1, 0]


# ---------------------------------------------------------------- oven

def test_oven_lag_and_door_dip():
    s = OvenSchedule(T0, [(T0, 200.0), (T0 + timedelta(minutes=60), 250.0)],
                     doors=[T0 + timedelta(minutes=30)])
    air = nominal_air(s, 120)
    assert air[0] < 200  # loading dip
    assert abs(air[25] - 200) < 1
    assert air[30] < 190  # door dip
    assert air[61] < 250 and air[70] == pytest.approx(250)


# ---------------------------------------------------------------- engine on model-generated data

def _truth_curve(r_mult=0.92, h_mult=1.3, oven=212.0, minutes=600):
    p = with_fit(default_params(ROAST), r_mult, h_mult)
    fld = simulate(p, f2c(40.0), np.full(minutes, f2c(oven)))
    cen = c2f(temp_at(fld, 0.0))
    return cen, first_crossing(np.arange(minutes + 1.0), cen, 118.0)


def _engine(dinner_h=5.5):
    plan = CookPlan(dinner_time=T0 + timedelta(hours=dinner_h))
    e = CookEngine(ROAST, plan)
    e.add_event(PhaseEvent(T0, Phase.LOW_ROAST, oven_setpoint_f=200))
    return e


def test_fit_moves_a_parameter_that_starts_near_zero():
    # A warm start can leave log_h a hair off zero. A finite-difference step relative to the
    # value is then too small to register, and the fit never moves it.
    from roastcmd.fit import Fitter, Obs
    base = default_params(ROAST)
    air = np.full(240, f2c(200.0))
    t_s = np.arange(10, 240, 10) * 60.0
    truth = temp_at(simulate(with_fit(base, 1.0, 1.6), f2c(40.0), air), 0.0)
    obs = Obs(["m1"], [t_s], [np.interp(t_s, np.arange(241) * 60.0, truth)])
    warm = np.array([0.0, 1e-21, f2c(40.0), 0.0, 0.02])
    fit = Fitter(base).fit(obs, air, f2c(40.0), 1.5 * 5 / 9, warm=warm)
    assert np.exp(fit.theta[1]) > 1.15


def test_engine_converges_and_is_fast():
    import time
    cen, truth = _truth_curve()
    eng = _engine()
    rng = np.random.default_rng(0)
    errs = []
    for m in range(0, int(truth), 20):
        eng.add_reading(Reading(T0 + timedelta(minutes=m), "m1", ProbeRole.MEAT,
                                round(cen[m] + rng.normal(0, 0.5)), "manual"))
        a = time.perf_counter()
        p = eng.predict(T0 + timedelta(minutes=m))
        assert time.perf_counter() - a < 2.0
        errs.append((m / truth, (p.pull_time - (T0 + timedelta(minutes=truth))).total_seconds() / 60))
    late = [abs(e) for f, e in errs if f >= 0.5]
    assert max(late) < 10
    assert p.pull_time_lo <= p.pull_time <= p.pull_time_hi
    assert p.core_forecast and p.profile
    assert p.profile[0][0] == 0.0 and p.profile[-1][0] == 1.0
    d = p.to_dict()
    assert isinstance(d["pull_time"], str)


def test_insufficient_data_early():
    eng = _engine()
    eng.add_reading(Reading(T0, "m1", ProbeRole.MEAT, 40, "manual"))
    p = eng.predict(T0 + timedelta(minutes=5))
    assert p.status == Status.INSUFFICIENT_DATA
    assert p.pull_time is not None


def test_two_probe_disagreement_flagged():
    eng = _engine()
    for m, a, b in [(0, 40, 41), (30, 42, 50), (60, 52, 62)]:
        t = T0 + timedelta(minutes=m)
        eng.add_reading(Reading(t, "m1", ProbeRole.MEAT, a, "manual"))
        eng.add_reading(Reading(t, "m2", ProbeRole.MEAT, b, "manual"))
    p = eng.predict(T0 + timedelta(minutes=60))
    assert any("off-center" in n for n in p.notes)


def test_typo_outlier_rejected():
    cen, truth = _truth_curve()
    eng = _engine()
    for m in range(0, 140, 20):
        eng.add_reading(Reading(T0 + timedelta(minutes=m), "m1", ProbeRole.MEAT, round(cen[m]), "manual"))
    clean = eng.predict(T0 + timedelta(minutes=120)).pull_time
    eng.add_reading(Reading(T0 + timedelta(minutes=125), "m1", ProbeRole.MEAT, 9.0, "manual"))
    eng.add_reading(Reading(T0 + timedelta(minutes=130), "m1", ProbeRole.MEAT, round(cen[130]), "manual"))
    dirty = eng.predict(T0 + timedelta(minutes=130)).pull_time
    assert abs((dirty - clean).total_seconds()) < 15 * 60


def test_pull_now_when_probe_at_temp():
    eng = _engine()
    eng.add_reading(Reading(T0, "m1", ProbeRole.MEAT, 40, "manual"))
    eng.add_reading(Reading(T0 + timedelta(minutes=200), "m1", ProbeRole.MEAT, 119, "manual"))
    p = eng.predict(T0 + timedelta(minutes=200))
    assert any("PULL NOW" in n for n in p.notes)


def test_phases_after_pull():
    eng = _engine()
    pull = T0 + timedelta(hours=4)
    eng.add_event(PhaseEvent(pull, Phase.REST))
    p = eng.predict(pull + timedelta(minutes=10))
    assert p.pull_time == pull
    assert p.dinner_ready_time == pull + timedelta(minutes=planner.post_pull_minutes(eng.plan))
    eng.add_event(PhaseEvent(pull + timedelta(minutes=30), Phase.SEAR_PREHEAT, oven_setpoint_f=500))
    p = eng.predict(pull + timedelta(minutes=31))
    assert p.dinner_ready_time == pull + timedelta(minutes=30 + eng.plan.sear_preheat_min + eng.plan.sear_min)


def _pulled(readings, pull):
    e = CookEngine(ROAST, CookPlan())
    e.add_event(PhaseEvent(T0, Phase.LOW_ROAST, oven_setpoint_f=200))
    for m, f in readings:
        e.add_reading(Reading(T0 + timedelta(minutes=m), "m1", ProbeRole.MEAT, float(f), "manual"))
    if pull is not None:
        e.add_event(PhaseEvent(T0 + timedelta(minutes=pull), Phase.REST))
    return e


# a cook that tracks the model: center temperature every 20 min
_CENTER = c2f(simulate(default_params(ROAST), f2c(40.0), np.full(400, f2c(200.0)))[:, 0])
_PULL = int(np.argmax(_CENTER >= 118.0))
_LOGGED = [(m, round(float(_CENTER[m]))) for m in range(0, _PULL, 20)]


def _peak(e, minutes):
    return e.predict(T0 + timedelta(minutes=minutes)).fitted_params["peak_temp_f"]


def test_peak_temp_low_roast_and_rest():
    low = _peak(_pulled(_LOGGED, None), _PULL - 5)
    assert 120 < low < 140
    e = _pulled(_LOGGED, _PULL)
    rest = _peak(e, _PULL + 1)
    assert rest == pytest.approx(low, abs=1.5)
    # oven and sear readings do not move it, and the fit is not repeated
    cached = e._peak_cache
    e.add_reading(Reading(T0 + timedelta(minutes=_PULL + 5), "o", ProbeRole.AMBIENT, 480.0, "manual"))
    e.add_event(PhaseEvent(T0 + timedelta(minutes=_PULL + 30), Phase.SEAR))
    e.add_reading(Reading(T0 + timedelta(minutes=_PULL + 33), "m1", ProbeRole.MEAT, 190.0, "manual"))
    e.add_event(PhaseEvent(T0 + timedelta(minutes=_PULL + 38), Phase.DONE))
    assert _peak(e, _PULL + 40) == rest
    assert e._peak_cache is cached


def test_peak_temp_uses_the_actual_pull():
    pull = _PULL - 25
    early = _peak(_pulled([x for x in _LOGGED if x[0] < pull], pull), pull + 1)
    assert early < _peak(_pulled(_LOGGED, _PULL), _PULL + 1) - 4


def test_peak_temp_rises_with_the_probe_but_not_another_one():
    e = _pulled(_LOGGED, _PULL)
    rest = _peak(e, _PULL + 1)
    e.add_reading(Reading(T0 + timedelta(minutes=_PULL + 10), "hot", ProbeRole.MEAT, rest + 9, "manual"))
    assert _peak(e, _PULL + 11) == rest
    e.add_reading(Reading(T0 + timedelta(minutes=_PULL + 12), "m1", ProbeRole.MEAT, rest + 3, "manual"))
    assert _peak(e, _PULL + 13) == pytest.approx(rest + 3)


def test_peak_temp_survives_resume_and_follows_undo(tmp_path):
    st = CookStore(tmp_path)
    cid = st.create(ROAST, CookPlan(), T0)
    s = CookSession(st, cid, CookEngine(ROAST, CookPlan()))
    src = _pulled(_LOGGED, None)
    s.add_event(Phase.LOW_ROAST, T0, 200.0)
    for r in src.readings:
        s.ingest_reading(r)
    s.predict(T0 + timedelta(minutes=_PULL - 5))  # leaves a warm start the resumed engine will not have
    s.phase_change(Phase.REST, T0 + timedelta(minutes=_PULL))
    peak = _peak(s.eng, _PULL + 10)
    roast, plan, readings, events = st.load(cid)
    resumed = CookEngine(roast, plan)
    for ev in events:
        resumed.add_event(ev)
    for r in readings:
        resumed.add_reading(r)
    assert _peak(resumed, _PULL + 10) == peak
    # the pull was logged at the wrong time: undo it and log it again
    s.undo()
    s.phase_change(Phase.REST, T0 + timedelta(minutes=_PULL - 25))
    assert _peak(s.eng, _PULL + 10) < peak - 4


def test_peak_temp_null_when_there_is_nothing_to_predict_from():
    assert _peak(_pulled([], None), 60) is None                # no meat readings, low roast
    assert _peak(_pulled([], 200), 210) is None                # ... and after the pull
    assert _peak(_pulled([(205, 119)], 200), 210) is None      # first reading came after the pull
    e = CookEngine(ROAST, CookPlan())                          # pulled, but never logged going in
    e.add_reading(Reading(T0, "m1", ProbeRole.MEAT, 110.0, "manual"))
    e.add_event(PhaseEvent(T0 + timedelta(minutes=5), Phase.REST))
    assert _peak(e, 10) is None
    e = _pulled(_LOGGED, None)                                 # sear logged, pull never was
    e.add_event(PhaseEvent(T0 + timedelta(minutes=_PULL), Phase.SEAR))
    assert _peak(e, _PULL + 2) is None


def test_sear_preheat_overlaps_rest():
    plan = CookPlan(rest_min=30, sear_preheat_min=15, sear_min=8)
    assert planner.post_pull_minutes(plan) == 38
    plan.sear_preheat_min = 40      # slow oven: the preheat outlasts the rest
    assert planner.post_pull_minutes(plan) == 48

    mins = lambda m: timedelta(minutes=m)
    eng = _engine()
    eng.plan.rest_min, eng.plan.sear_preheat_min, eng.plan.sear_min = 30, 15, 8
    pull = T0 + timedelta(hours=4)
    eng.add_event(PhaseEvent(pull, Phase.REST))
    assert eng.predict(pull + mins(10)).dinner_ready_time == pull + mins(38)
    # rest nearly over and the oven still isn't on: dinner slips
    assert eng.predict(pull + mins(25)).dinner_ready_time == pull + mins(25 + 15 + 8)
    # oven hot early: the roast still finishes its rest
    eng.add_event(PhaseEvent(pull + mins(2), Phase.SEAR_PREHEAT, oven_setpoint_f=500))
    eng.add_reading(Reading(pull + mins(14), "a1", ProbeRole.AMBIENT, 500, "manual"))
    p = eng.predict(pull + mins(15))
    assert p.dinner_ready_time == pull + mins(38)
    assert any("when the rest ends" in n for n in p.notes)
    assert any("roast in!" in n for n in eng.predict(pull + mins(31)).notes)


# ---------------------------------------------------------------- planner

def test_recommendation_raises_when_behind_and_respects_limits():
    cen, truth = _truth_curve(r_mult=1.1, h_mult=0.8, oven=195)
    eng = _engine(dinner_h=4.0)  # tight dinner -> behind
    for m in range(0, 100, 20):
        eng.add_reading(Reading(T0 + timedelta(minutes=m), "m1", ProbeRole.MEAT, round(cen[m]), "manual"))
    p = eng.predict(T0 + timedelta(minutes=80))
    assert p.status == Status.BEHIND
    r = p.recommendation
    assert r is not None and r.oven_setpoint_f > 200
    assert eng.plan.oven_min_f <= r.oven_setpoint_f <= eng.plan.oven_max_f
    assert r.oven_setpoint_f % 5 == 0
    assert "gray" in r.gray_band_note.lower()
    # hysteresis: same state again -> same recommendation
    p2 = eng.predict(T0 + timedelta(minutes=81))
    assert p2.recommendation.oven_setpoint_f == r.oven_setpoint_f


def test_status_classification():
    assert planner.classify(None, 100, False) == Status.INSUFFICIENT_DATA
    assert planner.classify(3, 100, True) == Status.ON_TRACK
    assert planner.classify(40, 100, True) == Status.AHEAD
    assert planner.classify(-40, 100, True) == Status.BEHIND


def test_precook_put_in_time_and_oven_for_start():
    plan = CookPlan(dinner_time=T0 + timedelta(hours=8))
    pi = planner.put_in_time(ROAST, plan, 200)
    assert pi["put_in_at"] < pi["target_pull"]
    assert 150 < pi["cook_min_p50"] < 330
    late = planner.oven_for_start(ROAST, plan, pi["put_in_at"] + timedelta(minutes=60))
    assert late["oven_f"] > 200


# ---------------------------------------------------------------- store / cli

def test_store_roundtrip(tmp_path):
    st = CookStore(tmp_path)
    plan = CookPlan(dinner_time=T0 + timedelta(hours=6))
    cid = st.create(ROAST, plan, T0, "test roast")
    st.append_event(cid, PhaseEvent(T0, Phase.LOW_ROAST, oven_setpoint_f=200))
    st.append_reading(cid, Reading(T0, "manual-meat-1", ProbeRole.MEAT, 40.0, "manual"))
    eng = st.load_engine(cid)
    p = eng.predict(T0 + timedelta(minutes=5))
    st.append_prediction(cid, p)
    roast, plan2, rs, es = st.load(cid)
    assert roast == ROAST and plan2.dinner_time == plan.dinner_time
    assert rs[0].temp_f == 40.0 and es[0].phase == Phase.LOW_ROAST
    assert len(st.load_predictions(cid)) == 1


def test_cli_parsing():
    now = datetime(2026, 12, 13, 15, 0).astimezone()
    assert parse_clock("14:35", now).hour == 14
    assert parse_clock("2:35pm", now).hour == 14
    assert parse_clock("6p", now).hour == 18
    body, t = split_when("m 87 @14:35", now)
    assert body == "m 87" and t.minute == 35
    body, t = split_when("m2 80 @-10", now)
    assert t == now - timedelta(minutes=10)
    with pytest.raises(ValueError):
        split_when("m 80 @16:30", now)


def test_cli_session_commands(tmp_path, capsys):
    st = CookStore(tmp_path)
    cid = st.create(ROAST, CookPlan(), T0, "")
    s = Session(st, cid, CookEngine(ROAST, CookPlan()))
    for line in ["m 40 @-130", "in @-120", "m 45 @-90", "m2 50 @-90", "m60 @-60", "o 205 @-59",
                 "sp 225 @-30", "door @-20", "m 80", "undo", ""]:
        assert s.handle(line)
    out = capsys.readouterr().out
    assert "PULL at" in out
    _, _, rs, es = st.load(cid)
    assert {r.probe_id for r in rs} == {"manual-meat-1", "manual-meat-2", "manual-ambient-1"}
    assert [r.temp_f for r in rs if r.probe_id == "manual-meat-1"] == [40, 45, 60]
    assert any(e.note == "setpoint" and e.oven_setpoint_f == 225 for e in es)
    assert s.handle("q") is False


def test_synthetic_generator_runs():
    c = make_cook(5)
    assert c.truth_pull is not None
    assert c.readings and c.readings[0].role == ProbeRole.MEAT
    assert 90 < c.info["truth_min"] < 600


# ---------------------------------------------------------------- cold start (Alton Brown method)

def test_cold_start_ramp_and_walls():
    from roastcmd.oven import cold_ramp_rate
    s = OvenSchedule(T0, [(T0, 250.0)], preheated=False)
    air = nominal_air(s, 60)
    assert air[0] < 100 and air[8] < 250 and 10 <= int(np.argmax(air >= 250)) <= 15
    eff = nominal_air(s, 60, walls=True)
    assert eff[15] < air[15] - 20 and eff[59] < 250  # walls lag the air
    # a slow-ramp ambient reading during warm-up overrides the default ramp
    s.ambient = [(T0 + timedelta(minutes=10), 150.0)]
    assert cold_ramp_rate(s) == pytest.approx(8.0)


def test_cold_start_prior_longer_than_preheated():
    hot = planner.prior_cook_minutes(ROAST, CookPlan(), 250.0)
    cold = planner.prior_cook_minutes(ROAST, CookPlan(cold_start=True), 250.0)
    assert cold[1] > hot[1] + 5
    assert 2.5 * 60 < cold[1] < 5 * 60


def test_cold_start_engine_messages():
    plan = CookPlan(cold_start=True, low_oven_f=250, dinner_time=T0 + timedelta(hours=9))
    eng = CookEngine(ROAST, plan)
    p = eng.predict(T0)
    assert "preheated" not in p.recommendation.action
    assert "cold oven" in p.recommendation.action
    eng.add_event(PhaseEvent(T0, Phase.LOW_ROAST, oven_setpoint_f=250))
    assert eng.schedule(T0).preheated is False


def test_cli_method_plan_defaults():
    from roastcmd.cli import method_plan
    p = method_plan()
    assert (p.cold_start, p.low_oven_f, p.oven_min_f, p.oven_max_f, p.sear_oven_f, p.sear_min, p.pull_temp_f) == \
        (True, 250.0, 200.0, 300.0, 550.0, 10.0, 118.0)
    assert CookPlan().cold_start is False and CookPlan().low_oven_f == 200.0  # contract defaults unchanged
