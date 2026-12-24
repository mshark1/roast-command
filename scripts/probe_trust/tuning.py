"""What the check is tuned on: normal cooks, slips and drops. Also reproduces the pilot's table with all the probes judged together.

    PYTHONPATH=. py -3.14 scripts/probe_trust/tuning.py <cooks folder> [--freeze]

`--freeze` saves the settings for trial.py in frozen.json."""
from __future__ import annotations

import json
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")   # one thread each: the processes already use the cores

import numpy as np

import resting
from check import (LAG, REFIT, START, SURE, bayes_path, drift_path, forecasts, learn_width, minute_means, todays_rules, widen,
                   windows)
from cooks import DAY, REAL, Cook, lose_packets, no_oven_probe, real_cook, sim2d_cook, sim3d_cook
from roastcmd.models import ProbeRole
from roastcmd.spikes import drop_spikes

DRIFT_K = .2
FROZEN = Path(__file__).with_name("frozen.json")
WORKERS = int(os.environ.get("TRIAL_WORKERS", min(12, max(1, (os.cpu_count() or 4) - 2))))
SLIPS = {20.: (0, 3, 10, 20, 40), 10.: (3, 10, 20, 30, 40), 5.: (1, 10, 20), -30.: (2,)}


@dataclass
class Case:
    fault: str
    readings: list
    start: int
    deadline: int
    detail: dict
    cook: Cook | None = None     # when the fault is in the log and not in the readings


@dataclass
class Clean:
    """A normal cook with its forecasts, ready to be judged or given a fault."""
    cook: Cook
    ids: list[str]
    y: np.ndarray
    fs: list
    flag: int | None = None      # when the check flags it with no fault in it: a false alarm


def clean(c: Cook) -> Clean:
    ids = c.meat_ids()
    return Clean(c, ids, minute_means(c, c.readings, ids, c.pull), forecasts(c, c.readings, ids, START, c.pull))


def pmap(f, jobs):
    with ProcessPoolExecutor(WORKERS) as ex:
        return list(ex.map(f, jobs))


def slip(c: Cook, pid: str, start: int, dur: float, size: float) -> Case:
    out = []
    for r in c.readings:
        m = c.minute(r.t)
        if r.probe_id == pid and m >= start:
            r = replace(r, temp_f=round(r.temp_f + size * (min(1.0, (m - start) / dur) if dur else 1.0), 1))
        out.append(r)
    return Case(f"{size:+.0f} F", out, start, int(min(c.pull, start + max(dur, 5) + 5)), dict(dur=dur, size=size, probe=pid))


def faulty(k: Clean, case: Case) -> tuple[np.ndarray, list]:
    """The minute means and forecasts with the fault in. A forecast made before the fault could reach its fit is reused."""
    c, rs = case.cook or k.cook, drop_spikes(case.readings)
    y = minute_means(c, rs, k.ids, c.pull)
    # a change left out of the log is missing from the forecast at once; a wrong reading reaches the fit LAG minutes later
    first = START + REFIT * int(np.ceil((case.start + (0 if case.cook else LAG) - START) / REFIT))
    fs = [f for f in k.fs if f.cut + LAG < first and f.cut + LAG <= case.deadline]
    return y, fs + (forecasts(c, rs, k.ids, first, case.deadline) if first <= case.deadline else [])


def first_over(path: dict, limit, start: int = 0) -> int | None:
    return next((m for m in sorted(path) if m >= start and np.max(path[m]) > limit), None)


def caught(bad: set[int], good: set[int], start: int, deadline: int) -> int | None:
    """The first minute, from the fault to the deadline, at which a method speaks up and would not have on the same cook without it."""
    return next((m for m in range(start, deadline + 1) if m in bad and m not in good), None)


def from_then(m: int | None, last: int) -> set[int]:
    return set() if m is None else set(range(m, last + 1))


def flags(a) -> Clean:
    """The cook with its own false alarm, if any, worked out once for all the faults put into it."""
    k, w = a
    return replace(k, flag=first_over(bayes_path(k.y, k.fs, k.cook.pull, w), SURE))


def judge(k: Clean, case: Case, width: np.ndarray, H: tuple[float, float], today: bool = True) -> dict:
    """The minute each method caught the fault, or None. A flag, once up, stays up; the notes come and go as they do in the app."""
    last, s = case.deadline, case.start
    y, fs = faulty(k, case)
    out = dict(cook=k.cook.name, group=k.cook.group, fault=case.fault, start=s, deadline=last, **case.detail)
    q = bayes_path(y, fs, last, width, s)          # up to the fault it is the same cook, and so are its flags
    out["bayes"] = caught(from_then(first_over(q, SURE), last), from_then(k.flag, last), s, last)
    out["sure"] = max((float(v.max()) for m, v in q.items() if m >= s), default=0.0)
    p, q = drift_path(k.y, k.fs, last, DRIFT_K), drift_path(y, fs, last, DRIFT_K)
    over = lambda d: from_then(next((m for m in sorted(d) if d[m][0] > H[0] or d[m][1] > H[1]), None), last)
    out["drift"] = caught(over(q), over(p), s, last)
    if today:
        a = todays_rules(k.cook, k.cook.readings, k.ids, max(START, s), last)
        b = todays_rules(case.cook or k.cook, drop_spikes(case.readings), k.ids, max(START, s), last)
        hits = {n: caught(b[n], a[n], s, last) for n in b}
        out["rules"] = {n: m for n, m in hits.items() if m is not None}
        out["today"] = min(out["rules"].values(), default=None)
    # how far the readings are from what they would have been, at most
    d = np.abs(y - k.y)[:, s:last + 1]
    out["off"] = float(np.nanmax(d)) if np.isfinite(d).any() else 0.0
    return out


