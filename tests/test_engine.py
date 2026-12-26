"""Engine-area tests: physics, fit, planner, engine, store, CLI parsing."""
from __future__ import annotations

import re
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pytest

from roastcmd import planner, profiles
from roastcmd.cli import Session, create_interactive, fmt_hm, format_prediction, parse_clock, split_when
from roastcmd.engine import CookEngine
from roastcmd.models import CookPlan, Phase, PhaseEvent, ProbeRole, Reading, Roast, Status
from roastcmd.oven import OvenSchedule, ambient_offset, nominal_air
from roastcmd.physics import (c2f, default_params, estimate_cook_minutes, f2c, first_crossing,
                              simulate, simulate_cn, temp_at, with_fit)
from roastcmd.profiles import CUTS, DEFAULT_PROFILE, PROFILES, Cut, display_info, get_profile, plan_for
from roastcmd.session import CookSession
from roastcmd.sim import make_cook
from roastcmd.store import CookStore, plan_from_dict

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

def _truth_curve(r_mult=0.92, h=18.2, oven=212.0, minutes=600):
    base = default_params(ROAST)
    p = with_fit(base, r_mult, h / base.h)    # h in W/m2K, so the cook stays the same when the default changes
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


@pytest.mark.scenario(166)
def test_engine_converges_and_is_fast():
    import time
    cen, truth = _truth_curve(h=8.0)     # inside the range fitted to the logged roasts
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


@pytest.mark.scenario(168)
def test_two_probe_disagreement_flagged():
    eng = _engine()
    for m, a, b in [(0, 40, 41), (30, 42, 50), (60, 52, 62)]:
        t = T0 + timedelta(minutes=m)
        eng.add_reading(Reading(t, "m1", ProbeRole.MEAT, a, "manual"))
        eng.add_reading(Reading(t, "m2", ProbeRole.MEAT, b, "manual"))
    p = eng.predict(T0 + timedelta(minutes=60))
    assert any("off-center" in n for n in p.notes)


@pytest.mark.scenario(168)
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


def _readings(eng, probe, points, source="rtl_433"):
    for m, f in points:
        eng.add_reading(Reading(T0 + timedelta(minutes=m), probe, ProbeRole.MEAT, f, source))


def _notes(eng, minute):
    return eng.predict(T0 + timedelta(minutes=minute)).notes


def test_old_typed_reading_does_not_hold_back_the_pull():   # #80
    eng = _engine()
    _readings(eng, "m1", [(20, 45)], "manual")
    _readings(eng, "tp08s-1", [(m, 40 + 60 * m / 180) for m in range(0, 180, 5)])
    assert not any("m1" in n for n in _notes(eng, 175))   # one check by hand: nothing to nag about
    _readings(eng, "tp08s-1", [(180, 120)])
    p = eng.predict(T0 + timedelta(minutes=180))
    assert p.notes[0].startswith("PULL NOW: coolest meat probe reads 120 F")
    assert p.pull_time == T0 + timedelta(minutes=180)
    assert p.notes[1].startswith("m1 last read 45 F 160 min ago") and "colder" in p.notes[1]


@pytest.mark.parametrize("age,pulls", [(3, False), (3.5, True)])
def test_pull_waits_three_minutes_for_a_silent_cooler_probe(age, pulls):
    eng = _engine()
    _readings(eng, "tp08s-1", [(0, 40), (100, 80), (200, 119)])
    _readings(eng, "tp08s-2", [(0, 40), (100, 75), (200 - age, 112)])
    notes = _notes(eng, 200)
    assert any(n.startswith("PULL NOW") for n in notes) == pulls
    assert any(n.startswith("tp08s-2 last read 112 F") and "colder" in n for n in notes) == pulls
    _readings(eng, "tp08s-2", [(201, 113)])   # heard again: it decides again
    assert not any("PULL NOW" in n or "last read" in n for n in _notes(eng, 201))


@pytest.mark.parametrize("age,pulls", [(3.5, False), (10, False), (10.5, True)])
def test_pull_waits_ten_minutes_for_a_hand_check(age, pulls):
    """A radio probe reports every 12 s, so a hand check of a colder spot must outlast the radio limit."""
    eng = _engine()
    _readings(eng, "tp08s-1", [(0, 40), (100, 80), (200, 119)])
    _readings(eng, "manual-meat-1", [(200 - age, 110)], "manual")
    notes = _notes(eng, 200)
    assert any(n.startswith("PULL NOW") for n in notes) == pulls
    assert any(n.startswith("manual-meat-1 last read 110 F") for n in notes) == pulls
    _readings(eng, "manual-meat-1", [(201, 118)], "manual")   # checked again at temperature: pull
    assert _notes(eng, 201)[0].startswith("PULL NOW")


@pytest.mark.scenario(173)
def test_alarm_stays_on_when_every_probe_goes_silent():
    eng = _engine()
    _readings(eng, "tp08s-1", [(0, 40), (199, 119)])
    _readings(eng, "tp08s-2", [(0, 40), (200, 120)])
    assert _notes(eng, 230)[0].startswith("PULL NOW: coolest meat probe reads 119 F")


# ---- the pull is due by the model, with no fresh reading (#195), or the roast is well past it (#196)

def _heating(source="rtl_433", every=5, last=180, dinner=None, **plan):
    """A roast read up to minute `last`, heading for its 118 F pull soon after. Returns (engine, first minute due)."""
    eng = _engine()
    eng.plan.dinner_time = dinner
    for k, v in plan.items():
        setattr(eng.plan, k, v)
    _readings(eng, "m1", [(m, 40 + 74 * (m / 180) ** 1.3) for m in range(0, last + 1, every)], source)
    return eng


def _due(eng, minute):
    p = eng.predict(T0 + timedelta(minutes=minute))
    return p, p.fitted_params["pull_due"]


def _first_due(eng, minutes):
    return next((m for m in minutes if _due(eng, m)[1]), None)


@pytest.mark.scenario(177)
def test_a_dead_probe_asks_for_a_check_when_the_model_is_due():
    eng = _heating()
    m = _first_due(eng, range(181, 240))
    p, due = _due(eng, m)
    assert m > 183 and due["reading"] is False and due["estimated"] and due["read_min"] == m - 180
    assert any(n.startswith("CHECK NOW: no meat reading for") and "estimate" in n for n in p.notes)
    assert not any("PULL NOW" in n for n in p.notes)
    assert p.pull_time == p.computed_at and p.recommendation is None
    later, due2 = _due(eng, m + 30)
    assert abs(datetime.fromisoformat(due2["since"]) - datetime.fromisoformat(due["since"])) < timedelta(minutes=2)   # stays put
    assert due2["past_f"] >= 5 and later.status == Status.BEHIND and later.minutes_vs_target is None
    _readings(eng, "m1", [(m + 31, 112)])          # heard again, and not there yet: no more asking
    assert _due(eng, m + 31)[1] is None


def test_an_ordinary_gap_between_typed_readings_asks_for_nothing():
    eng = _heating("manual", every=20)
    assert all(_due(eng, m)[1] is None for m in range(181, 191))   # under 10 min: the cook has just looked
    eng = _heating("manual", every=20, last=120)                   # an hour without a reading, far from the pull
    assert all(_due(eng, m)[1] is None for m in range(121, 165, 4))


def test_one_fresh_probe_is_enough_and_a_released_one_is_not():
    eng = _heating()
    m = _first_due(eng, range(181, 240))
    _readings(eng, "m2", [(m - 9, 117.8)], "manual")
    assert _due(eng, m)[1] is None                 # a hand check 9 min ago
    eng.released["m2"] = T0 + timedelta(minutes=m - 1)
    assert _due(eng, m)[1]["read_f"] < 117


def test_a_check_is_asked_for_with_no_reading_at_all():
    eng = _engine()
    p, due = _due(eng, 600)
    assert due["read_f"] is None and any(n.startswith("CHECK NOW: no meat reading yet") for n in p.notes)


def test_a_serving_temperature_plan_asks_for_a_check_too():
    eng = _heating(serve_temp_f=130.0)
    m = _first_due(eng, range(181, 260))
    assert m is not None and _due(eng, m)[1]["estimate_f"] >= eng.plan.pull_temp_f - 0.1


@pytest.mark.scenario(173)
@pytest.mark.parametrize("dinner_h", [None, 4, 9])
def test_a_roast_well_past_its_pull_is_never_on_track_or_ahead(dinner_h):
    eng = _heating(dinner=dinner_h and T0 + timedelta(hours=dinner_h))
    _readings(eng, "m1", [(181, 120)])
    p, due = _due(eng, 181)
    assert due["reading"] and not due["estimated"] and due["past_f"] == 2
    _readings(eng, "m1", [(182, 124)])
    p, due = _due(eng, 182)
    assert due["past_f"] == 6 and p.status == Status.BEHIND and p.minutes_vs_target is None


def _statuses(eng, temps, start=181):
    """(status, minutes against dinner, well past?) after each fresh reading, one a minute."""
    out = []
    for m, f in enumerate(temps, start):
        _readings(eng, "m1", [(m, f)])
        p, due = _due(eng, m)
        out.append((p.status, p.minutes_vs_target, bool(due and due["well_past"])))
    return out


def test_the_status_does_not_flip_around_five_degrees_past_the_pull():
    eng = _heating(dinner=T0 + timedelta(hours=9))
    got = _statuses(eng, [118, 120, 122.9, 123.1, 122.8, 123.1, 121.1])
    assert [s for s, _, _ in got] == [Status.ON_TRACK] * 3 + [Status.BEHIND] * 4
    assert [w for _, _, w in got] == [False] * 3 + [True] * 4
    assert all(m is None for _, m, _ in got)
    assert _statuses(eng, [120.9, 122.9], 188)[0][0] == Status.ON_TRACK   # clearly below: over, until 5 F past again
    assert _statuses(eng, [123], 190)[0][0] == Status.BEHIND


