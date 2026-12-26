"""Everything a post-roast analysis starts from, in one command.

    python scripts/post_roast.py COOK_ID

1. Saves a copy of the log (backup.zip) before anything else. The saved cook is never changed.
2. Looks for entries that do not fit the readings, and lists the questions only the cook can answer.
3. Reports the timeline, forecast, surface heat, rest, oven, probes and alerts.

Writes report.md, report.json and backup.zip to data/analysis/cooks/COOK_ID/ (local, not committed). Run it again after adding
corrections to real_cooks.json (see scripts/real_cooks.py). Exit code 2: the cook is not finished.
Exit code 1: no such cook or data folder.
The forecasts are the ones shown on the day. The fit, surface heat and rest model use today's code.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import sys
import tempfile
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import real_cooks as RC  # noqa: E402  (also puts the repo on the path)
from roastcmd.archive import MANIFEST, export_cook  # noqa: E402
from roastcmd.backtest import fitted_values  # noqa: E402
from roastcmd.debrief import debrief  # noqa: E402
from roastcmd.engine import CookEngine  # noqa: E402
from roastcmd.models import Phase, ProbeRole  # noqa: E402
from roastcmd.oven import ROOM_F, air_series  # noqa: E402
from roastcmd.physics import c2f, f2c, simulate, with_fit  # noqa: E402
from roastcmd.profiles import two_spots  # noqa: E402
from roastcmd.store import CookStore  # noqa: E402

SETTLED_MIN = 25.0       # a set point this old has finished its overshoot
UNLOGGED_F = 50.0        # and air this far above it, after rising by RISE_F, means somebody turned the oven up
RISE_F = 30.0            # (one that was turned down only cools, slowly)
LATE_MARK_MIN = 5.0      # dialed first and marked a few minutes later is normal
GAP_MIN = 1.0            # a longer silence says nothing about a door
DOOR_TAU_MIN = 12.0      # air falling faster than this time constant: a closed oven cools far slower (36 min or more)
DOOR_SHARE = 0.06        # and losing at least this share of its heat
SATURATED_F = 589.0      # a TP-07S never reads more than 590 F
UNPLUGGED_F = 600.0      # and reports 608 F when it is unplugged or broken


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
            return np.inf
        i = int(np.argmax(core >= goal))
        return i - 1 + (goal - core[i - 1]) / (core[i] - core[i - 1]) - real

    lo, hi = 2.0, 40.0
    if miss(lo) < 0 or miss(hi) > 0:
        return None
    for _ in range(25):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if miss(mid) > 0 else (lo, mid)
    error = miss(eng.base.h)       # None in the result: at the default the center never gets there
    return {"best_h": round((lo + hi) / 2, 1), "default_h": round(eng.base.h, 1),
            "error_at_default_min": round(error) if np.isfinite(error) else None, "weight_lb": eng.roast.weight_lb}


# ---------------------------------------------------------------- rest

def rest(eng: CookEngine) -> dict | None:
    """The highest rise of the pull probe up to the sear (or done), and the model's highest in the same time.

    None for a bird: it is hollow, so the engine does not trust its rest curve either.
    """
    pull = RC.pull_time(eng.events)
    if pull is None or two_spots(eng.roast.cut):
        return None
    model = eng._rest_model(pull)
    if model is None:
        return None
    pid, _, rise = model
    end = eng.phase_start(Phase.SEAR) or eng.phase_start(Phase.DONE) or eng.readings[-1].t
    rs = [r for r in eng.readings if r.probe_id == pid]
    at = [r for r in rs if r.t <= pull]
    after = [r for r in rs if pull < r.t <= end]
    if not at or not after:
        return None

    def minutes(t: datetime) -> float:
        return (t - pull).total_seconds() / 60

    top = max(after, key=lambda r: r.temp_f)
    seen = rise[:int(minutes(after[-1].t)) + 1]
    return {"probe": pid, "minutes": round(minutes(top.t)), "rise_f": round(top.temp_f - at[-1].temp_f, 1),
            "model_minutes": int(np.argmax(seen)), "model_f": round(float(seen.max()), 1)}


# ---------------------------------------------------------------- oven

def oven_air(eng: CookEngine) -> tuple[list[datetime], np.ndarray]:
    rs = [r for r in eng.readings if r.role == ProbeRole.AMBIENT and r.source != "manual" and r.temp_f < UNPLUGGED_F]
    return [r.t for r in rs], np.array([r.temp_f for r in rs])


def door_openings(times: list[datetime], air: np.ndarray) -> list[datetime]:
    """When the air started to fall too fast for a closed oven."""
    if len(times) < 2:
        return []
    m = np.array([(t - times[0]).total_seconds() / 60 for t in times])
    step = np.diff(m)
    fast = (np.diff(air) < -(air[:-1] - ROOM_F) * step / DOOR_TAU_MIN) & (step > 0) & (step <= GAP_MIN)
    out, i = [], 0
    while i < len(fast):
        start = i
        while i < len(fast) and fast[i]:
            i += 1
        if i > start and air[start] - air[i] >= DOOR_SHARE * (air[start] - ROOM_F):
            out.append(times[start])
        i += 1
    return out


def spans(eng: CookEngine, cook: RC.RealCook) -> list[tuple[datetime, datetime, float]]:
    """(from, to, set point) for every oven setting, logged or corrected, up to done."""
    dialed = [(datetime.fromisoformat(t), float(f)) for t, f in cook.corrections.get("oven_setpoints", [])]
    sps = sorted(dialed + [(e.t, float(e.oven_setpoint_f)) for e in eng.events if e.oven_setpoint_f])
    last = eng.phase_start(Phase.DONE) or max([x.t for x in [*eng.readings, *eng.events]], default=datetime.min)
    return [(t, b, f) for (t, f), b in zip(sps, [*(t for t, _ in sps[1:]), last]) if b > t]


# ---------------------------------------------------------------- what does not fit, and what to ask

def questions(eng: CookEngine, cook: RC.RealCook, listed: bool) -> list[str]:
    out = []
    if not listed:
        out.append("Was this a real cook? It is not in data/analysis/real_cooks.json yet.")
    if cook.oven is None:
        out.append("Which oven was it?")
    times, air = oven_air(eng)
    pull = RC.pull_time(eng.events)
    if pull is None:
        out.append("When did the roast come out? No pull was logged.")
    for phase in (Phase.REST, Phase.SEAR_PREHEAT, Phase.SEAR):
        at = [e.t for e in eng.events if e.phase == phase and not RC.is_marker(e)]
        if len(at) > 1:
            out.append(f"{phase.value} was marked {len(at)} times ({', '.join(map(clock, at))}). Which one is real?")
    if pull is not None and "pull" not in cook.corrections:
        near = [t for t in door_openings(times, air) if timedelta(0) <= pull - t <= timedelta(minutes=12)]
        if near and pull - near[0] > timedelta(minutes=1.5):
            out.append(f"Did the roast come out at about {clock(near[0])}? The pull was marked at {clock(pull)}, but the "
                       "oven air shows the door opening earlier.")
    for start, end, setpoint in spans(eng, cook):
        end -= timedelta(minutes=LATE_MARK_MIN)
        hot, low = [], np.inf
        for t, f in zip(times, air):
            if start <= t < end:
                low = min(low, f)
                if t > start + timedelta(minutes=SETTLED_MIN) and f > max(setpoint + UNLOGGED_F, low + RISE_F):
                    hot.append((t, f))
        if hot:
            out.append(f"Was the oven turned up shortly before {clock(hot[0][0])}? The air reached "
                       f"{max(f for _, f in hot):.0f} F with {setpoint:.0f} F logged. If so, to what, and when?")
    return [*out, *ALWAYS]


ALWAYS = ["How was it: center, edge, evenness end to end? About how thick was the overdone edge?",
          "When was it carved, and would you pull it earlier or later next time?",
          "Did anything happen that the app does not know about (doors, moved probes, another dish in the oven)?"]


# ---------------------------------------------------------------- report

def cell(value: object) -> str:
    """Free text (a note, a cook's name) must not end the cell or the row."""
    return " ".join(str(value).split()).replace("|", "\\|")


def table(head: list[str], rows: list[list]) -> list[str]:
    return ["| " + " | ".join(map(cell, r)) + " |" for r in [head, ["---"] * len(head), *rows]] + [""]


def corrected_debrief(data: Path, cook: RC.RealCook) -> dict:
    """The debrief of the cook with its corrections, from a temporary copy, so every table uses the same times."""
    with tempfile.TemporaryDirectory() as tmp:
        store = CookStore(tmp)
        shutil.copytree(data / cook.path, store.path(cook.id))
        if cook.corrections:
            store.rewrite_events(cook.id, RC.load_cook(data, cook)[3])
        return debrief(store, cook.id)


def late_text(minutes: float | None) -> str:
    if minutes is None:
        return ""
    return f", {abs(minutes):.0f} min {'late' if minutes > 0 else 'early'}"


def build(data: Path, cook_id: str) -> tuple[str, dict]:
    cooks = RC.load_list(data)
    cook = RC.find(cooks, cook_id)
    listed = cook is not None
    cook = cook or RC.RealCook(f"cooks/{cook_id}", cook_id)
    eng = engine(data, cook)
    saved = corrected_debrief(data, cook)
    pull = RC.pull_time(eng.events)
    ask = questions(eng, cook, listed)
    out = [f"# Post-roast analysis: {cook.name}", "", f"Source: the log of cook `{cook_id}`. Generated by "
           "scripts/post_roast.py; a starting point, not the finished analysis.", "", "## Ask the cook", ""]
    out += [f"- {q}" for q in ask]
    if cook.corrections:
        out += ["", "Corrections applied: " + json.dumps(cook.corrections)]
        out += ["Everything below uses the corrected times, except the alerts, which are as logged."]

    out += ["", "## Timeline", ""]
    meat = [r for r in eng.readings if r.role == ProbeRole.MEAT]

    def coolest(t: datetime) -> str:
        now = {r.probe_id: r.temp_f for r in meat if timedelta(0) <= t - r.t <= timedelta(minutes=5)}
        return f"{min(now.values()):.1f} F" if now else "-"

    rows = [[clock(e.t), f"{e.phase.value} {e.note}".strip(), "" if e.oven_setpoint_f is None else f"{e.oven_setpoint_f:.0f} F",
             coolest(e.t)] for e in eng.events]
    out += table(["Time", "Event", "Oven set", "Coolest probe"], rows)
    dinner = saved["dinner"]
    out += [f"Done {clock(dinner['t'])}, dinner planned {clock(dinner['target'])}{late_text(dinner['late_min'])}. "
            f"Pull temperature reached {clock(saved['pull']['reached'])}, pull {clock(pull)}.", ""]

    out += ["## Pull forecast, as shown on the day", ""]
    rows = [[f"{c['fraction']:.0%}", clock(c["computed_at"]), clock(c["pull_time"]), f"{c['error_min']:+.0f}",
             "yes" if c["pull_time_lo"] and pull and c["pull_time_lo"] <= pull <= c["pull_time_hi"] else "no"]
            for c in saved["forecast"]["checkpoints"] if c.get("pull_time") and c["error_min"] is not None]
    out += table(["Cook elapsed", "Made at", "Forecast pull", "Error, min (+ = too late)", "Range held the pull"], rows)

    out += ["## Surface heat, all real cooks", ""]
    heats, broken = {}, []
    for c in cooks if listed and "heat" in cook.use else [*cooks, cook]:
        if (c is cook or "heat" in c.use) and c.id not in heats:
            try:
                found = heat(eng if c is cook else engine(data, c)) or {}
            except Exception as e:      # whatever is wrong with another cook, this one still gets its report
                if c is cook:
                    raise
                found = {"problem": f"{type(e).__name__}: {e}"}
                broken.append(f"- {c.name} was not computed. {found['problem']}")
            heats[c.id] = {"name": c.name, **found}
    rows = [[f"**{h['name']}**" if i == cook_id else h["name"], h.get("weight_lb", "-"), h.get("best_h", "not computed"),
             h.get("default_h", "-"), "never reached" if h.get("error_at_default_min", "-") is None
             else h.get("error_at_default_min", "-")] for i, h in heats.items()]
    out += table(["Cook", "lb", "Best h", "Default h", "Error at the default, min"], rows)
    out += [*broken, ""] if broken else []
    fit = None
    if pull and eng.t_in and meat:
        fit = fitted_values(eng.roast, eng.plan, eng.events, eng.readings, pull)
        out += [f"Final fit: h {fit['h_w_m2k']:.1f} (default {fit['h_start']:.1f}), size x{fit['radius_mult']:.2f}, oven offset "
                f"{fit['oven_offset_f']:+.0f} F, misfit {fit['chi2_red']:.1f} (about 1 is good).", ""]

    got, temps = rest(eng), saved["temps"]
    out += ["## Rest", ""]
    if got:
        out += [f"- {got['probe']} rose {got['rise_f']} F by {got['minutes']} min. In the same rest the model rises "
                f"{got['model_f']} F by {got['model_minutes']} min."]
    else:
        out += ["- Not compared with the model: " + ("the engine has no rest curve for a bird." if two_spots(eng.roast.cut)
                                                    else "not enough readings.")]
    if temps["forecast_peak_f"] is not None:
        out += [f"- Forecast peak {temps['forecast_peak_f']} F, without the sear."]

    def deg(f: float | None) -> str:
        return "no reading" if f is None else f"{f:.1f} F"

    out += [f"- {p['probe_id']}: {deg(p['at_pull_f'])} at the pull, {deg(p['peak_f'])} at most in the rest." for p in temps["probes"]]
    if temps["safe_temp_f"] is not None:
        verdict = {True: "reached", False: "**NOT reached**", None: "**not known**"}[temps["reached_safe"]]
        out += [f"- Safe temperature, {temps['safe_temp_f']:.0f} F: {verdict} up to the sear or done. {temps['safe_why'] or ''}".rstrip()]
    out += [""]

    out += ["## Oven", ""]
    times, air = oven_air(eng)
    settled = timedelta(minutes=SETTLED_MIN)
    rows = []
    for start, end, setpoint in spans(eng, cook):
        early = [f for t, f in zip(times, air) if start <= t < min(end, start + settled)]
        late = [f for t, f in zip(times, air) if start + settled <= t < end]
        rows.append([clock(start), f"{setpoint:.0f} F", f"{max(early):.0f} F" if early else "-",
                     f"{np.median(late):.0f} F" if late else "-"])
    out += table(["From", "Oven set", f"Highest in the first {SETTLED_MIN:.0f} min", "Typical after that"], rows)
    if len(air) and air.max() >= SATURATED_F:
        out += [f"The oven probe stops at about {air.max():.0f} F, so the true sear temperature is not known.", ""]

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
             "accuracy": saved["accuracy"], "safe": {k: temps[k] for k in ("safe_temp_f", "reached_safe", "safe_why")}, "corrections": cook.corrections}
    return "\n".join(out) + "\n", facts


