"""Score the check with the oven explanation against the old check, today's app and the drift sum. TEST_PLAN_OVEN.md says what counts.

    PYTHONPATH=. py -3.14 scripts/probe_trust/oven_trial.py - run --from 5000 --count 30 --from2d 9000 --count2d 10 --out a.json
    PYTHONPATH=. py -3.14 scripts/probe_trust/oven_trial.py <cooks folder> real --out real.json
    PYTHONPATH=. py -3.14 scripts/probe_trust/oven_trial.py - score a.json b.json real.json

A run of 30 cooks is about a minute."""
from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import replace
from pathlib import Path

os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")   # one thread each: the processes already use the cores

import numpy as np

import oven_check
from check import LAG, REFIT, START, SURE, minute_means
from cooks import DAY, REAL, lose_packets, no_oven_probe, real_cook
from faults import cases, put_back, stuck, swapped
from oven_check import models, path
from roastcmd.spikes import drop_spikes
from tuning import Case, Clean, _sim, clean, flags, frozen, judge, pmap, score_clean, slip, width_for

DURS = (.5, 1, 2, 3, 5, 7, 10)
AFTER = 8
FROZEN = Path(__file__).with_name("frozen_oven.json")


def oven_widths() -> dict[str, np.ndarray]:
    """{day of real cooks left out, or "all": width}"""
    return {k: np.array(v) for k, v in json.loads(FROZEN.read_text(encoding="utf-8"))["widths"].items()}


def oven_width(name: str, W: dict) -> np.ndarray:
    return W[str(DAY.get(name.split(" (")[0], "all"))]


def record(p: dict[int, dict]) -> list:
    return [[m, round(v["oven"], 4), round(float(v["off"].max()), 4), round(v["moved"], 4), round(v["by"]), round(v["since"])] for m, v in sorted(p.items())]


def slip_case(k: Clean, rng) -> Case | None:
    dur = float(rng.choice(DURS))
    if k.cook.pull - dur - AFTER <= 45:
        return None
    s = int(rng.integers(45, k.cook.pull - dur - AFTER + 1))
    c = slip(k.cook, str(rng.choice(k.ids)), s, dur, float(rng.uniform(14, 25)))
    return replace(c, fault="slip", deadline=int(np.ceil(s + dur + AFTER)))


def faults_of(k: Clean, seed: int) -> list[Case]:
    """The faults put into a cook without an oven probe. The oven change is the old trial's; the rest are made the old trial's way."""
    c, rng = k.cook, np.random.default_rng([seed, 31])
    if c.group == "real":
        out = cases(c, seed)
        for s in range(40, c.pull - 14, 20):
            for p in k.ids:
                out.append(stuck(c, p, s))
                if len(k.ids) == 2:
                    out.append(put_back(c, p, s, rng.uniform(1, 3), bool(rng.random() < .5)))
            if len(k.ids) == 2:
                out.append(swapped(c, s))
        return out + [x for _ in range(6) if (x := slip_case(k, rng))]
    pick = lambda room: int(rng.integers(40, max(41, c.pull - room)))
    out = [stuck(c, str(rng.choice(k.ids)), pick(20))]
    if len(k.ids) == 2:
        out.append(swapped(c, pick(15)))
    if c.group == "sim3d":
        out += cases(c, seed)
        out.append(put_back(c, str(rng.choice(k.ids)), pick(15), rng.uniform(1, 3), bool(rng.random() < .5)))
    return out + [x for _ in range(2) if (x := slip_case(k, rng))]


def one(a) -> dict:
    """Everything about one cook: its false alarms, and each fault put into it. No oven probe."""
    k, seed, w, H, wide, share = a          # share: (i, n), do every n-th fault from the i-th; None for no faults
    c = k.cook
    Ms = models(c, c.readings, k.ids, START, c.pull)
    k = flags((k, w))
    s = score_clean((k, w))
    base = path(k.y, Ms, c.pull, wide)
    out = dict(cook=c.name, group=c.group, probes=len(k.ids), pull=c.pull, old=k.flag, drift=s["up"] > H[0] or s["down"] > H[1],
               moved=min((s["today"][n] for n in ("moved", "poor fit") if n in s["today"]), default=None), path=record(base), faults=[])
    for case in faults_of(k, seed)[share[0]::share[1]] if share else []:
        r = judge(k, case, w, H)
        d = case.cook or c
        rs = drop_spikes(case.readings)
        first = START + REFIT * int(np.ceil((case.start + (0 if case.cook else LAG) - START) / REFIT))
        M2 = [M for M in Ms if M.cut + LAG < first and M.cut + LAG <= case.deadline]
        if first <= case.deadline:
            M2 += models(d, rs, k.ids, first, case.deadline)
        y = minute_means(d, rs, k.ids, c.pull)
        p = path(y, M2, case.deadline, wide, case.start)
        r["matters"] = abs(r["by_f"]) >= 40 if c.group == "real" and r["fault"] == "oven" else r["off"] > 3
        r["path"] = record(p)
        r["probes"] = len(k.ids)
        if r["fault"] == "oven":
            r["best"] = visible(k, d, y, Ms, case, wide)
        out["faults"].append(r)
    return out