def test_a_reading_that_hovers_at_the_pull_does_not_flip_to_ahead():
    eng = _heating(dinner=T0 + timedelta(hours=9))
    assert _statuses(eng, [117.5])[0][0] == Status.AHEAD    # not there yet: ahead of a late dinner is true
    assert {s for s, _, _ in _statuses(eng, [118, 117.8, 118.1, 116.2, 118], 182)} == {Status.ON_TRACK}
    assert _statuses(eng, [115.5], 187)[0][0] == Status.AHEAD


def test_a_late_dinner_time_still_says_behind_at_the_pull():
    eng = _heating(dinner=T0 + timedelta(hours=1))
    status, minutes, well_past = _statuses(eng, [119])[0]
    assert status == Status.BEHIND and minutes < 0 and not well_past


def test_what_is_remembered_about_the_pull_ends_with_a_new_pull_temp_an_undo_or_the_pull():
    eng = _heating(dinner=T0 + timedelta(hours=9))
    assert _statuses(eng, [119, 124])[1][0] == Status.BEHIND
    for pull, status in [(122.0, Status.ON_TRACK), (130.0, Status.AHEAD), (118.0, Status.BEHIND)]:   # 2 F past, not there, 6 F past
        eng.plan.pull_temp_f = pull
        assert _due(eng, 182)[0].status == status
    del eng.readings[-2:]                                   # both were typos
    assert _due(eng, 182)[0].status == Status.AHEAD
    assert _statuses(eng, [119, 124], 183)[1][0] == Status.BEHIND
    eng.add_event(PhaseEvent(T0 + timedelta(minutes=185), Phase.REST))
    eng.predict(T0 + timedelta(minutes=185))
    eng.events.pop()                                        # a pull that is undone starts from the reading
    assert _statuses(eng, [122], 186)[0][0] == Status.ON_TRACK


def test_the_status_follows_the_estimate_when_the_probe_dies_at_the_pull():
    eng = _heating()
    _readings(eng, "m1", [(181, 119)])
    p, due = _due(eng, 220)
    assert due["reading"] and due["estimated"] and due["read_f"] == 119 and due["past_f"] > 5
    assert p.status == Status.BEHIND and p.notes[0].startswith("PULL NOW")


@pytest.mark.parametrize("dinner_h", [None, 5, 9])
def test_a_probe_that_may_have_moved_is_not_called_past_the_pull(dinner_h):
    eng = _engine()
    eng.plan.dinner_time = dinner_h and T0 + timedelta(hours=dinner_h)
    _readings(eng, "m1", [(m, 40 + 40 * m / 120) for m in range(0, 121, 5)] + [(121, 150)])
    p, due = _due(eng, 121)
    assert p.notes[0].startswith("PULL NOW") and due["doubt"] and due["read_f"] == 150 and due["past_f"] < 0
    assert p.status == Status.INSUFFICIENT_DATA and p.minutes_vs_target is None


@pytest.mark.parametrize("due", [False, True])
def test_dont_pull_early_is_not_said_once_the_pull_is_due(due):
    plan = CookPlan(sear_min=0, sear_preheat_min=0, dinner_time=T0)
    rec = planner.recommend(plan, T0, 275, T0, 0.0, lambda sp: None, None, True, pull_due=due)
    assert ("don't pull early" in rec.reason) != due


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


def test_peak_temp_follows_the_rest_style_not_the_oven_start():
    peaks = {}
    for uncovered in (False, True):
        e = _pulled(_LOGGED, _PULL)
        assert e.plan.cold_start is False
        e.plan.rest_uncovered = uncovered
        peaks[uncovered] = _peak(e, _PULL + 1)
    assert peaks[True] < peaks[False] - 0.5   # a bare roast loses more heat, so it rises less


def test_peak_temp_rises_with_the_probe_but_not_another_one():
    e = _pulled(_LOGGED, _PULL)
    rest = _peak(e, _PULL + 1)
    e.add_reading(Reading(T0 + timedelta(minutes=_PULL + 10), "hot", ProbeRole.MEAT, rest + 9, "manual"))
    assert _peak(e, _PULL + 11) == rest
    # the pull probe passing the model's peak 12 min in: rising faster than the model, so the peak goes past
    # it, by the scale between its rise and the model's (no reading near the pull: it builds on the fitted one)
    e.add_reading(Reading(T0 + timedelta(minutes=_PULL + 12), "m1", ProbeRole.MEAT, rest + 3, "manual"))
    _, fitted, rise = e._rest_model(T0 + timedelta(minutes=_PULL))
    k = min(2.0, (rest + 3 - fitted) / rise[12])
    assert _peak(e, _PULL + 13) == pytest.approx(fitted + k * rise.max(), abs=0.06)
    assert _peak(e, _PULL + 13) > rest + 3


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
    cen, truth = _truth_curve(r_mult=1.1, h=11.2, oven=195)
    eng = _engine(dinner_h=4.0)  # tight dinner -> behind
    for m in range(0, 140, 20):
        eng.add_reading(Reading(T0 + timedelta(minutes=m), "m1", ProbeRole.MEAT, round(cen[m]), "manual"))
    p = eng.predict(T0 + timedelta(minutes=120))
    assert p.status == Status.BEHIND
    r = p.recommendation
    assert r is not None and r.oven_setpoint_f > 200
    assert eng.plan.oven_min_f <= r.oven_setpoint_f <= eng.plan.oven_max_f
    assert r.oven_setpoint_f % 5 == 0
    assert "gray" in r.gray_band_note.lower()
    # hysteresis: same state again -> same recommendation
    p2 = eng.predict(T0 + timedelta(minutes=121))
    assert p2.recommendation.oven_setpoint_f == r.oven_setpoint_f


def test_no_oven_advice_until_the_forecast_settles():
    """On the first real cook the app said "lower to 170 F" 20 min in, then took it back."""
    cen, _ = _truth_curve(r_mult=1.1, h=11.2, oven=195)
    eng = _engine(dinner_h=5.75)  # there is advice to give, but the early end of the forecast makes dinner
    advised = []
    for m in range(0, 150, 5):
        t = T0 + timedelta(minutes=m)
        eng.add_reading(Reading(t, "m1", ProbeRole.MEAT, round(cen[m], 1), "manual"))
        p = eng.predict(t)
        waiting = any("Oven advice starts when" in n for n in p.notes)
        if cen[m] < 40 + 0.15 * 78:
            assert p.recommendation is None and p.status == Status.INSUFFICIENT_DATA, m
            assert waiting == (m >= 20), m
        if cen[m] > 40 + 0.25 * 78:
            assert p.status != Status.INSUFFICIENT_DATA and not waiting, m
            advised.append(p.recommendation.oven_setpoint_f)
    assert max(advised) > 200


def _early_cook(dinner_h):
    """60 min in, with the probe still short of the 20% rise."""
    cen, _ = _truth_curve()
    eng = _engine(dinner_h=dinner_h)
    for m in range(0, 61, 10):
        eng.add_reading(Reading(T0 + timedelta(minutes=m), "m1", ProbeRole.MEAT, float(cen[m]), "manual"))
    assert cen[60] < 40 + 0.2 * 78 - 3
    return eng, eng.predict(T0 + timedelta(minutes=60))


def test_a_clearly_late_cook_is_behind_before_the_forecast_settles():
    """On the 2026-12-20 pork rib roast the app gave no advice for 50 min while 50-80 min behind (#123)."""
    eng, p = _early_cook(dinner_h=3.0)
    assert p.pull_time_lo > planner.target_pull_time(eng.plan) + timedelta(minutes=20)
    assert p.status == Status.BEHIND
    assert p.recommendation is not None and p.recommendation.oven_setpoint_f > 200
    assert any("even the early end" in n for n in p.notes)
    assert not any("Oven advice starts when" in n for n in p.notes)


def test_an_early_behind_call_does_not_come_and_go():
    eng, p = _early_cook(dinner_h=3.0)
    now, after = p.computed_at, timedelta(minutes=planner.post_pull_minutes(eng.plan) + eng.plan.buffer_min)
    eng.plan.dinner_time = p.pull_time_lo + after - timedelta(minutes=3)   # inside the band: the call holds
    assert eng.predict(now).status == Status.BEHIND
    eng.plan.dinner_time = p.pull_time_lo + after + timedelta(minutes=3)   # the early end makes it: call dropped
    assert eng.predict(now).status == Status.INSUFFICIENT_DATA
    eng.plan.dinner_time = p.pull_time_lo + after - timedelta(minutes=3)   # and not made again by a hair
    assert eng.predict(now).status == Status.INSUFFICIENT_DATA


STEPS = [(0, Phase.LOW_ROAST), (180, Phase.REST), (195, Phase.SEAR_PREHEAT), (212, Phase.SEAR), (220, Phase.DONE)]


@pytest.mark.parametrize("sear_min", [8, 0])
@pytest.mark.parametrize("buffer", [0, 20])
def test_after_the_pull_the_status_goes_by_the_dinner_time_alone(buffer, sear_min):   # #243
    plan = CookPlan(buffer_min=buffer, sear_min=sear_min)
    eng = CookEngine(ROAST, plan)
    for m, phase in STEPS:
        if not sear_min and phase in (Phase.SEAR_PREHEAT, Phase.SEAR):
            continue
        eng.add_event(PhaseEvent(T0 + timedelta(minutes=m), phase, oven_setpoint_f=200 if not m else None))
        if phase == Phase.LOW_ROAST:
            continue
        now = T0 + timedelta(minutes=m + 2)
        plan.dinner_time = None
        p = eng.predict(now)
        assert p.minutes_vs_target is None and p.status == Status.ON_TRACK
        for early, status in ((36, Status.AHEAD), (15, Status.AHEAD), (9, Status.ON_TRACK), (0, Status.ON_TRACK),
                              (-9, Status.ON_TRACK), (-15, Status.BEHIND)):
            plan.dinner_time = p.dinner_ready_time + timedelta(minutes=early)
            q = eng.predict(now)
            assert (q.minutes_vs_target, q.status) == (early, status), (phase, early)
            assert "buffer" not in format_prediction(q, eng, now)


