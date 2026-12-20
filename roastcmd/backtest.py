"""Replay cooks through CookEngine and score pull-time predictions.

    python -m roastcmd.backtest                 # 40 synthetic cooks
    python -m roastcmd.backtest --n 100 --seed 1000
    python -m roastcmd.backtest --cook <cook_id> # a recorded cook from data/cooks

    python -m roastcmd.backtest --radio         # 40 synthetic cooks with radio probes

A prediction is made at every reading time (the manual-entry cadence), or every 5 minutes for
cooks with radio probes. Error = predicted
median pull - true pull (minutes; + = predicted too late). Reported vs fraction of the cook
elapsed and vs time remaining, with 10-90% interval coverage. The goal check: from the
halfway point on, are >= 80% of predictions within +/-10 min?
"""
from __future__ import annotations

import argparse
import time
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np

from .engine import CookEngine
from .models import Phase, PhaseEvent, ProbeRole, Reading
from .sim import make_cook

RADIO_EVERY_MIN = 5.0


@dataclass
class Row:
    cook: str
    frac: float          # fraction of cook elapsed at prediction time
    remaining: float     # true minutes remaining
    err: float           # predicted - true, minutes
    covered: bool        # truth inside [p10, p90]
    width: float         # p90 - p10, minutes
    secs: float          # predict() wall time


def replay(roast, plan, events: list[PhaseEvent], readings: list[Reading], truth: datetime,
           name: str = "", every_min: float = 0.0) -> list[Row]:
    eng = CookEngine(roast, plan)
    t_in = next(e.t for e in events if e.phase == Phase.LOW_ROAST and not e.note)
    for e in events:
        if e.phase == Phase.LOW_ROAST:
            eng.add_event(e)
    total = (truth - t_in).total_seconds() / 60
    rows = []
    rs = sorted(readings, key=lambda r: r.t)
    i = 0
    times = sorted({r.t for r in rs if r.t < truth})
    if every_min:  # radio: predicting at every packet would take hours
        n = int((truth - t_in).total_seconds() / 60 / every_min)
        times = [t_in + timedelta(minutes=every_min * k) for k in range(n + 1)]
    for now in times:
        while i < len(rs) and rs[i].t <= now:
            eng.add_reading(rs[i])
            i += 1
        if not any(r.role == ProbeRole.MEAT for r in eng.readings):
            continue
        a = time.perf_counter()
        p = eng.predict(now)
        dt = time.perf_counter() - a
        if p.pull_time is None:
            continue
        err = (p.pull_time - truth).total_seconds() / 60
        rem = (truth - now).total_seconds() / 60
        cov = p.pull_time_lo <= truth <= p.pull_time_hi
        rows.append(Row(name, (now - t_in).total_seconds() / 60 / total, rem, err, bool(cov),
                        (p.pull_time_hi - p.pull_time_lo).total_seconds() / 60, dt))
    return rows


def recorded_truth(eng_readings: list[Reading], events: list[PhaseEvent], pull_f: float) -> datetime | None:
    for e in events:
        if e.phase == Phase.REST:
            return e.t
    by: dict[str, list[Reading]] = {}
    for r in eng_readings:
        if r.role == ProbeRole.MEAT:
            by.setdefault(r.probe_id, []).append(r)
    best = None
    for rs in by.values():
        rs.sort(key=lambda r: r.t)
        for a, b in zip(rs, rs[1:]):
            if a.temp_f < pull_f <= b.temp_f:
                f = (pull_f - a.temp_f) / (b.temp_f - a.temp_f)
                t = a.t + (b.t - a.t) * f
                best = t if best is None else min(best, t)
                break
    return best


