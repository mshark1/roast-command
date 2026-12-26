"""Measure how a cooker behaves from its own air readings (research spike for #135).

Nothing in the app imports this yet. It reads a calibration run or a saved cook and measures, for each stretch
between two commands (set point, door, roast in or out, off):

* climbs: how fast the air rises, how far it sails past the set point and for how long,
* holds: mean minus set point, thermostat cycle and swing, over whole cycles only,
* cooldowns: the time constant toward room temperature.

A stretch ends at any command and at any radio gap, so a measure is either taken from clean readings or missing.

    python -m roastcmd.cooker_profile RUN [RUN ...]

RUN is a cook folder (data/cooks/<id>) or a calibration log (oven-cal_*.jsonl, with its .events.jsonl beside it).
Temperatures are deg F and times are minutes from the first reading, unless the name says otherwise.
"""
from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import numpy as np

from .oven import COOL_TAU_MIN, DOOR_DIP_FRAC, HEAT_RATE_F_PER_MIN, ROOM_F

GAP_MIN = 1.0            # a longer silence ends a stretch (the probe sends every 12 s)
MAX_PROBE_F = 600.0      # the TP07S reports 608 F for an unplugged or failed probe
SATURATED_F = 589.0      # and never more than 590 F for a working one: the oven may be hotter
CYCLE_PROMINENCE_F = 3.0  # a peak or trough counts once the air turns back by this much
MIN_CLIMB_F = 15.0       # smaller set point rises say little about the climb
MIN_COOL_MIN = 8.0
NO_CLIMB_MIN = 6.0       # a lowered oven that has not heated by now is not going to
SETTLE_BAND_F = 10.0
# Falling this many times faster than a closed oven cools means a door is open (or the probe was taken out).
DOOR_COOL_TAU_MIN = 12.0
PROBE_OUT_FRAC = 0.6     # air staying under this share of the set point after a pull: the probe left with the roast


@dataclass
class Command:
    """Something done to the cooker. ``setpoint_f`` is None when the air is not being controlled (off, roast out)."""
    m: float
    kind: str                       # "setpoint" | "door" | "load" | "unload" | "off" | "other"
    setpoint_f: float | None = None
    logged: bool = True             # False = found in the readings (a door nobody logged)
    from_cold: bool = False         # a cold start: the probe and the oven warm together


@dataclass
class Run:
    name: str
    t0: datetime
    m: np.ndarray                   # minutes from t0
    f: np.ndarray
    commands: list[Command] = field(default_factory=list)


@dataclass
class Climb:
    m: float
    from_f: float
    setpoint_f: float
    rate_f_per_min: float | None    # None when the probe itself was warming up, or a gap hid the climb
    heat_min: float                 # from the command to the peak
    peak_f: float
    overshoot_f: float
    over_min: float | None          # minutes more than SETTLE_BAND_F over the set point; None = the return was not seen
    cut_short: bool                 # a door, a command or the probe's own limit ended the climb: the true
                                    # overshoot is at least this


@dataclass
class Hold:
    m: float
    setpoint_f: float
    offset_f: float
    period_min: float
    swing_f: float                  # half of peak to trough
    cycles: int


@dataclass
class Cool:
    m: float
    from_f: float
    to_f: float
    tau_min: float
    rms_f: float


@dataclass
class Dip:
    m: float
    from_f: float
    to_f: float
    frac: float                     # share of (air - room) lost
    back_min: float | None          # from the bottom to within SETTLE_BAND_F of the set point (or the air before);
                                    # None = not seen, or it never fell below that
    logged: bool


@dataclass
class Measures:
    climbs: list[Climb] = field(default_factory=list)
    holds: list[Hold] = field(default_factory=list)
    cools: list[Cool] = field(default_factory=list)
    dips: list[Dip] = field(default_factory=list)


# ---------------------------------------------------------------- reading logs