def logs(zipped: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(zipped)) as z:
        return {n: z.read(n) for n in z.namelist() if n != MANIFEST}


def back_up(out: Path, new: bytes) -> None:
    """Keep the log safe. A backup is replaced only by one that holds all of it and more; otherwise both are kept."""
    path, now = out / "backup.zip", logs(new)
    if path.exists():
        try:
            old = logs(path.read_bytes())
        except zipfile.BadZipFile:
            old = None
        if old == now:
            return
        if old is None or any(not now.get(n, b"").startswith(data) for n, data in old.items()):
            n, path = 2, out / "backup-2.zip"
            while path.exists():
                try:
                    if logs(path.read_bytes()) == now:
                        return
                except zipfile.BadZipFile:
                    pass
                n += 1
                path = out / f"backup-{n}.zip"
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(new)
    os.replace(tmp, path)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Report on a finished roast.")
    ap.add_argument("cook")
    ap.add_argument("--data", type=Path, default=Path(__file__).resolve().parents[1] / "data",
                    help="the data folder that holds cooks/ and analysis/ (default: data/ in this checkout)")
    ap.add_argument("--unfinished", action="store_true", help="report on a cook that was never marked done")
    args = ap.parse_args(argv)
    if not (args.data / "cooks").is_dir():
        print(f"{args.data} has no cooks folder. Point --data at the data folder of the checkout that ran the cook.")
        return 1
    listed = RC.find(RC.load_list(args.data), args.cook)
    store = CookStore((args.data / listed.path).parent if listed else args.data / "cooks")
    if args.cook not in store.list_cooks():
        print(f"No cook {args.cook} in {store.root}.")
        return 1
    _, _, _, events = store.load(args.cook)
    if not args.unfinished and not any(e.phase == Phase.DONE for e in events):
        print(f"{args.cook} is not marked done. Leave a running cook alone. If it is over, use --unfinished.")
        return 2
    out = args.data / "analysis" / "cooks" / args.cook
    out.mkdir(parents=True, exist_ok=True)
    back_up(out, export_cook(store, args.cook, raw=True))
    text, facts = build(args.data, args.cook)
    (out / "report.md").write_text(text, encoding="utf-8")
    (out / "report.json").write_text(json.dumps(facts, indent=1, default=str), encoding="utf-8")
    print(text)
    print(f"Saved in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