def visible(k: Clean, d, y, Ms, case: Case, w) -> float:
    """How far apart "changed" and "as logged" are at the deadline, in spreads, for a judge who knows when and by how much the oven changed."""
    M = next((M for M in Ms[::-1] if M.cut + LAG <= case.deadline), None)
    v = oven_check.view(y, M, min(case.deadline, M.cut + LAG + REFIT - 1), w) if M else None
    if v is None:
        return 0.0
    i = int(np.clip(round(case.start / oven_check.STEP), 0, len(M.starts) - 1))
    by = case.detail["by_f"]
    j = int(np.argmin([abs(x - by) for x in oven_check.SIZES]))
    eff = v.A @ M.oven[0, i, j][:, :v.m].ravel() * (by / oven_check.SIZES[j])
    z = np.linalg.solve(np.linalg.cholesky(v.S), eff)
    return round(float(np.sqrt(z @ z)), 2)


def _real(a):
    root, n = a
    return clean(no_oven_probe(real_cook(root, n)))


def arg(name: str, default: int = 0) -> int:
    return int(sys.argv[sys.argv.index(name) + 1]) if name in sys.argv else default


def run(jobs_of, faulty: bool = True) -> list[dict]:
    Z, W = frozen(), oven_widths()
    ks = jobs_of()
    jobs = [(k, i, width_for(k.cook, Z["widths"]), Z["drift"], oven_width(k.cook.name, W), (j, n) if faulty else None)
            for k, i in ks if k for n in [12 if faulty and k.cook.group == "real" else 1] for j in range(n)]
    out: dict[str, dict] = {}
    for r in pmap(one, jobs):
        out.setdefault(r["cook"], dict(r, faults=[]))["faults"] += r["faults"]
    return list(out.values())


def sims() -> list[tuple[Clean, int]]:
    a, n, b, n2 = arg("--from"), arg("--count"), arg("--from2d"), arg("--count2d")
    todo = [("3D", a + i, "no oven") for i in range(n)] + [("2D", b + i, "oven") for i in range(n2)]
    out = [(k, t[1]) for k, t in zip(pmap(_sim, todo), todo) if k]
    if "--lost" in sys.argv:
        return list(zip(pmap(clean, [lose_packets(no_oven_probe(k.cook), i) for k, i in out]), [i for _, i in out]))
    redo = iter(pmap(clean, [no_oven_probe(k.cook) for k, _ in out if k.cook.group == "sim2d"]))
    return [(next(redo) if k.cook.group == "sim2d" else k, i) for k, i in out]


# ---- the width -----------------------------------------------------------------------------------------------------------
TUNING = range(400, 425)             # 3D seeds whose normal cooks, with the real ones of other days, set the width


def _normal(k: Clean):
    c = k.cook
    return c.name, (k.y, models(c, c.readings, k.ids, START, c.pull))


def freeze(root: Path) -> None:
    real = pmap(_normal, pmap(_real, [(root, n) for n in REAL]))
    sim = [x for _, x in pmap(_normal, [k for k in pmap(_sim, [("3D", i, "no oven") for i in TUNING]) if k])]
    days = [*sorted(set(DAY.values())), "all"]
    ws = pmap(oven_check.learn, [[x for n, x in real if DAY[n.split(" (")[0]] != d] + sim for d in days])
    for d, w in zip(days, ws):
        print(f"without day {d}: rate {np.exp(w[0]):.3f} F/min, slow error {np.exp(w[1]):.2f} F over {np.exp(w[2]):.0f} min, "
              f"noise {np.exp(w[3]):.2f} F, shared {1 / (1 + np.exp(-w[4])):.2f}")
    FROZEN.write_text(json.dumps(dict(widths={str(d): w.round(4).tolist() for d, w in zip(days, ws)}), indent=1) + "\n", encoding="utf-8")


# ---- the score -----------------------------------------------------------------------------------------------------------
NEEDS = 3.69      # spreads between "changed" and "as logged" for an even chance that P(oven changed) passes 90%, knowing when and by how much


def flag_of(path_: list, old: int | None) -> tuple[int | None, str | None]:
    """When the new check first speaks up, and what it says: the old check flags a probe, or P(oven changed) is over 90%."""
    hits = [p[0] for p in path_ if p[1] > SURE] + ([old] if old is not None else [])
    if not hits:
        return None, None
    m = min(hits)
    at = next((p for p in path_ if p[0] == m), None)
    return m, "oven" if at and at[1] > at[3] else "probe"


