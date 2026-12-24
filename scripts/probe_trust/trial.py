"""Score the frozen check. TEST_PLAN.md says what each part measures; tuning.py --freeze made the settings.

    PYTHONPATH=. py -3.14 scripts/probe_trust/trial.py <cooks folder> clean|faults|reached|rest [--seeds N]

Each part takes about a minute or less. `--seeds N` moves every simulated cook to fresh seeds."""
from __future__ import annotations

import json
import sys
import time
from dataclasses import replace
from pathlib import Path

import numpy as np

import resting
from check import LAG, SURE, minute_means, warmed
from cooks import REAL, Cook
from faults import WINDOW, cases
from roastcmd.models import ProbeRole
from roastcmd.spikes import drop_spikes, moved_probes, safe_peaks
from tuning import (DRIFT_K, _judge, _real, _rest, _sim, first_over, flags, frozen, holds, judge, pmap, score_clean, slip, width_for)

SEEDS_2D, SEEDS_3D, N_2D, N_3D = 8000, 2000, 20, 60
DURS = (.5, 1, 2, 3, 5, 7, 10)
MARGIN_F, AFTER = 12, 8      # "safe" is this far above the reading at the slip; judged this long after the slip ends


def group(name: str) -> str:
    g = "2D" if name.startswith("2D") else "3D" if name.startswith("3D") else "real"
    return g + (" no oven probe" if "(no oven" in name else " lost packets" if "(lost" in name else "")


def build(root: Path, shift: int, kinds: tuple[str, ...]) -> list:
    """The real roasts and the simulated ones, with their own false alarms worked out."""
    W = frozen()["widths"]
    ks = pmap(_real, [(root, n, o) for o in (True, False) for n in REAL])
    sims = [("2D", SEEDS_2D + shift + i, "oven") for i in range(N_2D)]
    sims += [("3D", SEEDS_3D + shift + i, h) for i in range(N_3D) for h in kinds]
    ks += [k for k in pmap(_sim, sims) if k]
    return pmap(flags, [(k, width_for(k.cook, W)) for k in ks])


def part_clean(root: Path, shift: int) -> dict:
    Z = frozen()
    ks = build(root, shift, ("oven", "no oven", "lost"))
    sc = pmap(score_clean, [(k, width_for(k.cook, Z["widths"])) for k in ks])
    H, out = Z["drift"], {}
    for g in sorted({group(x["cook"]) for x in sc}):
        s = [x for x in sc if group(x["cook"]) == g]
        out[g] = dict(cooks=len(s), bayes=[(x["cook"], x["bayes"]) for x in s if x["bayes"] is not None],
                      drift=[x["cook"] for x in s if x["up"] > H[0] or x["down"] > H[1]], holds_80=round(holds(s)),
                      today={n: sum(n in x["today"] for x in s) for n in ("moved", "stale", "poor fit", "runs hot", "disagree")})
        print(g, out[g])
    return out


def part_faults(root: Path, shift: int) -> dict:
    Z = frozen()
    ks = build(root, shift, ("oven", "no oven"))
    seed = lambda k, i: i if k.cook.group == "real" else int(k.cook.name.split(" (")[0].split()[-1].split("/")[-1])
    made = pmap(_cases, [(k.cook, seed(k, i)) for i, k in enumerate(ks)])
    jobs = [(k, [c], width_for(k.cook, Z["widths"]), Z["drift"], True) for k, cs in zip(ks, made) for c in cs]
    rows = [r for x in pmap(_judge, jobs) for r in x]
    for r in rows:      # an unlogged change in a real roast leaves the readings as they are; it matters if it was 40 F or more
        r["matters"] = abs(r["by_f"]) >= 40 if r["group"] == "real" and r["fault"] == "oven" else r["off"] > 3
    show_faults(rows)
    return dict(rows=rows)


def _cases(a):
    return cases(*a)


