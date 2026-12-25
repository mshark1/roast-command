"""Practice cooks for the setup page: cook the planned roast many times before it goes in (proof of concept).

Each practice cook is a roast that measures the same but behaves a little differently: how fast it takes heat, how
far off the oven dial is, the thermostat's cycle, a door opening, where the probe sits. The real `CookEngine` watches
its (noisy) probes, and whenever it advises another oven temperature the simulated cook sets it. The same roast is
also run with the oven left alone, so the two can be compared. A cook can also borrow the trouble of one of the cooking
stories (presim_stories.py): a power cut, late guests, a probe that slips.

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
from .oven import ROOM_F, OvenSchedule, nominal_air
from .physics import c2f, default_params, f2c, first_crossing, simulate, temp_at, with_fit
from .presim_stories import TWISTS, Twist

STEPS = planner.PRIOR_STEPS     # minutes simulated at most
# Spreads (1 sd) of what differs between practice cooks. All are judgment values except the first.
SD_SHARE = 0.55                 # of the fitter's priors; at full size they are wider than simulated prime ribs need
SD_OVEN_F = 10.0                # oven air against the dial
SD_FLUX_WM2 = 40.0              # surface heat the engine's model has no term for, fading over FLUX_TAU_H
FLUX_TAU_H = 2.0
SD_START_F = 1.5
DOOR_CHANCE = 0.5
CHECK_MIN = 15                  # the cook looks at the app this often
RECHECK_MIN = 10                # with a dead probe: this long between checks with another thermometer
READ_EVERY = 2                  # minutes between readings; often enough for the engine to see a probe slip
AJAR_SHARE = 0.25               # of the oven's heat above the room lost with the door open an inch (a guess)
CURVE_EVERY = 5
MAX_COOKS = 60
PLAIN = Twist("")


def _draw(roast: Roast, plan: CookPlan, seed: int) -> dict:
    rng = np.random.default_rng([seed, 2512])
    zr, zh, zo, zf, zs = rng.standard_normal(5)
    return {"size": float(np.exp(zr * PRIOR_SD_LOG_R * SD_SHARE)), "heat": float(np.exp(zh * PRIOR_SD_LOG_H * SD_SHARE)),
            "oven_off_f": float(zo * SD_OVEN_F), "flux": float(zf * SD_FLUX_WM2), "start_off_f": float(zs * SD_START_F),
            "cycle_f": float(rng.uniform(3, 12)), "cycle_min": float(rng.uniform(8, 18)), "cycle_at": float(rng.random()),
            "door_min": float(rng.uniform(30, 150)) if rng.random() < DOOR_CHANCE else None,
            "rho": float(min(0.3, abs(rng.normal(0, 0.12)))), "noise": rng.normal(0, 0.4, (2, STEPS + 1))}


class _Oven:
    """One roast in its oven, with everything the story does to them. `sets` is what the dial is turned to."""

    def __init__(self, roast: Roast, plan: CookPlan, d: dict, t_in: datetime, twist: Twist, expected_min: float):
        self.roast, self.plan, self.d, self.t_in, self.twist = roast, plan, d, t_in, twist
        self.sets = [(0.0, plan.low_oven_f)]
        self.out = None                 # (from, power back, on again) in minutes
        if twist.heat_out:
            a, power, notice = twist.heat_out
            self.out = [a * expected_min, a * expected_min + power, a * expected_min + power + notice]
        self.ajar = None if twist.ajar is None else (twist.ajar[0] * expected_min, twist.ajar[1])
        self.cook()

    def set(self, minute: float, sp: float) -> None:
        self.sets.append((minute, sp))
        if self.out and self.out[1] <= minute < self.out[2]:
            self.out[2] = minute        # turning the dial shows that the oven is off
        self.cook()

    def _schedule(self) -> OvenSchedule:
        sets = self.sets
        if self.out:
            a, _, b = self.out
            again = [sp for m, sp in sets if m <= b][-1]
            sets = [x for x in sets if not a <= x[0] <= b] + [(a, ROOM_F), (b, again)]
        at = lambda m: self.t_in + timedelta(minutes=m)     # noqa: E731
        door = self.d["door_min"]
        return OvenSchedule(t_in=self.t_in, setpoints=sorted((at(m), sp) for m, sp in sets),
                            doors=[at(door)] if door else [], preheated=not self.plan.cold_start)

    def cook(self) -> None:
        d, minutes = self.d, np.arange(STEPS)
        off = d["oven_off_f"] if self.twist.oven_off_f is None else self.twist.oven_off_f + 0.3 * d["oven_off_f"]
        wave = d["cycle_f"] * np.sin(2 * np.pi * (minutes / d["cycle_min"] + d["cycle_at"])) + off
        if self.plan.cold_start:
            wave = wave * np.minimum(1.0, minutes / 20)     # a cold oven starts at room temperature
        if self.out:
            wave = np.where((minutes >= self.out[0]) & (minutes < self.out[2]), 0.0, wave)
        sched = self._schedule()
        walls, self.air = (nominal_air(sched, STEPS, walls=w) + wave for w in (True, False))
        if self.ajar:
            m = (minutes >= self.ajar[0]) & (minutes < sum(self.ajar))
            walls, self.air = (np.where(m, x - AJAR_SHARE * (x - ROOM_F), x) for x in (walls, self.air))
        p = replace(with_fit(default_params(self.roast, self.plan.convection), d["size"], d["heat"]),
                    evap_wm2=d["flux"], evap_tau_s=FLUX_TAU_H * 3600)
        start = (38.0 if self.roast.start_temp_f is None else self.roast.start_temp_f) + d["start_off_f"]
        self.core = c2f(temp_at(simulate(p, f2c(start), f2c(walls)), d["rho"]))     # where the probe was put


def _pull_without_app(oven: _Oven, expected_min: float) -> float | None:
    """The oven left alone, taken out when the thermometer says so."""
    pull_f, tw = oven.plan.pull_temp_f, oven.twist
    due = first_crossing(np.arange(STEPS + 1.0), oven.core, pull_f)
    if tw.probe_dies is not None and (due is None or tw.probe_dies * expected_min < due):
        return expected_min             # nothing left to read, so by the clock
    if tw.slip and not tw.doubts_slip:
        at = first_crossing(np.arange(STEPS + 1.0), oven.core, pull_f - tw.slip[0])
        due = None if at is None else at + 1 if tw.slip[1] >= tw.slip[0] else first_crossing(
            np.arange(STEPS + 1.0), oven.core, pull_f - tw.slip[1])
    late = tw.hears_late_min + tw.looks_late_min
    return None if due is None or due + late > STEPS else due + late


def _pull_with_app(oven: _Oven, expected_min: float) -> tuple[float | None, list]:
    """The engine watches, and the cook does what it says. (pull minute, what happened: [minute, kind, value])."""
    tw, d, t_in = oven.twist, oven.d, oven.t_in
    plan = replace(oven.plan)           # the dinner time moves in this one
    eng = CookEngine(oven.roast, plan)
    eng.add_event(PhaseEvent(t_in, Phase.LOW_ROAST, oven_setpoint_f=plan.low_oven_f))
    first_dinner, moves = plan.dinner_time, [(share * expected_min, by) for share, by in tw.dinner]
    dies = tw.probe_dies and tw.probe_dies * expected_min
    slipped = fixed = checked = None
    did: list = []
    for m in range(STEPS):
        now = t_in + timedelta(minutes=m)
        true_f = float(oven.core[m])
        if tw.slip and slipped is None and true_f >= plan.pull_temp_f - tw.slip[0]:
            slipped = m
            did.append([m, "slip", tw.slip[1]])
        dead = dies is not None and m >= dies
        shown = true_f + (tw.slip[1] if slipped is not None and fixed is None else 0.0)
        due = not dead and shown >= plan.pull_temp_f
        if not dead and (m % READ_EVERY == 0 or due):
            eng.add_reading(Reading(now, "sim-meat-1", ProbeRole.MEAT, shown + (0.0 if due else d["noise"][0, m]), "sim"))
        if m % READ_EVERY == 0:
            eng.add_reading(Reading(now, "sim-ambient-1", ProbeRole.AMBIENT, float(oven.air[m] + d["noise"][1, m]), "sim"))
        if d["door_min"] and m == round(d["door_min"]):
            eng.add_event(PhaseEvent(now, Phase.LOW_ROAST, note="door"))
        while moves and m >= moves[0][0]:
            by = moves.pop(0)[1]
            plan.dinner_time = first_dinner + timedelta(minutes=by)
            did.append([m, "dinner", by])
        ask_check = slipped is not None and fixed is None and not dead
        look = m and m % CHECK_MIN == 0
        if not (due or ask_check or look or (dead and m % 5 == 0)):
            continue
        p = eng.predict(now)
        state = p.fitted_params.get("pull_due")
        doubt = ask_check and bool(eng.probe_moves(now)[1])
        if doubt or (state and not state["reading"] and (checked is None or m >= checked + RECHECK_MIN)):
            # the app asks for a second thermometer, so the cook gets one and types in what it says
            checked = m
            did.append([m, "check", round(true_f)])
            eng.add_reading(Reading(now, "manual-meat-1", ProbeRole.MEAT, true_f, "manual"))
            if doubt:
                fixed = m               # and puts the probe back where it was
            if true_f >= plan.pull_temp_f - 1:
                return m + tw.hears_late_min, did
        elif due and not (ask_check and tw.doubts_slip):
            return m + tw.hears_late_min, did
        elif due:
            fixed = m
        rec = p.recommendation
        away = tw.away and tw.away[0] * expected_min <= m < tw.away[1] * expected_min
        if look and not away and rec is not None and not state and rec.oven_setpoint_f != oven.sets[-1][1]:
            found = bool(oven.out and oven.out[1] <= m < oven.out[2])
            oven.set(float(m), rec.oven_setpoint_f)
            did.append([m, "oven_found_off" if found else "oven", rec.oven_setpoint_f])
            eng.add_event(PhaseEvent(now, Phase.LOW_ROAST, oven_setpoint_f=rec.oven_setpoint_f, note="setpoint"))
    return None, did


def practice_cook(roast: Roast, plan: CookPlan, t_in: datetime, seed: int, story: str | None = None,
                  expected_min: float | None = None) -> dict:
    """One practice cook, with the oven left alone ("fixed") and following the app ("steered").

    Minutes count from the roast going in. "steered" is None without a dinner time: the app then gives no advice.
    ``story``: a presim_stories.TWISTS id, whose events happen to this roast. ``expected_min``: the planned roast time.
    """
    if plan.serve_temp_f is not None:
        raise ValueError("practice cooks need a pull temperature, not a serving temperature")
    if story is not None and plan.dinner_time is None:
        raise ValueError("a practice cook with a story needs a dinner time")
    twist = TWISTS[story] if story else PLAIN
    if expected_min is None:
        expected_min = planner.prior_cook_minutes(roast, plan, plan.low_oven_f)[1]
    d = _draw(roast, plan, seed)
    t_in += timedelta(minutes=twist.starts_late_min)
    dinner = plan.dinner_time and plan.dinner_time + timedelta(minutes=twist.dinner[-1][1] if twist.dinner else 0)
    oven = _Oven(roast, plan, d, t_in, twist, expected_min)
    out = {"seed": seed, "story": story, "start_min": twist.starts_late_min, "dinner": dinner and dinner.isoformat(),
           "oven_off_f": round(d["oven_off_f"] if twist.oven_off_f is None else twist.oven_off_f + 0.3 * d["oven_off_f"], 1),
           "door_min": d["door_min"] and round(d["door_min"]),
           "fixed": _result(oven, _pull_without_app(oven, expected_min), dinner, []), "steered": None}
    if plan.dinner_time is not None:
        oven = _Oven(roast, plan, d, t_in, twist, expected_min)
        pull, did = _pull_with_app(oven, expected_min)
        out["steered"] = _result(oven, pull, dinner, did)
    return out


def _result(oven: _Oven, pull: float | None, dinner: datetime | None, did: list) -> dict:
    """early_min: how long before dinner it is ready to serve (negative = late), None without a dinner time or a pull.
    pull_f: how hot the center really is when it comes out, whatever the probe says."""
    end = STEPS if pull is None else int(pull)
    curve = [[m, round(float(oven.core[m]), 1)] for m in range(0, end + 1, CURVE_EVERY)]
    early = pull_f = None
    if pull is not None:
        pull_f = round(float(np.interp(pull, np.arange(STEPS + 1), oven.core)), 1)
        curve.append([round(pull, 1), pull_f])
        if dinner is not None:
            ready = planner.dinner_ready_from_pull(oven.plan, oven.t_in + timedelta(minutes=pull))
            early = round((dinner - ready).total_seconds() / 60, 1)
    return {"pull_min": None if pull is None else round(pull, 1), "pull_f": pull_f, "early_min": early,
            "sets": [[m, sp] for m, sp in oven.sets], "out": oven.out and [round(x) for x in oven.out], "did": did,
            "curve": curve}


def run(roast: Roast, plan: CookPlan, t_in: datetime, n: int, with_stories: bool = False, workers: int = 4
        ) -> Iterator[dict]:
    """n practice cooks, each as soon as it is finished (so not in seed order). with_stories: each takes the next
    story in turn.

    In their own processes: this is seconds of solid work, and a server with a real cook on must not stall for it.
    """
    ids = list(TWISTS) if with_stories else [None]
    expected = planner.prior_cook_minutes(roast, plan, plan.low_oven_f)[1]
    pool = ProcessPoolExecutor(max_workers=max(1, min(workers, n)))
    try:
        for f in as_completed([pool.submit(practice_cook, roast, plan, t_in, s, ids[s % len(ids)], expected)
                               for s in range(n)]):
            yield f.result()
    finally:    # also when the page went away
        pool.shutdown(wait=False, cancel_futures=True)
