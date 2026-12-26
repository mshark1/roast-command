"""Everything a post-roast analysis starts from, in one command.

    python scripts/post_roast.py COOK_ID --data DATA_DIR

1. Saves a copy of the log (backup.zip) before anything else, and works on the saved cook without changing it.
2. Looks for entries that do not fit the readings, and lists the questions only the cook can answer.
3. Reports the timeline, forecast, surface heat, rest, oven, probes and alerts.

Writes report.md, report.json and backup.zip to DATA_DIR/analysis/cooks/COOK_ID/. Run it again after adding
corrections to real_cooks.json (see scripts/real_cooks.py). Exit code 2: the cook is not finished.
The forecasts are the ones shown on the day. The fit, surface heat and rest model use today's code.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import real_cooks as RC  # noqa: E402  (also puts the repo on the path)
from roastcmd.archive import export_cook  # noqa: E402
from roastcmd.backtest import fitted_values  # noqa: E402
from roastcmd.cooker_profile import SATURATED_F, door_dips, measure, report  # noqa: E402
from roastcmd.debrief import debrief  # noqa: E402
from roastcmd.engine import CookEngine  # noqa: E402
from roastcmd.models import Phase, ProbeRole  # noqa: E402
from roastcmd.oven import air_series  # noqa: E402
from roastcmd.physics import c2f, f2c, simulate, with_fit  # noqa: E402
from roastcmd.store import CookStore  # noqa: E402

SETTLED_MIN = 25.0       # a set point this old has finished its overshoot
UNLOGGED_F = 50.0        # and air this far above it means somebody turned the oven up


def clock(t: datetime | None) -> str:
    return "not logged" if t is None else f"{t:%I:%M %p}".lstrip("0")


def engine(data: Path, cook: RC.RealCook) -> CookEngine:
    roast, plan, readings, events = RC.load_cook(data, cook)
    eng = CookEngine(roast, plan)
    for e in events:
        eng.add_event(e)
    for r in readings:
        eng.add_reading(r)
    return eng


# ---------------------------------------------------------------- surface heat

def heat(eng: CookEngine) -> dict | None:
    """The surface heat h that times this roast, from the measured air and the size and start temp as entered.

    The center must reach what the coolest probe read at the pull. Size, probe depth and h all change the timing,
    so this one number holds every error; it is for comparing cooks, not a measurement of h.
    """
    pull = RC.pull_time(eng.events)
    t_in = eng.t_in
    if pull is None or t_in is None or not any(r.role == ProbeRole.AMBIENT for r in eng.readings):
        return None
    last = {r.probe_id: r.temp_f for r in eng.readings if r.role == ProbeRole.MEAT and t_in <= r.t <= pull}
    if not last:
        return None
    goal, real = min(last.values()), (pull - t_in).total_seconds() / 60
    before = CookEngine(eng.roast, eng.plan)
    before.events = [e for e in eng.events if e.t <= pull and e.phase == Phase.LOW_ROAST]
    before.readings = [r for r in eng.readings if r.t <= pull]
    air = f2c(air_series(before.schedule(t_in), int(real) + 600, 60.0)[0])
    start = eng.roast.start_temp_f
    if start is None:
        start = min(r.temp_f for r in eng.readings if r.role == ProbeRole.MEAT and r.t >= t_in)

    def miss(h: float) -> float:
        core = c2f(simulate(with_fit(eng.base, 1.0, h / eng.base.h), f2c(start), air, 60.0)[:, 0])
        if core.max() < goal:
            return 600.0
        i = int(np.argmax(core >= goal))
        return i - 1 + (goal - core[i - 1]) / (core[i] - core[i - 1]) - real

    lo, hi = 2.0, 40.0
    if miss(lo) < 0 or miss(hi) > 0:
        return None
    for _ in range(25):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if miss(mid) > 0 else (lo, mid)
    return {"best_h": round((lo + hi) / 2, 1), "default_h": round(eng.base.h, 1),
            "error_at_default_min": round(miss(eng.base.h)), "weight_lb": eng.roast.weight_lb}


# ---------------------------------------------------------------- rest

def rest(eng: CookEngine) -> dict | None:
    """The rise of the pull probe until the sear (or done), against the model's rest curve."""
    pull = RC.pull_time(eng.events)
    model = eng._rest_model(pull) if pull else None
    if model is None:
        return None
    pid, _, rise = model
    end = eng.phase_start(Phase.SEAR) or eng.phase_start(Phase.DONE) or eng.readings[-1].t
    rs = [r for r in eng.readings if r.probe_id == pid]
    at = [r for r in rs if r.t <= pull]
    after = [r for r in rs if pull < r.t <= end]
    if not at or not after:
        return None
    top = max(after, key=lambda r: r.temp_f)
    minutes = (top.t - pull).total_seconds() / 60
    return {"probe": pid, "minutes": round(minutes), "rise_f": round(top.temp_f - at[-1].temp_f, 1),
            "model_f": round(float(np.interp(minutes, np.arange(len(rise)), rise)), 1)}