def score(files: list[str]) -> None:
    cooks = [c for f in files for c in json.loads(Path(f).read_text(encoding="utf-8"))]
    print("False alarms without an oven probe")
    for g in sorted({c["group"] for c in cooks}):
        for lost in (False, True):
            v = [c for c in cooks if c["group"] == g and ("(lost" in c["cook"]) == lost]
            if v:
                new = [(c["cook"], c["probes"], *flag_of(c["path"], c["old"])) for c in v]
                print(f"  {g}{' lost packets' if lost else ''}: of {len(v)}: old {sum(c['old'] is not None for c in v)}, new {sum(n[2] is not None for n in new)}, "
                      f"drift {sum(c['drift'] for c in v)}, today {sum(c['moved'] is not None for c in v)}; new:", [n for n in new if n[2] is not None][:12])
    rows = []
    for c in cooks:
        clean_flag = flag_of(c["path"], c["old"])[0]
        for f in c["faults"]:
            m, name = flag_of(f["path"], f["bayes"])
            hit = m is not None and (clean_flag is None or m < clean_flag)
            end = f["path"][-1] if f["path"] else None
            rows.append(dict(f, new=m if hit else None, name=name if hit else None, last="oven" if end and end[1] > end[3] else "probe"))
    ways = ("today", "drift", "bayes", "new")
    for title, pick in (("real", lambda r: r["group"] == "real"), ("simulated", lambda r: r["group"] != "real")):
        print(f"\n{title}: faults that matter, caught in time")
        for f in ("stuck", "swapped", "put back", "slip", "oven"):
            for P in (1, 2, 0):
                v = [r for r in rows if r["fault"] == f and r["matters"] and pick(r) and (not P or r["probes"] == P)]
                if not v:
                    continue
                h = [r for r in v if r["new"] is not None]
                late = np.median([r["new"] - r["start"] for r in h]) if h else np.nan
                print(f"  {f:9}{P or 'all'!s:>4} n={len(v):<4}", "  ".join(f"{w} {100 * np.mean([r[w] is not None for r in v]):3.0f}%" for w in ways),
                      f" new after {late:.0f} min; called oven {sum(r['name'] == 'oven' for r in h)} of {len(h)}, at the deadline {sum(r['last'] == 'oven' for r in h)}")
    probe = [r for r in rows if r["fault"] != "oven" and r["matters"] and r["group"] != "real" and r["new"] is not None]
    print(f"\nsimulated probe faults called an oven change: {sum(r['name'] == 'oven' for r in probe)} of {len(probe)}",
          {P: f"{sum(r['name'] == 'oven' for r in probe if r['probes'] == P)} of {sum(r['probes'] == P for r in probe)}" for P in (1, 2)})
    o = [r for r in rows if r["fault"] == "oven" and r["matters"] and r["group"] != "real"]
    if not o:
        return
    rng, by = np.random.default_rng(1), np.array([[r[w] is not None for w in ways] for r in o], float)      # one oven change per cook
    boot = 100 * np.array([by[rng.integers(0, len(by), len(by))].mean(0) for _ in range(4000)])
    lo, hi = np.percentile(boot, [2.5, 97.5], axis=0)
    print("oven changes, 95% range:", {w: f"{lo[i]:.0f} to {hi[i]:.0f}%" for i, w in enumerate(ways)},
          "new minus old: {:+.0f} to {:+.0f}".format(*np.percentile(boot[:, 3] - boot[:, 2], [2.5, 97.5])))
    hard = [r for r in o if r["best"] < NEEDS]
    print(f"too small to see in time even knowing when and how much: {len(hard)} of {len(o)} (caught {sum(r['new'] is not None for r in hard)}); "
          f"of the others the new check caught {sum(r['new'] is not None for r in o if r['best'] >= NEEDS)} of {len(o) - len(hard)}")
    for name, key in (("by size", lambda r: int(5 * round(r["by_f"] / 5)) if abs(r["by_f"]) in (50, 75, 100) else "other"), ("most a reading is off, F", lambda r: "3-6" if r["off"] < 6 else "6-12" if r["off"] < 12 else "12+")):
        print(name, {k: f"{sum(r['new'] is not None for r in v)} of {len(v)}" for k in sorted({key(r) for r in o}, key=str) for v in [[r for r in o if key(r) == k]]})
    print("all oven changes, small ones too:", {w: round(100 * float(np.mean([r[w] is not None for r in rows if r["fault"] == "oven" and r["group"] != "real"]))) for w in ways})


if __name__ == "__main__":
    t = time.time()
    what = sys.argv[2]
    if what == "score":
        score(sys.argv[3:])
        sys.exit()
    if what == "freeze":
        freeze(Path(sys.argv[1]))
    else:
        res = run(sims if what == "run" else lambda: [(k, i) for i, k in enumerate(pmap(_real, [(Path(sys.argv[1]), n) for n in REAL]))],
                  "--lost" not in sys.argv)
        Path(sys.argv[sys.argv.index("--out") + 1]).write_text(json.dumps(res, default=float), encoding="utf-8")
        print(len(res), "cooks")
    print(f"{time.time() - t:.0f} s")
