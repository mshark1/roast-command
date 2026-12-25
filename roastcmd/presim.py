"""Practice cooks for the setup page: cook the planned roast many times before it goes in (proof of concept).

Each practice cook is a roast that measures the same but behaves a little differently: how fast it takes heat, how
far off the oven dial is, the thermostat's cycle, a door opening, where the probe sits. The real `CookEngine` watches
its (noisy) probes, and whenever it advises another oven temperature the simulated cook sets it. The same roast is
also run with the oven left alone, so the two can be compared.

The roast is drawn from the engine's own kind of heat model, so the engine finds these cooks easier than real ones.
`sim.py`, which uses a different model, stays the generator for backtests; it can't take a given roast or oven changes.
"""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor, as_completed
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Iterator

import numpy as np

from . import planner
from .engine import CookEngine
from .fit import PRIOR_SD_LOG_H, PRIOR_SD_LOG_R
from .models import CookPlan, Phase, PhaseEvent, ProbeRole, Reading, Roast
from .oven import OvenSchedule, nominal_air
from .physics import c2f, default_params, f2c, first_crossing, simulate, temp_at, with_fit

STEPS = planner.PRIOR_STEPS     # minutes simulated at most
# Spreads (1 sd) of what differs between practice cooks. All are judgment values except the first.
SD_SHARE = 0.55                 # of the fitter's priors; at full size they are wider than simulated prime ribs need
SD_OVEN_F = 10.0                # oven air against the dial
SD_FLUX_WM2 = 40.0              # surface heat the engine's model has no term for, fading over FLUX_TAU_H
FLUX_TAU_H = 2.0
SD_START_F = 1.5
DOOR_CHANCE = 0.5
CHECK_MIN = 15                  # the cook looks at the app this often
REACT_MIN = 2                   # and sets the oven this long after
MEAT_EVERY, AIR_EVERY = 5, 2    # minutes between readings; the engine bins the meat to 5 min anyway
CURVE_EVERY = 5
MAX_COOKS = 60


def _draw(roast: Roast, plan: CookPlan, seed: int) -> dict:
    rng = np.random.default_rng([seed, 2512])
    zr, zh, zo, zf, zs = rng.standard_normal(5)
    return {"size": float(np.exp(zr * PRIOR_SD_LOG_R * SD_SHARE)), "heat": float(np.exp(zh * PRIOR_SD_LOG_H * SD_SHARE)),
            "oven_off_f": float(zo * SD_OVEN_F), "flux": float(zf * SD_FLUX_WM2), "start_off_f": float(zs * SD_START_F),
            "cycle_f": float(rng.uniform(3, 12)), "cycle_min": float(rng.uniform(8, 18)), "cycle_at": float(rng.random()),
            "door_min": float(rng.uniform(30, 150)) if rng.random() < DOOR_CHANCE else None,
            "rho": float(min(0.3, abs(rng.normal(0, 0.12)))), "noise": rng.normal(0, 0.4, (2, STEPS + 1))}


def _cook(roast: Roast, plan: CookPlan, d: dict, t_in: datetime, sets: list[tuple[float, float]]):
    """(probe F, oven air F, pull minute or None) for one roast. ``sets``: (minute, set point), the first at 0."""
    sched = OvenSchedule(t_in=t_in, setpoints=[(t_in + timedelta(minutes=m), sp) for m, sp in sets],
                         doors=[t_in + timedelta(minutes=d["door_min"])] if d["door_min"] else [],
                         preheated=not plan.cold_start)
    wave = d["cycle_f"] * np.sin(2 * np.pi * (np.arange(STEPS) / d["cycle_min"] + d["cycle_at"])) + d["oven_off_f"]
    if plan.cold_start:
        wave = wave * np.minimum(1.0, np.arange(STEPS) / 20)    # a cold oven starts at room temperature
    p = replace(with_fit(default_params(roast, plan.convection), d["size"], d["heat"]),
                evap_wm2=d["flux"], evap_tau_s=FLUX_TAU_H * 3600)
    start = (38.0 if roast.start_temp_f is None else roast.start_temp_f) + d["start_off_f"]
    fld = simulate(p, f2c(start), f2c(nominal_air(sched, STEPS, walls=True) + wave))
    probe = c2f(temp_at(fld, d["rho"]))
    return probe, nominal_air(sched, STEPS) + wave, first_crossing(np.arange(STEPS + 1.0), probe, plan.pull_temp_f)