def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def load_run(path: str | Path, setpoint_f: float | None = None) -> Run:
    """A cook folder or a calibration log. ``setpoint_f`` is the set point in force at the start, when not logged."""
    path = Path(path)
    cook = path.is_dir()
    rows = [r for r in _jsonl(path / "readings.jsonl" if cook else path) if r["role"] == "ambient"]
    rows = [r for r in rows if r["temp_f"] < MAX_PROBE_F]
    if not rows:
        raise ValueError(f"{path} has no oven air readings")
    t0 = datetime.fromisoformat(rows[0]["t"])

    def mins(t: str) -> float:
        return (datetime.fromisoformat(t) - t0).total_seconds() / 60

    m, f = np.array([mins(r["t"]) for r in rows]), np.array([r["temp_f"] for r in rows], float)
    order = np.argsort(m, kind="stable")
    run = Run(path.stem if not cook else path.name, t0, m[order], f[order])
    events = _jsonl(path / "events.jsonl" if cook else path.with_suffix(".events.jsonl"))
    if setpoint_f is not None:
        run.commands.append(Command(0.0, "setpoint", setpoint_f))
    if cook:
        cold = json.loads((path / "plan.json").read_text(encoding="utf-8")).get("cold_start", False)
        run.commands += _cook_commands(events, mins, cold)
        _drop_probe_out(run)
    else:
        run.commands += _calibration_commands(events, mins, setpoint_f)
    _add_seen_doors(run)
    return run


def _drop_probe_out(run: Run) -> None:
    """Forget the readings between a pull and the sear when the probe came out with the roast."""
    for k, c in enumerate(run.commands):
        if c.kind != "unload" or c.setpoint_f is None:
            continue
        back = next((x.m for x in run.commands[k + 1:] if x.kind in ("load", "off")), np.inf)
        out = (run.m >= c.m + 3) & (run.m < back)
        if out.any() and np.median(run.f[out]) < PROBE_OUT_FRAC * c.setpoint_f:
            # After the probe goes back in it needs a few minutes to warm up, so the rest is no use either.
            keep = run.m < c.m
            run.m, run.f, run.commands = run.m[keep], run.f[keep], run.commands[:k]
            return


def door_dips(m: np.ndarray, f: np.ndarray) -> list[tuple[int, int]]:
    """(start, bottom) of each fall too fast for a closed oven."""
    step = np.diff(f) / np.maximum(np.diff(m), 1e-3)
    fast = (step < -(f[:-1] - ROOM_F) / DOOR_COOL_TAU_MIN) & (np.diff(m) <= GAP_MIN)
    out: list[tuple[int, int]] = []
    i = 0
    while i < len(fast):
        if not fast[i]:
            i += 1
            continue
        a = i
        while i < len(fast) and (fast[i] or (i + 1 < len(fast) and fast[i + 1])):
            i += 1
        if f[a] - f[i] >= 0.06 * (f[a] - ROOM_F):
            out.append((a, i))
    return out


def _add_seen_doors(run: Run) -> None:
    """End a stretch at each dip, so a door nobody logged does not pass for the thermostat."""
    logged = [c.m for c in run.commands]
    for a, b in door_dips(run.m, run.f):
        if any(run.m[a] - 1.5 <= t <= run.m[b] + 1.5 for t in logged):
            continue
        before = [c for c in run.commands if c.m <= run.m[a]]
        if before:
            run.commands.append(Command(float(run.m[b]), "door", before[-1].setpoint_f, logged=False))
    run.commands.sort(key=lambda c: c.m)


def _cook_commands(events: list[dict], mins, cold: bool) -> list[Command]:
    out: list[Command] = []
    sp = None
    for e in events:
        at, phase, new = mins(e["t"]), e["phase"], e.get("oven_setpoint_f")
        sp = new or sp
        if phase == "low_roast" and e.get("note") == "door":
            out.append(Command(at, "door", sp))
        elif phase == "low_roast":
            change = e.get("note") == "setpoint"
            out.append(Command(at, "setpoint" if change else "load", sp, from_cold=cold and not change))
        elif phase in ("rest", "sear"):
            out.append(Command(at, "unload" if phase == "rest" else "load", sp))
        elif phase == "sear_preheat":
            out.append(Command(at, "setpoint", sp))
        else:
            out.append(Command(at, "off"))   # assumed: nobody logs the oven going off
    return out


def _calibration_commands(events: list[dict], mins, setpoint_f: float | None) -> list[Command]:
    """Free-text notes. Only what these notes say is read; anything else just ends the stretch."""
    out = []
    for e in events:
        at, text = mins(e["t"]), e["text"].lower()
        if e.get("kind") in ("setpoint", "door", "off"):      # scripts/oven_run.py says what each step was
            sp = e.get("setpoint_f") or (out[-1].setpoint_f if out else setpoint_f)
            out.append(Command(at, e["kind"], None if e["kind"] == "off" else sp, from_cold=not out))
        elif e.get("kind"):
            continue                                          # the door closing: the readings show it
        elif hit := re.search(r"preheating to (\d+)", text):
            out.append(Command(at, "setpoint", float(hit[1])))
        elif "turned off" in text:
            out.append(Command(at, "off"))
        else:
            sp = out[-1].setpoint_f if out else setpoint_f
            out.append(Command(at, "other", sp))
    return out


