"""Check a cook profile against a 3D heat simulation, from the oven to carving.

    python -m roastcmd.profile_check top-loin-low-slow      # one profile, at its cut's example size
    python -m roastcmd.profile_check                        # every profile it can simulate
    python -m roastcmd.profile_check top-loin-low-slow --size 4.79 7.5 18.5

The probes correct a wrong roast time while the cook runs. Nothing corrects a wrong rest or sear, so those
must be right in the profile. The engine's model is a round cylinder; this one is a solid, flat-ended piece
with an elliptical section that has the measured weight, length and girth, so a flat roast is really flat.
Meat properties, oven error, surface heat and drying are drawn at random, as in sim.py.

It is a simulation too, not a measurement: no bones, no fat cap, and the surface heat during the rest and the
sear is an assumption. A logged cook overrules it. A hollow or jointed cut (chicken) can't be checked.
For a solid cut with a fixed carryover the rise only has to be at least that much: the fixed value is meant to be low.
"""
from __future__ import annotations

import argparse
import math
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import numpy as np

from . import planner
from .engine import CookEngine
from .models import Phase, PhaseEvent, ProbeRole, Reading, Roast
from .physics import LB_PER_IN3
from .profiles import CUTS, PROFILES, Profile, get_profile, plan_for
from .sim import IN, _ellipse_perimeter, c2f, f2c

DX, DT = 0.004, 10.0       # m, s
STAND_MIN = 10             # from the end of the sear to carving
SETTLED_F = 2.0            # a rest has done its job when the center is this close to its peak
CARRY_TOL_F = 4.0          # how far the app's carryover may be from the simulated one


@dataclass
class Run:
    pull_min: float        # oven to pull
    rest_f: np.ndarray     # center at each minute of a long rest, starting at the pull
    carve_f: float         # center when carved, after the profile's own rest and sear
    core_f: np.ndarray     # center at each minute of the roast


def half_axes(roast: Roast) -> tuple[float, float]:
    """Half width and half height (in) of the ellipse with this roast's section area and girth."""
    area = roast.weight_lb / LB_PER_IN3 / roast.length_in
    r = math.sqrt(area / math.pi)
    if _ellipse_perimeter(r, r) >= roast.girth_in:         # rounder than round: the tape read short
        return r, r
    lo, hi = 1.0, 8.0                                      # width / height
    for _ in range(50):
        q = (lo + hi) / 2
        lo, hi = (q, hi) if _ellipse_perimeter(r * math.sqrt(q), r / math.sqrt(q)) < roast.girth_in else (lo, q)
    return r * math.sqrt(lo), r / math.sqrt(lo)


class Block:
    """One eighth of the roast on a grid: the other seven mirror it."""

    def __init__(self, roast: Roast, k: float, cap: float):
        a, b = (v * IN for v in half_axes(roast))
        self.k = k
        n = [max(3, round(d / DX)) for d in (a, b, roast.length_in * IN / 2)]
        self.d = [a / n[0], b / n[1], roast.length_in * IN / 2 / n[2]]
        x, y = ((np.arange(n[i]) + 0.5) * self.d[i] for i in (0, 1))
        self.inside = np.broadcast_to(((x[:, None] / a) ** 2 + (y[None, :] / b) ** 2 <= 1)[:, :, None], n)
        dx, dy, dz = self.d
        # a stepped edge is longer than the curve it follows: scale it to the real surface
        steps = 4 * (n[0] * dx + n[1] * dy)
        round_ = math.pi * (3 * (a + b) - math.sqrt((3 * a + b) * (a + 3 * b))) / steps
        self.area = [dy * dz * round_, dx * dz * round_, dx * dy]
        self.link, self.skin = [], []
        for ax in range(3):
            nxt = np.zeros(n, bool)
            here = tuple(slice(None, -1) if i == ax else slice(None) for i in range(3))
            there = tuple(slice(1, None) if i == ax else slice(None) for i in range(3))
            nxt[here] = self.inside[there]
            face = dx * dy * dz / self.d[ax]
            self.link.append((self.inside[here] & self.inside[there]) * k * face / self.d[ax])
            self.skin.append(self.inside & ~nxt)
        self.heat_cap = cap * dx * dy * dz
        self.surface = np.logical_or.reduce(self.skin)

    def step(self, T: np.ndarray, air_c: float, h: float, evap: float) -> np.ndarray:
        q = np.zeros_like(T)
        for ax in range(3):
            here = tuple(slice(None, -1) if i == ax else slice(None) for i in range(3))
            there = tuple(slice(1, None) if i == ax else slice(None) for i in range(3))
            f = self.link[ax] * (T[there] - T[here])
            q[here] += f
            q[there] -= f
            u = 1 / (1 / h + self.d[ax] / 2 / self.k)
            q += self.skin[ax] * self.area[ax] * (u * (air_c - T) - evap)
        T = T + q * DT / self.heat_cap
        return np.where(self.surface, np.minimum(T, 100.0), T)   # wet meat doesn't pass boiling


