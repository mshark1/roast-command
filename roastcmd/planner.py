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
from .physics import (H_REST_TENTED, H_REST_UNCOVERED, c2f, default_params, end_map, f2c, first_crossing, simulate,
                      temp_at)
from .fit import PRIOR_SD_LOG_H, PRIOR_SD_LOG_R, structural_sd_min
from .physics import with_fit
from .oven import OvenSchedule, nominal_air
from .limits import PULL_TEMP_F
from .profiles import fixed_carryover_f, safe_temp_f, serve_min_pull_f, serve_rise_share, timing_checked

GRAY_BAND_THRESHOLD_F = 145.0
MIN_CHANGE_F = 10.0
HYSTERESIS_F = 10.0
MIN_REMAINING_FOR_CHANGE_MIN = 40.0
AHEAD_SLACK_MIN = 10.0      # finishing early is cheap: the roast can rest/hold longer
# The range shown before the cook (setup_range_minutes). With the fitter's priors at full size, a range that says 80%
# held 90-98% of simulated prime ribs. At this share it holds about 80% with the oven left alone (somewhat more if the
# cook follows the oven advice), and all five roasts logged so far.
SETUP_SD_SHARE = 0.55
ADVICE_AT = 0.4             # share of the roast gone at the first oven change; median 0.39 in those simulations
# A late start has almost no margin while the median beats dinner by less than this share of the slow side shown (p90 -
# median). Over eight cooks of six cuts, dinner is then late in 40-53% of simulated roasts with the oven left alone. A
# share of the buffer would not do: many plans have none, and with 15 min left a big rib roast is late in 42% but a
# chicken in 26%.
NO_MARGIN_SHARE = 0.15
PRIOR_STEPS = 16 * 60       # minutes the uncalibrated model runs


def has_sear(plan: CookPlan) -> bool:
    return plan.sear_min > 0


def shows_gray_band(plan: CookPlan, cut: str) -> bool:
    """The gray (overcooked) band is a beef idea: it only means something when the center is pulled below it.
    A cut with a safe temperature (pork, poultry) has to get about that hot all through. Decided by the roast's
    cut, as the pages do (`profile.safe_temp_f`), so that a cook saved without a profile id gets the same answer."""
    return plan.pull_temp_f < GRAY_BAND_THRESHOLD_F and safe_temp_f(cut) is None


def rest_minutes(plan: CookPlan) -> float:
    """How long the roast really rests. The oven preheats for the sear during the rest, so the longer one counts."""
    return max(plan.rest_min, plan.sear_preheat_min) if has_sear(plan) else plan.rest_min