# ---------------------------------------------------------------- what does not fit, and what to ask

def questions(eng: CookEngine, run, cook: RC.RealCook, listed: bool) -> list[str]:
    out = []
    if not listed:
        out.append("Was this a real cook? It is not in real_cooks.json yet.")
    if cook.oven is None and run is not None:
        out.append("Which oven was it, top or bottom? (oven_ingest.py gives a guess, but only the cook can settle it.)")
    pull = RC.pull_time(eng.events)
    if pull is None:
        out.append("When did the roast come out? No pull was logged.")
    for phase in (Phase.SEAR, Phase.REST, Phase.SEAR_PREHEAT):
        at = [e.t for e in eng.events if e.phase == phase]
        if len(at) > 1:
            out.append(f"{phase.value} was marked {len(at)} times ({', '.join(map(clock, at))}). Which one is real?")
    if run is None:
        return [*out, *ALWAYS]

    def when(m: float) -> datetime:
        return run.t0 + timedelta(minutes=float(m))

    if pull is not None and "pull" not in cook.corrections:
        dips = [when(run.m[a]) for a, _ in door_dips(run.m, run.f)]
        near = [t for t in dips if timedelta(0) <= pull - t <= timedelta(minutes=12)]
        if near and pull - near[0] > timedelta(minutes=1.5):
            out.append(f"Did the roast come out at about {clock(near[0])}? The pull was marked at {clock(pull)}, but the "
                       "oven air shows the door opening earlier.")
    for c, following in zip(run.commands, [*run.commands[1:], None]):
        if not c.logged or c.setpoint_f is None:
            continue
        until = next((x.m for x in run.commands if x.logged and x.m > c.m), np.inf)
        hot = np.flatnonzero((run.m > c.m) & (run.m < until) & (run.f > c.setpoint_f + UNLOGGED_F))
        since = max((x.m for x in run.commands if x.logged and x.m <= c.m and x.kind in ("setpoint", "load")), default=c.m)
        hot = hot[run.m[hot] - since > SETTLED_MIN]
        if len(hot) and c.kind != "off":
            out.append(f"Was the oven turned up shortly before {clock(when(run.m[hot[0]]))}? The air reached "
                       f"{run.f[hot].max():.0f} F with {c.setpoint_f:.0f} F logged. If so, to what, and when?")
    return [*out, *ALWAYS]


ALWAYS = ["How was it: center, edge, evenness end to end? About how thick was the overdone edge?",
          "When was it carved, and would you pull it earlier or later next time?",
          "Did anything happen that the app does not know about (doors, moved probes, another dish in the oven)?"]


# ---------------------------------------------------------------- report

def table(head: list[str], rows: list[list]) -> list[str]:
    return ["| " + " | ".join(map(str, r)) + " |" for r in [head, ["---"] * len(head), *rows]] + [""]


