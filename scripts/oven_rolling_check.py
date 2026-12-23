"""Rolling oven forecasts. (Spike for #135.)

    python scripts/oven_rolling_check.py DATA_DIR FITS.json      # FITS.json comes from oven_model_fit.py

Every 10 min of an unseen cook: use the readings so far, then predict the next 60 min of air. The set points the cook
went on to dial are given to every model; doors are given to none.
"""
from __future__ import annotations

import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

import oven_model_fit as F
from roastcmd.oven_model import NAMES, Oven, simulate

AHEAD, BACK, EVERY = 60.0, 45.0, 10.0
TRIES = np.arange(-40, 41, 2.0)


def offsets_table(o: Oven) -> np.ndarray:
    table = np.repeat(F.vector(o), len(TRIES), axis=0)
    table[:, NAMES.index("offset")] = TRIES
    return table


def run_model(case: F.Case, table: np.ndarray, until: float, seen_until: float):
    return simulate(table, case.commands, case.start, until - case.start, start_air=case.start_air, cold=case.cold,
                    dt=F.DT, seen=(case.m, case.f), seen_until=seen_until)


def explain(case: F.Case, o: Oven, now: float, back: float) -> tuple[float, float]:
    """(offset, rms miss) of the offset that best explains the last ``back`` minutes before ``now``."""
    since = max(case.start + case.skip, now - back)
    t, air = run_model(case, offsets_table(o), now, since)
    e = np.minimum(np.abs(F.smooth(air) - F.smooth(np.interp(t, case.m, case.f))[:, None]), 40)[t > since]
    miss = np.mean(e ** 2, axis=0)
    best = int(np.argmin(miss + (TRIES - o.offset) ** 2 / 20))
    return float(TRIES[best]), float(np.sqrt(miss[best]))


def rolling(args) -> dict[str, np.ndarray]:
    case, runs, o = args
    base = F.baseline(case, runs)
    rows: dict[str, list] = {k: [] for k in ("model", *base)}
    for now in np.arange(case.start + 10, case.start + case.minutes - 15, EVERY):
        end = min(now + AHEAD, case.start + case.minutes)
        off, _ = explain(case, o, now, BACK)
        t, air = run_model(case, F.vector(o, off), end, now)
        real = np.interp(t, case.m, case.f)
        later = t > now
        rows["model"].append(_err(air[later, 0], real[later]))
        for name, minute in base.items():
            a = np.interp(t, case.start + np.arange(len(minute)) + 0.5, minute)
            past = (t <= now) & (t > max(now - BACK, case.start + case.skip))
            rows[name].append(_err((a + np.clip(np.median((real - a)[past]), -60, 60))[later], real[later]))
    return {k: np.array(v) for k, v in rows.items()}


def _err(a: np.ndarray, real: np.ndarray) -> tuple[float, float]:
    e = F.smooth(a) - F.smooth(real)
    return float(np.sqrt(np.mean(e ** 2))), float(np.mean(a - real))


def main(data: Path, fits: Path) -> None:
    bottom = F.bottom_cases(data)
    cooks = [n for n in bottom if n != "calibration"]
    ovens = {(r["kind"], r["left_out"]): Oven(**r["oven"]) for r in json.loads(fits.read_text(encoding="utf-8"))}
    with ProcessPoolExecutor(12) as pool:
        print("Next 60 min of oven air, every 10 min of an unseen cook: rms / mean size of the average miss (F)")
        jobs = [(kind, n) for kind in ("boost", "lag") for n in cooks]
        got = dict(zip(jobs, pool.map(rolling, [(bottom[n], bottom, ovens[j, n]) for j, n in jobs])))
        for label, kind, key in (("today", "boost", "today"), ("simple profile", "boost", "profile"),
                                 ("oven model, lag", "lag", "model"), ("oven model, boost", "boost", "model")):
            cells = [got[kind, n][key] for n in cooks]
            print(f"  {label:20s}", " | ".join(f"{n} {c[:, 0].mean():5.1f} /{np.abs(c[:, 1]).mean():5.1f}" for n, c in zip(cooks, cells)),
                  f"   all {np.mean([c[:, 0].mean() for c in cells]):5.1f} /{np.mean([np.abs(c[:, 1]).mean() for c in cells]):5.1f}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(Path(sys.argv[1]), Path(sys.argv[2]))