# ---------------------------------------------------------------- measuring

def turning_points(m: np.ndarray, f: np.ndarray, prominence_f: float = CYCLE_PROMINENCE_F) -> list[tuple[int, int]]:
    """(index, +1 peak or -1 trough), alternating, each confirmed by the air turning back ``prominence_f``."""
    out: list[tuple[int, int]] = []
    hi = lo = 0
    way = 0
    for i in range(len(f)):
        if f[i] > f[hi]:
            hi = i
        if f[i] < f[lo]:
            lo = i
        if way >= 0 and f[hi] - f[i] >= prominence_f:
            if way or hi > 0:
                out.append((hi, 1))
            way, lo = -1, i
        elif way <= 0 and f[i] - f[lo] >= prominence_f:
            if way or lo > 0:
                out.append((lo, -1))
            way, hi = 1, i
    return out


def measure(run: Run) -> Measures:
    out = Measures()
    for k, c in enumerate(run.commands):
        end = run.commands[k + 1].m if k + 1 < len(run.commands) else np.inf
        keep = (run.m >= c.m) & (run.m < end)
        m, f = run.m[keep], run.f[keep]
        if len(m) < 5:
            continue
        if c.setpoint_f is None:
            if c.kind == "off" and (cool := _cooldown(m, f)):
                out.cools.append(cool)
            continue
        if c.kind in ("setpoint", "load") and (climb := _climb(c, m, f, np.isfinite(end))):
            out.climbs.append(climb)
        elif c.kind == "setpoint" and f[0] > c.setpoint_f + MIN_CLIMB_F and m[-1] - c.m >= NO_CLIMB_MIN and (
                f[(m <= c.m + NO_CLIMB_MIN)].max() < f[0] + CYCLE_PROMINENCE_F):
            # Lowered, and it simply cooled. Worth recording: some ovens heat up even then.
            out.climbs.append(Climb(c.m, float(f[0]), c.setpoint_f, None, 0.0, float(f[0]), 0.0, None, False))
        for part in np.split(np.arange(len(m)), np.flatnonzero(np.diff(m) > GAP_MIN) + 1):
            if len(part) >= 5:
                _measure_stretch(out, c.setpoint_f, m[part], f[part])
    for a, b in door_dips(run.m, run.f):
        now = [c for c in run.commands if c.m <= run.m[b] + 1.5]
        if now and now[-1].kind == "door":
            goal = min(now[-1].setpoint_f or np.inf, run.f[a]) - SETTLE_BAND_F
            back = np.flatnonzero(run.f[b:] >= goal)
            out.dips.append(Dip(float(run.m[a]), float(run.f[a]), float(run.f[b]),
                                float((run.f[a] - run.f[b]) / (run.f[a] - ROOM_F)),
                                float(run.m[b + back[0]] - run.m[b]) if len(back) and back[0] > 0 else None, now[-1].logged))
    return out


def _measure_stretch(out: Measures, sp: float, m: np.ndarray, f: np.ndarray) -> None:
    if hold := _hold(sp, m, f):
        out.holds.append(hold)
    # A set point below the air, or an overshoot, cools passively until the thermostat calls for heat.
    top = int(np.argmax(f))
    turns = [i for i, way in turning_points(m[top:], f[top:]) if way < 0]
    stop = top + (turns[0] if turns else int(np.argmin(f[top:])))
    if cool := _cooldown(m[top:stop + 1], f[top:stop + 1]):
        out.cools.append(cool)


