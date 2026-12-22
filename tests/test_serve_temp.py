"""Planning from a serving temperature (CookPlan.serve_temp_f, #128 part 1)."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

import numpy as np
import pytest

from roastcmd import planner
from roastcmd import store as store_module
from roastcmd.engine import CookEngine
from roastcmd.limits import check_cook, check_serve_temp
from roastcmd.models import CookPlan, Phase, PhaseEvent, ProbeRole, Reading, Roast
from roastcmd.physics import c2f, default_params, end_map, f2c, simulate, temp_at
from roastcmd.profiles import CUTS, display_info, plan_for
from roastcmd.session import CookSession
from roastcmd.store import CookStore, plan_from_dict, plan_to_dict

T0 = datetime(2026, 12, 13, 12, 0).astimezone()
BEEF = Roast(9, 8, 22, ribs=4, start_temp_f=40)
PORK = Roast(5.0, 8.0, 15.5, start_temp_f=38, cut="pork_rib_roast")
CHICKEN = Roast(4.5, 8.0, 17.0, bone_in=False, start_temp_f=38, cut="chicken")


def mins(m: float) -> timedelta:
    return timedelta(minutes=m)


def beef_plan(**kw) -> CookPlan:
    return plan_for("prime-rib-preheated", **{"serve_temp_f": 130.0, "low_oven_f": 225.0, **kw})


def pork_plan(**kw) -> CookPlan:
    return plan_for("pork-rib-roast", **{"serve_temp_f": 150.0, **kw})


def truth(roast: Roast, sp: float, change: tuple[int, float] | None = None, minutes: int = 600) -> np.ndarray:
    """A roast that behaves exactly as the model says (field in C, a row a minute)."""
    air = np.full(minutes, float(sp))
    if change:
        at, new = change
        air[at:] = new
    return simulate(default_params(roast), f2c(roast.start_temp_f), f2c(air))


def cook(roast: Roast, plan: CookPlan, fld: np.ndarray, upto: int, every: int = 5, rhos=(0.0,)) -> CookEngine:
    eng = CookEngine(roast, plan)
    eng.add_event(PhaseEvent(T0, Phase.LOW_ROAST, oven_setpoint_f=plan.low_oven_f))
    for m in range(0, upto + 1, every):
        for k, rho in enumerate(rhos):
            f = round(float(c2f(temp_at(fld[m:m + 1], rho)[0])), 1)
            eng.add_reading(Reading(T0 + mins(m), f"m{k}", ProbeRole.MEAT, f, "rtl_433"))
    return eng


def pull_note(p) -> str | None:
    return next((n for n in p.notes if n.startswith("PULL NOW")), None)


# ---------------------------------------------------------------- the rise

def test_end_map_matches_the_simulation():
    p = replace(default_params(PORK), evap_frac=0.5, t_wb_c=18.0)
    start, air = truth(PORK, 250)[120], np.full(30, f2c(70.0))
    M, c = end_map(p, air)
    assert M @ start + c == pytest.approx(simulate(p, start, air)[-1], abs=1e-8)


@pytest.mark.parametrize("uncovered", [False, True])
def test_every_minutes_pull_temp_matches_a_rest_simulated_from_it(uncovered):
    plan, fld, p = beef_plan(rest_uncovered=uncovered), truth(BEEF, 225), default_params(BEEF)
    pulls = planner.pull_temps_f(p, fld, 0.2, plan, BEEF.cut)
    for m in (100, 180, 240):
        rise = planner.rest_rise_f(p, fld[m], 0.2, plan.rest_min, uncovered=uncovered)[int(plan.rest_min)]
        assert pulls[m] == pytest.approx(130 - rise, abs=1e-6)


def test_counted_rise_per_cut():
    assert planner.counted_rise_f("prime_rib", 12.0) == 12
    assert planner.counted_rise_f("pork_rib_roast", 20.0) == 10
    assert planner.counted_rise_f("pork_rib_roast", 6.0) == 5
    assert planner.counted_rise_f("pork_rib_roast", 2.0) == 2            # never more than the model's own rise
    for cut in ("prime_rib", "pork_rib_roast"):
        assert planner.counted_rise_f(cut, -4.0) == 0                    # cooled in a long rest


def test_pork_that_cools_in_a_long_rest_counts_no_rise():
    loin = Roast(4.2, 10.0, 12.5, bone_in=False, start_temp_f=38, cut="pork_loin")
    plan = plan_for("pork-loin", serve_temp_f=145.0, rest_min=120.0)
    assert planner.prior_pull_temp_f(loin, plan, 250) == pytest.approx(145)


def test_a_preheat_longer_than_the_rest_is_the_rest():
    long_rest, long_preheat = beef_plan(rest_min=30.0), beef_plan(rest_min=10.0, sear_preheat_min=30.0)
    pulls = [planner.prior_pull_temp_f(BEEF, p, 225) for p in (long_rest, long_preheat, beef_plan(rest_min=10.0))]
    assert pulls[0] == pulls[1] < pulls[2]
    no_sear = replace(long_preheat, sear_min=0.0)
    assert planner.rest_minutes(no_sear) == 10 and planner.post_pull_minutes(no_sear) == 10


def test_a_new_cut_with_a_safe_temperature_must_set_a_lowest_pull():
    # a check on the profile table: without serve_min_pull_f the engine would have no floor for that cut
    for cut in CUTS.values():
        if cut.serve_rise_share is not None and cut.safe_temp_f is not None:
            assert cut.serve_min_pull_f is not None and cut.serve_rise_share <= 0.5 and cut.carryover_f


# ---------------------------------------------------------------- the engine

def test_beef_pulled_at_the_alarm_is_served_at_the_serving_temperature():
    # the oven goes up late, which makes the rise much bigger: the pull has to follow it down
    fld, plan = truth(BEEF, 225, (150, 350)), beef_plan()
    eng = cook(BEEF, plan, fld, 149, every=5)
    before = eng.predict(T0 + mins(149))
    pull_before = plan.pull_temp_f
    assert pull_note(before) is None
    eng.add_event(PhaseEvent(T0 + mins(150), Phase.LOW_ROAST, oven_setpoint_f=350, note="setpoint"))
    for m in range(150, 260):
        eng.add_reading(Reading(T0 + mins(m), "m0", ProbeRole.MEAT, round(float(c2f(fld[m, 0])), 1), "rtl_433"))
        p = eng.predict(T0 + mins(m))
        if pull_note(p):
            break
    else:
        pytest.fail("no PULL NOW")
    assert plan.pull_temp_f < pull_before - 4
    assert f"(target {plan.pull_temp_f:.0f} F)" in pull_note(p)
    rise = planner.rest_rise_f(default_params(BEEF), fld[m], 0.0, plan.rest_min)[int(plan.rest_min)]
    assert float(c2f(fld[m, 0])) + rise == pytest.approx(130, abs=1.5)
    assert p.fitted_params["carryover_f"] == pytest.approx(130 - plan.pull_temp_f, abs=0.1)


def test_pull_temp_does_not_depend_on_the_one_in_the_plan():
    fld = truth(PORK, 250)
    temps = []
    for start in (100.0, 200.0):
        plan = pork_plan(pull_temp_f=start)
        cook(PORK, plan, fld, 100).predict(T0 + mins(100))
        temps.append(plan.pull_temp_f)
    assert temps[0] == temps[1] and 135 <= temps[0] <= 145


def test_pork_pull_is_never_set_below_135():
    # 145 from a hot oven: half the model's rise would allow a pull below 135
    fld, plan = truth(PORK, 425), pork_plan(serve_temp_f=145.0, low_oven_f=425.0)
    eng = cook(PORK, plan, fld, 60)
    p = eng.predict(T0 + mins(60))
    assert plan.pull_temp_f == 135
    assert any("never set below 135 F" in n for n in p.notes)
    m = int(np.argmax(c2f(fld[:, 0]) >= 135))                 # the first minute at 135
    assert pull_note(cook(PORK, plan, fld, m - 1, every=1).predict(T0 + mins(m - 1))) is None
    assert pull_note(cook(PORK, plan, fld, m, every=1).predict(T0 + mins(m)))


def test_pork_rest_still_waits_for_145_by_the_readings():
    plan = pork_plan()
    eng = cook(PORK, plan, truth(PORK, 250), 150)
    p = eng.predict(T0 + mins(150))
    assert not any("NOT SAFE" in n for n in p.notes)          # the pull itself may be under 140 F for these plans
    pulled_at = plan.pull_temp_f
    eng.add_event(PhaseEvent(T0 + mins(151), Phase.REST))
    eng.add_reading(Reading(T0 + mins(155), "m0", ProbeRole.MEAT, 143.0, "rtl_433"))
    p = eng.predict(T0 + mins(156))
    assert any(n.startswith("NOT SAFE YET") for n in p.notes)
    assert plan.pull_temp_f == pulled_at                      # fixed once the roast is out


def test_a_pork_pull_under_140_says_when_it_is_safe():
    words = "don't carve until the coolest probe has read 145 F"
    plan = pork_plan(serve_temp_f=145.0)
    p = cook(PORK, plan, truth(PORK, 250), 100).predict(T0 + mins(100))
    assert plan.pull_temp_f < 140 and any(words in n for n in p.notes)
    plan = pork_plan(serve_temp_f=145.0)
    p = CookEngine(PORK, plan).predict(T0)                    # before it goes in, too
    assert plan.pull_temp_f < 140 and any(words in n for n in p.notes)
    plan = pork_plan(serve_temp_f=165.0)
    p = cook(PORK, plan, truth(PORK, 250), 100).predict(T0 + mins(100))
    assert plan.pull_temp_f >= 140 and not any(words in n for n in p.notes)


def test_the_live_peak_uses_the_rest_the_pull_was_planned_on():
    plan = beef_plan(rest_min=10.0, sear_preheat_min=30.0)
    eng = cook(BEEF, plan, truth(BEEF, 225), 150)
    pull = T0 + mins(151)
    eng.add_event(PhaseEvent(pull, Phase.REST))
    assert len(eng._rest_model(pull)[2]) >= 30 + planner.REST_CURVE_EXTRA_MIN
    assert eng.rest_rising(pull + mins(70)) and not eng.rest_rising(pull + mins(76))


def test_unsafe_serving_temperature_in_a_saved_plan_is_flagged():
    eng = cook(PORK, pork_plan(serve_temp_f=140.0), truth(PORK, 250), 60)
    assert any(n.startswith("NOT SAFE: serving at 140 F") for n in eng.predict(T0 + mins(60)).notes)


def test_two_probes_wait_for_the_coolest():
    fld, plan = truth(BEEF, 225), beef_plan()
    m = int(np.argmax(c2f(temp_at(fld, 0.35)) >= 122))        # the outer probe is hot enough, the center is not
    eng = cook(BEEF, plan, fld, m, rhos=(0.0, 0.35))
    p = eng.predict(T0 + mins(m))
    assert pull_note(p) is None and plan.pull_temp_f > c2f(fld[m, 0])


def test_hotter_oven_is_quicker_with_the_bigger_rise_in_the_outcome():
    plan = pork_plan()
    eng = cook(PORK, plan, truth(PORK, 250), 100)
    now = T0 + mins(100)
    eng.predict(now)
    outcome = eng._outcome_fn(eng._build(now), now, 0.0)
    fixed = cook(PORK, pork_plan(serve_temp_f=None, pull_temp_f=plan.pull_temp_f), truth(PORK, 250), 100)
    fixed_outcome = fixed._outcome_fn(fixed._build(now), now, 0.0)
    assert outcome(400).pull < fixed_outcome(400).pull < outcome(250).pull


def test_setup_estimate_uses_the_serving_temperature():
    plan = pork_plan()
    p = CookEngine(PORK, plan).predict(T0)
    assert 135 <= plan.pull_temp_f <= 145
    assert any(n.startswith(f"Pull at about {plan.pull_temp_f:.0f} F to serve at about 150 F") for n in p.notes)
    q = planner.prior_cook_minutes(PORK, plan, 250)
    fixed = planner.prior_cook_minutes(PORK, replace(plan, serve_temp_f=None), 250)
    assert q[1] == pytest.approx(fixed[1], abs=3)
    typed = CookPlan(pull_temp_f=118.25)                      # a typed pull temp is left exactly as it is
    CookEngine(BEEF, typed).predict(T0)
    assert typed.pull_temp_f == 118.25


# ---------------------------------------------------------------- entering and saving it

def test_serving_temperature_is_checked_when_entered():
    check_cook(BEEF, beef_plan())
    check_cook(PORK, pork_plan(serve_temp_f=145.0))
    for roast, plan, words in ((PORK, pork_plan(serve_temp_f=144.0), "not safe"),
                               (CHICKEN, plan_for("roast-chicken", serve_temp_f=170.0), "whole chicken"),
                               (BEEF, beef_plan(serve_temp_f=float("nan")), "finite"),
                               (BEEF, beef_plan(serve_temp_f=1300.0), "expected 90 to 210"),
                               (BEEF, beef_plan(serve_temp_f="130"), "must be a number")):
        with pytest.raises(ValueError, match=words):
            check_cook(roast, plan)


def test_an_unknown_cut_is_named_as_such():
    with pytest.raises(ValueError, match="unknown cut 'zzz'"):
        check_serve_temp("zzz", 150)


@pytest.mark.parametrize("broken", ["fsync", "replace"])
def test_a_failed_save_leaves_the_old_files(tmp_path, monkeypatch, broken):
    store = CookStore(tmp_path)
    cid = store.create(PORK, pork_plan(), T0)
    before = sorted(f.name for f in store.path(cid).iterdir())

    def fail(*args):
        raise OSError("disk full")
    monkeypatch.setattr(store_module.os, broken, fail)
    with pytest.raises(OSError, match="disk full"):
        store.save_plan(cid, pork_plan(serve_temp_f=160.0))
    with pytest.raises(OSError, match="disk full"):
        store.save_roast(cid, replace(PORK, weight_lb=9.0))
    monkeypatch.undo()
    roast, plan = store.load(cid)[:2]
    assert (roast.weight_lb, plan.serve_temp_f) == (5.0, 150)
    assert sorted(f.name for f in store.path(cid).iterdir()) == before    # and no temp file


def test_a_save_waits_out_a_file_held_open_for_a_moment(tmp_path, monkeypatch):
    store, real, tries = CookStore(tmp_path), store_module.os.replace, []
    cid = store.create(PORK, pork_plan(), T0)

    def busy_once(src, dst):
        tries.append(dst)
        if len(tries) == 1:
            raise PermissionError("in use")
        real(src, dst)
    monkeypatch.setattr(store_module.os, "replace", busy_once)
    store.save_plan(cid, pork_plan(serve_temp_f=160.0))
    assert len(tries) == 2 and store.load(cid)[1].serve_temp_f == 160


def test_a_serving_temperature_is_ignored_for_a_cut_that_cannot_have_one():
    plan = plan_for("roast-chicken", serve_temp_f=170.0)      # only from an edited file: check_cook refuses it
    CookEngine(CHICKEN, plan).predict(T0)
    assert plan.pull_temp_f == 160


def test_plan_file_round_trip_and_older_plans():
    plan = pork_plan()
    assert plan_from_dict(plan_to_dict(plan)) == plan
    old = plan_to_dict(CookPlan())
    del old["serve_temp_f"]
    assert plan_from_dict(old).serve_temp_f is None


def test_a_moving_pull_temp_does_not_make_the_profile_changed():
    assert "(changed)" not in display_info(PORK, pork_plan(pull_temp_f=137.2))["name"]
    assert "(changed)" in display_info(PORK, pork_plan(pull_temp_f=137.2, serve_temp_f=None))["name"]


class _Clock:
    def now(self):
        return T0 + mins(100)


def test_session_saves_the_pull_and_a_typed_one_clears_the_serving_temperature(tmp_path):
    store, plan = CookStore(tmp_path), pork_plan(pull_temp_f=150.0)
    cid = store.create(PORK, plan, T0)
    s = CookSession(store, cid, cook(PORK, plan, truth(PORK, 250), 100), clock=_Clock())
    events = []
    s.add_listener(events.append)
    s.predict()
    saved = store.load(cid)[1]
    assert saved.pull_temp_f == plan.pull_temp_f < 146 and saved.serve_temp_f == 150
    assert [e.get("reason") for e in events if e["type"] == "state"] == ["prediction"]   # "plan" would predict again

    # small moves wait, but the pull temp at the pull is saved exactly
    plan.pull_temp_f = s._saved_pull_f + 0.3
    s._save_derived_pull(T0 + mins(100))
    assert store.load(cid)[1].pull_temp_f == saved.pull_temp_f
    s.eng.add_event(PhaseEvent(T0 + mins(101), Phase.REST))
    s._save_derived_pull(T0 + mins(102))
    assert store.load(cid)[1].pull_temp_f == plan.pull_temp_f

    assert "no longer planned" in s.set_pull_temp(141)
    saved = store.load(cid)[1]
    assert (saved.pull_temp_f, saved.serve_temp_f) == (141, None)
