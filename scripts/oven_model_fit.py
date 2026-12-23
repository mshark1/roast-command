"""Fit the oven model to the bottom oven and score it on cooks it has not seen. (Spike for #135.)

    python scripts/oven_model_fit.py DATA_DIR OUT.json

Compares three explanations of the overshoot: a lagging sensor, a preheat boost, and both. About a minute.
"""
from __future__ import annotations

import json
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import astuple, dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
from scipy.optimize import differential_evolution

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from roastcmd.cooker_profile import Command, Run, door_dips, learn, load_run, measure, predict_air  # noqa: E402
from roastcmd.oven import ROOM_F, OvenSchedule, nominal_air  # noqa: E402
from roastcmd.oven_model import NAMES, Oven, simulate  # noqa: E402

DT = 0.2
BOUNDS = {"power": (15, 120), "power_slope": (-0.2, 1.0), "element_lag": (0.1, 3), "air_wall": (0.7, 30),
          "wall_air": (3, 120), "loss": (20, 300), "wall_power": (0, 1), "sensor_lag": (0.2, 20),
          "sensor_wall": (0, 0.8), "offset": (-30, 40), "band": (0.1, 8), "boost": (0, 120), "boost_hot": (0, 150)}
FIXED = {"lag": {"boost": 0.0, "boost_hot": 0.0}, "boost": {"sensor_lag": 0.5, "sensor_wall": 0.0}, "both": {}}


@dataclass
class Case:
    """One stretch of a labelled run. ``dips`` are used in fitting only: a forecast cannot know them."""
    name: str
    commands: list[Command]
    start: float
    minutes: float
    start_air: float
    cold: bool
    m: np.ndarray
    f: np.ndarray
    dips: list[tuple[float, float]]
    skip: float = 3.0
    run: Run | None = None


def two_oven_case(data: Path, oven: str) -> Case:
    """The test of 2026-12-23, up to switching off (today's model has no "off"). See the README beside the logs."""
    run = load_run(data / "calibration" / f"oven-cal_2026-12-23_094117_{oven}.jsonl")
    start, off = run.commands[0].m, next(c.m for c in run.commands if c.kind == "off")
    commands = [c for c in run.commands if c.logged and c.kind == "setpoint"]
    dips = [(float(run.m[b]), float(run.f[b])) for _, b in door_dips(run.m, run.f) if run.m[b] > 100]
    return Case("two-oven test", commands, start, off - start, float(np.interp(start, run.m, run.f)), True,
                run.m, run.f, dips, 0.0, run)


def top_cases(data: Path) -> dict[str, Case]:
    cal = load_run(data / "calibration" / "oven-cal_2026-12-21_081440.jsonl", 350.0)
    at = 4.6                               # the door dip at 08:19, dial just moved to 0
    commands = [Command(at, "door", 350.0), *[c for c in cal.commands if c.kind == "off"]]
    return {"calibration": Case("calibration", commands, at, cal.m[-1] - at - 0.5, float(np.interp(at, cal.m, cal.f)),
                                False, cal.m, cal.f, [], 0.0, cal), "two-oven test": two_oven_case(data, "top")}


def bottom_cases(data: Path) -> dict[str, Case]:
    out = {}
    cal = load_run(data / "calibration" / "oven-cal_2026-12-21_090157.jsonl")
    out["calibration"] = Case("calibration", cal.commands, cal.commands[0].m, cal.m[-1] - cal.commands[0].m,
                              float(np.interp(cal.commands[0].m, cal.m, cal.f)), True, cal.m, cal.f, [], 0.0, cal)
    for name, folder, end in (("top loin", "20261219-1220-test-roast", 171.0),
                              ("pork rib roast", "20261220-1552-pork-roast-test", 112.0),
                              ("tri-tips", "20261222-1533-test-tri-tip-probe-1", 104.0)):
        run = load_run(data / "cooks" / folder)
        load = next(c for c in run.commands if c.kind == "load")
        air = float(np.interp(load.m, run.m, run.f)) if load.from_cold else load.setpoint_f - 0.25 * (load.setpoint_f - ROOM_F)
        dips = [(float(run.m[b]), float(run.f[b])) for _, b in door_dips(run.m, run.f) if run.m[b] > load.m + 1]
        commands = [c for c in run.commands if c.kind in ("load", "setpoint")]
        if name == "tri-tips":      # the second load is the sear; its door is already among the dips
            commands = [c for c in commands if c.kind == "setpoint" or c is load]
        out[name] = Case(name, commands, load.m, end - load.m, air, load.from_cold, run.m, run.f, dips,
                         0.0 if load.from_cold else 3.0, run)
    out["two-oven test"] = two_oven_case(data, "bottom")
    return out