def test_the_buffer_counts_until_the_pull():
    cen, _ = _truth_curve()
    for buffer in (0, 20):
        eng = _engine(dinner_h=7)
        eng.plan.buffer_min = buffer
        for m in range(0, 121, 10):
            eng.add_reading(Reading(T0 + timedelta(minutes=m), "m1", ProbeRole.MEAT, float(cen[m]), "manual"))
        now = T0 + timedelta(minutes=120)
        p = eng.predict(now)
        early = (eng.plan.dinner_time - p.dinner_ready_time).total_seconds() / 60
        assert p.minutes_vs_target == pytest.approx(early - buffer, abs=0.1)
        text = format_prediction(p, eng, now)
        assert "min vs target" in text and ("incl. 20 min buffer" in text) == (buffer == 20)


def test_a_maybe_late_or_early_cook_still_waits_to_settle():
    _, p = _early_cook(dinner_h=3.0)
    into = lambda t: (t - T0).total_seconds() / 3600 + (planner.post_pull_minutes(CookPlan()) + CookPlan().buffer_min) / 60
    # the middle of the forecast 20+ min late, but not its early end; then a cook far ahead
    maybe = into(p.pull_time_lo + (p.pull_time - p.pull_time_lo) * 0.05)
    for dinner_h in (maybe, 14.0):
        _, q = _early_cook(dinner_h=dinner_h)
        assert abs(q.minutes_vs_target) > 20
        assert q.status == Status.INSUFFICIENT_DATA and q.recommendation is None
        assert any("Oven advice starts when" in n for n in q.notes)


def test_settling_waits_for_the_coolest_probe():
    cen, _ = _truth_curve()
    eng = _engine()
    for m in range(0, 61, 10):
        for pid, f in (("m1", cen[m]), ("m2", cen[m] + m * 0.5)):
            eng.add_reading(Reading(T0 + timedelta(minutes=m), pid, ProbeRole.MEAT, float(f), "manual"))
    settle = 40 + 0.2 * 78
    assert cen[60] < settle - 3 and cen[60] + 30 > settle + 3
    assert eng.predict(T0 + timedelta(minutes=60)).recommendation is None


@pytest.mark.parametrize("current, late", [(325, True), (250, True), (150, False)])
def test_advice_never_goes_the_wrong_way_outside_the_plan_limits(current, late):
    """The oven can be set above the plan's max (or below its min): a late cook must not be told to lower it."""
    plan = CookPlan(dinner_time=T0 + timedelta(hours=8), oven_min_f=170, oven_max_f=250)
    pull = planner.target_pull_time(plan) + timedelta(minutes=60 if late else -60)
    out = lambda sp: planner.SetpointOutcome(sp, pull + timedelta(minutes=current - sp), 0.5)
    r = planner.recommend(plan, T0, current, pull, 200.0, out, None, True)
    assert r.oven_setpoint_f == current and r.action.startswith("Keep")
    assert ("already as hot as the plan allows" in r.reason) == late


def test_status_classification():
    assert planner.classify(None, 100, False) == Status.INSUFFICIENT_DATA
    assert planner.classify(3, 100, True) == Status.ON_TRACK
    assert planner.classify(40, 100, True) == Status.AHEAD
    assert planner.classify(-40, 100, True) == Status.BEHIND


def test_setup_range_is_narrower_and_counts_on_oven_advice():
    plan = plan_for("prime-rib-cold-start")

    def widths(oven, roast=ROAST, plan=plan):
        q = planner.prior_cook_minutes(roast, plan, oven)
        out = [q[2] - q[0]]
        for steered in (False, True):
            lo, hi = planner.setup_range_minutes(roast, plan, oven, q, steered)
            assert lo <= q[1] <= hi
            out.append(hi - lo)
        return out
    cautious, alone, steered = widths(250.0)
    assert steered < alone < 0.7 * cautious
    # no advice to count on: the oven can move less than `recommend` ever advises, or too little time is left
    for limits in ((250.0, 250.0), (245.0, 255.0)):
        _, alone, stuck = widths(250.0, plan=replace(plan, oven_min_f=limits[0], oven_max_f=limits[1]))
        assert stuck == alone
    _, alone, short = widths(450.0, CHICKEN, plan_for("roast-chicken"))    # as hot as the plan allows
    assert short == alone
    # no logged bird, so chicken keeps the cautious range
    cautious, alone, _ = widths(425.0, CHICKEN, plan_for("roast-chicken"))
    assert alone == pytest.approx(cautious)
    assert not Cut("new", "new cut").timing_checked       # a new cut has to opt in


def test_range_before_the_roast_is_in_counts_on_advice_only_while_there_is_time():
    def predict(hours):
        plan = plan_for("prime-rib-cold-start", dinner_time=T0 + timedelta(hours=hours) if hours else None)
        p = CookEngine(ROAST, plan).predict(T0)
        return (p.pull_time_hi - p.pull_time_lo).total_seconds() / 60, p
    no_dinner, p = predict(None)
    assert "oven advice" not in p.notes[0]
    early, p = predict(8)
    assert early < no_dinner and "if you follow the oven advice" in p.notes[0]
    assert "allowing" in p.recommendation.reason
    late, p = predict(3)                                  # past the put-in time
    assert "Running late" in p.recommendation.action
    assert late == no_dinner and "oven advice" not in p.notes[0]


def test_cli_plan_shows_the_same_range_as_the_setup_page(tmp_path, capsys):
    plan = plan_for("prime-rib-cold-start", dinner_time=T0 + timedelta(hours=8))
    st = CookStore(tmp_path)
    Session(st, st.create(ROAST, plan, T0, ""), CookEngine(ROAST, plan)).show_plan(T0)
    out = capsys.readouterr().out
    q = planner.prior_cook_minutes(ROAST, plan, 250.0)
    lo, hi = planner.setup_range_minutes(ROAST, plan, 250.0, q, True)
    assert f"250 F: {fmt_hm(q[1])} (80%: {fmt_hm(lo)}-{fmt_hm(hi)})" in out
    assert "assume you follow the oven advice" in out


@pytest.mark.scenario(163)
def test_precook_put_in_time_and_oven_for_start():
    plan = CookPlan(dinner_time=T0 + timedelta(hours=8))
    pi = planner.put_in_time(ROAST, plan, 200)
    assert pi["put_in_at"] < pi["target_pull"]
    assert 150 < pi["cook_min_p50"] < 330
    late = planner.oven_for_start(ROAST, plan, pi["put_in_at"] + timedelta(minutes=90))
    assert late["oven_f"] > 200


LATE_START_CASES = {
    "preheated": (ROAST, dict(cold_start=False)),
    "cold start": (ROAST, dict()),
    "serving temperature": (ROAST, dict(serve_temp_f=130.0)),
    "buffer": (ROAST, dict(buffer_min=20.0)),
    "odd set point": (ROAST, dict(low_oven_f=252.0)),
    "already hottest": (ROAST, dict(low_oven_f=300.0, oven_max_f=300.0)),
}


@pytest.mark.scenario(163)
@pytest.mark.parametrize("case", LATE_START_CASES)
def test_past_the_put_in_time_the_oven_goes_up_only_when_the_median_misses_dinner(case):
    """#199: a cook past the cautious put-in time was told "Running late", and to use a cooler oven than planned."""
    roast, kw = LATE_START_CASES[case]
    plan = plan_for("prime-rib-cold-start", dinner_time=T0 + timedelta(hours=8), **kw)
    planned, put = plan.low_oven_f, planner.put_in_time(roast, plan)["put_in_at"]
    ovens, said = [], set()
    for minutes in range(1, 122, 8):
        p = CookEngine(roast, plan).predict(put + timedelta(minutes=minutes))
        rec, makes_dinner = p.recommendation, p.dinner_ready_time <= plan.dinner_time
        ovens.append(rec.oven_setpoint_f)
        late = "Running late" in rec.action
        said.add(late)
        assert late != makes_dinner, rec.action
        if makes_dinner:
            assert rec.oven_setpoint_f == planned and "still makes dinner" in rec.reason and not rec.gray_band_note
            assert ("cold oven" in rec.action) == plan.cold_start
        elif rec.oven_setpoint_f == planned:             # no hotter oven to offer
            assert planned == plan.oven_max_f and "cannot fully make up" in rec.action
        else:
            assert planned < rec.oven_setpoint_f <= plan.oven_max_f and rec.gray_band_note
    assert said == {False, True}
    assert ovens == sorted(ovens)                         # never back down as time passes
    assert ovens[-1] == plan.oven_max_f and "cannot fully make up" in rec.action


@pytest.mark.scenario(163)
def test_oven_for_a_late_start_is_the_coolest_that_makes_dinner():
    plan = plan_for("prime-rib-cold-start", dinner_time=T0 + timedelta(hours=8))
    latest = planner.oven_for_start(ROAST, plan, T0)["latest_start"]
    on_time = planner.oven_for_start(ROAST, plan, latest - timedelta(minutes=1))
    assert (on_time["oven_f"], on_time["late"], on_time["feasible"]) == (250.0, False, True)
    # no leap in the first late minute: before #199 it planned for a slow roast and asked for close to the hottest
    just = planner.oven_for_start(ROAST, plan, latest + timedelta(minutes=1))
    assert (just["oven_f"], just["late"], just["feasible"]) == (255.0, True, True)
    late = planner.oven_for_start(ROAST, plan, latest + timedelta(minutes=25))
    assert late["feasible"] and 255 < late["oven_f"] < plan.oven_max_f
    cooler = planner.prior_cook_minutes(ROAST, plan, late["oven_f"] - 5)[1]
    assert late["cook_min_p50"] <= late["available_min"] < cooler