def _climb(c: Command, m: np.ndarray, f: np.ndarray, ended: bool) -> Climb | None:
    """The rise that follows a command, up to the first peak. Some ovens heat after every command, even one that
    lowers the set point, so the air may start above it."""
    sp = c.setpoint_f
    over = np.flatnonzero(f >= sp)
    if not len(over):
        return None
    cross = int(over[0])
    if m[cross] - c.m < 2.5:            # already hot: look for the rise that starts right after the command
        near = np.flatnonzero(m <= c.m + 2.5)
        base = int(np.argmin(f[near]))
        cross = max(cross, base)
    else:
        base = int(np.argmin(f[:cross + 1]))
    turns = [i for i, way in turning_points(m[cross:], f[cross:]) if way > 0]
    peak = cross + (turns[0] if turns else int(np.argmax(f[cross:])))
    if f[peak] - f[base] < MIN_CLIMB_F or (not turns and not ended):
        return None                     # no rise, or the log stops while it is still climbing
    top = cross if cross > base else peak
    fast = np.arange(base, top + 1)
    fast = fast[f[fast] >= f[base] + 0.2 * (f[top] - f[base])]
    rate = None
    if (c.kind == "setpoint" or c.from_cold) and len(fast) >= 3 and np.diff(m[base:top + 1]).max() <= GAP_MIN:
        rate = float(np.polyfit(m[fast], f[fast], 1)[0])
    after = np.flatnonzero(f[peak:] <= sp + SETTLE_BAND_F)
    hot = np.flatnonzero(f[:peak + 1] > sp + SETTLE_BAND_F)
    over_min = 0.0 if not len(hot) else None
    if len(hot) and len(after) and np.diff(m[hot[0]:peak + after[0] + 1]).max() <= GAP_MIN:
        over_min = float(m[peak + after[0]] - m[hot[0]])
    return Climb(c.m, float(f[base]), sp, rate, float(m[peak] - c.m), float(f[peak]), float(f[peak] - sp), over_min,
                 cut_short=bool(f[peak] >= SATURATED_F) or (ended and m[-1] - m[peak] < 1.0))


def _hold(sp: float, m: np.ndarray, f: np.ndarray) -> Hold | None:
    """Mean and cycle over whole cycles, trough to trough, once swings have settled to a common size."""
    turns = turning_points(m, f)
    size = [abs(f[b] - f[a]) for (a, _), (b, _) in zip(turns, turns[1:])]
    if len(size) < 4:
        return None
    # Work back from the end while each half-swing is no more than twice the typical late one.
    typical = float(np.median(size[-6:]))
    k = len(size)
    while k > 0 and size[k - 1] <= 2 * typical:
        k -= 1
    turns = turns[k:]
    troughs = [i for i, way in turns if way < 0]
    peaks = [i for i, way in turns if way > 0]
    if len(troughs) < 3:
        return None
    a, b = troughs[0], troughs[-1]
    mean = float(np.trapezoid(f[a:b + 1], m[a:b + 1]) / (m[b] - m[a]))
    return Hold(float(m[a]), sp, mean - sp, float(m[b] - m[a]) / (len(troughs) - 1),
                float(np.median(f[peaks]) - np.median(f[troughs])) / 2, len(troughs) - 1)


def _cooldown(m: np.ndarray, f: np.ndarray, room_f: float = ROOM_F) -> Cool | None:
    """tau of (air - room) = A exp(-t/tau), skipping the start, where the element still gives heat."""
    keep = (m >= m[0] + 1.5) & (f > room_f + 30) if len(m) else np.array([], bool)
    m, f = m[keep], f[keep]
    if len(m) < 10 or m[-1] - m[0] < MIN_COOL_MIN or f[0] - f[-1] < 10:
        return None
    slope, icept = np.polyfit(m, np.log(f - room_f), 1)
    if slope >= 0:
        return None
    fit = room_f + np.exp(icept + slope * m)
    return Cool(float(m[0]), float(f[0]), float(f[-1]), float(-1 / slope), float(np.sqrt(np.mean((fit - f) ** 2))))


# ---------------------------------------------------------------- a profile, and the air it predicts

@dataclass
class Profile:
    """What a cooker does, learned from its runs. Empty lists and default values are today's ``oven.py``."""
    heat_rate_f_per_min: float = HEAT_RATE_F_PER_MIN
    cool_tau_min: float = COOL_TAU_MIN
    door_frac: float = DOOR_DIP_FRAC
    overshoot: list[tuple[float, float]] = field(default_factory=list)   # (set point, F over it), one per climb
    offset: list[tuple[float, float]] = field(default_factory=list)      # (set point, mean minus set point), one per hold
    counts: dict[str, int] = field(default_factory=dict)

    def overshoot_at(self, sp: float) -> float:
        return _interp(self.overshoot, sp)

    def offset_at(self, sp: float) -> float:
        return _interp(self.offset, sp)


def _interp(points: list[tuple[float, float]], sp: float) -> float:
    """Between the set points seen, a straight line; outside them, the nearest one. 0 with no data."""
    if not points:
        return 0.0
    xs = sorted({x for x, _ in points})
    return float(np.interp(sp, xs, [np.median([v for x, v in points if x == at]) for at in xs]))