def smooth(x: np.ndarray, minutes: float = 5.0) -> np.ndarray:
    k = max(1, int(minutes / DT)) | 1
    pad = np.pad(x, [(k // 2, k // 2)] + [(0, 0)] * (x.ndim - 1), mode="edge")
    total = np.cumsum(np.concatenate([np.zeros_like(pad[:1]), pad]), axis=0)
    return (total[k:] - total[:-k]) / k


def error(case: Case, table: np.ndarray, dips: bool = True, minutes: float | None = None) -> np.ndarray:
    """(times, ovens) predicted minus measured, only where there are readings."""
    t, air = simulate(table, case.commands, case.start, min(minutes or np.inf, case.minutes), start_air=case.start_air,
                      cold=case.cold, dips=case.dips if dips else [], dt=DT)
    near = np.abs(case.m[np.clip(np.searchsorted(case.m, t), 1, len(case.m) - 1)] - t) < 1
    real = np.interp(t, case.m, case.f)
    # Smoothed: where the thermostat is within its cycle is luck, its mean and the overshoots are not.
    diff = smooth(air) - smooth(real)[:, None]
    return diff[near & (t > case.start + case.skip)]


def cost(cases: list[Case], tables: list[np.ndarray]) -> np.ndarray:
    """Mean over the runs of an rms that counts big misses less than fully (doors nobody logged)."""
    parts = [np.sqrt(np.mean(800 * (np.sqrt(1 + error(c, table) ** 2 / 400) - 1), axis=0))
             for c, table in zip(cases, tables)]
    return np.nan_to_num(np.mean(parts, axis=0), nan=1e3, posinf=1e3)


def fit(cases: list[Case], kind: str, seed: int = 0, iterations: int = 200) -> tuple[Oven, dict[str, float], float]:
    """The oven, the offset of each run, and the cost. The dial can move between runs, so each has its own offset."""
    held = FIXED[kind]
    free = [n for n in NAMES if n not in held and n != "offset"]
    bounds = [BOUNDS[n] for n in free] + [BOUNDS["offset"]] * len(cases)

    def tables(x: np.ndarray) -> list[np.ndarray]:
        rows = np.tile([held.get(n, 0.0) for n in NAMES], (x.shape[1], 1)).astype(float)
        rows[:, [NAMES.index(n) for n in free]] = x[:len(free)].T
        out = []
        for k in range(len(cases)):
            out.append(rows.copy())
            out[-1][:, NAMES.index("offset")] = x[len(free) + k]
        return out

    got = differential_evolution(lambda x: cost(cases, tables(x)), bounds, popsize=6, seed=seed, maxiter=iterations,
                                 tol=1e-4, polish=False, vectorized=True, updating="deferred", init="sobol",
                                 mutation=(0.4, 0.9), recombination=0.8)
    offsets = dict(zip([c.name for c in cases], map(float, got.x[len(free):])))
    row = tables(got.x[:, None])[0][0]
    row[NAMES.index("offset")] = np.median(list(offsets.values()))
    return Oven(*map(float, row)), offsets, float(got.fun)


def vector(o: Oven, offset: float | None = None) -> np.ndarray:
    row = np.array(astuple(o), float)
    if offset is not None:
        row[NAMES.index("offset")] = offset
    return row[None, :]


def live_offset(o: Oven, case: Case, minutes: float) -> float:
    """The offset that best explains the first ``minutes`` of readings: what the app could know by then."""
    tries = np.arange(-40, 41, 2.0)
    table = np.repeat(vector(o), len(tries), axis=0)
    table[:, NAMES.index("offset")] = tries
    e = error(case, table, dips=False, minutes=minutes)
    # A weak pull toward the usual offset, worth one 10 F miss.
    return float(tries[np.argmin(np.mean(np.minimum(np.abs(e), 40) ** 2, axis=0) + (tries - o.offset) ** 2 / 10)])


def baseline(case: Case, runs: dict[str, Case]) -> dict[str, np.ndarray]:
    """Air each minute from today's model and from the simple learned profile, for the same commands."""
    steps = int(case.minutes)
    t0 = datetime(2026, 1, 1, tzinfo=timezone.utc)
    s = OvenSchedule(t0, [(t0 + timedelta(minutes=c.m - case.start), c.setpoint_f) for c in case.commands],
                     preheated=not case.cold)
    profile = replace(learn([measure(r.run) for n, r in runs.items() if n != case.name]), offset=[])
    first = case.start_air if case.cold else case.commands[0].setpoint_f
    return {"today": nominal_air(s, steps), "profile": predict_air(profile, case.commands, case.start, steps, first)}


def score(case: Case, minute_air: np.ndarray, after: float = 0.0) -> str:
    t = case.start + (np.arange(int(round(case.minutes / DT))) + 1) * DT
    diff = smooth(np.interp(t, case.start + np.arange(len(minute_air)) + 0.5, minute_air)) - smooth(np.interp(t, case.m, case.f))
    return _show(diff[t > case.start + max(case.skip, after)])


def _show(e: np.ndarray) -> str:
    return f"{np.sqrt(np.mean(e ** 2)):5.1f} /{e.mean():+6.1f}"


def _job(args):
    cases, kind, left_out, seed = args
    return kind, left_out, *fit(cases, kind, seed)


def main(data: Path, out: Path) -> None:
    cases = bottom_cases(data)
    cooks = [n for n in cases if n != "calibration"]
    jobs = [([c for n, c in cases.items() if n != left], kind, left, seed)
            for kind in FIXED for left in [None, *cooks] for seed in (0, 1, 2)]
    with ProcessPoolExecutor(12) as pool:
        top = [pool.submit(_job, (list(top_cases(data).values()), "boost", None, seed)) for seed in (0, 1, 2)]
        results = list(pool.map(_job, jobs))
        _, _, top_oven, top_offsets, top_cost = min((f.result() for f in top), key=lambda r: r[4])
    best: dict[tuple, tuple] = {}
    for kind, left, oven, offsets, value in results:
        if (kind, left) not in best or value < best[kind, left][2]:
            best[kind, left] = (oven, offsets, value)
    print("Fit cost, best of 3 starts (all 3)")
    for key in best:
        print(f"  {key[0]:6s} without {str(key[1]):15s} {best[key][2]:5.1f}  ",
              " ".join(f"{r[4]:.1f}" for r in results if r[:2] == key))
    print(f"\nUnseen cook, rms / mean F of 5-min means      {'   '.join(f'{n:>15s}' for n in cooks)}")
    for label in ("today", "profile"):
        print(f"  {label:42s}", "   ".join(f"{score(cases[n], baseline(cases[n], cases)[label]):>15s}" for n in cooks))
    for kind in FIXED:
        print(f"  {kind + ', commands only':42s}", "   ".join(
            f"{_show(error(cases[n], vector(best[kind, n][0]), dips=False)[:, 0]):>15s}" for n in cooks))
    print("  From minute 40, once 40 min of readings have set the offset:")
    for kind in FIXED:
        row = []
        for n in cooks:
            off = live_offset(best[kind, n][0], cases[n], 40)
            e = error(cases[n], vector(best[kind, n][0], off), dips=False)[:, 0]
            row.append(f"{_show(e[int((40 - cases[n].skip) / DT):]):>15s}")
        print(f"  {kind + ', live offset':42s}", "   ".join(row))
    for label in ("today", "profile"):
        row = []
        for n in cooks:
            air = baseline(cases[n], cases)[label]
            c = cases[n]
            real = np.interp(c.start + np.arange(len(air)) + 0.5, c.m, c.f)
            row.append(f"{score(c, air + np.median((real - air)[5:40]), 40):>15s}")
        print(f"  {label + ', live offset':42s}", "   ".join(row))
    print("\nFitted to every bottom run")
    for kind in FIXED:
        oven, offsets, _ = best[kind, None]
        print(f"  {kind:6s}", {k: round(v, 2) for k, v in vars(oven).items()}, {k: round(v) for k, v in offsets.items()})
    print("  top   ", {k: round(v, 2) for k, v in vars(top_oven).items()}, {k: round(v) for k, v in top_offsets.items()},
          f"cost {top_cost:.1f}")
    best["top", None] = (top_oven, top_offsets, top_cost)
    out.write_text(json.dumps([{"kind": k, "left_out": left, "cost": v, "oven": vars(o), "offsets": off}
                               for (k, left), (o, off, v) in best.items()], indent=1), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(Path(sys.argv[1]), Path(sys.argv[2]))