def show_faults(rows: list[dict]) -> None:
    ways = ("today", "drift", "bayes")
    for title, pick in (("Faults that put a reading more than 3 F off (these count)", lambda r: r["matters"]), ("All faults", lambda r: True)):
        print(title)
        rates = {w: [] for w in ways}
        for f in WINDOW:
            for g in ("real", "sim", "all"):
                v = [r for r in rows if r["fault"] == f and pick(r) and (g == "all" or (r["group"] == "real") == (g == "real"))]
                if not v:
                    continue
                hit = {w: 100 * np.mean([r[w] is not None for r in v]) for w in ways}
                late = {w: np.median([r[w] - r["start"] for r in v if r[w] is not None] or [np.nan]) for w in ways}
                if g == "all":
                    for w in ways:
                        rates[w].append(hit[w])
                print(f"  {f:9} {g:4} n={len(v):<3}", "  ".join(f"{w} {hit[w]:3.0f}% (after {late[w]:.0f} min)" for w in ways))
        print("  mean of the faults ", {w: round(float(np.mean(v))) for w, v in rates.items()}, " all cases ",
              {w: round(100 * float(np.mean([r[w] is not None for r in rows if pick(r)]))) for w in ways})
    v = [r for r in rows if r["matters"]]
    print("today, by rule:", {f: {n: sum(n in r["rules"] for r in v if r["fault"] == f) for n in ("moved", "stale", "poor fit", "runs hot", "disagree")}
                              for f in WINDOW})
    print("put back, silent while out:", {s: {w: round(100 * float(np.mean([r[w] is not None for r in v if r["fault"] == "put back" and r["silent"] == s] or [0])))
                                             for w in ways} for s in (True, False)})


# ---- a wrong "Reached" ---------------------------------------------------------------------------------------------------
def wrongly(c: Cook, readings: list, start: int, dur: float, safe_f: float, flag: int | None, since: float = 0,
            already: bool = False) -> dict:
    """Would the app say the meat reached `safe_f`? At the end of the slip and AFTER minutes, by today's rule, by the check alone, and
    with today's rule kept inside the check. "live" is whether the check alone was ever wrong on the way there.

    `already`: the check had flagged the probe falsely before the slip. The app then says nothing, so that is not a wrong "Reached".
    "strict" gives no credit for it, as the first run did."""
    end = start + dur + AFTER
    rs = [r for r in drop_spikes(readings) if r.role == ProbeRole.MEAT and since <= c.minute(r.t) <= end]
    trusted, moves = moved_probes(rs)
    peaks, doubt = safe_peaks(trusted, moves, safe_f)
    by_today = doubt is None and bool(peaks) and max(peaks.values()) >= safe_f
    over = next((c.minute(r.t) for r in rs if r.temp_f >= safe_f), None)
    alone = over is not None and flag is None and not already
    return dict(today=by_today, bayes=alone, both=alone and by_today, strict=over is not None and flag is None,
                live=over is not None and not already and (flag is None or flag > np.ceil(over)))


def _before(a) -> list[dict]:
    k, w, H, seed = a
    rng, out = np.random.default_rng([seed, 21]), []
    for pid in k.ids:
        i = k.ids.index(pid)
        for dur in DURS:
            if k.cook.pull - dur - AFTER <= 45:
                continue
            s = int(rng.integers(45, k.cook.pull - dur - AFTER + 1))
            case = slip(k.cook, pid, s, dur, float(rng.uniform(14, 25)))
            case = replace(case, deadline=int(np.ceil(s + dur + AFTER)))
            safe = np.nanmax(k.y[i, s - 1:s + 1]) + MARGIN_F
            if not np.nanmax(k.y[i, :case.deadline + 1]) < safe - .5:
                continue            # the meat itself gets there
            r = judge(k, case, w, H, False)
            only = [x for x in case.readings if x.probe_id == pid]
            begins = next((f.cut + LAG for f in k.fs if warmed(k.y, f.cut)[i]), k.cook.pull)
            out.append(dict(cook=k.cook.name, dur=dur, judged=begins <= s, **wrongly(k.cook, only, s, dur, safe, r["bayes"])))
    return out


def _during(a) -> list[dict]:
    (c, f, y), w, seed, starts = a
    rng, out, ids = np.random.default_rng([seed, 22]), [], c.meat_ids()
    clean = first_over(resting.path(y, f, w), SURE)
    for i, pid in enumerate(ids):
        for dur in DURS:
            for _ in range(starts):
                last = y.shape[1] - dur - AFTER
                if last < 2:
                    continue
                s = int(rng.integers(2, min(40, last) + 1))
                case = slip(c, pid, c.pull + s, dur, float(rng.uniform(14, 25)))
                end = int(np.ceil(s + dur + AFTER))
                safe = np.nanmax(y[i, :s]) + MARGIN_F
                if not np.nanmax(y[i, :end]) < safe - .5:
                    continue
                q = minute_means(c, drop_spikes(case.readings), ids, c.end)[:, c.pull + 1:]
                p = resting.path(q, f, w, s, end)
                flag = next((m for m in sorted(p) if p[m][i] > SURE), None)
                already = clean is not None and clean <= s
                flag = None if flag is None or (clean is not None and clean <= flag) else c.pull + flag
                only = [r for r in case.readings if r.probe_id == pid]
                out.append(dict(cook=c.name, dur=dur, **wrongly(c, only, c.pull + s, dur, safe, flag, c.pull, already)))
    return out