def summarize(rows: list[Row]) -> str:
    if not rows:
        return "no predictions"
    err = np.array([r.err for r in rows])
    frac = np.array([r.frac for r in rows])
    rem = np.array([r.remaining for r in rows])
    cov = np.array([r.covered for r in rows])
    wid = np.array([r.width for r in rows])
    secs = np.array([r.secs for r in rows])
    out = []

    def line(label, m):
        if m.sum() == 0:
            return f"  {label:>14s}  (none)"
        e = err[m]
        return (f"  {label:>14s}  n={m.sum():4d}  bias {np.mean(e):+6.1f}  MAE {np.mean(np.abs(e)):5.1f}  "
                f"p80|err| {np.percentile(np.abs(e), 80):5.1f}  within10 {np.mean(np.abs(e) <= 10) * 100:5.1f}%  "
                f"cover80 {np.mean(cov[m]) * 100:5.1f}%  width {np.median(wid[m]):5.0f}")
    out.append("By fraction of cook elapsed (minutes; + = predicted late):")
    for lo, hi in [(0, .25), (.25, .5), (.5, .75), (.75, 1.01)]:
        out.append(line(f"{lo:.2f}-{min(hi, 1):.2f}", (frac >= lo) & (frac < hi)))
    out.append("By true time remaining:")
    for lo, hi in [(240, 1e9), (120, 240), (60, 120), (30, 60), (0, 30)]:
        out.append(line(f"{lo}-{hi if hi < 1e8 else 'inf'} min", (rem >= lo) & (rem < hi)))
    m = frac >= 0.5
    w10 = np.mean(np.abs(err[m]) <= 10) if m.any() else float("nan")
    out.append(f"GOAL (from halfway on, >=80% within +/-10 min): {w10 * 100:.1f}% -> "
               f"{'MET' if w10 >= 0.8 else 'NOT MET'}")
    out.append(f"predict() time: median {np.median(secs) * 1000:.0f} ms, max {secs.max() * 1000:.0f} ms")
    return "\n".join(out)


def run_synthetic(n: int, seed: int, verbose: bool = False, **kw) -> list[Row]:
    rows: list[Row] = []
    for k in range(n):
        c = make_cook(seed + k, **kw)
        if c.truth_pull is None:
            continue
        rr = replay(c.roast, c.plan, c.events, c.readings, c.truth_pull, f"sim{seed + k}",
                    every_min=RADIO_EVERY_MIN if kw.get("radio") else 0.0)
        if verbose and rr:
            half = [r for r in rr if r.frac >= 0.5]
            e0 = rr[0].err
            eh = half[0].err if half else float("nan")
            print(f"  sim{seed + k}: ribs {c.info['ribs']} truth {c.info['truth_min']:.0f} min, oven off "
                  f"{c.info['offset_f']:+.0f} F, amb {c.info['ambient']}, probes "
                  f"{ {k2: round(v, 2) for k2, v in c.info['probe_off_in'].items()} }  err@start {e0:+.0f}  "
                  f"err@half {eh:+.0f}  max|err| 2nd half {max((abs(r.err) for r in half), default=0):.0f}")
        rows.extend(rr)
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m roastcmd.backtest")
    ap.add_argument("--n", type=int, default=40)
    ap.add_argument("--seed", type=int, default=100)
    ap.add_argument("--oven", type=float, default=200.0)
    ap.add_argument("--cook", help="replay a recorded cook id from data/cooks")
    ap.add_argument("--data", help="cooks directory")
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("--wet", action="store_true",
                    help="robustness variant: surface stays wet all cook (persistent evaporation)")
    ap.add_argument("--radio", action="store_true",
                    help="synthetic cooks with radio probes (meat and oven air every 12 s)")
    a = ap.parse_args(argv)
    if a.cook:
        from .store import CookStore
        st = CookStore(a.data)
        roast, plan, readings, events = st.load(a.cook)
        truth = recorded_truth(readings, events, plan.pull_temp_f)
        if truth is None:
            print("cook never reached pull temp; nothing to score")
            return 1
        dense = any(r.source == "rtl_433" for r in readings)
        rows = replay(roast, plan, events, readings, truth, a.cook, every_min=RADIO_EVERY_MIN if dense else 0.0)
        for r in rows:
            print(f"  elapsed {r.frac * 100:5.1f}%  remaining {r.remaining:6.1f}  err {r.err:+6.1f}  covered {r.covered}")
    else:
        kw = {"evap_tau_h": (8.0, 20.0)} if a.wet else {}
        rows = run_synthetic(a.n, a.seed, a.verbose, oven_sp_f=a.oven, radio=a.radio, **kw)
        print(f"{len({r.cook for r in rows})} synthetic cooks (2D elliptical generator, oven {a.oven:.0f} F)")
    print(summarize(rows))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
