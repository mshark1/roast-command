"""Cooks for the probe trust trial: the four real roasts, the app's 2D test simulator, and 3D simulated roasts that go on
into the rest. Times are minutes since the roast went in; temperatures are F."""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

from roastcmd.engine import CookEngine
from roastcmd.models import CookPlan, Phase, PhaseEvent, ProbeRole, Reading, Roast
from roastcmd.profile_check import DT, Block, half_axes
from roastcmd.profiles import CUTS, get_profile, plan_for
from roastcmd.sim import c2f, f2c, make_cook
from roastcmd.spikes import drop_spikes
from roastcmd.store import CookStore

REAL = {"beef": "20261219-1220-test-roast", "pork": "20261220-1552-pork-roast-test",
        "tri-tip 1": "20261222-1533-test-tri-tip-probe-1", "tri-tip 2": "20261222-1536-probe-2"}
DAY = {"beef": 19, "pork": 20, "tri-tip 1": 22, "tri-tip 2": 22}
T0 = datetime(2026, 3, 1, 12, tzinfo=timezone.utc)
SOLID = ("prime-rib-rare", "top-loin-low-slow", "pork-rib-roast", "pork-loin", "tri-tip")   # profiles of one solid piece
REST_MIN = 60


@dataclass
class Cook:
    name: str
    group: str                       # "real", "sim2d" or "sim3d"
    roast: Roast
    plan: CookPlan
    readings: list[Reading]          # oven to the end of the rest
    events: list[PhaseEvent]
    t_in: datetime
    pull: int                        # minute of the pull
    end: int                         # last minute of the rest that was logged
    spots: dict[str, np.ndarray] = field(default_factory=dict)   # sim3d: true F each minute at other spots in the meat
    info: dict = field(default_factory=dict)

    def minute(self, t: datetime) -> float:
        return (t - self.t_in).total_seconds() / 60

    def at(self, m: float) -> datetime:
        return self.t_in + timedelta(minutes=float(m))

    def meat_ids(self) -> list[str]:
        return sorted({r.probe_id for r in self.readings if r.role == ProbeRole.MEAT and 0 <= self.minute(r.t) <= self.pull})


def no_oven_probe(c: Cook) -> Cook:
    return replace(c, name=c.name + " (no oven probe)", readings=[r for r in c.readings if r.role == ProbeRole.MEAT])


def lose_packets(c: Cook, seed: int, share: float = 0.3) -> Cook:
    """Drop `share` of the packets at random, and all of them in two gaps of 2 to 6 minutes."""
    rng = np.random.default_rng([seed, 77])
    gaps = [(s, s + rng.uniform(2, 6)) for s in rng.uniform(20, max(21, c.pull), 2)]
    keep = [r for r in c.readings if rng.random() > share and not any(a <= c.minute(r.t) <= b for a, b in gaps)]
    return replace(c, name=c.name + " (lost packets)", readings=keep)


def real_cook(root: Path, name: str) -> Cook:
    roast, plan, rs, ev = CookStore(root).load(REAL[name])
    e = CookEngine(roast, plan)
    e.readings, e.events = drop_spikes(rs), ev
    end = e.phase_start(Phase.SEAR) or e.phase_start(Phase.DONE)
    mins = lambda t: int((t - e.t_in).total_seconds() / 60)
    return Cook(name, "real", roast, plan, e.readings, ev, e.t_in, mins(e.phase_start(Phase.REST)), mins(end))


def sim2d_cook(seed: int, oven: float, pull_f: float) -> Cook:
    """A cook from roastcmd/sim.py, as in the pilot. It stops at the pull."""
    k = make_cook(seed, oven_sp_f=oven, pull_f=pull_f, radio=True)
    pull = int((k.truth_pull - k.t_in).total_seconds() / 60)
    return Cook(f"2D {oven:.0f}/{seed}", "sim2d", k.roast, k.plan, k.readings, k.events, k.t_in, pull, pull)


def packets(series: dict[str, tuple[ProbeRole, np.ndarray]], end: float, seed: int) -> list[Reading]:
    """Radio readings about every 12 s, to 0.1 C, from one true value a minute."""
    rng, out = np.random.default_rng([seed, 433]), []
    for pid, (role, v) in series.items():
        ts = np.arange(rng.uniform(0, .2), end, .2)
        f = np.interp(ts, np.arange(len(v)), v) + rng.normal(0, .15, len(ts))
        f = np.round((f - 32) / 1.8, 1) * 1.8 + 32
        out += [Reading(T0 + timedelta(minutes=float(t)), pid, role, round(float(x), 2), "rtl_433") for t, x in zip(ts, f)]
    return sorted(out, key=lambda r: r.t)