def build(data: Path, cook_id: str) -> tuple[str, dict]:
    cooks = RC.load_list(data)
    cook = RC.find(cooks, cook_id)
    listed = cook is not None
    cook = cook or RC.RealCook(f"cooks/{cook_id}", cook_id)
    eng = engine(data, cook)
    saved = debrief(CookStore((data / cook.path).parent), cook_id)
    pull = RC.pull_time(eng.events)
    run = RC.load_oven_run(data, cook) if any(r.role == ProbeRole.AMBIENT for r in eng.readings) else None
    ask = questions(eng, run, cook, listed)
    out = [f"# Post-roast analysis: {cook.name}", "", f"Source: the log of cook `{cook_id}`. Generated by "
           "scripts/post_roast.py; a starting point, not the finished analysis.", "", "## Ask the cook", ""]
    out += [f"- {q}" for q in ask]
    if cook.corrections:
        out += ["", "Corrections applied: " + json.dumps(cook.corrections)]
        out += ["The forecast and alert tables below are as logged, without corrections."]

    out += ["", "## Timeline", ""]
    meat = [r for r in eng.readings if r.role == ProbeRole.MEAT]

    def coolest(t: datetime) -> str:
        now = {r.probe_id: r.temp_f for r in meat if timedelta(0) <= t - r.t <= timedelta(minutes=5)}
        return f"{min(now.values()):.1f} F" if now else "-"

    rows = [[clock(e.t), f"{e.phase.value} {e.note}".strip(), "" if e.oven_setpoint_f is None else f"{e.oven_setpoint_f:.0f} F",
             coolest(e.t)] for e in eng.events]
    out += table(["Time", "Event", "Oven set", "Coolest probe"], rows)
    dinner = saved["dinner"]
    out += [f"Done {clock(dinner['t'])}, dinner planned {clock(dinner['target'])} (late by {dinner['late_min']} min). "
            f"Pull temperature reached {clock(saved['pull']['reached'])}, pull {clock(pull)}.", ""]

    out += ["## Pull forecast, as shown on the day", ""]
    rows = [[f"{c['fraction']:.0%}", clock(c["computed_at"]), clock(c["pull_time"]), f"{c['error_min']:+.0f}",
             "yes" if c["pull_time_lo"] and pull and c["pull_time_lo"] <= pull <= c["pull_time_hi"] else "no"]
            for c in saved["forecast"]["checkpoints"] if c.get("pull_time") and c["error_min"] is not None]
    out += table(["Cook elapsed", "Made at", "Forecast pull", "Error, min (+ = too late)", "Range held the pull"], rows)

    out += ["## Surface heat, all real cooks", ""]
    heats = {}
    for c in cooks if listed and "heat" in cook.use else [*cooks, cook]:
        if (c is cook or "heat" in c.use) and c.id not in heats:
            heats[c.id] = {"name": c.name, **(heat(eng if c is cook else engine(data, c)) or {})}
    rows = [[f"**{h['name']}**" if i == cook_id else h["name"], h.get("weight_lb", "-"), h.get("best_h", "not computed"),
             h.get("default_h", "-"), h.get("error_at_default_min", "-")] for i, h in heats.items()]
    out += table(["Cook", "lb", "Best h", "Default h", "Error at the default, min"], rows)
    fit = None
    if pull and eng.t_in and meat:
        fit = fitted_values(eng.roast, eng.plan, eng.events, eng.readings, pull)
        out += [f"Final fit: h {fit['h_w_m2k']:.1f} (default {fit['h_start']:.1f}), size x{fit['radius_mult']:.2f}, oven offset "
                f"{fit['oven_offset_f']:+.0f} F, misfit {fit['chi2_red']:.1f} (about 1 is good).", ""]

    got = rest(eng)
    out += ["## Rest", ""]
    out += [f"{got['probe']} rose {got['rise_f']} F in {got['minutes']} min; the model says {got['model_f']} F."
            if got else "Not enough readings."]
    out += [f"Forecast peak {saved['temps']['forecast_peak_f']} F."] + [
        f"{p['probe_id']}: {p['at_pull_f']} F at the pull, {p['peak_f']} F at most before the sear."
        for p in saved["temps"]["probes"]] + [""]

    out += ["## Oven", ""]
    if run is not None:
        out += ["```", report(run, measure(run)), "```", ""]
        if run.f.max() >= SATURATED_F:
            out += [f"The oven probe stops at about {run.f.max():.0f} F, so the true sear temperature is not known.", ""]

    out += ["## Probes and radio", ""]
    for pid in sorted({r.probe_id for r in eng.readings}):
        t = [r.t for r in eng.readings if r.probe_id == pid and (eng.t_in or r.t) <= r.t <= (dinner["t"] or r.t)]
        gap = max(((b - a).total_seconds() for a, b in zip(t, t[1:])), default=0)
        out += [f"- {pid}: {len(t)} readings, longest gap {gap:.0f} s"]
    out += [f"- Silence over {saved['stale_after_min']:.0f} min: {g['probe_id']}, {clock(g['start'])}, {g['minutes']} min"
            for g in saved["gaps"]]
    out += ["", "## Alerts, as logged", ""]
    out += [f"- {clock(datetime.fromisoformat(a['t']) if isinstance(a['t'], str) else a['t'])} {a['level']}: {a['text']}"
            for a in saved["alerts"]]
    facts = {"cook": cook_id, "name": cook.name, "questions": ask, "heat": heats, "rest": got, "fit": fit,
             "accuracy": saved["accuracy"], "corrections": cook.corrections}
    return "\n".join(out) + "\n", facts


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Report on a finished roast.")
    ap.add_argument("cook")
    ap.add_argument("--data", type=Path, required=True, help="the data folder that holds cooks/ and analysis/")
    ap.add_argument("--unfinished", action="store_true", help="report on a cook that was never marked done")
    args = ap.parse_args(argv)
    listed = RC.find(RC.load_list(args.data), args.cook)
    store = CookStore((args.data / listed.path).parent if listed else args.data / "cooks")
    _, _, _, events = store.load(args.cook)
    if not args.unfinished and not any(e.phase == Phase.DONE for e in events):
        print(f"{args.cook} is not marked done. Leave a running cook alone. If it is over, use --unfinished.")
        return 2
    out = args.data / "analysis" / "cooks" / args.cook
    out.mkdir(parents=True, exist_ok=True)
    if not (out / "backup.zip").exists():       # the first copy is the one closest to the cook
        (out / "backup.zip").write_bytes(export_cook(store, args.cook, raw=True))
    text, facts = build(args.data, args.cook)
    (out / "report.md").write_text(text, encoding="utf-8")
    (out / "report.json").write_text(json.dumps(facts, indent=1, default=str), encoding="utf-8")
    print(text)
    print(f"Saved in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