def run(roast: Roast, plan, seed: int, rest_min: int = 90) -> Run:
    rng = np.random.default_rng(seed)
    block = Block(roast, k=rng.uniform(0.40, 0.50), cap=rng.uniform(3.35e6, 3.85e6))
    h_oven = rng.uniform(9, 20) * (2.0 if plan.convection else 1.0)
    oven = plan.low_oven_f + rng.uniform(-10, 10)
    evap0, tau = rng.uniform(50, 300), rng.uniform(1, 4) * 3600
    # uncovered was 8-13; the tri-tips of 2026-12-22 cooled about twice as fast (physics.H_REST_UNCOVERED)
    h_rest = rng.uniform(15, 25) if plan.rest_uncovered else rng.uniform(4, 8)
    room = rng.uniform(66, 76)
    h_sear = rng.uniform(20, 35)
    per_min = round(60 / DT)
    T = np.full(block.inside.shape, float(f2c(roast.start_temp_f or 38.0)))
    core = lambda: float(c2f(T[0, 0, 0]))

    track = [core()]
    while track[-1] < plan.pull_temp_f:
        if len(track) > 16 * 60:
            raise ValueError("does not reach the pull temperature in 16 h")
        m = len(track) - 1
        air = room + (oven - room) * (1 - math.exp(-m / 12)) if plan.cold_start else oven
        for _ in range(per_min):
            T = block.step(T, float(f2c(air)), h_oven, evap0 * math.exp(-m * 60 / tau))
        track.append(core())
    pull = len(track) - 2 + (plan.pull_temp_f - track[-2]) / (track[-1] - track[-2])

    wait = round(max(plan.rest_min, plan.sear_preheat_min) if planner.has_sear(plan) else plan.rest_min)
    rest, at_sear = [core()], T
    for m in range(1, max(rest_min, wait) + 1):
        for _ in range(per_min):
            T = block.step(T, float(f2c(room)), h_rest, 0.0)
        rest.append(core())
        if m == wait:
            at_sear = T
    T = at_sear
    for _ in range(round(plan.sear_min * per_min)):
        T = block.step(T, float(f2c(plan.sear_oven_f)), h_sear, 0.0)
    if planner.has_sear(plan):
        for _ in range(STAND_MIN * per_min):
            T = block.step(T, float(f2c(room)), h_rest, 0.0)
    return Run(pull, np.array(rest), core(), np.array(track))


def app_carryover(roast: Roast, plan, r: Run) -> float:
    """The rise the app shows just before the pull, when its probe has read the simulated center."""
    t0 = datetime(2026, 1, 1, 12, tzinfo=timezone.utc)
    eng = CookEngine(roast, plan)
    eng.add_event(PhaseEvent(t0, Phase.LOW_ROAST, oven_setpoint_f=plan.low_oven_f))
    last = int(r.pull_min) - 1
    for m in range(0, last + 1, 5):
        eng.add_reading(Reading(t0 + timedelta(minutes=m), "m", ProbeRole.MEAT, round(float(r.core_f[m]), 1), "sim"))
    return float(eng.predict(t0 + timedelta(minutes=last)).fitted_params["carryover_f"])


