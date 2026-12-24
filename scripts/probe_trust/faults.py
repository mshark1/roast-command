"""The four faults the check was not built for. How each is made is written down in TEST_PLAN.md; change neither after a run."""
from __future__ import annotations

from dataclasses import replace

import numpy as np

from cooks import Cook, no_oven_probe, sim3d_cook
from roastcmd.models import Phase, ProbeRole
from tuning import Case

WINDOW = {"stuck": 30, "swapped": 15, "oven": 45, "put back": 15}     # minutes a method has to speak up
AIR_F = 75.0          # what a probe lying on the counter goes to
LAG_MIN = .5          # how fast a thin probe follows a new temperature


def _case(c: Cook, name: str, readings: list, start: int, **detail) -> Case:
    return Case(name, readings, start, min(c.pull, start + WINDOW[name]), detail)


def stuck(c: Cook, pid: str, start: int) -> Case:
    held, out = None, []
    for r in c.readings:
        if r.probe_id == pid:
            if c.minute(r.t) < start:
                held = r.temp_f
            else:
                r = replace(r, temp_f=held)
        out.append(r)
    return _case(c, "stuck", out, start, probe=pid)


def swapped(c: Cook, start: int) -> Case:
    a, b = c.meat_ids()
    other = {a: b, b: a}
    return _case(c, "swapped", [replace(r, probe_id=other[r.probe_id]) if r.probe_id in other and c.minute(r.t) >= start else r
                                for r in c.readings], start)


def put_back(c: Cook, pid: str, start: int, out_min: float, silent: bool) -> Case:
    """Out from `start` for `out_min` minutes, then in the other spot: a simulated one, or where a real roast's other probe is."""
    if c.spots:
        there = lambda m, f: f + float(np.interp(m, np.arange(len(c.spots[pid])), c.spots["elsewhere"] - c.spots[pid]))
    else:
        q = [(c.minute(r.t), r.temp_f) for r in c.readings if r.role == ProbeRole.MEAT and r.probe_id != pid]
        t, v = np.array(q).T
        there = lambda m, f: float(np.interp(m, t, v))
    out, left, cold = [], None, None
    for r in c.readings:
        m = c.minute(r.t)
        if r.probe_id != pid or m < start:
            if r.probe_id == pid:
                left = r.temp_f
            out.append(r)
        elif m < start + out_min:
            cold = AIR_F + (left - AIR_F) * np.exp(-(m - start) / LAG_MIN)
            if not silent:
                out.append(replace(r, temp_f=round(cold, 1)))
        else:
            new = there(m, r.temp_f)
            cold = AIR_F if cold is None else cold
            out.append(replace(r, temp_f=round(new + (cold - new) * np.exp(-(m - start - out_min) / LAG_MIN), 1)))
    return _case(c, "put back", out, start, probe=pid, out_min=round(out_min, 1), silent=silent)


def oven_changed(c: Cook, seed: int, start: int, by_f: float) -> Case:
    """The same simulated cook with the oven turned by `by_f` at `start` and nobody saying so. No oven probe."""
    now = [v for t, v in c.info["setpoints"] if t <= start][-1]
    new = float(np.clip(now + by_f, 170, 425))
    k = no_oven_probe(sim3d_cook(seed, change=(start, new)))
    case = _case(c, "oven", k.readings, start, by_f=new - now)
    return replace(case, deadline=min(case.deadline, k.pull))


def oven_unlogged(c: Cook, start: int) -> Case:
    """A real roast without its oven probe and without the logged oven change (and door) of about minute `start`: the readings are real."""
    near = lambda e: e.phase == Phase.LOW_ROAST and abs(c.minute(e.t) - start) < 6
    was = [e.oven_setpoint_f for e in c.events if e.oven_setpoint_f and c.minute(e.t) < start - 6][-1]
    new = [e.oven_setpoint_f for e in c.events if e.oven_setpoint_f and near(e)][-1]
    case = _case(c, "oven", c.readings, start, by_f=new - was)
    return replace(case, cook=replace(c, events=[e for e in c.events if not near(e)]))


def cases(c: Cook, seed: int) -> list[Case]:
    """The faults put into one cook. Which ones and when is fixed by the seed."""
    rng = np.random.default_rng([seed, 11])
    ids, out = c.meat_ids(), []
    oven = any(r.role == ProbeRole.AMBIENT for r in c.readings)
    if c.group == "real":
        if not oven:
            return [oven_unlogged(c, m) for m in {"beef": (46, 67), "pork": (59,)}.get(c.name.split(" (")[0], (42,))]
        for s in range(40, c.pull - 14, 20):
            for p in ids:
                out.append(stuck(c, p, s))
                if len(ids) == 2:
                    out.append(put_back(c, p, s, rng.uniform(1, 3), bool(rng.random() < .5)))
            if len(ids) == 2:
                out.append(swapped(c, s))
        return out
    pick = lambda room: int(rng.integers(40, max(41, c.pull - room)))
    if not oven:
        if c.group == "sim3d":
            out.append(oven_changed(c, seed, pick(30), float(rng.choice([-100, -75, -50, 50, 75, 100]))))
        return out
    out.append(stuck(c, str(rng.choice(ids)), pick(20)))
    if len(ids) == 2:
        out.append(swapped(c, pick(15)))
    if c.group == "sim3d":
        out.append(put_back(c, str(rng.choice(ids)), pick(15), rng.uniform(1, 3), bool(rng.random() < .5)))
    return out
