"""Pool the fault runs of several seed sets: py -3.14 scripts/probe_trust/pool.py <out.json> ... (from `trial.py ... faults --out`).

The real roasts are the same in every run, so they count once, from the first file. The range is a bootstrap over cooks."""
import json
import sys
from pathlib import Path

import numpy as np

FAULTS, WAYS = ("stuck", "swapped", "oven", "put back"), ("today", "drift", "bayes")


def rates(rows: list[dict], way: str) -> list[float]:
    return [100 * float(np.mean([r[way] is not None for r in rows if r["fault"] == f])) for f in FAULTS]


def main(files: list[str]) -> None:
    rows = [r for i, f in enumerate(files) for r in json.loads(Path(f).read_text(encoding="utf-8"))["rows"]
            if r["matters"] and (i == 0 or r["group"] != "real")]
    print("cases", {f: sum(r["fault"] == f for r in rows) for f in FAULTS})
    for w in WAYS:
        r = rates(rows, w)
        print(f"{w:6}", {f: round(x) for f, x in zip(FAULTS, r)}, f"mean {np.mean(r):.1f}  all cases {100 * np.mean([x[w] is not None for x in rows]):.1f}")
    by: dict[str, list[dict]] = {}
    for r in rows:
        by.setdefault(r["cook"].split(" (")[0], []).append(r)
    rng, names = np.random.default_rng(1), sorted(by)
    diff = {"today": [], "drift": []}
    for _ in range(1000):
        s = [r for c in rng.choice(names, len(names)) for r in by[c]]
        for w, d in diff.items():
            d.append(np.mean(rates(s, "bayes")) - np.mean(rates(s, w)))
    for w, d in diff.items():
        print(f"check minus {w}: 95% range {np.percentile(d, 2.5):+.1f} to {np.percentile(d, 97.5):+.1f} points")


if __name__ == "__main__":
    main(sys.argv[1:])
