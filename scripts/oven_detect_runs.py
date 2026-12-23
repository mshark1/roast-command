"""Test roastcmd.oven_detect on every radio run, each time without that run's own data. (Spike for #135.)

    python scripts/oven_detect_runs.py DATA_DIR
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from roastcmd.cooker_profile import Run, load_run, measure  # noqa: E402
from roastcmd.oven_detect import detect  # noqa: E402

RUNS = [("bottom", "cooks/20261219-1220-test-roast", None), ("bottom", "cooks/20261220-1552-pork-roast-test", None),
        ("bottom", "cooks/20261222-1533-test-tri-tip-probe-1", None),
        ("bottom", "calibration/oven-cal_2026-12-21_090157.jsonl", None),
        ("bottom", "calibration/oven-cal_2026-12-23_094117_bottom.jsonl", None),
        ("top", "calibration/oven-cal_2026-12-21_081440.jsonl", 350.0),
        ("top", "calibration/oven-cal_2026-12-23_094117_top.jsonl", None)]


def first(run: Run, minutes: float, start: float | None = None) -> Run:
    a = run.commands[0].m if start is None else start
    keep = (run.m >= a) & (run.m < a + minutes)
    return Run(run.name, run.t0, run.m[keep], run.f[keep], [c for c in run.commands if a - 0.01 <= c.m < a + minutes])


def main(data: Path) -> None:
    runs = [(oven, load_run(data / path, sp)) for oven, path, sp in RUNS]
    full = [measure(r) for _, r in runs]
    windows = (15, 30, 60, 1e3)
    print("Each run judged without its own data: answer (miss bottom / top)")
    tally = {"right": 0, "wrong": 0, "unknown": 0}

    def judge(i: int, part: Run) -> tuple[str, str]:
        ovens = {o: [full[j] for j in range(len(runs)) if j != i and runs[j][0] == o] for o in ("bottom", "top")}
        got = detect(measure(part), ovens)
        verdict = "unknown" if got.oven is None else "right" if got.oven == runs[i][0] else "WRONG"
        show = "/".join(f"{got.misses[o]:.1f}" if o in got.misses else "-" for o in ovens)
        return verdict, f"{verdict} ({show})"

    print(f"  {'':42s}" + "".join(f"{'whole run' if w > 500 else f'{w:.0f} min':>20s}" for w in windows))
    for i, (oven, run) in enumerate(runs):
        cells = [judge(i, first(run, w)) for w in windows]
        tally[cells[-1][0].lower()] += 1
        print(f"  {oven:7s}{run.name:35s}" + "".join(f"{c[1]:>20s}" for c in cells))
    print("  whole runs:", tally)
    print("\nOne command at a time: the 20 min after each")
    for i, (oven, run) in enumerate(runs):
        cells = [f"{c.setpoint_f:.0f} F {judge(i, first(run, 20, c.m))[1]}"
                 for c in run.commands if c.logged and c.kind in ("load", "setpoint") and c.setpoint_f]
        print(f"  {oven:7s}{run.name[:32]:33s}", "; ".join(cells))


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(Path(sys.argv[1]))