def sim3d_cook(seed: int, change: tuple[float, float] | None = None, probes: int | None = None) -> Cook:
    """A solid roast in 3D (roastcmd/profile_check.py's block), with one or two probes near its middle.

    `change`: (minute, F) the real oven is turned to without a word in the log. All else stays as for the same seed."""
    rng = np.random.default_rng([seed, 3])
    prof = get_profile(SOLID[int(rng.integers(len(SOLID)))])
    plan = plan_for(prof.id)
    plan.low_oven_f = float(rng.choice([200, 225, 250, 300, 325]))
    w, length, girth = CUTS[prof.cut].example
    s = rng.uniform(.85, 1.15)
    true = Roast(w * s, length * s ** (1 / 3), girth * s ** (1 / 3), bone_in=False, start_temp_f=rng.uniform(36, 44), cut=prof.cut)
    block = Block(true, k=rng.uniform(.40, .50), cap=rng.uniform(3.35e6, 3.85e6))
    said = replace(true, weight_lb=round(true.weight_lb, 1), length_in=round(true.length_in + rng.uniform(-.5, .5), 1),
                   girth_in=round(true.girth_in + rng.uniform(-.5, .8), 1), start_temp_f=float(round(true.start_temp_f)))
    h_oven = rng.uniform(9, 20) * (2.0 if plan.convection else 1.0)
    offset, amp, per, phase = rng.uniform(-20, 20), rng.uniform(5, 15), rng.uniform(6, 16), rng.random()
    evap0, tau = rng.uniform(50, 300), rng.uniform(1, 4) * 60
    h_rest = rng.uniform(15, 25) if plan.rest_uncovered else rng.uniform(4, 8)
    room, heat, cool = rng.uniform(66, 76), rng.uniform(8, 18), rng.uniform(25, 60)
    sps = [(0.0, plan.low_oven_f)]
    logged = (float(rng.integers(30, 110)), float(rng.choice([-50, -25, 25, 50, 75])))
    if rng.random() < .5:
        sps.append((logged[0], float(np.clip(plan.low_oven_f + logged[1], 170, 400))))
    doors = sorted(float(x) for x in rng.uniform(20, 200, int(rng.integers(0, 3))))
    dips = rng.uniform(.15, .35, len(doors) + 1)
    # where the probes are: inches from the center. The third spot is for a probe put back somewhere else.
    a, b = half_axes(true)

    def spot(lo: float, hi: float) -> tuple[float, float, float]:
        for _ in range(200):
            r, ang = rng.uniform(lo, hi), rng.uniform(0, 2 * math.pi)
            x, y = r * math.cos(ang), r * math.sin(ang)
            if (x / a) ** 2 + (y / b) ** 2 < .55:
                return x, y, rng.uniform(-.8, .8)
        return 0., 0., 0.
    at = {"meat-1": spot(0, .4), "meat-2": spot(.4, 1.1), "elsewhere": spot(.5, 1.2)}
    two = bool(rng.random() < .6) if probes is None else probes == 2

    def weights(p):
        idx, fr = [], []
        for v, d, n in zip(p, block.d, block.inside.shape):
            u = max(0.0, abs(v) * .0254 / d - .5)
            i = min(int(u), n - 2)
            idx.append(i)
            fr.append(min(u - i, 1.0))
        return idx, fr
    W = {k: weights(p) for k, p in at.items()}

    def value(T, k):
        (i, j, l), (u, v, w_) = W[k]
        c = T[i:i + 2, j:j + 2, l:l + 2]
        return float(c2f(np.einsum("ijk,i,j,k", c, [1 - u, u], [1 - v, v], [1 - w_, w_])))

    T = np.full(block.inside.shape, float(f2c(true.start_temp_f)))
    per_min = round(60 / DT)
    air = room if plan.cold_start else plan.low_oven_f - dips[-1] * (plan.low_oven_f - room)
    track, air_f, m, pull = {k: [value(T, k)] for k in at}, [air], 0, None
    seen = ["meat-1", "meat-2"] if two else ["meat-1"]
    turned = sps + ([(change[0], None)] if change else [])
    while pull is None or m < pull + REST_MIN:
        sp = [v for t, v in sorted(turned, key=lambda x: x[0]) if t <= m][-1]
        if sp is None:
            sp = change[1]
        if any(m <= d < m + 1 for d in doors):
            air -= dips[[m <= d < m + 1 for d in doors].index(True)] * (air - room)
        air = min(sp, air + heat) if air < sp else max(sp, air - (air - room) * (1 - math.exp(-1 / cool)))
        real = air + offset * min(1, (air - room) / 100) + amp * (4 * abs((m / per + phase) % 1 - .5) - 1)
        for _ in range(per_min):
            if pull is None:
                T = block.step(T, float(f2c(real)), h_oven, evap0 * math.exp(-m / tau))
            else:
                T = block.step(T, float(f2c(room)), h_rest, 0.0)
        m += 1
        air_f.append(real if pull is None else room)
        for k in at:
            track[k].append(value(T, k))
        if pull is None and (min(track[k][-1] for k in seen) >= plan.pull_temp_f or m > 480):
            pull = m
    spots = {k: np.array(v) for k, v in track.items()}
    series = {k: (ProbeRole.MEAT, spots[k]) for k in seen} | {"oven": (ProbeRole.AMBIENT, np.array(air_f))}
    ev = [PhaseEvent(T0, Phase.LOW_ROAST, oven_setpoint_f=plan.low_oven_f)]
    ev += [PhaseEvent(T0 + timedelta(minutes=t), Phase.LOW_ROAST, oven_setpoint_f=v, note="setpoint") for t, v in sps[1:] if t < pull]
    ev += [PhaseEvent(T0 + timedelta(minutes=d), Phase.LOW_ROAST, note="door") for d in doors if d < pull]
    ev = sorted(ev, key=lambda e: e.t) + [PhaseEvent(T0 + timedelta(minutes=pull), Phase.REST)]
    info = dict(profile=prof.id, oven=plan.low_oven_f, setpoints=sps)
    return Cook(f"3D {seed}", "sim3d", said, plan, packets(series, m, seed), ev, T0, pull, m, spots, info)