# ---- widths, learned from the real roasts of other days ------------------------------------------------------------------
def _width(a):
    return learn_width(a)


def widths(real: list[Clean]) -> dict:
    """{(day left out or None, has an oven probe): width}"""
    keys = [(d, o) for d in (19, 20, 22, None) for o in (True, False)]
    has = lambda k: any(r.role == ProbeRole.AMBIENT for r in k.cook.readings)
    day = lambda k: DAY[k.cook.name.split(" (")[0]]
    sets = [[(k.y, k.fs, k.cook.pull) for k in real if has(k) == o and day(k) != d] for d, o in keys]
    return dict(zip(keys, pmap(_width, sets)))


def width_for(k: Cook, W: dict) -> np.ndarray:
    return W[DAY[k.name.split(" (")[0]] if k.group == "real" else None, any(r.role == ProbeRole.AMBIENT for r in k.readings)]


# ---- building and scoring ------------------------------------------------------------------------------------------------
def _real(a):
    root, n, oven = a
    c = real_cook(root, n)
    return clean(c if oven else no_oven_probe(c))


def _sim(a) -> Clean | None:
    kind, seed, how = a
    if kind == "2D":
        c = sim2d_cook(seed, *((200., 118.) if seed % 2 else (325., 140.)))
    else:
        c = sim3d_cook(seed)
        if c.pull < 75:
            return None                      # over before there is much to judge
    return clean({"oven": lambda c: c, "no oven": no_oven_probe, "lost": lambda c: lose_packets(c, seed)}[how](c))


def score_clean(a) -> dict:
    k, w = a
    last = k.cook.pull
    p, d = bayes_path(k.y, k.fs, last, w), drift_path(k.y, k.fs, last, DRIFT_K)
    z = []
    for m, r, C, n in windows(k.y, k.fs, last, True):
        S = widen(C, len(k.y), n, w)
        z += [r[i] / np.sqrt(S[i, i]) for i in range(n - 1, len(r), n) if np.isfinite(r[i])]
    t = todays_rules(k.cook, k.cook.readings, k.ids, START, last)
    return dict(cook=k.cook.name, group=k.cook.group, probes=len(k.ids), pull=last, bayes=first_over(p, SURE), top=max((float(v.max()) for v in p.values()), default=0.0), begins=min(p, default=None),
                up=max((v[0] for v in d.values()), default=0), down=max((v[1] for v in d.values()), default=0), z=z, today={n: min(v) for n, v in t.items() if v})


def slips_of(k: Clean, seed: int, starts: list[int] | None = None) -> list[Case]:
    rng = np.random.default_rng([seed, 5])
    out = []
    starts = starts or [int(rng.integers(START + 5, max(START + 6, k.cook.pull - 45)))]
    for pid in k.ids:
        out += [slip(k.cook, pid, s, d, size) for s in starts for size, ds in SLIPS.items() for d in ds if s + d <= k.cook.pull]
    return out


def _judge(a):
    k, cases, w, H, today = a
    return [judge(k, c, w, H, today) for c in cases]


def drift_limits(scores: list[dict]) -> tuple[float, float]:
    """The lowest limits, from the pilot's 2 F up, that flag no real roast and at most 1 in 20 simulated tuning cooks. That is the
    drift sum at its best within the false alarm marks; the pilot's own recipe (a quarter above the worst cook) is stricter."""
    real, sim = ([x for x in scores if (x["group"] == "real") == r] for r in (True, False))
    best = None
    for u in np.arange(2.0, 30.1, .25):
        for d in np.arange(2.0, 30.1, .25):
            hit = lambda v: sum(x["up"] > u or x["down"] > d for x in v)
            if not hit(real) and hit(sim) <= len(sim) / 20 and (best is None or u + d < sum(best)):
                best = float(u), float(d)
    return best


def holds(scores: list[dict], z: float = 1.2816) -> float:
    return 100 * float(np.mean([abs(v) < z for x in scores for v in x["z"]]))


def table(rows: list[dict], cols: tuple[str, ...]) -> None:
    keys = sorted({(r["fault"], r["dur"]) for r in rows}, key=lambda x: (-float(x[0].split()[0]), x[1]))
    for f, d in keys:
        v = [r for r in rows if r["fault"] == f and r["dur"] == d]
        print(f"   {f:>6} over {d:>2} min  n={len(v):<3}", "  ".join(f"{c} {100 * np.mean([r[c] is not None for r in v]):3.0f}%" for c in cols))