def learn(runs: list[Measures]) -> Profile:
    climbs = [c for r in runs for c in r.climbs]
    rates = [c.rate_f_per_min for c in climbs if c.rate_f_per_min is not None]
    taus = [c.tau_min for r in runs for c in r.cools]
    dips = [d.frac for r in runs for d in r.dips]
    out = Profile(overshoot=[(c.setpoint_f, c.overshoot_f) for c in climbs if not c.cut_short],
                  offset=[(h.setpoint_f, h.offset_f) for r in runs for h in r.holds],
                  counts={"heat_rate": len(rates), "cool_tau": len(taus), "door": len(dips)})
    if rates:
        out.heat_rate_f_per_min = float(np.median(rates))
    if taus:
        out.cool_tau_min = float(np.median(taus))
    if dips:
        out.door_frac = float(np.median(dips))
    return out


def predict_air(p: Profile, commands: list[Command], start: float, steps: int, start_f: float) -> np.ndarray:
    """Air for each minute from ``start``. A climb runs on to the overshoot, then cools passively to the hold."""
    todo = sorted((c for c in commands if c.logged and c.m >= start - 0.01), key=lambda c: c.m)
    air = np.empty(steps)
    t, sp, peak = start_f, None, None      # peak: where the element stops, while it is heating
    keep = float(np.exp(-1 / p.cool_tau_min))
    for i in range(steps):
        while todo and todo[0].m <= start + i + 0.5:
            c = todo.pop(0)
            sp = c.setpoint_f
            if c.kind == "door" or (c.kind == "load" and not c.from_cold):
                t -= p.door_frac * (t - ROOM_F)
            if c.kind != "door" and sp is not None and t < sp + p.overshoot_at(sp):
                peak = sp + p.overshoot_at(sp)
        cooled = ROOM_F + (t - ROOM_F) * keep
        if sp is None:
            t = cooled
        elif peak is not None:
            t = min(peak, t + p.heat_rate_f_per_min)
            peak = None if t >= peak else peak
        else:
            hold = sp + p.offset_at(sp)
            t = max(hold, cooled) if t > hold else min(hold, t + p.heat_rate_f_per_min)
        air[i] = t
    return air


# ---------------------------------------------------------------- command line

def report(run: Run, got: Measures) -> str:
    lines = [f"{run.name}: {len(run.m)} readings, {run.m[-1]:.0f} min"]
    for c in got.climbs:
        over = "return not seen" if c.over_min is None else f"{c.over_min:.1f} min"
        rate = "rate not seen" if c.rate_f_per_min is None else f"{c.rate_f_per_min:.1f} F/min"
        lines.append(f"  climb {c.m:6.1f}  {c.from_f:.0f} -> {c.setpoint_f:.0f} F, {rate}, peak {c.peak_f:.0f} "
                     f"({c.overshoot_f:+.0f}{' or more' if c.cut_short else ''}) after {c.heat_min:.1f} min, "
                     f"over by {SETTLE_BAND_F:.0f} F: {over}")
    for h in got.holds:
        lines.append(f"  hold  {h.m:6.1f}  set {h.setpoint_f:.0f} F, mean {h.offset_f:+.1f}, cycle {h.period_min:.1f} min, "
                     f"swing +/-{h.swing_f:.1f}, {h.cycles} cycles")
    for x in got.cools:
        lines.append(f"  cool  {x.m:6.1f}  {x.from_f:.0f} -> {x.to_f:.0f} F, tau {x.tau_min:.0f} min (fit {x.rms_f:.1f} F)")
    for d in got.dips:
        back = "not seen" if d.back_min is None else f"{d.back_min:.1f} min"
        lines.append(f"  door  {d.m:6.1f}  {d.from_f:.0f} -> {d.to_f:.0f} F ({d.frac:.0%}), back in {back}"
                     f"{'' if d.logged else ', not logged'}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description="Measure how a cooker behaves from its air readings (#135).")
    ap.add_argument("runs", nargs="+", help="cook folder or calibration log")
    ap.add_argument("--setpoint", type=float, help="set point at the start, for logs that do not say")
    args = ap.parse_args(argv)
    for path in args.runs:
        run = load_run(path, args.setpoint)
        print(report(run, measure(run)))


if __name__ == "__main__":
    main()