def check(profile: Profile, size: tuple[float, float, float] | None = None, n: int = 20) -> dict:
    """Simulate `n` cooks. Returns the numbers and a list of warnings."""
    cut = CUTS[profile.cut]
    if cut.probe2_hint is not None:      # two muscles that heat differently: not one solid piece
        raise ValueError(f"{cut.name}: not a solid piece, so it can't be simulated")
    weight, length, girth = size or cut.example
    roast = Roast(weight, length, girth, bone_in=False, start_temp_f=38, cut=profile.cut)
    plan = plan_for(profile.id)
    runs = [run(roast, plan, seed) for seed in range(n)]
    pct = lambda v: [round(float(x), 1) for x in np.percentile(v, (10, 50, 90))]
    rest = np.array([r.rest_f for r in runs])
    settled = [int(np.argmax(r.rest_f >= r.rest_f.max() - SETTLED_F)) for r in runs]
    wait = round(planner.post_pull_minutes(plan) - plan.sear_min)
    a, b = half_axes(roast)
    out = {
        "section_in": (round(2 * a, 1), round(2 * b, 1)),
        "pull_min": pct([r.pull_min for r in runs]),
        "app_pull_min": [round(float(x), 1) for x in planner.prior_cook_minutes(roast, plan, plan.low_oven_f)],
        "rest_curve": {m: pct(rest[:, m]) for m in (0, 10, 15, 20, 30, 45, 60)},
        "settled_min": pct(settled),
        "rise_f": pct(rest[:, wait] - rest[:, 0]),
        "app_rise_f": pct([app_carryover(roast, plan, r) for r in runs[:5]]),
        "carve_f": pct([r.carve_f for r in runs]),
        "warnings": [],
    }
    warn = out["warnings"].append
    slow = out["settled_min"][2]
    if wait > slow + 5:
        warn(f"the rest is {wait} min, but the center is within {SETTLED_F:.0f} F of its peak after {slow:.0f}")
    if wait < out["settled_min"][0] - 5:
        warn(f"the rest is {wait} min, but the center is still rising until about {out['settled_min'][1]:.0f}")
    if cut.carryover_f is not None:
        if out["rise_f"][0] < cut.carryover_f:
            warn(f"the profile counts on +{cut.carryover_f:.0f} F during the rest, but the simulation gives "
                 f"as little as +{out['rise_f'][0]:.0f}")
    elif abs(out["app_rise_f"][1] - out["rise_f"][1]) > CARRY_TOL_F:
        warn(f"the app expects +{out['app_rise_f'][1]:.0f} F during the rest, the simulation +{out['rise_f'][1]:.0f}")
    if not out["app_pull_min"][0] <= out["pull_min"][1] <= out["app_pull_min"][2]:
        warn("the simulated roast time is outside the app's cautious range, which the put-in time is planned from")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("profile", nargs="?", help="profile id (default: all)")
    ap.add_argument("--size", nargs=3, type=float, metavar=("LB", "LENGTH_IN", "GIRTH_IN"))
    ap.add_argument("-n", type=int, default=20, help="simulated cooks (default 20)")
    args = ap.parse_args(argv)
    bad = 0
    for p in [get_profile(args.profile)] if args.profile else PROFILES:
        print(f"\n{p.id}")
        try:
            r = check(p, args.size, args.n)
        except ValueError as e:
            print(f"  skipped: {e}")
            continue
        span = lambda v, unit: f"{v[1]:.0f} {unit}  ({v[0]:.0f} to {v[2]:.0f})"
        print(f"  section           {r['section_in'][0]} x {r['section_in'][1]} in, no bones")
        print(f"  roast to the pull {span(r['pull_min'], 'min')}   app: {span(r['app_pull_min'], 'min')}")
        print("  center in the rest" + "".join(f"  {m} min {v[1]:.0f} F" for m, v in r["rest_curve"].items()))
        print(f"  rest settled after {span(r['settled_min'], 'min')}   profile: {plan_for(p.id).rest_min:.0f} min")
        print(f"  rise in the rest  {span(r['rise_f'], 'F')}   app: {span(r['app_rise_f'], 'F')}")
        print(f"  center at carving {span(r['carve_f'], 'F')}")
        for w in r["warnings"]:
            print(f"  CHECK: {w}")
        bad += bool(r["warnings"])
    return int(bad > 0)


if __name__ == "__main__":
    raise SystemExit(main())
