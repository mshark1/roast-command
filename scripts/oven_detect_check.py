"""Rolling oven forecasts, and telling two ovens apart. (Spike for #135.)

    python scripts/oven_detect_check.py DATA_DIR FITS.json      # FITS.json comes from oven_model_fit.py

1. Every 10 min of an unseen cook: use the readings so far, then predict the next 60 min of air. The set points the cook
   went on to dial are given to every model; doors are given to none.
2. Which oven is it? Each oven's model explains the start of a run it was not fitted to; the better one wins.
"""
from __future__ import annotations

import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

import oven_model_fit as F
from roastcmd.cooker_profile import load_run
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


def top_cases(data: Path) -> dict[str, F.Case]:
    cal = load_run(data / "calibration" / "oven-cal_2026-12-21_081440.jsonl", 350.0)
    at = 4.6                               # the door dip at 08:19, dial just moved to 0
    commands = [F.Command(at, "door", 350.0), *[c for c in cal.commands if c.kind == "off"]]
    first = F.Case("top calibration", commands, at, cal.m[-1] - at - 0.5, float(np.interp(at, cal.m, cal.f)), False,
                   cal.m, cal.f, [], 0.0, cal)
    run = load_run(data / "cooks-loin" / "20261220-1602")
    load = next(c for c in run.commands if c.kind == "load")
    # The typed readings start 9 min in, from another thermometer, so only their shape is used (the offset is free).
    loin = F.Case("pork loin (typed)", [c for c in run.commands if c.kind in ("load", "setpoint") and c.m < 95], load.m,
                  run.m[-1] - load.m, 220.0, False, run.m, run.f, [], 9.0, run)
    return {c.name: c for c in (first, loin)}


def _fit(args):
    return F.fit(*args)


def main(data: Path, fits: Path) -> None:
    bottom, top = F.bottom_cases(data), top_cases(data)
    cooks = [n for n in bottom if n != "calibration"]
    ovens = {(r["kind"], r["left_out"]): Oven(**r["oven"]) for r in json.loads(fits.read_text(encoding="utf-8"))}
    with ProcessPoolExecutor(12) as pool:
        print("Next 60 min of oven air, every 10 min of an unseen cook: rms / mean size of the average miss (F)")
        jobs = [(kind, n) for kind in ("boost", "lag") for n in cooks]
        got = dict(zip(jobs, pool.map(rolling, [(bottom[n], bottom, ovens[j, n]) for j, n in jobs])))
        for label, kind, key in (("today", "boost", "today"), ("simple profile", "boost", "profile"),
                                 ("oven model, lag", "lag", "model"), ("oven model, boost", "boost", "model")):
            cells = [got[kind, n][key] for n in cooks]
            print(f"  {label:20s}", "   ".join(f"{n} {c[:, 0].mean():5.1f} /{np.abs(c[:, 1]).mean():5.1f}" for n, c in zip(cooks, cells)),
                  f"   all {np.mean([c[:, 0].mean() for c in cells]):5.1f} /{np.mean([np.abs(c[:, 1]).mean() for c in cells]):5.1f}")

        # Bottom runs are judged by a bottom model that has not seen them; likewise the top calibration.
        both = list(top.values())
        starts = [(both, "boost", s) for s in range(3)] + [([both[1]], "boost", s) for s in range(3)]
        done = list(pool.map(_fit, starts))
        top_all = min(done[:3], key=lambda r: r[2])[0]
        top_from_loin = min(done[3:], key=lambda r: r[2])[0]
    print("\nTop oven, boost F (cool, hot), fits from three starts:", [(round(r[0].boost), round(r[0].boost_hot)) for r in done[:3]],
          "| bottom:", (round(ovens["boost", None].boost), round(ovens["boost", None].boost_hot)))
    print("\nWhich oven? rms miss (F) of each oven's model on the first minutes of the run (lower fits better)")
    print(f"  {'run':20s} {'really':7s}" + "".join(f"{f'{w} min: bottom/top':>24s}" for w in (15, 30, 60)))
    rows = [(bottom[n], "bottom", ovens["boost", n], top_all) for n in cooks]
    rows.append((top["top calibration"], "top", ovens["boost", None], top_from_loin))
    for case, really, b, u in rows:
        cells = []
        for w in (15, 30, 60):
            now = min(case.start + w, case.start + case.minutes)
            x, y = explain(case, b, now, 1e3)[1], explain(case, u, now, 1e3)[1]
            cells.append(f"{x:5.1f} /{y:5.1f} {'bottom' if x < y else 'top':>7s}")
        print(f"  {case.name:20s} {really:7s}" + "".join(f"{c:>24s}" for c in cells))


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(Path(sys.argv[1]), Path(sys.argv[2]))
