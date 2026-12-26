"""Does a learned cooker profile predict a cook's oven air better than today's constants? (Spike for #135.)

    python scripts/cooker_profile_check.py DATA_DIR [SURFACE_H]

Leaves one cook out at a time: the profile comes from every other run, then predicts that cook's low roast from its
commands alone, with no air readings, as the first forecast must. DATA_DIR holds cooks/ and calibration/ (local).

"Pull error" isolates the oven: the same roast model run on the predicted air and on the measured air, so an error
in the roast model itself cancels. Negative means the predicted air reaches the pull temperature too early.
"""
from __future__ import annotations

import json
import sys
from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from roastcmd import physics  # noqa: E402
from roastcmd.cooker_profile import Profile, Run, learn, load_run, measure, predict_air  # noqa: E402
from roastcmd.models import Roast  # noqa: E402
from roastcmd.oven import OvenSchedule, nominal_air  # noqa: E402

COOKS = {  # real cooks with a radio air probe, and minutes to drop before the logged pull (door already open)
    "20261219-1220-test-roast": 2, "20261220-1552-pork-roast-test": 2, "20261222-1533-test-tri-tip-probe-1": 4}
CALIBRATION = {"oven-cal_2026-12-21_081440.jsonl": 350.0, "oven-cal_2026-12-21_090157.jsonl": None}
# Surface heat of the roast model. 10 is what the real roasts took up (PR #209); the ranking is the same at 8 and 14.
H = float(sys.argv[2]) if len(sys.argv) > 2 else 10.0


def today_air(run: Run, start: float, steps: int, cold: bool) -> np.ndarray:
    at = [(run.t0 + timedelta(minutes=c.m), c) for c in run.commands if c.logged and c.m >= start - 0.01]
    s = OvenSchedule(run.t0 + timedelta(minutes=start),
                     [(t, c.setpoint_f) for t, c in at if c.kind in ("load", "setpoint")],
                     [t for t, c in at if c.kind == "door"], preheated=not cold)
    return nominal_air(s, steps)


def pull_min(folder: Path, air_f: np.ndarray) -> float:
    d = json.loads((folder / "roast.json").read_text(encoding="utf-8"))
    pull = json.loads((folder / "plan.json").read_text(encoding="utf-8"))["pull_temp_f"]
    p = replace(physics.default_params(Roast(**d)), h=H)
    air = np.concatenate([air_f, np.full(600, air_f[-20:].mean())])   # after the log, hold the last mean
    core = physics.simulate(p, physics.f2c(d["start_temp_f"]), physics.f2c(air))[:, 0]
    got = physics.first_crossing(np.arange(len(core)) * 60.0, core, physics.f2c(pull))
    return float("nan") if got is None else got / 60


def main(data: Path) -> None:
    runs = {name: load_run(data / "cooks" / name) for name in COOKS}
    cal = {name: load_run(data / "calibration" / name, sp) for name, sp in CALIBRATION.items()}
    measures = {name: measure(r) for name, r in (runs | cal).items()}
    totals: dict[str, list[tuple[float, float, float]]] = {}
    for name, early in COOKS.items():
        run = runs[name]
        load = next(c for c in run.commands if c.kind == "load")
        end = next((c.m for c in run.commands if c.kind == "unload"), run.m[-1]) - early
        steps = int(end - load.m)
        real = np.interp(load.m + np.arange(steps) + 0.5, run.m, run.f)
        full = learn([m for k, m in measures.items() if k != name])
        start = float(np.interp(load.m, run.m, run.f)) if load.from_cold else load.setpoint_f
        kinds = {
            "today": today_air(run, load.m, steps, load.from_cold),
            "+ overshoot": Profile(overshoot=full.overshoot),
            "+ overshoot, rate, cooling": replace(full, offset=[]),
            "+ offset (all)": full,
        }
        truth = pull_min(data / "cooks" / name, real)
        print(f"\n{name}: {steps} min, measured mean {real.mean():.0f} F, pull at {truth:.0f} min on measured air")
        for label, k in kinds.items():
            air = predict_air(k, run.commands, load.m, steps, start) if isinstance(k, Profile) else k
            err = (float(np.sqrt(np.mean((air - real) ** 2))), float((air - real).mean()),
                   pull_min(data / "cooks" / name, air) - truth)
            totals.setdefault(label, []).append(err)
            print(f"  {label:28s} rms {err[0]:5.1f} F   mean {err[1]:+6.1f} F   pull error {err[2]:+6.1f} min")
    print("\nAverage over the cooks (sizes, ignoring sign)")
    for label, rows in totals.items():
        a = np.abs(rows).mean(axis=0)
        print(f"  {label:28s} rms {a[0]:5.1f} F   mean {a[1]:6.1f} F   pull error {a[2]:6.1f} min")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    main(Path(sys.argv[1]))