def test_a_probe_in_room_air_does_not_make_a_late_start_look_on_time():
    plan = plan_for("prime-rib-cold-start", dinner_time=T0 + timedelta(hours=8))
    latest = planner.oven_for_start(ROAST, plan, T0)["latest_start"]

    def action(now, reading_f):
        eng = CookEngine(ROAST, plan)
        eng.add_reading(Reading(now, "manual-meat-1", ProbeRole.MEAT, reading_f, "manual"))
        rec = eng.predict(now).recommendation
        # said only when a warmer reading is left out, because the forecast shown does count it
        assert ("counting from the planned 40 F start" in rec.reason) == (reading_f > 40)
        return rec.action
    assert "Running late" in action(latest + timedelta(minutes=5), 70.0)
    assert "Running late" not in action(latest - timedelta(minutes=2), 40.0)
    assert "Running late" in action(latest - timedelta(minutes=2), 32.0)      # colder than planned: slower
    assert "Running late" not in action(latest - timedelta(minutes=2), 70.0)


def test_a_late_start_that_uses_the_buffer_says_how_much():
    plan = plan_for("prime-rib-cold-start", dinner_time=T0 + timedelta(hours=8), buffer_min=20.0)
    latest = planner.oven_for_start(ROAST, plan, T0)["latest_start"]

    def reason(before_latest):
        return CookEngine(ROAST, plan).predict(latest - timedelta(minutes=before_latest)).recommendation.reason
    assert "uses 15 min of your 20 min buffer" in reason(5)
    assert "buffer" not in reason(25)
    assert "buffer" not in reason(-5)                     # late: dinner itself is missed


@pytest.mark.parametrize("buffer_min", [0.0, 10.0])
def test_a_late_start_minute_by_minute_goes_calm_then_no_margin_then_late(buffer_min):
    """The calm text a minute before the latest start hid that dinner was by then about a coin flip."""
    plan = plan_for("prime-rib-cold-start", dinner_time=T0 + timedelta(hours=8), buffer_min=buffer_min)
    latest = planner.oven_for_start(ROAST, plan, T0)["latest_start"].replace(second=0, microsecond=0)
    seen = []
    for minutes in range(-20, 6):                         # the latest start is inside minute 0
        p = CookEngine(ROAST, plan).predict(latest + timedelta(minutes=minutes))
        rec = p.recommendation
        late, no_margin = "Running late" in rec.action, "almost no margin left" in rec.action
        assert late == (minutes > 0) == (p.dinner_ready_time > plan.dinner_time)
        assert no_margin == ("About an even chance dinner is late if the oven stays at 250 F. " in rec.reason)
        assert not (late and no_margin)
        assert rec.oven_setpoint_f == 250 or late
        seen.append("late" if late else "no margin" if no_margin else "calm")
    assert seen == sorted(seen, key=["calm", "no margin", "late"].index)
    assert 5 <= seen.count("no margin") <= 12 and "calm" in seen


@pytest.mark.parametrize("roast, profile", [
    (ROAST, "prime-rib-cold-start"), (ROAST, "prime-rib-preheated"),
    (Roast(4.5, 8, 17, bone_in=False, start_temp_f=38, cut="chicken"), "roast-chicken"),
    (Roast(2.5, 10, 12, bone_in=False, start_temp_f=38, cut="tri_tip"), "tri-tip"),
    (Roast(4.2, 10, 12.5, bone_in=False, start_temp_f=38, cut="pork_loin"), "pork-loin")])
def test_no_margin_is_about_an_even_chance_of_a_late_dinner(roast, profile):
    plan = plan_for(profile, dinner_time=T0 + timedelta(hours=8))
    latest = planner.oven_for_start(roast, plan, T0)["latest_start"]
    margin = next(m / 2 for m in range(1, 80)
                  if not planner.oven_for_start(roast, plan, latest - timedelta(minutes=m / 2))["no_margin"])
    p50 = planner.prior_cook_minutes(roast, plan, plan.low_oven_f)[1]
    for share in (1.0, planner.SETUP_SD_SHARE if planner.timing_checked(roast.cut) else 1.0):
        # other roasts, and more of them, than the advice is worked out from
        _, t, z = planner._prior_draws(roast, plan, plan.low_oven_f, None, 400, 99, share)
        minutes = t + z * planner.structural_sd_min(float(np.median(t)))
        assert 0.35 <= float((minutes > p50 + margin).mean()) <= 0.55


def test_no_margin_says_so_when_the_plan_has_no_hotter_oven():
    for oven_max_f, said in ((250.0, True), (300.0, False)):
        plan = plan_for("prime-rib-cold-start", dinner_time=T0 + timedelta(hours=8), oven_max_f=oven_max_f)
        latest = planner.oven_for_start(ROAST, plan, T0)["latest_start"]
        rec = CookEngine(ROAST, plan).predict(latest - timedelta(minutes=1)).recommendation
        assert "almost no margin left" in rec.action
        assert ("no hotter oven to catch up with" in rec.reason) == said


@pytest.mark.parametrize("cold_start", [True, False])
def test_a_cooler_oven_never_has_a_shorter_median(cold_start):
    """oven_for_start halves the range of ovens, which is only right if this holds."""
    plan = plan_for("prime-rib-cold-start", cold_start=cold_start)
    medians = [planner.prior_cook_minutes(ROAST, plan, float(s))[1] for s in range(200, 455, 5)]
    assert medians == sorted(medians, reverse=True)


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


def test_default_profile_plan():
    p = plan_for()
    assert (p.cold_start, p.low_oven_f, p.oven_min_f, p.oven_max_f, p.sear_oven_f, p.sear_min, p.pull_temp_f) == \
        (True, 250.0, 200.0, 300.0, 550.0, 10.0, 118.0)
    assert p.rest_uncovered is True and p.profile == DEFAULT_PROFILE.id
    assert CookPlan().cold_start is False and CookPlan().low_oven_f == 200.0  # contract defaults unchanged


# ---------------------------------------------------------------- cook profiles

@pytest.mark.parametrize("profile", PROFILES, ids=lambda p: p.id)
def test_only_short_cooks_start_with_a_buffer(profile):   # #243
    assert plan_for(profile.id).buffer_min == (10 if profile.cut in ("chicken", "tri_tip") else 0)


def test_profiles_differ_the_way_they_say():
    def minutes(pid):
        plan = plan_for(pid)
        return planner.prior_cook_minutes(ROAST, plan, plan.low_oven_f)[1]
    standard = minutes(None)
    assert minutes("prime-rib-rare") < standard < minutes("prime-rib-medium")
    assert minutes("prime-rib-preheated") > standard
    slow = plan_for("prime-rib-preheated")
    assert not slow.cold_start and not slow.rest_uncovered


@pytest.mark.parametrize("profile", PROFILES, ids=lambda p: p.id)
def test_profile_look_exists(profile):
    # an unknown visual silently shows the rib roast
    root = Path(__file__).resolve().parents[1]
    looks = (root / "web/js/looks.js").read_text(encoding="utf-8")
    m = re.search(rf"^  {profile.visual}: {{\s*glbUrl: '/assets/([\w.]+)'", looks, re.M)
    assert m and (root / "assets" / m.group(1)).is_file(), profile.visual


@pytest.mark.parametrize("profile", PROFILES, ids=lambda p: p.id)
def test_profile_is_valid(profile):
    assert [p.id for p in PROFILES].count(profile.id) == 1
    assert profile.cut in CUTS
    assert profile.oven_min_f <= profile.low_oven_f <= profile.oven_max_f
    assert profile.pull_temp_f in [t for t, _ in profile.pull_options]
    # a shared list must not recommend a temperature other than the one this profile selects (#34)
    assert all(t == profile.pull_temp_f for t, label in profile.pull_options if "recommended" in label)
    plan = plan_for(profile.id, pull_temp_f=121.0, rest_uncovered=not profile.rest_uncovered)
    assert (plan.profile, plan.pull_temp_f, plan.low_oven_f) == (profile.id, 121.0, profile.low_oven_f)
    assert plan.rest_uncovered is not profile.rest_uncovered


def test_unknown_profile_rejected():
    with pytest.raises(ValueError, match="unknown profile"):
        plan_for("no-such-profile")


@pytest.mark.parametrize("cold, uncovered", [(False, True), (True, False), (True, True), (False, False)])
def test_rest_style_independent_of_cold_start(tmp_path, cold, uncovered):
    plan = CookPlan(cold_start=cold, rest_uncovered=uncovered)
    st = CookStore(tmp_path)
    s = Session(st, st.create(ROAST, plan, T0, ""), CookEngine(ROAST, plan))
    s.add_event(Phase.LOW_ROAST, T0, 200)
    s.add_reading("m", 40, T0)
    s.add_reading("m", 70, T0 + timedelta(minutes=100))
    notes = s.eng.predict(T0 + timedelta(minutes=100)).notes
    carryover = next(n for n in notes if "carryover" in n)
    assert ("uncovered rest" in carryover) is uncovered
    pull = T0 + timedelta(hours=4)
    advice = " ".join(s.core.phase_change(Phase.REST, pull))
    assert ("UNCOVERED" in advice, "Tent loosely" in advice) == (uncovered, not uncovered)
    notes = s.eng.predict(pull + timedelta(minutes=1)).notes
    assert any("Rest uncovered" in n for n in notes) is uncovered


def test_old_plan_rest_style_follows_cold_start():
    assert plan_from_dict({"cold_start": True}).rest_uncovered is True
    assert plan_from_dict({"cold_start": False}).rest_uncovered is False
    assert plan_from_dict({}).rest_uncovered is False
    assert plan_from_dict({"cold_start": True, "rest_uncovered": False}).rest_uncovered is False
    assert plan_from_dict({"cold_start": False, "rest_uncovered": True}).rest_uncovered is True


def _new_cook(tmp_path, monkeypatch, *answers):
    """Run create_interactive on (prompt start, answer) pairs; every prompt must be expected."""
    script = iter(answers)

    def fake_input(prompt):
        expected, answer = next(script)
        assert prompt.strip().startswith(expected)
        return answer
    monkeypatch.setattr("builtins.input", fake_input)
    s = create_interactive(CookStore(tmp_path))
    assert next(script, None) is None
    roast, plan, _, _ = s.store.load(s.cid)
    return roast, plan