def show_reached(title: str, rows: list[dict]) -> None:
    print(title)
    ways = ("today", "bayes", "both", "strict", "live")
    for name, pick in [(f"{d} min", lambda r, d=d: r["dur"] == d) for d in DURS] + [("3 min or less", lambda r: r["dur"] <= 3), ("all", lambda r: True)]:
        v = [r for r in rows if pick(r)]
        if v:
            print(f"  {name:>13} n={len(v):<4}", "  ".join(f"{w} {100 * np.mean([r[w] for r in v]):3.0f}%" for w in ways))


def part_reached(root: Path, shift: int) -> dict:
    Z = frozen()
    ks = build(root, shift, ("oven",))
    ks = [k for k in ks if "(no oven" not in k.cook.name]
    before = [r for x in pmap(_before, [(k, width_for(k.cook, Z["widths"]), Z["drift"], i) for i, k in enumerate(ks)]) for r in x]
    rests = pmap(_rest, [(root, n) for n in REAL] + list(range(SEEDS_3D + shift, SEEDS_3D + shift + N_3D)))
    during = [r for x in pmap(_during, [(r, Z["rest_width"], i, 3 if r[0].group == "real" else 1) for i, r in enumerate(rests)]) for r in x]
    early = [r for r in before if not r["judged"]]
    print("Before the pull: wrong with the check and today's rule", sum(r["both"] for r in before), "; the check alone", sum(r["bayes"] for r in before),
          "of", len(before), "; of these the slip began before the probe was judged:", sum(r["both"] for r in early), "and",
          sum(r["bayes"] for r in early), "of", len(early))
    real = lambda rows, yes: [r for r in rows if (r["cook"] in REAL) == yes]
    for where, rows in (("Before the pull", before), ("In the rest", during)):
        show_reached(f"{where}, real roasts: wrong 'Reached'", real(rows, True))
        show_reached(f"{where}, simulated: wrong 'Reached'", real(rows, False))
    return dict(before=before, during=during)


def _rest_score(a) -> dict:
    (c, f, y), w = a
    p, d = resting.path(y, f, w), resting.drift(y, f, DRIFT_K)
    z = resting.sigmas(y, f, w, tuple(range(5, y.shape[1] + 1, 5)))
    return dict(cook=c.name, T=y.shape[1], bayes=first_over(p, SURE), up=max(v[0] for v in d.values()), down=max(v[1] for v in d.values()),
                z=[v for x in z.values() for v in x], miss={m: (y[:, m - 1] - f.mid[:, m - 1]).round(1).tolist() for m in (5, 10, 15, 30, 60) if m <= y.shape[1]})


def part_rest(root: Path, shift: int) -> dict:
    Z = frozen()
    rests = pmap(_rest, [(root, n) for n in REAL] + list(range(SEEDS_3D + shift, SEEDS_3D + shift + N_3D)))
    sc, H = pmap(_rest_score, [(r, Z["rest_width"]) for r in rests]), Z["rest_drift"]
    for x in sc[:len(REAL)]:
        print(x["cook"], "rest of", x["T"], "min: check flags at", x["bayes"], "drift sums", round(x["up"], 1), round(x["down"], 1), "misses F", x["miss"])
    for n, s in (("real", sc[:len(REAL)]), ("simulated", sc[len(REAL):])):
        early = [x for x in s if x["bayes"] is not None and x["bayes"] <= 30]
        print(n, len(s), "rests: false alarms bayes", sum(x["bayes"] is not None for x in s), f"({len(early)} in the first 30 min)",
              "drift", sum(x["up"] > H[0] or x["down"] > H[1] for x in s), f"80% range holds {holds(s):.0f}%")
    return dict(rests=sc)


if __name__ == "__main__":
    t = time.time()
    root_, what = Path(sys.argv[1]), sys.argv[2]
    shift_ = int(sys.argv[sys.argv.index("--seeds") + 1]) if "--seeds" in sys.argv else 0
    res = dict(clean=part_clean, faults=part_faults, reached=part_reached, rest=part_rest)[what](root_, shift_)
    if "--out" in sys.argv:
        Path(sys.argv[sys.argv.index("--out") + 1]).write_text(json.dumps(res, default=float), encoding="utf-8")
    print(f"{time.time() - t:.0f} s")
