"""Teach an oven's profile from a new cook. First step of every post-roast oven analysis. (Spike for #135.)

    python scripts/oven_ingest.py COOK_ID --data DATA_DIR            # check, score, refit, save
    python scripts/oven_ingest.py COOK_ID --data DATA_DIR --dry-run  # everything but save

The cook must be in DATA_DIR/analysis/real_cooks.json, with "oven" in its "use" (see scripts/real_cooks.py).
In this order, because a cook can only test a profile that has not seen it:

1. Guess the oven from the other runs. No oven in the list, or a guess that names the other one: stop, ask the cook.
2. Score the saved profile on this cook, next hour of air, against today's oven.py. Goes in scores.jsonl.
3. Refit the oven with this cook added.
4. Keep the new fit only if it still predicts the older runs about as well as the saved one did.

Profiles are DATA_DIR/analysis/oven-profiles/<oven>.json; the one replaced goes to history/. The app uses none of this.
Exit codes: 0 saved (or dry run), 2 a question for the cook, 3 the new fit was worse and is in <oven>.candidate.json.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from datetime import datetime
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oven_model_fit as F  # noqa: E402
import oven_rolling_check as K  # noqa: E402
import real_cooks as RC  # noqa: E402
from roastcmd.cooker_profile import Command, Run, door_dips, load_run, measure, report  # noqa: E402
from roastcmd.oven_detect import detect  # noqa: E402
from roastcmd.oven_model import Oven  # noqa: E402
from roastcmd.store import CookStore  # noqa: E402

SEEDS = (0, 1, 2)
WORSE_F = 2.0            # how much worse, on average over the older runs, a new fit may be
SHORTEST_CHECK_MIN = 40.0
PULL_MARGIN_MIN = 2.0    # the door is already open when the pull is marked


def load_oven_run(data: Path, cook: RC.RealCook) -> Run:
    """The oven air and what was done to the oven, with the corrections applied."""
    run = load_run(data / cook.path, cook.start_setpoint_f)

    def mins(text: str) -> float:
        return (datetime.fromisoformat(text) - run.t0).total_seconds() / 60

    if drops := cook.corrections.get("drop_events"):
        _, _, _, events = CookStore((data / cook.path).parent).load(cook.id)
        gone = [(e.t - run.t0).total_seconds() / 60 for e in events if any(e.t.isoformat().startswith(d) for d in drops)]
        run.commands = [c for c in run.commands if not (c.logged and any(abs(c.m - g) < 0.01 for g in gone))]
    if pull := cook.corrections.get("pull"):
        out = next((c for c in run.commands if c.kind == "unload"), None)
        if out is None:
            before = [c.setpoint_f for c in run.commands if c.logged and c.setpoint_f and c.m <= mins(pull)]
            out = Command(mins(pull), "unload", before[-1] if before else None)
            run.commands.append(out)
        out.m = mins(pull)
    for text, setpoint in cook.corrections.get("oven_setpoints", []):
        run.commands.append(Command(mins(text), "setpoint", float(setpoint)))
    run.commands.sort(key=lambda c: c.m)
    return run


def cook_case(data: Path, cook: RC.RealCook) -> F.Case:
    """The stretch of a cook the oven model learns from: roast in to the pull, or to ``oven_until``."""
    run = load_oven_run(data, cook)
    load = next((c for c in run.commands if c.kind == "load"), None)
    if load is None:
        raise ValueError(f"{cook.id}: the roast was never marked in the oven")
    pull = next((c.m for c in run.commands if c.kind == "unload"), None)
    if cook.oven_until:
        end = (datetime.fromisoformat(cook.oven_until) - run.t0).total_seconds() / 60
    else:
        end = (pull if pull is not None else float(run.m[-1])) - PULL_MARGIN_MIN
    commands = [c for c in run.commands if (c is load or c.kind == "setpoint") and c.logged and load.m <= c.m < end]
    air = float(np.interp(load.m, run.m, run.f)) if load.from_cold else load.setpoint_f - 0.25 * (load.setpoint_f - F.ROOM_F)
    dips = [(float(run.m[b]), float(run.f[b])) for _, b in door_dips(run.m, run.f) if load.m + 1 < run.m[b] < end]
    return F.Case(cook.name, commands, load.m, end - load.m, air, load.from_cold, run.m, run.f, dips,
                  0.0 if load.from_cold else 3.0, run)


def cases(data: Path, cooks: list[RC.RealCook], oven: str) -> dict[str, F.Case]:
    """By run id. The first runs keep the hand-set limits of the spike (oven_model_fit.py)."""
    mine = [c for c in cooks if c.oven == oven and "oven" in c.use]
    spike = {}
    if any(c.case for c in mine):
        spike = F.bottom_cases(data) if oven == "bottom" else F.top_cases(data)
    return {c.id: spike[c.case] if c.case else cook_case(data, c) for c in mine}


def guess(data: Path, cooks: list[RC.RealCook], cook: RC.RealCook):
    known: dict[str, list] = {"bottom": [], "top": []}
    for c in cooks:
        if c.path != cook.path and c.oven and "oven" in c.use:
            known[c.oven].append(measure(load_oven_run(data, c)))
    return detect(measure(load_oven_run(data, cook)), known)


def until_off(case: F.Case) -> F.Case:
    """The part before the oven was switched off: the hourly check cannot follow an oven that is off."""
    off = next((c.m for c in case.commands if c.kind == "off"), None)
    if off is None:
        return case
    return replace(case, minutes=off - case.start, commands=[c for c in case.commands if c.kind != "off"])


def _fit(args) -> tuple[Oven, dict[str, float], float]:
    return F.fit(*args)


def rms(rows: dict[str, np.ndarray], key: str = "model") -> float:
    return float(rows[key][:, 0].mean())


def save(path: Path, d: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Teach an oven's profile from a new cook (#135).")
    ap.add_argument("cook")
    ap.add_argument("--data", type=Path, required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--oven-confirmed", action="store_true",
                    help="the cook was asked again and is sure, though the readings look like the other oven")
    args = ap.parse_args(argv)
    cooks = RC.load_list(args.data)
    cook = RC.find(cooks, args.cook)
    if cook is None or "oven" not in cook.use:
        print(f'{args.cook} is not in {RC.LIST.as_posix()} with "oven" in its "use". Add it first.')
        return 2
    run = load_oven_run(args.data, cook)
    print(report(run, measure(run)))

    match = guess(args.data, cooks, cook)
    print(f"\n1. Oven: the readings look like {match.oven or 'neither for sure'} (misses "
          f"{', '.join(f'{k} {v:.1f}' for k, v in match.misses.items()) or 'none'}); the cook says {cook.oven or 'nothing yet'}.")
    if cook.oven not in ("top", "bottom"):
        print("   Ask the cook which oven it was, then fill in oven and oven_from. The guess is not proof.")
        return 2
    if match.oven not in (None, cook.oven) and not args.oven_confirmed:
        print("   These disagree. Ask the cook again before this teaches the wrong oven.")
        return 2

    home = args.data / "analysis" / "oven-profiles"
    at = home / f"{cook.oven}.json"
    old = json.loads(at.read_text(encoding="utf-8"))
    if cook.id in old["runs"]:
        print(f"   The {cook.oven} profile already learned from this cook. To redo it, put back the profile from history/.")
        return 0
    before = Oven(**old["oven"])
    every = cases(args.data, cooks, cook.oven)
    if missing := set(old["runs"]) - set(every):
        raise ValueError(f"the saved profile learned from runs that are no longer in the list: {', '.join(sorted(missing))}")
    learn = {k: every[k] for k in [*old["runs"], cook.id]}     # one new cook at a time, so each gets a blind score
    if waiting := set(every) - set(learn):
        print(f"   Not learned yet, run them too: {', '.join(sorted(waiting))}")
    # Fits are told apart by case name, so use the run id.
    for k, c in learn.items():
        c.name = k
    with ProcessPoolExecutor(min(12, os.cpu_count() or 4)) as pool:
        blind = pool.submit(K.rolling, (learn[cook.id], learn, before))
        fits = pool.map(_fit, [(list(learn.values()), "boost", s) for s in SEEDS])
        got = blind.result()
        print(f"2. Next hour of air, on this cook before learning from it: saved profile {rms(got):.1f} F rms, "
              f"today's oven.py {rms(got, 'today'):.1f} F.", flush=True)
        after, offsets, cost = min(fits, key=lambda r: r[2])
        print(f"3. Refit on {len(learn)} runs, cost {cost:.1f}. Before -> after:")
        for name, was in vars(before).items():
            print(f"     {name:12s} {was:7.2f} -> {vars(after)[name]:7.2f}")
        checks = {k: c for k, c in ((k, until_off(c)) for k, c in learn.items()) if c.minutes >= SHORTEST_CHECK_MIN}
        jobs = [(c, learn, o) for c in checks.values() for o in (before, after)]
        scored = [rms(r) for r in pool.map(K.rolling, jobs)]
    pairs = {k: (scored[2 * i], scored[2 * i + 1]) for i, k in enumerate(checks)}
    print("4. Next hour of air with the old and the new fit, F rms (the older runs taught both):")
    for k, (a, b) in pairs.items():
        print(f"     {k:42s} {a:5.1f} -> {b:5.1f}{'   (new)' if k == cook.id else ''}")
    change = float(np.mean([b - a for k, (a, b) in pairs.items() if k != cook.id]))
    keep = change <= WORSE_F
    print(f"   Older runs: {change:+.1f} F on average. " + ("Kept." if keep else f"More than {WORSE_F:.0f} F worse: not kept."))
    if args.dry_run:
        print("Dry run: nothing saved.")
        return 0
    now = datetime.now().astimezone()
    new = {"oven": vars(after), "runs": list(learn), "offsets": offsets, "cost": cost, "made_at": now.isoformat(),
           "learned_last": cook.id}
    with (home / "scores.jsonl").open("a", encoding="utf-8") as f:
        f.write(json.dumps({"t": now.isoformat(), "cook": cook.id, "oven": cook.oven, "guess": match.oven,
                            "blind_rms_f": round(rms(got), 1), "today_rms_f": round(rms(got, "today"), 1),
                            "older_runs_change_f": round(change, 1), "kept": keep}) + "\n")
    if not keep:
        save(home / f"{cook.oven}.candidate.json", new)
        print(f"The new fit is in {cook.oven}.candidate.json. Look at the curves before using it.")
        return 3
    (home / "history").mkdir(exist_ok=True)
    save(home / "history" / f"{cook.oven}_until_{now:%Y%m%d-%H%M%S}.json", old)
    save(at, new)
    print(f"Saved {at}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