def practice_cook(roast: Roast, plan: CookPlan, t_in: datetime, seed: int) -> dict:
    """One practice cook, with the oven left alone ("fixed") and following the app's advice ("steered").

    Minutes count from the roast going in. "steered" is None without a dinner time: the app then gives no advice.
    """
    if plan.serve_temp_f is not None:
        raise ValueError("practice cooks need a pull temperature, not a serving temperature")
    plan = replace(plan)
    d = _draw(roast, plan, seed)
    sets = [(0.0, plan.low_oven_f)]
    probe, air, pull = _cook(roast, plan, d, t_in, sets)
    out = {"seed": seed, "oven_off_f": round(d["oven_off_f"], 1), "door_min": d["door_min"] and round(d["door_min"]),
           "fixed": _result(probe, pull, sets, plan, t_in), "steered": None}
    if plan.dinner_time is None:
        return out
    eng = CookEngine(roast, plan)
    eng.add_event(PhaseEvent(t_in, Phase.LOW_ROAST, oven_setpoint_f=plan.low_oven_f))
    door_told = d["door_min"] is None
    seen, minute = -1, 0
    while minute + CHECK_MIN < (STEPS if pull is None else pull):
        minute += CHECK_MIN
        now = t_in + timedelta(minutes=minute)
        for m in range(seen + 1, minute + 1):
            t = t_in + timedelta(minutes=m)
            if m % MEAT_EVERY == 0:
                eng.add_reading(Reading(t, "sim-meat-1", ProbeRole.MEAT, float(probe[m] + d["noise"][0, m]), "sim"))
            if m % AIR_EVERY == 0:
                eng.add_reading(Reading(t, "sim-ambient-1", ProbeRole.AMBIENT, float(air[m] + d["noise"][1, m]), "sim"))
        seen = minute
        if not door_told and d["door_min"] <= minute:
            eng.add_event(PhaseEvent(t_in + timedelta(minutes=d["door_min"]), Phase.LOW_ROAST, note="door"))
            door_told = True
        rec = eng.predict(now).recommendation
        if rec is None or rec.oven_setpoint_f == sets[-1][1] or minute + REACT_MIN >= (pull or STEPS):
            continue
        at = float(minute + REACT_MIN)
        sets.append((at, rec.oven_setpoint_f))
        eng.add_event(PhaseEvent(t_in + timedelta(minutes=at), Phase.LOW_ROAST, oven_setpoint_f=rec.oven_setpoint_f,
                                 note="setpoint"))
        probe, air, pull = _cook(roast, plan, d, t_in, sets)
    out["steered"] = _result(probe, pull, sets, plan, t_in)
    return out


def _result(probe: np.ndarray, pull: float | None, sets, plan: CookPlan, t_in: datetime) -> dict:
    """early_min: how long before dinner it is ready to serve (negative = late), None without a dinner time or a pull."""
    end = STEPS if pull is None else int(pull)
    curve = [[m, round(float(probe[m]), 1)] for m in range(0, end + 1, CURVE_EVERY)]
    early = None
    if pull is not None:
        curve.append([round(pull, 1), plan.pull_temp_f])
        if plan.dinner_time is not None:
            ready = planner.dinner_ready_from_pull(plan, t_in + timedelta(minutes=pull))
            early = round((plan.dinner_time - ready).total_seconds() / 60, 1)
    return {"pull_min": None if pull is None else round(pull, 1), "early_min": early,
            "sets": [[m, sp] for m, sp in sets], "curve": curve}


def run(roast: Roast, plan: CookPlan, t_in: datetime, n: int, workers: int = 4) -> Iterator[dict]:
    """n practice cooks, each as soon as it is finished (so not in seed order).

    In their own processes: this is seconds of solid work, and a server with a real cook on must not stall for it.
    """
    pool = ProcessPoolExecutor(max_workers=max(1, min(workers, n)))
    try:
        for f in as_completed([pool.submit(practice_cook, roast, plan, t_in, s) for s in range(n)]):
            yield f.result()
    finally:    # also when the page went away
        pool.shutdown(wait=False, cancel_futures=True)