def frozen() -> dict:
    """The widths and the drift sum's limits that `main` saved."""
    d = json.loads(FROZEN.read_text(encoding="utf-8"))
    W = {(None if k.split()[0] == "None" else int(k.split()[0]), k.endswith("True")): np.array(v) for k, v in d["widths"].items()}
    return dict(widths=W, drift=tuple(d["drift"]), rest_width=np.array(d["rest_width"]), rest_drift=tuple(d["rest_drift"]))


def _rest(a) -> tuple:
    c = sim3d_cook(a) if isinstance(a, int) else real_cook(*a)
    ids, T = c.meat_ids(), c.end - c.pull
    return c, resting.forecast(c, c.readings, ids, T), minute_means(c, c.readings, ids, c.end)[:, c.pull + 1:]


def rest_settings() -> tuple[np.ndarray, tuple[float, float]]:
    """The rest's width and the drift sum's limits there, from 60 simulated rests."""
    sims = pmap(_rest, range(300, 360))
    w = resting.learn([(y, f) for _, f, y in sims])
    top = [tuple(max(v[i] for v in resting.drift(y, f, DRIFT_K).values()) for i in (0, 1)) for _, f, y in sims]
    return w, drift_limits([dict(group="sim3d", up=u, down=d) for u, d in top])


def main(root: Path, save: bool = False) -> None:
    t = time.time()
    real = pmap(_real, [(root, n, o) for o in (True, False) for n in REAL])
    W = widths(real)
    for (d, o), w in W.items():
        print(f"width without day {d}, {'oven probe' if o else 'no oven probe'}: rate {np.exp(w[0]):.3f} wander {np.exp(w[1]):.4f} "
              f"noise {np.exp(w[2]):.2f} shared {1 / (1 + np.exp(-w[3])):.2f}")
    sims = pmap(_sim, [("2D", 5000 + i, "oven") for i in range(20)] + [("3D", 100 + i, h) for i in range(40) for h in ("oven", "no oven", "lost")])
    ks = real + [k for k in sims if k]
    ks = pmap(flags, [(k, width_for(k.cook, W)) for k in ks])
    sc = pmap(score_clean, [(k, width_for(k.cook, W)) for k in ks])
    H = drift_limits(sc)
    print("at the pilot's 2 F the drift sum would flag", sum(max(x["up"], x["down"]) > 2 for x in sc if x["group"] != "real"), "of the simulated and",
          sum(max(x["up"], x["down"]) > 2 for x in sc if x["group"] == "real"), "of the real cooks")
    print("drift limits up, down", H, f"({time.time() - t:.0f} s)")
    rw, rh = rest_settings()
    print("rest width", np.exp(rw).round(4), "rest drift limits", rh)
    if save:
        d = dict(widths={f"{d} {o}": w.round(4).tolist() for (d, o), w in W.items()}, drift=H, rest_width=rw.round(4).tolist(), rest_drift=rh)
        FROZEN.write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")
    kind = lambda n: "no oven probe" if "(no oven" in n else "lost packets" if "(lost" in n else "as logged"
    for g in ("real", "sim2d", "sim3d"):
        for h in ("as logged", "no oven probe", "lost packets"):
            s = [x for x in sc if x["group"] == g and kind(x["cook"]) == h]
            if s:
                print(f"{g} {h}: {len(s)} cooks, 80% range holds {holds(s):.0f}%, false alarms: bayes {[(x['cook'], x['bayes']) for x in s if x['bayes']]}, "
                      f"drift {[x['cook'] for x in s if x['up'] > H[0] or x['down'] > H[1]]}, top P {sorted(round(x['top'], 2) for x in s)[-4:]}")
                print("      judging begins at min", sorted((x["begins"] or 999) for x in s))
                print("      today:", {n: sum(n in x["today"] for x in s) for n in ("moved", "stale", "poor fit", "runs hot", "disagree")})
    jobs = [(k, slips_of(k, i, list(range(START + 5, k.cook.pull - 15, 40 if kind(k.cook.name) != 'as logged' else 20)) if k.cook.group == "real" else None), width_for(k.cook, W), H, False)
            for i, k in enumerate(ks) if k.cook.group == "real" or i % 5 == 0]
    jobs = [(k, cs[i::6], w, h, o) for k, cs, w, h, o in jobs for i in range(6)]
    rows = [r for x in pmap(_judge, jobs) for r in x]
    for g in ("real", "sim2d", "sim3d"):
        for h in ("as logged", "no oven probe", "lost packets"):
            v = [r for r in rows if r["group"] == g and kind(r["cook"]) == h]
            if v:
                print(g, h)
                table(v, ("bayes", "drift"))
    print(f"{time.time() - t:.0f} s")


if __name__ == "__main__":
    main(Path(sys.argv[1]), "--freeze" in sys.argv)