def test_new_cook_defaults(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("roastcmd.cli.PROFILES", (DEFAULT_PROFILE,))
    roast, plan = _new_cook(
        tmp_path, monkeypatch, ("Weight", "9.2"), ("Number of ribs", ""), ("Length", "8"), ("Girth", "22"),
        ("Bone-in", ""), ("Core temp", ""), ("Pull temp", ""), ("Cold oven", ""), ("Low-oven", ""),
        ("Dinner", ""), ("Convection", ""), ("Rest uncovered", ""), ("Rest 30 min", ""), ("Label", ""))
    assert plan == plan_for()
    assert roast == Roast(9.2, 8, 22, bone_in=True, ribs=4, start_temp_f=38, cut="prime_rib")
    out = capsys.readouterr().out
    assert DEFAULT_PROFILE.name in out and "4 ribs" in out


def test_new_cook_changed_values(tmp_path, monkeypatch):
    monkeypatch.setattr("roastcmd.cli.PROFILES", (DEFAULT_PROFILE,))
    roast, plan = _new_cook(
        tmp_path, monkeypatch, ("Weight", "9"), ("Number of ribs", "3"), ("Length", "8"), ("Girth", "22"),
        ("Bone-in", "n"), ("Core temp", "41"), ("Pull temp", "125"), ("Cold oven", "n"), ("Low-oven", "225"),
        ("Dinner", ""), ("Convection", "y"), ("Rest uncovered", "n"), ("Rest 30 min", "n"), ("Rest (min)", "40"),
        ("Sear preheat", ""), ("Sear (min)", "7"), ("Buffer", ""), ("Label", ""))
    assert plan == plan_for(pull_temp_f=125, cold_start=False, low_oven_f=225, convection=True,
                            rest_uncovered=False, rest_min=40, sear_min=7)
    assert roast == Roast(9, 8, 22, bone_in=False, ribs=3, start_temp_f=41)


def test_new_cook_second_profile_without_ribs(tmp_path, monkeypatch, capsys):
    tender = replace(DEFAULT_PROFILE, id="test-tenderloin", name="Test tenderloin", cut="tenderloin",
                     bone_in=False, pull_temp_f=120.0, low_oven_f=225.0, cold_start=False,
                     rest_uncovered=False, convection=True)
    monkeypatch.setitem(CUTS, "tenderloin", Cut("tenderloin", "beef tenderloin"))
    monkeypatch.setitem(profiles._BY_ID, tender.id, tender)
    monkeypatch.setattr("roastcmd.cli.PROFILES", (DEFAULT_PROFILE, tender))
    roast, plan = _new_cook(
        tmp_path, monkeypatch, ("Profile [1]", "x"), ("Profile [1]", "0"), ("Profile [1]", "3"), ("Profile [1]", "2"),
        ("Weight", "5"), ("Length", "12"), ("Girth", "13"), ("Core temp", ""), ("Pull temp (F) [120.0]", ""),
        ("Cold oven start? (y/n) [n]", ""), ("Low-oven set point (F) [225.0]", ""), ("Dinner", ""),
        ("Convection fan on? (y/n) [y]", ""), ("Rest uncovered (no foil)? (y/n) [n]", ""), ("Rest 30 min", ""),
        ("Label", ""))
    assert plan == plan_for(tender.id)
    assert (roast.cut, roast.ribs, roast.bone_in) == ("tenderloin", None, False)
    out = capsys.readouterr().out
    assert "Profile: Test tenderloin" in out and " ribs" not in out


# ---------------------------------------------------------------- top loin (boneless, flat)

TOP_LOIN = Roast(4.79, 7.5, 18.5, bone_in=False, start_temp_f=38, cut="top_loin")


def test_top_loin_published_time_is_in_range():
    # published: a 4 lb strip roast takes 2 to 2.5 h at 225 F to a medium-rare pull. The estimate is on
    # the early side of that (p50 is under 2 h), which is one reason the profile is experimental.
    p10, _, p90 = planner.prior_cook_minutes(replace(TOP_LOIN, weight_lb=4.0, length_in=6.5), plan_for("top-loin-low-slow"), 225)
    assert p10 < 120 < p90


def test_top_loin_is_experimental_and_not_changed_by_default():
    p = profiles.get_profile("top-loin-low-slow")
    assert p.description.startswith("Experimental")
    info = profiles.display_info(TOP_LOIN, plan_for(p.id))
    assert (info["name"], info["cut_name"], info["safe_temp_f"]) == (p.name, "top loin roast", None)


def test_top_loin_advice_has_no_rib_or_poultry_text():
    eng = CookEngine(TOP_LOIN, plan_for("top-loin-low-slow"))
    eng.add_event(PhaseEvent(T0, Phase.LOW_ROAST, oven_setpoint_f=200))
    for m, f in ((0, 38), (60, 70), (90, 92)):
        eng.add_reading(Reading(T0 + timedelta(minutes=m), "m", ProbeRole.MEAT, f, "manual"))
    notes = eng.predict(T0 + timedelta(minutes=90)).notes
    eng.add_event(PhaseEvent(T0 + timedelta(minutes=140), Phase.REST))
    notes += eng.predict(T0 + timedelta(minutes=141)).notes
    text = " ".join(notes).lower()
    assert "sear ~5 min" in text
    assert not any(w in text for w in ("rib", "bone", "breast", "thigh", "not safe"))


def test_new_top_loin_cook_does_not_ask_about_ribs(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("roastcmd.cli.PROFILES", (profiles.get_profile("top-loin-low-slow"),))
    roast, plan = _new_cook(
        tmp_path, monkeypatch, ("Weight", "4.79"), ("Length", "7.5"), ("Girth", "18.5"), ("Core temp", ""),
        ("Pull temp", ""), ("Cold oven", ""), ("Low-oven", ""), ("Dinner", ""), ("Convection", ""),
        ("Rest uncovered", ""), ("Rest 20 min", ""), ("Label", ""))
    assert plan == plan_for("top-loin-low-slow") and roast == TOP_LOIN
    assert "half the height" in capsys.readouterr().out


# ---------------------------------------------------------------- roast chicken (no sear, safe temperature)

CHICKEN = Roast(4.5, 8.0, 17.0, bone_in=False, start_temp_f=38, cut="chicken")


def _chicken(**changes):
    eng = CookEngine(CHICKEN, plan_for("roast-chicken", **changes))
    eng.add_event(PhaseEvent(T0, Phase.LOW_ROAST, oven_setpoint_f=425))
    return eng


@pytest.mark.parametrize("profile_id, simulated_min", [
    ("prime-rib-cold-start", 173), ("prime-rib-preheated", 216), ("top-loin-low-slow", 153),
    ("pork-rib-roast", 171), ("pork-loin", 134)])
def test_first_forecast_is_near_the_simulated_time(profile_id, simulated_min):
    # the table in profiles.py. With the old surface heat of 14 each one was 11-20% early, as the real cooks were (#83).
    plan = plan_for(profile_id)
    cut = CUTS[get_profile(profile_id).cut]
    roast = Roast(*cut.example, bone_in=False, start_temp_f=38, cut=cut.id)
    _, p50, _ = planner.prior_cook_minutes(roast, plan, plan.low_oven_f)
    assert p50 == pytest.approx(simulated_min, rel=0.10)


def test_uncovered_rest_rise_is_closer_to_the_logged_tri_tips():
    # 2026-12-22: 231 F air for 42 min, then 306 F, out at 78 min. They rose 7.4 and 7.7 F. The model
    # gives 10.8 here, still too much, and gave 12.4 with the old rest value.
    p = replace(default_params(Roast(3.0, 13, 13, bone_in=False, cut="tri_tip")), h=7.0)
    at_pull = simulate(p, f2c(45.0), f2c(np.r_[np.full(42, 231.0), np.full(36, 306.0)]))[-1]
    assert 6 < planner.rest_rise_f(p, at_pull, 0.0, 15, uncovered=True).max() < 11.5


def test_chicken_keeps_its_own_surface_heat():
    assert default_params(CHICKEN).h == 14.0 and default_params(replace(CHICKEN, cut="prime_rib")).h == 10.0
    assert default_params(CHICKEN, convection=True).h == default_params(ROAST, convection=True).h


def test_chicken_cook_time_is_realistic():
    plan = plan_for("roast-chicken")
    _, p50, _ = planner.prior_cook_minutes(CHICKEN, plan, 425.0)
    assert 60 < p50 < 95     # typical for 4.5 lb at 425 F


@pytest.mark.scenario(169)
def test_no_sear_goes_from_rest_to_dinner():
    eng = _chicken(dinner_time=T0 + timedelta(hours=2))
    assert planner.post_pull_minutes(eng.plan) == 15
    assert planner.target_pull_time(eng.plan) == T0 + timedelta(minutes=120 - 15 - 10)
    pull = T0 + timedelta(minutes=80)
    eng.add_event(PhaseEvent(pull, Phase.REST))
    assert eng.post_pull_times(pull, pull) == (None, None, pull + timedelta(minutes=15))
    p = eng.predict(pull + timedelta(minutes=5))
    assert p.dinner_ready_time == pull + timedelta(minutes=15)
    assert "sear" not in " ".join(p.notes).lower()
    late = pull + timedelta(minutes=40)     # not served yet: ready now, not in the past
    assert eng.predict(late).dinner_ready_time == late


def test_chicken_low_roast_advice_has_no_beef_or_sear_text():
    for dinner_min in (70, 100, 300):
        eng = _chicken(dinner_time=T0 + timedelta(minutes=dinner_min))
        for m, f in ((0, 38), (15, 50), (30, 80), (45, 112)):
            eng.add_reading(Reading(T0 + timedelta(minutes=m), "m", ProbeRole.MEAT, f, "manual"))
        p = eng.predict(T0 + timedelta(minutes=45))
        text = " ".join([p.recommendation.action, p.recommendation.reason, p.recommendation.gray_band_note, *p.notes])
        assert "sear" not in text and "gray" not in text and "60-90" not in text
        assert "+5 F" in text and p.fitted_params["carryover_f"] == 5


@pytest.mark.parametrize("pull_f, warned", [(150, True), (159, True), (160, False), (165, False)])
def test_chicken_unsafe_pull_temp_is_flagged(pull_f, warned):
    eng = _chicken(pull_temp_f=pull_f)
    eng.add_reading(Reading(T0, "m", ProbeRole.MEAT, 38, "manual"))
    assert any("NOT SAFE" in n for n in eng.predict(T0 + timedelta(minutes=10)).notes) is warned


@pytest.mark.scenario(169)
def test_chicken_rest_waits_for_165_on_the_coolest_probe():
    eng = _chicken()
    pull = T0 + timedelta(minutes=80)
    eng.add_event(PhaseEvent(pull, Phase.REST))

    def note(minutes):
        return next(n for n in eng.predict(pull + timedelta(minutes=minutes)).notes if "165" in n)
    assert note(1).startswith("NOT SAFE YET: no reading")
    eng.add_reading(Reading(pull + timedelta(minutes=5), "m1", ProbeRole.MEAT, 168, "manual"))
    eng.add_reading(Reading(pull + timedelta(minutes=5), "m2", ProbeRole.MEAT, 162, "manual"))
    assert note(6).startswith("NOT SAFE YET: peak so far 162")
    eng.add_reading(Reading(pull + timedelta(minutes=12), "m2", ProbeRole.MEAT, 165.2, "manual"))
    assert note(13) == "Reached 165 F at all 2 meat probes."


def test_chicken_with_one_probe_is_told_to_check_the_thigh():
    eng = _chicken()
    pull = T0 + timedelta(minutes=80)
    eng.add_event(PhaseEvent(pull, Phase.REST))
    eng.add_reading(Reading(pull + timedelta(minutes=5), "m1", ProbeRole.MEAT, 168, "manual"))
    assert any("Reached 165" in n and "Check the thigh" in n for n in eng.predict(pull + timedelta(minutes=6)).notes)


def test_chicken_has_no_expected_peak():
    # the model's rise is several times the real one for a bird: a peak from it would look safe
    eng = _chicken()
    for m, f in ((0, 38), (15, 50), (30, 80), (45, 112), (60, 140), (75, 158)):
        eng.add_reading(Reading(T0 + timedelta(minutes=m), "m1", ProbeRole.MEAT, f, "manual"))
    assert _peak(eng, 75) is None
    eng.add_event(PhaseEvent(T0 + timedelta(minutes=77), Phase.REST))
    eng.add_reading(Reading(T0 + timedelta(minutes=80), "m1", ProbeRole.MEAT, 161, "manual"))
    assert _peak(eng, 81) is None
    eng.add_reading(Reading(T0 + timedelta(minutes=90), "m1", ProbeRole.MEAT, 166, "manual"))   # rising in the rest
    assert _peak(eng, 91) is None


def test_chicken_profile_is_experimental_and_not_changed_by_default():
    plan = plan_for("roast-chicken")
    assert display_info(CHICKEN, plan)["name"] == "Roast chicken"
    plan.pull_temp_f = 150
    assert display_info(CHICKEN, plan)["name"] == "Roast chicken (changed)"
    assert "Experimental" in get_profile("roast-chicken").description


def test_chicken_thigh_probe_is_not_called_off_center():
    eng = _chicken()
    for m, breast, thigh in ((0, 38, 38), (20, 62, 55), (40, 112, 96)):
        eng.add_reading(Reading(T0 + timedelta(minutes=m), "breast", ProbeRole.MEAT, breast, "manual"))
        eng.add_reading(Reading(T0 + timedelta(minutes=m), "thigh", ProbeRole.MEAT, thigh, "manual"))
    notes = " ".join(eng.predict(T0 + timedelta(minutes=40)).notes)
    assert "thigh is the slower spot" in notes and "re-seat" not in notes and "off-center" not in notes
    eng.add_reading(Reading(T0 + timedelta(minutes=60), "breast", ProbeRole.MEAT, 163, "manual"))
    eng.add_reading(Reading(T0 + timedelta(minutes=60), "thigh", ProbeRole.MEAT, 155, "manual"))
    assert not any("PULL NOW" in n for n in eng.predict(T0 + timedelta(minutes=60)).notes)


def test_chicken_phase_commands(tmp_path):
    eng = _chicken()
    st = CookStore(tmp_path)
    s = Session(st, st.create(CHICKEN, eng.plan, T0, ""), eng)
    advice = " ".join(s.core.phase_change(Phase.REST, T0 + timedelta(minutes=80)))
    assert "165 F" in advice and "sear" not in advice
    for ph in (Phase.SEAR_PREHEAT, Phase.SEAR):
        with pytest.raises(ValueError, match="no sear"):
            s.core.phase_change(ph, T0 + timedelta(minutes=85))
    s.core.phase_change(Phase.DONE, T0 + timedelta(minutes=95))


def test_new_chicken_cook(tmp_path, monkeypatch, capsys):
    n = [p.id for p in PROFILES].index("roast-chicken") + 1
    roast, plan = _new_cook(
        tmp_path, monkeypatch, ("Profile", str(n)), ("Weight", "4.5"), ("Length", "8"), ("Girth", "17"),
        ("Core temp", ""), ("Pull temp (F) [160.0]", ""), ("Cold oven start? (y/n) [n]", ""),
        ("Oven set point (F) [425.0]", ""), ("Dinner", ""), ("Convection", ""), ("Rest uncovered", ""),
        ("Rest 15 min, no sear", ""), ("Label", ""))
    assert plan == plan_for("roast-chicken") and roast == CHICKEN
    out = capsys.readouterr().out
    assert "breast" in out and "no sear" in out


# ---------------------------------------------------------------- pork rib roast (bones, safe temperature and a sear)

PORK = Roast(5.0, 8.0, 15.5, bone_in=True, start_temp_f=38, cut="pork_rib_roast")


def _pork(**changes):
    eng = CookEngine(PORK, plan_for("pork-rib-roast", **changes))
    eng.add_event(PhaseEvent(T0, Phase.LOW_ROAST, oven_setpoint_f=250))
    return eng


def test_pork_rib_roast_published_times_are_in_range():
    # all at 250 F: Wyse Guide, 3-3.5 lb to 140 F, 2-3 h; America's Test Kitchen 7613, 5 lb to 145 F, 3-4 h.
    # The estimate is on the early side of the second.
    plan = plan_for("pork-rib-roast")
    _, p50, _ = planner.prior_cook_minutes(replace(PORK, weight_lb=3.25, length_in=5.5, girth_in=15), plan, 250)
    assert 120 < p50 < 180
    _, p50, p90 = planner.prior_cook_minutes(PORK, replace(plan, pull_temp_f=145), 250)
    assert 165 < p50 < 240 and p90 > 210


def test_pork_rib_roast_is_experimental_and_not_changed_by_default():
    p = get_profile("pork-rib-roast")
    assert p.description.startswith("Experimental")
    info = display_info(PORK, plan_for(p.id))
    assert (info["name"], info["cut_name"]) == (p.name, "bone-in pork rib roast")
    assert (info["safe_temp_f"], info["safe_spot"]) == (145, "the thickest part")


@pytest.mark.scenario(174)
def test_every_pork_pull_option_reaches_the_safe_temperature():
    cut, temps = CUTS["pork_rib_roast"], [t for t, _ in get_profile("pork-rib-roast").pull_options]
    assert min(temps) + cut.carryover_f >= cut.safe_temp_f and max(temps) >= cut.safe_temp_f


@pytest.mark.parametrize("pull_f, warned", [(135, True), (140, False), (145, False)])
def test_pork_unsafe_pull_temp_is_flagged(pull_f, warned):
    eng = _pork(pull_temp_f=pull_f)
    eng.add_reading(Reading(T0, "m", ProbeRole.MEAT, 38, "manual"))
    assert any("NOT SAFE" in n for n in eng.predict(T0 + timedelta(minutes=10)).notes) is warned


def test_pork_advice_has_no_poultry_or_gray_band_text():
    for dinner_min in (120, 600):     # late and early, so that the oven advice changes the set point
        eng = _pork(dinner_time=T0 + timedelta(minutes=dinner_min))
        for m, f in ((0, 38), (30, 46), (60, 66), (90, 90)):
            eng.add_reading(Reading(T0 + timedelta(minutes=m), "m", ProbeRole.MEAT, f, "manual"))
        p = eng.predict(T0 + timedelta(minutes=90))
        assert p.recommendation.oven_setpoint_f != 250
        text = " ".join([p.recommendation.action, p.recommendation.reason, p.recommendation.gray_band_note, *p.notes]).lower()
        assert not any(w in text for w in ("gray", "breast", "thigh"))
        assert p.fitted_params["carryover_f"] == 5 and p.fitted_params["peak_temp_f"] is None


@pytest.mark.scenario(167, 174)
def test_pork_rest_waits_for_145_then_sears():
    eng = _pork()
    pull = T0 + timedelta(minutes=170)
    eng.add_event(PhaseEvent(pull, Phase.REST))

    def notes(minutes):
        return " ".join(eng.predict(pull + timedelta(minutes=minutes)).notes)
    assert "NOT SAFE YET: no reading" in notes(1) and "Check the thickest part before carving" in notes(1)
    eng.add_reading(Reading(pull + timedelta(minutes=3), "m", ProbeRole.MEAT, 142, "manual"))
    assert "NOT SAFE YET: peak so far 142" in notes(4)
    eng.add_reading(Reading(pull + timedelta(minutes=12), "m", ProbeRole.MEAT, 147, "manual"))
    text = notes(13)
    assert "Reached 145 F at the probe." in text and "NOT SAFE" not in text and "sear ~8 min" in text
    assert not any(w in text for w in ("breast", "thigh"))
    assert eng.predict(pull + timedelta(minutes=13)).dinner_ready_time == pull + timedelta(minutes=38)


# a pork rib roast that tracks the model at 250 F, readings every 10 min, pulled at 140 F
_PORK_CENTER = c2f(simulate(default_params(PORK), f2c(38.0), np.full(600, f2c(250.0)))[:, 0])
_PORK_PULL = int(np.argmax(_PORK_CENTER >= 140.0))


def _pork_pulled(scale=None, upto=12, every=1.0):
    """A pulled pork roast. With `scale`, rest readings every `every` min up to `upto` min that rise
    `scale` times as fast as the model says. Returns (engine, pull, model rise curve)."""
    eng = _pork()
    for m in range(0, _PORK_PULL, 10):
        eng.add_reading(Reading(T0 + timedelta(minutes=m), "m", ProbeRole.MEAT, round(float(_PORK_CENTER[m]), 1), "radio"))
    pull = T0 + timedelta(minutes=_PORK_PULL)
    eng.add_reading(Reading(pull, "m", ProbeRole.MEAT, 140.0, "radio"))
    eng.add_event(PhaseEvent(pull, Phase.REST))
    _, _, rise = eng._rest_model(pull)
    if scale is not None:
        for m in np.arange(every, upto + 1e-9, every):
            y = 140.0 + scale * float(np.interp(m, np.arange(len(rise)), rise))
            eng.add_reading(Reading(pull + timedelta(minutes=float(m)), "m", ProbeRole.MEAT, round(y, 1), "radio"))
    return eng, pull, rise


@pytest.mark.scenario(172)
def test_pork_expected_peak_follows_the_rest_readings():
    # the 2026-12-20 rib roast rose slower than the model at first: the peak should follow the probe
    eng, pull, rise = _pork_pulled(scale=0.7)
    early = eng.predict(pull + timedelta(minutes=3))
    assert early.fitted_params["peak_temp_f"] is None            # rule of thumb until it has rested and risen
    p = eng.predict(pull + timedelta(minutes=12))
    assert p.fitted_params["peak_temp_f"] == pytest.approx(140 + 0.7 * rise.max(), abs=0.6)
    peak_t = (pull + timedelta(minutes=int(np.argmax(rise)))).strftime("%H:%M")
    assert any(n.startswith("Expected peak ~") and peak_t in n for n in p.notes)
    # a predicted peak past 145 never clears the safety warning while the readings are under it
    eng2, pull2, _ = _pork_pulled(scale=0.7, upto=6)
    p2 = eng2.predict(pull2 + timedelta(minutes=6))
    assert p2.fitted_params["peak_temp_f"] > 145
    assert max(r.temp_f for r in eng2.readings if r.t >= pull2) < 145
    assert any(n.startswith("NOT SAFE YET") for n in p2.notes)


def test_pork_expected_peak_waits_for_five_minutes_and_two_degrees():
    eng, pull, _ = _pork_pulled(scale=1.0, upto=4)
    assert eng.predict(pull + timedelta(minutes=4)).fitted_params["peak_temp_f"] is None
    flat, pull, _ = _pork_pulled(scale=0.05, upto=10)            # barely rising: under 2 F
    assert flat.predict(pull + timedelta(minutes=10)).fitted_params["peak_temp_f"] is None


def test_expected_peak_holds_when_the_probe_goes_silent_and_stops_when_it_leaves_the_meat():
    eng, pull, _ = _pork_pulled(scale=0.7, upto=12)
    base = eng.predict(pull + timedelta(minutes=12)).fitted_params["peak_temp_f"]
    assert eng.predict(pull + timedelta(minutes=25)).fitted_params["peak_temp_f"] == base    # 13 min of silence
    eng.add_reading(Reading(pull + timedelta(minutes=26), "m", ProbeRole.MEAT, 80.0, "radio"))
    p = eng.predict(pull + timedelta(minutes=26))
    assert p.fitted_params["peak_temp_f"] is None and not any(n.startswith("Expected peak") for n in p.notes)


def test_expected_peak_scale_is_clamped_and_ignores_the_sear_and_the_future():
    eng, pull, rise = _pork_pulled(scale=1.0, upto=8)
    base = eng.predict(pull + timedelta(minutes=8)).fitted_params["peak_temp_f"]
    assert base == pytest.approx(140 + rise.max(), abs=0.6)
    # readings after `now` (a replay) and from the sear on do not count
    eng.add_reading(Reading(pull + timedelta(minutes=20), "m", ProbeRole.MEAT, 175.0, "radio"))
    assert eng.predict(pull + timedelta(minutes=8)).fitted_params["peak_temp_f"] == base
    eng.add_event(PhaseEvent(pull + timedelta(minutes=9), Phase.SEAR))
    eng.add_reading(Reading(pull + timedelta(minutes=10), "m", ProbeRole.MEAT, 190.0, "radio"))
    p = eng.predict(pull + timedelta(minutes=11))
    assert p.fitted_params["peak_temp_f"] == base and not any(n.startswith("Expected peak") for n in p.notes)
    # one wild reading cannot send it anywhere
    wild, pull, rise = _pork_pulled(scale=1.0, upto=5)
    wild.add_reading(Reading(pull + timedelta(minutes=6), "m", ProbeRole.MEAT, 230.0, "radio"))
    _, predicted, _, live = wild._carryover_peak(pull, pull + timedelta(minutes=6))
    assert live and predicted == pytest.approx(140 + 2.0 * rise.max())   # the scale stops at 2


def test_beef_expected_peak_moves_to_the_rest_readings():
    # without rest readings the beef peak is the model's; a probe rising faster raises it
    e = _pulled(_LOGGED, _PULL)
    model_only = _peak(e, _PULL + 1)
    _, fitted, rise = e._rest_model(T0 + timedelta(minutes=_PULL))
    for m in range(1, 11):
        y = fitted + 1.3 * float(rise[m])
        e.add_reading(Reading(T0 + timedelta(minutes=_PULL + m), "m1", ProbeRole.MEAT, round(y, 1), "radio"))
    assert _peak(e, _PULL + 10) > model_only + 1


def test_rest_rising_keeps_a_done_cook_predicting_until_the_rest_is_over():
    eng, pull, _ = _pork_pulled()
    assert not _pork().rest_rising(T0 + timedelta(minutes=30))            # not pulled
    eng.add_event(PhaseEvent(pull + timedelta(minutes=4), Phase.DONE))
    assert eng.rest_rising(pull + timedelta(minutes=10))
    assert not eng.rest_rising(pull + timedelta(minutes=eng.plan.rest_min + 46))
    seared, pull, _ = _pork_pulled()
    seared.add_event(PhaseEvent(pull + timedelta(minutes=30), Phase.SEAR))
    assert seared.rest_rising(pull + timedelta(minutes=20))
    assert not seared.rest_rising(pull + timedelta(minutes=31))


def test_safe_cuts_rest_long_enough():
    # USDA's 3 min rest after 145 F (pork) is not timed by the app: the profile's rest has to cover it
    for p in PROFILES:
        if CUTS[p.cut].safe_temp_f is not None:
            assert p.rest_min >= 3, p.id


@pytest.mark.parametrize("cut, pull_f, shown", [
    ("prime_rib", 118, True), ("prime_rib", 150, False), ("top_loin", 120, True),
    ("pork_rib_roast", 140, False), ("chicken", 140, False), ("tri_tip", 110, True)])
def test_gray_band_goes_by_the_cut_not_the_profile_id(cut, pull_f, shown):
    # a cook saved without a profile id still has its cut, and the pages decide by the cut too
    for profile in (None, "prime-rib-cold-start"):
        assert planner.shows_gray_band(plan_for(pull_temp_f=pull_f, profile=profile), cut) is shown


def test_pork_safe_reading_during_the_sear_clears_not_safe():
    # the probe comes out for the sear, so the first reading at 145 can come late, from a hand check
    eng = _pork()
    pull = T0 + timedelta(minutes=170)
    eng.add_event(PhaseEvent(pull, Phase.REST))
    eng.add_reading(Reading(pull + timedelta(minutes=10), "m", ProbeRole.MEAT, 143, "manual"))
    eng.add_event(PhaseEvent(pull + timedelta(minutes=15), Phase.SEAR_PREHEAT, oven_setpoint_f=500))
    eng.add_event(PhaseEvent(pull + timedelta(minutes=30), Phase.SEAR))
    sear = " ".join(eng.predict(pull + timedelta(minutes=33)).notes)
    assert "NOT SAFE YET: peak so far 143 F" in sear and "Searing" in sear
    eng.add_reading(Reading(pull + timedelta(minutes=36), "m", ProbeRole.MEAT, 146, "manual"))
    eng.add_event(PhaseEvent(pull + timedelta(minutes=38), Phase.DONE))
    done = " ".join(eng.predict(pull + timedelta(minutes=39)).notes)
    assert "Reached 145 F at the probe." in done and "NOT SAFE" not in done


def test_new_pork_rib_roast_cook(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("roastcmd.cli.PROFILES", (get_profile("pork-rib-roast"),))
    roast, plan = _new_cook(
        tmp_path, monkeypatch, ("Weight", "5"), ("Length: along the backbone", "8"), ("Girth: around the meat", "15.5"),
        ("Core temp", ""), ("Pull temp (F) [140.0]", ""), ("Cold oven", ""), ("Low-oven set point (F) [250.0]", ""),
        ("Dinner", ""), ("Convection", ""), ("Rest uncovered", ""), ("Rest 30 min", ""), ("Label", ""))
    assert plan == plan_for("pork-rib-roast") and roast == PORK
    assert "not touching bone" in capsys.readouterr().out


# ---------------------------------------------------------------- boneless pork loin (safe temperature and a sear)

LOIN = Roast(4.2, 10.0, 12.5, bone_in=False, start_temp_f=38, cut="pork_loin")


def _loin(**changes):
    eng = CookEngine(LOIN, plan_for("pork-loin", **changes))
    eng.add_event(PhaseEvent(T0, Phase.LOW_ROAST, oven_setpoint_f=250))
    return eng


def test_pork_loin_published_times_are_in_range():
    # all at 250 F. Thyme & Joy, 30-40 min per lb to 140 F: 126-168 min for 4.2 lb; the estimate is inside that
    # (p50 about 146 min).
    # Two Kooks in the Kitchen, 2.2 lb to 135 F in 60-75 min: the estimate is slower and its range starts just past it.
    # The default surface heat follows the logged roasts instead (physics.H_CONVENTIONAL).
    plan = plan_for("pork-loin")
    p10, p50, p90 = planner.prior_cook_minutes(LOIN, plan, 250)
    assert 110 < p50 < 170 and p10 < 126 < p90
    p10, p50, _ = planner.prior_cook_minutes(replace(LOIN, weight_lb=2.2, length_in=6.5, girth_in=11.5),
                                             replace(plan, pull_temp_f=135), 250)
    assert p10 < 85 and p50 < 115


def test_pork_loin_is_experimental_and_not_changed_by_default():
    p = get_profile("pork-loin")
    assert p.description.startswith("Experimental") and p.bone_in is False
    info = display_info(LOIN, plan_for(p.id))
    assert (info["name"], info["cut_name"], info["visual"]) == (p.name, "boneless pork loin roast", "pork_loin")
    assert (info["safe_temp_f"], info["safe_spot"]) == (145, "the thickest part")


def test_every_pork_loin_pull_option_reaches_the_safe_temperature():
    cut, temps = CUTS["pork_loin"], [t for t, _ in get_profile("pork-loin").pull_options]
    assert min(temps) + cut.carryover_f >= cut.safe_temp_f and max(temps) >= cut.safe_temp_f


@pytest.mark.parametrize("pull_f, warned", [(135, True), (140, False), (145, False)])
def test_pork_loin_unsafe_pull_temp_is_flagged(pull_f, warned):
    eng = _loin(pull_temp_f=pull_f)
    eng.add_reading(Reading(T0, "m", ProbeRole.MEAT, 38, "manual"))
    assert any("NOT SAFE" in n for n in eng.predict(T0 + timedelta(minutes=10)).notes) is warned


def test_pork_loin_advice_has_no_bone_poultry_or_gray_band_text():
    for dinner_min in (120, 600):     # late and early, so that the oven advice changes the set point
        eng = _loin(dinner_time=T0 + timedelta(minutes=dinner_min))
        for m, f in ((0, 38), (30, 50), (60, 72), (90, 98)):
            eng.add_reading(Reading(T0 + timedelta(minutes=m), "m", ProbeRole.MEAT, f, "manual"))
        p = eng.predict(T0 + timedelta(minutes=90))
        assert p.recommendation.oven_setpoint_f != 250
        text = " ".join([p.recommendation.action, p.recommendation.reason, p.recommendation.gray_band_note, *p.notes]).lower()
        assert not any(w in text for w in ("gray", "breast", "thigh", "rib", "bone"))
        assert p.fitted_params["carryover_f"] == 5 and p.fitted_params["peak_temp_f"] is None


def test_pork_loin_rest_waits_for_145_then_sears():
    eng = _loin()
    pull = T0 + timedelta(minutes=130)
    eng.add_event(PhaseEvent(pull, Phase.REST))

    def notes(minutes):
        return " ".join(eng.predict(pull + timedelta(minutes=minutes)).notes)
    assert "NOT SAFE YET: no reading" in notes(1) and "Check the thickest part before carving" in notes(1)
    eng.add_reading(Reading(pull + timedelta(minutes=3), "m", ProbeRole.MEAT, 143, "manual"))
    assert "NOT SAFE YET: peak so far 143" in notes(4)
    eng.add_reading(Reading(pull + timedelta(minutes=8), "m", ProbeRole.MEAT, 146, "manual"))
    text = notes(9)
    assert "Reached 145 F at the probe." in text and "NOT SAFE" not in text and "sear ~8 min" in text
    # 25 min rest, then the 8 min sear; the 15 min preheat still fits inside the rest
    assert eng.predict(pull + timedelta(minutes=9)).dinner_ready_time == pull + timedelta(minutes=33)


def test_new_pork_loin_cook(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("roastcmd.cli.PROFILES", (get_profile("pork-loin"),))
    roast, plan = _new_cook(
        tmp_path, monkeypatch, ("Weight", "4.2"), ("Length: end to end", "10"), ("Girth: around the middle", "12.5"),
        ("Core temp", ""), ("Pull temp (F) [140.0]", ""), ("Cold oven", ""), ("Low-oven set point (F) [250.0]", ""),
        ("Dinner", ""), ("Convection", ""), ("Rest uncovered", ""), ("Rest 25 min", ""), ("Label", ""))
    assert plan == plan_for("pork-loin") and roast == LOIN
    assert "halfway along its length" in capsys.readouterr().out


# ---------------------------------------------------------------- tri-tip (flat, tapered, short cook)

TRI_TIP = Roast(2.5, 11.0, 13.5, bone_in=False, start_temp_f=38, cut="tri_tip")


def _tri_tip(**changes):
    eng = CookEngine(TRI_TIP, plan_for("tri-tip", **changes))
    eng.add_event(PhaseEvent(T0, Phase.LOW_ROAST, oven_setpoint_f=250))
    return eng


@pytest.mark.scenario(175)
def test_tri_tip_estimate_range_covers_published_times():
    # at 250 F, pulled at 110-115 F: about 40-55 min for a typical tri-tip (BBQGuys, Running to the Kitchen). The p50
    # (about 70 min) is slower than that, outside the guide's rule: the piece is flatter than the model's cylinder
    # (roundness 0.42), so the engine sizes it from the girth alone. The 80% range only reaches the slow end of the
    # published times. Two real ones (3 and 3.25 lb, 2026-12-22) took 77-79 min to 115 F, at 220 F and then 300 F.
    p10, _, p90 = planner.prior_cook_minutes(TRI_TIP, plan_for("tri-tip"), 250)
    assert p10 <= 55 <= p90


def test_tri_tip_is_experimental_and_not_changed_by_default():
    p = get_profile("tri-tip")
    assert p.description.startswith("Experimental") and p.bone_in is False
    assert not profiles.is_changed(p, plan_for(p.id))
    info = display_info(TRI_TIP, plan_for(p.id))
    assert (info["name"], info["cut_name"], info["visual"], info["safe_temp_f"]) == (p.name, "tri-tip roast", "tri_tip", None)
    assert [t for t, s in p.pull_options if "(recommended)" in s] == [p.pull_temp_f]


def test_tri_tip_advice_has_no_rib_poultry_or_safety_text():
    eng = _tri_tip()
    for m, f in ((0, 38), (20, 60), (40, 88)):
        eng.add_reading(Reading(T0 + timedelta(minutes=m), "m", ProbeRole.MEAT, f, "manual"))
    notes = eng.predict(T0 + timedelta(minutes=40)).notes
    pull = T0 + timedelta(minutes=55)
    eng.add_event(PhaseEvent(pull, Phase.REST))
    p = eng.predict(pull)
    text = " ".join([*notes, *p.notes]).lower()
    assert "sear ~3 min" in text
    assert not any(w in text for w in ("rib", "bone", "breast", "thigh", "not safe"))
    # 15 min rest while the oven heats for the sear, then the 3 min sear. The preheat counts from now, so this is
    # checked at the pull.
    assert p.dinner_ready_time == pull + timedelta(minutes=18)


def test_new_tri_tip_cook(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr("roastcmd.cli.PROFILES", (get_profile("tri-tip"),))
    roast, plan = _new_cook(
        tmp_path, monkeypatch, ("Weight", "2.5"), ("Length: tip to tip", "11"), ("Girth: around the thickest part", "13.5"),
        ("Core temp", ""), ("Pull temp (F) [110.0]", ""), ("Cold oven", ""), ("Low-oven set point (F) [250.0]", ""),
        ("Dinner", ""), ("Convection", ""), ("Rest uncovered", ""), ("Rest 15 min", ""), ("Label", ""))
    assert plan == plan_for("tri-tip") and roast == TRI_TIP
    out = capsys.readouterr().out
    assert "halfway up" in out and " ribs" not in out


# ---------------------------------------------------------------- oven offset with radio probes

def _cycling_oven(every_min, end_min=120, offset=-5.0):  # stays clear of the -30 F door filter
    amb = []
    for i in range(int(end_min / every_min) + 1):
        m = i * every_min
        amb.append((T0 + timedelta(minutes=m), 200 + offset + 18 * np.sin(2 * np.pi * m / 14)))
    return amb


@pytest.mark.scenario(171)
def test_radio_offset_is_the_mean_of_the_thermostat_cycle():
    """Ten radio packets cover two minutes: the offset used to swing with the thermostat."""
    amb, seen = _cycling_oven(0.2), []
    for m in range(60, 120, 2):
        s = OvenSchedule(T0, [(T0, 200.0)], ambient=[a for a in amb if a[0] <= T0 + timedelta(minutes=m)])
        seen.append(ambient_offset(s, np.full(200, 200.0)))
    # 45 min is not a whole number of cycles, so a little of the +/-18 F swing is left
    assert max(abs(x + 5) for x in seen) < 9
    short = [ambient_offset(OvenSchedule(T0, [(T0, 200.0)], ambient=amb[:m * 5]), np.full(200, 200.0), window_min=0)
             for m in range(60, 120, 2)]
    assert max(short) - min(short) > 25  # what it did before


def test_sparse_manual_offset_still_uses_the_last_ten_readings():
    amb = _cycling_oven(20, end_min=400)
    s = OvenSchedule(T0, [(T0, 200.0)], ambient=amb)
    want = float(np.median([f - 200 for _, f in amb[-10:]]))
    assert ambient_offset(s, np.full(500, 200.0)) == pytest.approx(want)


def test_radio_readings_do_not_change_the_simulated_cook():
    a, b = make_cook(101), make_cook(101, radio=True)
    assert (a.truth_pull, a.roast, a.plan) == (b.truth_pull, b.roast, b.plan)
    amb = [r.t for r in b.readings if r.role == ProbeRole.AMBIENT]
    assert max(y - x for x, y in zip(amb, amb[1:])) <= timedelta(seconds=13)