def post_pull_minutes(plan: CookPlan) -> float:
    """Pull to dinner."""
    return rest_minutes(plan) + (plan.sear_min if has_sear(plan) else 0.0)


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
              last_rec_sp: float | None, enough_data: bool, cut: str = "prime_rib",
              pull_due: bool = False) -> Recommendation | None:
    """Recommend an oven set point (or holding) to hit dinner_time - buffer.

    Hysteresis: changes < MIN_CHANGE_F are not recommended, set points are rounded to 5 F,
    and a previously recommended (not yet applied) set point is kept unless the new optimum
    differs from it by >= HYSTERESIS_F.

    ``pull_due``: the model says the roast is already at its pull temp, so nothing may tell the cook to wait (#195).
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
                else "dinner will be a little late; the pull is about due, so go by the thermometer" if pull_due
                else "dinner will be a little late; don't pull early")
    ahead_tol = tol + AHEAD_SLACK_MIN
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


# ---------------------------------------------------------------- serving temperature

def serve_target_f(plan: CookPlan, cut: str) -> float | None:
    """The serving temperature the pull is worked out from. None = pull at plan.pull_temp_f as entered."""
    return plan.serve_temp_f if serve_rise_share(cut) is not None else None


def counted_rise_f(cut: str, model_rise_f):
    """The rise in the rest (F) a serving temperature counts on, from the model's rise at the end of it.

    The cut's share of it, or its rule-of-thumb carryover if that is more, but never more than the model's own rise
    (a short rest, or one that ends after the roast has cooled). Never negative: a rest long enough to cool the
    roast must not make it cook past the serving temperature.
    """
    rise = np.maximum(0.0, np.asarray(model_rise_f, float))
    return np.minimum(rise, np.maximum(fixed_carryover_f(cut) or 0.0, (serve_rise_share(cut) or 0.0) * rise))


def min_pull_f(cut: str) -> float:
    """The lowest pull temp a serving temperature may lead to."""
    return max(PULL_TEMP_F[0], serve_min_pull_f(cut) or 0.0)


def pull_temps_f(params, fld_c: np.ndarray, rho: float, plan: CookPlan, cut: str) -> np.ndarray:
    """For each row of a simulated field: the temperature at rho from which a roast pulled then is served at
    the serving temperature. The hotter the oven has been, the bigger the rise and the lower this is."""
    rest = _rest_params(params, plan.rest_uncovered)
    M, c = end_map(rest, np.full(max(0, round(rest_minutes(plan))), f2c(REST_ROOM_F)))
    end = fld_c @ temp_at(M.T, rho) + temp_at(c[None, :], rho)[0]
    rise = (end - temp_at(fld_c, rho)) * 9 / 5
    return np.maximum(min_pull_f(cut), serve_target_f(plan, cut) - counted_rise_f(cut, rise))


def pull_step(params, fld_c: np.ndarray, rho: float, plan: CookPlan, cut: str, i0: int = 0
              ) -> tuple[float | None, float]:
    """(step, pull temp F): the first step from i0 on at which the roast can be pulled, None if there is none."""
    s = temp_at(fld_c, rho)[i0:]
    grid = np.arange(i0, i0 + len(s), dtype=float)
    if serve_target_f(plan, cut) is None:
        return first_crossing(grid, s, f2c(plan.pull_temp_f)), plan.pull_temp_f
    pulls = pull_temps_f(params, fld_c[i0:], rho, plan, cut)
    step = first_crossing(grid, c2f(s) - pulls, 0.0)
    return step, float(pulls[-1] if step is None else np.interp(step, grid, pulls))


# ---------------------------------------------------------------- pre-cook planning

def _prior_inputs(roast: Roast, plan: CookPlan, oven_f: float, start_f: float | None, steps: int):
    """(params, start temp C, air C) of the uncalibrated model."""
    start = start_f if start_f is not None else (roast.start_temp_f if roast.start_temp_f is not None else 38.0)
    sched = OvenSchedule(t_in=datetime(2000, 1, 1), setpoints=[(datetime(2000, 1, 1), oven_f)],
                         preheated=not plan.cold_start)
    return default_params(roast, plan.convection), f2c(start), f2c(nominal_air(sched, steps, walls=True))


def prior_pull_temp_f(roast: Roast, plan: CookPlan, oven_f: float, start_f: float | None = None) -> float:
    """The pull temp to expect before the cook: plan.pull_temp_f, or worked out from the serving temperature."""
    if serve_target_f(plan, roast.cut) is None:
        return plan.pull_temp_f
    p, start, air = _prior_inputs(roast, plan, oven_f, start_f, PRIOR_STEPS)
    return pull_step(p, simulate(p, start, air), 0.0, plan, roast.cut)[1]


def _prior_draws(roast: Roast, plan: CookPlan, oven_f: float, start_f: float | None, k: int, seed: int,
                 sd_share: float = 1.0):
    """k possible roasts from the prior, the first one the model's best guess: (their thermal params, minutes to
    the pull with the oven left at oven_f, a standard normal for each to scale the model-form error with)."""
    base, start, air = _prior_inputs(roast, plan, oven_f, start_f, PRIOR_STEPS)
    rng = np.random.default_rng(seed)
    params, times = [], []
    for i in range(k):
        zr, zh = (0.0, 0.0) if i == 0 else rng.standard_normal(2) * sd_share
        p = with_fit(base, float(np.exp(zr * PRIOR_SD_LOG_R)), float(np.exp(zh * PRIOR_SD_LOG_H)))
        tc, _ = pull_step(p, simulate(p, start, air), 0.0, plan, roast.cut)
        params.append(p)
        times.append(tc if tc is not None else PRIOR_STEPS)
    return params, np.array(times, float), rng.standard_normal(k)


def prior_cook_minutes(roast: Roast, plan: CookPlan, oven_f: float, start_f: float | None = None,
                       k: int = 60, seed: int = 3) -> tuple[float, float, float] | None:
    """(p10, p50, p90) minutes from roast-in to pull, from the prior.

    Preheated oven by default; plan.cold_start = roast in a cold oven that is then turned on
    (time counted from switching the oven on). The range is cautious (see SETUP_SD_SHARE): the put-in time is
    planned from it.
    """
    _, t, z = _prior_draws(roast, plan, oven_f, start_f, k, seed)
    t = t + z * structural_sd_min(float(np.median(t)))
    p10, p50, p90 = np.percentile(t, [10, 50, 90])
    return float(p10), float(p50), float(p90)


def slow_side_minutes(p50: float, p90: float) -> float:
    """Minutes to allow for the roast: on the slow side (p75-ish), so we finish early rather than late."""
    return p50 + 0.5 * (p90 - p50)


def setup_range_minutes(roast: Roast, plan: CookPlan, oven_f: float, prior: tuple[float, float, float],
                        steered: bool, start_f: float | None = None, k: int = 60, seed: int = 3) -> tuple[float, float]:
    """(p10, p90) minutes from roast-in to pull to show before the cook. ``prior`` is prior_cook_minutes for the same
    cook; the put-in time is planned from it, not from this.

    steered: the roast goes in at the planned time and the cook follows the oven advice. Once the probes have shown
    how fast this roast cooks, one that would miss the planned pull by more than `recommend` tolerates gets one oven
    change, as far as the plan's oven limits allow, unless too little time is left for `recommend` to advise one. A
    changed roast keeps only the model-form error of the time after the change; the others keep all of it.
    False = the oven is left at oven_f: no dinner time, so no advice, or the planned put-in time has passed.
    """
    _, p50, p90 = prior
    share = SETUP_SD_SHARE if timing_checked(roast.cut) else 1.0
    params, t, z = _prior_draws(roast, plan, oven_f, start_f, k, seed, share)
    out = t + z * structural_sd_min(float(np.median(t)))
    if steered:
        change = round(ADVICE_AT * p50)
        target, tol = slow_side_minutes(p50, p90), status_tolerance_min(p50 - change)
        _, start, _ = _prior_inputs(roast, plan, oven_f, start_f, 1)
        t0 = datetime(2000, 1, 1)

        def air_to(sp: float) -> np.ndarray:
            sched = OvenSchedule(t_in=t0, setpoints=[(t0, oven_f), (t0 + timedelta(minutes=change), sp)],
                                 preheated=not plan.cold_start)
            return f2c(nominal_air(sched, PRIOR_STEPS, walls=True))
        hottest, coolest = max(oven_f, plan.oven_max_f), min(oven_f, plan.oven_min_f)
        hot, cool = air_to(hottest), air_to(coolest)
        for i, p in enumerate(params):
            late = out[i] > target + tol
            left = out[i] - change
            room = hottest - oven_f if late else oven_f - coolest
            if (room < MIN_CHANGE_F or left < MIN_REMAINING_FOR_CHANGE_MIN
                    or not (late or out[i] < target - tol - AHEAD_SLACK_MIN)):
                continue
            tc, _ = pull_step(p, simulate(p, start, hot if late else cool), 0.0, plan, roast.cut)
            limit = tc if tc is not None else PRIOR_STEPS   # the pull with the oven at its limit from now on
            limit += out[i] - t[i]                          # the model-form error is there at any oven temperature
            steered_to = target + z[i] * structural_sd_min(left)
            out[i] = max(steered_to, limit) if late else min(steered_to, limit)
    lo, hi = np.percentile(out, [10, 90])
    return min(float(lo), p50), max(float(hi), p50)


def put_in_time(roast: Roast, plan: CookPlan, oven_f: float | None = None) -> dict | None:
    """When to put the roast in at oven_f to hit dinner_time - buffer (median plan)."""
    oven_f = oven_f or plan.low_oven_f
    tgt = target_pull_time(plan)
    q = prior_cook_minutes(roast, plan, oven_f)
    if tgt is None or q is None:
        return None
    p10, p50, p90 = q
    plan_min = slow_side_minutes(p50, p90)
    return {"oven_f": oven_f, "cook_min_p10": p10, "cook_min_p50": p50, "cook_min_p90": p90,
            "put_in_at": tgt - timedelta(minutes=plan_min), "target_pull": tgt}


def oven_for_start(roast: Roast, plan: CookPlan, start: datetime, start_f: float | None = None) -> dict | None:
    """The oven for a roast put in at `start`, after the planned put-in time (`put_in_time`): the planned oven while its
    median still makes dinner, else the coolest hotter one (5 F steps within the plan's limits) whose median does.

    It goes by the median: the slow side would ask for a much hotter oven one minute after the planned one was still
    fine. ``late``: the planned oven would miss dinner. ``feasible``: the oven returned would not. Both are about dinner
    itself, so a late start may use up the buffer (``buffer_used_min``, at the planned oven). `recommend` aims at dinner
    minus the buffer, so once the roast is in it can call the same start behind (#262). ``no_margin``: not late, but
    about an even chance of it if the oven stays as planned (`NO_MARGIN_SHARE`).
    """
    tgt = target_pull_time(plan)
    if tgt is None:
        return None
    avail = (tgt - start).total_seconds() / 60.0 + plan.buffer_min
    planned = float(plan.low_oven_f)

    def median(oven_f: float) -> float:
        return prior_cook_minutes(roast, plan, oven_f, start_f)[1]
    prior = prior_cook_minutes(roast, plan, planned, start_f)
    at_planned = p50 = prior[1]
    oven_f, late, no_margin = planned, at_planned > avail, False
    if not late and avail - at_planned < NO_MARGIN_SHARE * (prior[2] - at_planned):    # the range shown is no wider
        slow = setup_range_minutes(roast, plan, planned, prior, False, start_f)[1]
        no_margin = avail - at_planned < NO_MARGIN_SHARE * (slow - at_planned)
    hotter = [s for s in np.arange(round5(planned), plan.oven_max_f + 0.1, 5.0).tolist() if s > planned]
    if late and hotter:
        oven_f, p50 = hotter[-1], median(hotter[-1])
        lo, hi = 0, len(hotter) - 1
        while p50 <= avail and lo < hi:     # every oven tried costs a full set of simulations, so halve the range
            mid = (lo + hi) // 2
            m = median(hotter[mid])
            if m <= avail:
                hi, oven_f, p50 = mid, hotter[mid], m
            else:
                lo = mid + 1
    return {"oven_f": oven_f, "available_min": avail, "cook_min_p50": p50, "late": late, "feasible": p50 <= avail,
            "no_margin": no_margin,
            "buffer_used_min": min(plan.buffer_min, max(0.0, at_planned - (avail - plan.buffer_min))),
            "latest_start": start + timedelta(minutes=avail - at_planned)}


def oven_start_text(plan: CookPlan) -> str:
    return "cold oven, then turn it on" if plan.cold_start else "preheated"


REST_ROOM_F = 70.0
REST_CURVE_EXTRA_MIN = 45   # the rest curve runs this long past rest_min, for a peak after the planned rest


def _rest_params(params, uncovered: bool):
    """The roast resting at room temperature. The wet surface keeps evaporating during the rest, which is
    included as a steady surface loss."""
    from dataclasses import replace
    h_rest = H_REST_UNCOVERED if uncovered else H_REST_TENTED
    return replace(with_fit(params, 1.0, h_rest / params.h), evap_frac=0.7 if uncovered else 0.5,
                   t_wb_c=18.0, evap_wm2=0.0)


def rest_rise_f(params, field_at_pull_c: np.ndarray, rho: float, rest_min: float,
                room_f: float = REST_ROOM_F, uncovered: bool = False) -> np.ndarray:
    """Model rise (F) at radial position rho during the rest, one value a minute from the pull.

    Runs REST_CURVE_EXTRA_MIN past rest_min, so a peak after the planned rest is still in it.
    """
    p = _rest_params(params, uncovered)
    steps = int(max(rest_min, 1) + REST_CURVE_EXTRA_MIN)
    fld = simulate(p, field_at_pull_c, np.full(steps, f2c(room_f)), evap=True)
    s = c2f(temp_at(fld, rho))
    return s - s[0]


def carryover_f(params, field_at_pull_c: np.ndarray, rho: float, rest_min: float,
                room_f: float = REST_ROOM_F, uncovered: bool = False) -> tuple[float, float, float]:
    """Carryover during a tented rest at radial position rho.

    Returns (rise at end of rest F, peak rise F, minutes to peak).
    """
    s = rest_rise_f(params, field_at_pull_c, rho, rest_min, room_f, uncovered)
    i = int(np.argmax(s))
    j = int(min(len(s) - 1, round(rest_min)))
    return float(s[j]), float(s[i]), float(i)
