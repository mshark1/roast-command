"""Dinner-time planning on top of the heat model.

Timeline (Alton Brown style reverse sear):
    low oven (~200 F) until the core reaches pull temp (~118 F)
    -> rest (tented, carryover is small at low oven temps)
       while the oven heats to the sear temp (~500 F) -> short sear -> dinner.

dinner_ready = pull + max(rest, sear_preheat) + sear: the oven preheats during the rest. We aim for the low roast to finish
``buffer_min`` before it strictly needs to, so the target pull time is
dinner_time - buffer - max(rest, preheat) - sear.

A plan with ``sear_min`` 0 has no sear: pull, rest, serve.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Callable

import numpy as np

from .models import CookPlan, Recommendation, Roast, Status
from .physics import (H_REST_TENTED, H_REST_UNCOVERED, c2f, default_params, f2c, first_crossing, simulate, temp_at)
from .fit import PRIOR_SD_LOG_H, PRIOR_SD_LOG_R, structural_sd_min
from .physics import with_fit
from .oven import OvenSchedule, nominal_air
from .profiles import safe_temp_f

GRAY_BAND_THRESHOLD_F = 145.0
MIN_CHANGE_F = 10.0
HYSTERESIS_F = 10.0
MIN_REMAINING_FOR_CHANGE_MIN = 40.0


def has_sear(plan: CookPlan) -> bool:
    return plan.sear_min > 0


def shows_gray_band(plan: CookPlan, cut: str) -> bool:
    """The gray (overcooked) band is a beef idea: it only means something when the center is pulled below it.
    A cut with a safe temperature (pork, poultry) has to get about that hot all through. Decided by the roast's
    cut, as the pages do (`profile.safe_temp_f`), so that a cook saved without a profile id gets the same answer."""
    return plan.pull_temp_f < GRAY_BAND_THRESHOLD_F and safe_temp_f(cut) is None


def post_pull_minutes(plan: CookPlan) -> float:
    """Pull to dinner. The oven preheats for the sear during the rest, so the longer one counts."""
    if not has_sear(plan):
        return plan.rest_min
    return max(plan.rest_min, plan.sear_preheat_min) + plan.sear_min


def target_pull_time(plan: CookPlan) -> datetime | None:
    if plan.dinner_time is None:
        return None
    return plan.dinner_time - timedelta(minutes=plan.buffer_min + post_pull_minutes(plan))


def dinner_ready_from_pull(plan: CookPlan, pull: datetime | None) -> datetime | None:
    return None if pull is None else pull + timedelta(minutes=post_pull_minutes(plan))


def status_tolerance_min(remaining_min: float) -> float:
    """On-track band: +/-10 min near the end, up to +/-20 min with hours to go."""
    return float(np.clip(0.1 * max(remaining_min, 0.0), 10.0, 20.0))


def classify(minutes_vs_target: float | None, remaining_min: float, enough_data: bool) -> Status:
    if not enough_data:
        return Status.INSUFFICIENT_DATA
    if minutes_vs_target is None:
        return Status.ON_TRACK
    tol = status_tolerance_min(remaining_min)
    if minutes_vs_target > tol:
        return Status.AHEAD
    if minutes_vs_target < -tol:
        return Status.BEHIND
    return Status.ON_TRACK


def round5(x: float) -> float:
    return float(5 * round(x / 5))


def gray_band_note(gb_now_in: float, gb_new_in: float, sp_now: float, sp_new: float) -> str:
    if sp_new <= sp_now:
        return (f"Lower oven = gentler gradient: est. gray band ~{gb_new_in:.2f} in "
                f"(vs ~{gb_now_in:.2f} in at {sp_now:.0f} F).")
    extra = gb_new_in - gb_now_in
    tone = "small cost" if extra < 0.1 else "noticeable cost" if extra < 0.25 else "big cost"
    return (f"Hotter oven widens the overcooked (gray, >{GRAY_BAND_THRESHOLD_F:.0f} F) band: est. "
            f"~{gb_new_in:.2f} in at {sp_new:.0f} F vs ~{gb_now_in:.2f} in at {sp_now:.0f} F ({tone}).")


@dataclass
class SetpointOutcome:
    setpoint_f: float
    pull: datetime | None
    gray_band_in: float


def recommend(plan: CookPlan, now: datetime, current_sp: float, pull_median: datetime | None,
              remaining_min: float, outcome_for: Callable[[float], SetpointOutcome],
              last_rec_sp: float | None, enough_data: bool, cut: str = "prime_rib") -> Recommendation | None:
    """Recommend an oven set point (or holding) to hit dinner_time - buffer.

    Hysteresis: changes < MIN_CHANGE_F are not recommended, set points are rounded to 5 F,
    and a previously recommended (not yet applied) set point is kept unless the new optimum
    differs from it by >= HYSTERESIS_F.
    """
    target = target_pull_time(plan)
    if target is None or pull_median is None or not enough_data:
        return None
    diff = (target - pull_median).total_seconds() / 60.0   # + = ahead
    tol = status_tolerance_min(remaining_min)
    hold = Recommendation(oven_setpoint_f=current_sp, action=f"Keep oven at {current_sp:.0f} F",
                          reason=_diff_text(diff) + ".")
    sear = has_sear(plan)
    catch_up = ("start the sear preheat as soon as you pull and shorten the rest" if sear
                else "dinner will be a little late; don't pull early")
    ahead_tol = tol + 10.0  # finishing early is cheap: the roast can rest/hold longer
    if -tol <= diff <= ahead_tol:
        return hold
    if remaining_min < MIN_REMAINING_FOR_CHANGE_MIN:
        if diff > 0:
            hold.reason = (_diff_text(diff) + ". Too late for an oven change to matter; pull on temp "
                           + ("and extend the rest (up to ~60-90 min is fine)." if sear
                              else "and rest a little longer (up to ~30 min)."))
        else:
            hold.reason = (_diff_text(diff) + ". Too late for an oven change to help much; "
                           + catch_up + (" a little." if sear else "."))
        return hold
    lo, hi = plan.oven_min_f, plan.oven_max_f
    if diff < 0 and current_sp >= hi:
        hold.reason = _diff_text(diff) + ". The oven is already as hot as the plan allows: " + catch_up + "."
        return hold
    # The oven can be set outside the plan's limits, so the limits alone could lower it for a late cook
    # or raise it for an early one.
    cands = [float(s) for s in np.arange(round5(lo), round5(hi) + 0.1, 5.0)
             if lo <= s <= hi and (s >= current_sp if diff < 0 else s <= current_sp)]
    now_out = outcome_for(current_sp)
    best, best_err = None, None
    for s in cands:
        o = outcome_for(s)
        if o.pull is None:
            err = 1e9
        else:
            err = abs((target - o.pull).total_seconds() / 60.0)
        err += 0.02 * abs(s - current_sp)  # tie-break toward the smaller change
        if best_err is None or err < best_err:
            best, best_err = o, err
    if best is None:
        return hold
    sp = best.setpoint_f
    if last_rec_sp is not None and abs(sp - last_rec_sp) < HYSTERESIS_F and abs(last_rec_sp - current_sp) >= MIN_CHANGE_F:
        sp = last_rec_sp
        best = outcome_for(sp)
    if abs(sp - current_sp) < MIN_CHANGE_F:
        return hold
    verb = "Raise" if sp > current_sp else "Lower"
    new_diff = (target - best.pull).total_seconds() / 60.0 if best.pull else None
    reason = _diff_text(diff)
    if new_diff is not None:
        reason += f"; at {sp:.0f} F: {_diff_text(new_diff).lower().replace('projected ', '')}"
    if sp >= hi and diff < 0 and (new_diff or 0) < -tol:
        reason += ". Even max oven can't fully catch up: " + catch_up
    if sp <= lo and diff > 0 and (new_diff or 0) > tol:
        reason += ". Still early at the minimum: plan a longer rest"
    return Recommendation(oven_setpoint_f=sp, action=f"{verb} oven to {sp:.0f} F now",
                          reason=reason + ".",
                          gray_band_note=gray_band_note(now_out.gray_band_in, best.gray_band_in, current_sp, sp)
                          if shows_gray_band(plan, cut) else "")


def _diff_text(diff: float) -> str:
    if abs(diff) < 1:
        return "Projected right on the dinner target"
    return f"Projected {abs(diff):.0f} min {'ahead of' if diff > 0 else 'behind'} the dinner target"


# ---------------------------------------------------------------- pre-cook planning

def prior_cook_minutes(roast: Roast, plan: CookPlan, oven_f: float, start_f: float | None = None,
                       k: int = 60, seed: int = 3) -> tuple[float, float, float] | None:
    """(p10, p50, p90) minutes from roast-in to pull, from the prior.

    Preheated oven by default; plan.cold_start = roast in a cold oven that is then turned on
    (time counted from switching the oven on).
    """
    base = default_params(roast, plan.convection)
    start = start_f if start_f is not None else (roast.start_temp_f if roast.start_temp_f is not None else 38.0)
    steps = 16 * 60
    sched = OvenSchedule(t_in=datetime(2000, 1, 1), setpoints=[(datetime(2000, 1, 1), oven_f)],
                         preheated=not plan.cold_start)
    air = f2c(nominal_air(sched, steps, walls=True))
    rng = np.random.default_rng(seed)
    times = []
    grid = np.arange(steps + 1) * 60.0
    for i in range(k):
        zr, zh = (0.0, 0.0) if i == 0 else rng.standard_normal(2)
        p = with_fit(base, float(np.exp(zr * PRIOR_SD_LOG_R)), float(np.exp(zh * PRIOR_SD_LOG_H)))
        fld = simulate(p, f2c(start), air)
        tc = first_crossing(grid, fld[:, 0], f2c(plan.pull_temp_f))
        times.append(tc / 60.0 if tc is not None else steps)
    t = np.array(times)
    med = float(np.median(t))
    t = t + rng.standard_normal(len(t)) * structural_sd_min(med)
    p10, p50, p90 = np.percentile(t, [10, 50, 90])
    return float(p10), float(p50), float(p90)


def put_in_time(roast: Roast, plan: CookPlan, oven_f: float | None = None) -> dict | None:
    """When to put the roast in at oven_f to hit dinner_time - buffer (median plan)."""
    oven_f = oven_f or plan.low_oven_f
    tgt = target_pull_time(plan)
    q = prior_cook_minutes(roast, plan, oven_f)
    if tgt is None or q is None:
        return None
    p10, p50, p90 = q
    # plan on the slow side (p75-ish) so we finish early rather than late
    plan_min = p50 + 0.5 * (p90 - p50)
    return {"oven_f": oven_f, "cook_min_p10": p10, "cook_min_p50": p50, "cook_min_p90": p90,
            "put_in_at": tgt - timedelta(minutes=plan_min), "target_pull": tgt}


def oven_for_start(roast: Roast, plan: CookPlan, start: datetime) -> dict | None:
    """Oven set point (5 F steps within plan limits) so a roast put in at `start` hits the target."""
    tgt = target_pull_time(plan)
    if tgt is None:
        return None
    avail = (tgt - start).total_seconds() / 60.0
    best = None
    for s in np.arange(round5(plan.oven_min_f), round5(plan.oven_max_f) + 0.1, 5.0):
        q = prior_cook_minutes(roast, plan, float(s), k=24)
        if q is None:
            continue
        plan_min = q[1] + 0.5 * (q[2] - q[1])
        err = abs(plan_min - avail)
        if best is None or err < best[0]:
            best = (err, float(s), q, plan_min)
    if best is None:
        return None
    _, s, q, plan_min = best
    return {"oven_f": s, "available_min": avail, "cook_min_p50": q[1], "cook_min_plan": plan_min,
            "feasible": abs(plan_min - avail) <= 20.0}


def oven_start_text(plan: CookPlan) -> str:
    return "cold oven, then turn it on" if plan.cold_start else "preheated"


REST_CURVE_EXTRA_MIN = 45   # the rest curve runs this long past rest_min, for a peak after the planned rest


def rest_rise_f(params, field_at_pull_c: np.ndarray, rho: float, rest_min: float,
                room_f: float = 70.0, uncovered: bool = False) -> np.ndarray:
    """Model rise (F) at radial position rho during the rest, one value a minute from the pull.

    Runs REST_CURVE_EXTRA_MIN past rest_min, so a peak after the planned rest is still in it. The wet surface
    keeps evaporating during the rest, which is included as a steady surface loss.
    """
    from dataclasses import replace
    h_rest = H_REST_UNCOVERED if uncovered else H_REST_TENTED
    p = replace(with_fit(params, 1.0, h_rest / params.h), evap_frac=0.7 if uncovered else 0.5,
                t_wb_c=18.0, evap_wm2=0.0)
    steps = int(max(rest_min, 1) + REST_CURVE_EXTRA_MIN)
    fld = simulate(p, field_at_pull_c, np.full(steps, f2c(room_f)), evap=True)
    s = c2f(temp_at(fld, rho))
    return s - s[0]


def carryover_f(params, field_at_pull_c: np.ndarray, rho: float, rest_min: float,
                room_f: float = 70.0, uncovered: bool = False) -> tuple[float, float, float]:
    """Carryover during a tented rest at radial position rho.

    Returns (rise at end of rest F, peak rise F, minutes to peak).
    """
    s = rest_rise_f(params, field_at_pull_c, rho, rest_min, room_f, uncovered)
    i = int(np.argmax(s))
    j = int(min(len(s) - 1, round(rest_min)))
    return float(s[j]), float(s[i]), float(i)
