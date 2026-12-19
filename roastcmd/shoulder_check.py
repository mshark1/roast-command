"""Check the shoulder model against published cooks: ``python -m roastcmd.shoulder_check``.

* no option: the model and a two-constant lag with no water in it, on the same cooks.
* ``--fit``: recalibrate, with leave-one-out errors (each cook predicted by a model fitted without it).
* ``--window``: how often the forecast's 10-90% window holds the truth, on synthetic cooks that come
  from different physics than the model ships with (a few minutes).

The cooks are home logs, read off a lid thermometer and a hand-held probe in several spots, so
differences of 5-10 F are within the data's own noise. They have one to three readings each, all late
in the cook: they cannot show whether the model gets a stall right.
"""
from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace

import numpy as np
from scipy.optimize import least_squares

from .shoulder import PORK, SMOKERS, forecast, simulate

TVWB = "https://www.virtualweberbullet.com/"


@dataclass(frozen=True)
class LoggedCook:
    id: str
    source: str
    smoker: str
    weight_lb: float                          # each piece, trimmed
    pieces: int
    pit: tuple[tuple[float, float], ...]      # (hour, deg F)
    meat: tuple[tuple[float, float], ...]     # (hour, deg F): middle of the range reported
    pan: bool = True


COOKS = (
    LoggedCook("mustard", TVWB + "pork1.html", "bullet", 7.44, 2,
               ((0, 70), (.25, 167), (.5, 200), (1, 205), (1.5, 215), (2.75, 230), (3.75, 244), (4.75, 244),
                (6.25, 250), (12, 180), (12.25, 234), (13.25, 210), (14.25, 255), (15.25, 251), (16.25, 235), (17.75, 249)),
               ((14.25, 165), (16.25, 180), (17.75, 190.5))),
    LoggedCook("mr-brown", TVWB + "pork2.html", "bullet", 6.27, 4,
               ((0, 70), (.42, 140), (.83, 150), (1.33, 159), (1.83, 160), (2.58, 204), (3.33, 240), (4.33, 210),
                (5.08, 225), (7.08, 245), (9.08, 226), (10.83, 210), (11.08, 212), (12.08, 241), (13.08, 235),
                (13.58, 232), (14.08, 260), (15.08, 242), (16.08, 247), (17.08, 235)),
               ((11.08, 174), (15.08, 185), (16.6, 195))),
    # (mr-brown's source says only "170s", "180s" and "190s": the values above are stand-ins)
    # wrapped at 7 h, so only the reading before that is used
    LoggedCook("harry-soo", TVWB + "pork3.html", "bullet", 8.2, 2,
               ((0, 100), (.33, 192), (.75, 275), (1.25, 280), (1.75, 273), (2.5, 267), (3, 274), (4, 265), (7, 267)),
               ((7, 172.5),), pan=False),
    LoggedCook("direct-heat", TVWB + "pork-butt-untrimmed-direct-heat", "bullet", 8.0, 2,
               ((0, 100), (.25, 245), (.5, 250), (.75, 268), (1, 277), (1.25, 302), (1.75, 300), (2, 294), (2.5, 277),
                (3, 280), (3.5, 310), (4, 267), (6.5, 276), (6.83, 285), (7.5, 295), (8, 299), (8.25, 326), (8.5, 305)),
               ((8.5, 206),), pan=False),
    # in open foil pans until 8.25 h, which shields the underside: expect the model to run a bit hot
    LoggedCook("foil-pans", TVWB + "pork-butts-in-foil-pans", "bullet", 8.0, 2,
               ((0, 100), (.25, 192), (.5, 230), (.75, 250), (1.25, 265), (1.75, 270), (2.75, 274), (3.75, 266),
                (4.75, 259), (5.75, 245), (6.25, 225), (6.75, 267), (7.25, 280), (8.25, 276)),
               ((6.25, 156), (8.25, 163))),
    # "almost 14 hours" to tender, unwrapped; 200 F assumed
    LoggedCook("blonder-3lb", "https://genuineideas.com/ArticlesIndex/stallbbq.html", "pellet", 3.0, 1,
               ((0, 230),), ((14, 200),), pan=False),
)
LOSS = 0.36        # typical water loss at 200 F: 60-65% yield, some of the loss being fat
NAMES = ("perm", "perm_raw_ratio", "dry_exp")
BULLET_H = SMOKERS["bullet"].h_conv


def run(cook: LoggedCook, meat=PORK, h_mult: float = 1.0):
    s = SMOKERS[cook.smoker]
    s = replace(s, h_conv=s.h_conv * h_mult, pan_water_kg_h=s.pan_water_kg_h if cook.pan else 0.0)
    return simulate(cook.weight_lb, cook.pit, s, pieces=cook.pieces, meat=meat, stop_f=400.0,
                    max_h=cook.meat[-1][0] + 0.1)


def errors(cook: LoggedCook, meat=PORK, h_mult: float = 1.0) -> np.ndarray:
    r = run(cook, meat, h_mult)
    return np.array([float(r.core_at(t)) - f for t, f in cook.meat])


def fit(cooks, start=None):
    """MAP fit of the three water parameters and one multiplier on airflow (h_conv)."""
    mu = np.log([1e-16, 0.3, 2.5, 1.0])
    sd = np.array([1.0, 0.6, 0.35, 0.25])

    def unpack(z):
        v = np.exp(mu + sd * z)
        return replace(PORK, **dict(zip(NAMES, map(float, v[:3])))), float(v[3])

    def resid(z):
        meat, hm = unpack(z)
        parts = [errors(c, meat, hm) / 6.0 / np.sqrt(len(c.meat)) for c in cooks]
        r = simulate(8, 235, replace(SMOKERS["bullet"], h_conv=SMOKERS["bullet"].h_conv * hm), meat=meat, stop_f=200)
        return np.concatenate(parts + [[(r.water_loss - LOSS) / 0.04], z])

    def jac(z):     # fixed step: one relative to z would vanish at the prior, z = 0
        r0 = resid(z)
        return np.column_stack([(resid(z + 0.05 * e) - r0) / 0.05 for e in np.eye(4)])
    sol = least_squares(resid, np.zeros(4) if start is None else start, jac=jac, max_nfev=20, xtol=1e-3, ftol=1e-3)
    return *unpack(sol.x), sol.x


def lag_core(hours, pit, weight_lb: float, tau_h: float, drop_f: float) -> np.ndarray:
    """Baseline: the center closes on (pit - drop_f) at a rate set by tau_h for 8 lb. No water, no stall."""
    dt = 1 / 60
    t = np.arange(0.0, max(hours) + dt, dt)
    core, out = 40.0, np.empty(len(t))
    tau = tau_h * (weight_lb / 8) ** (2 / 3)
    for i, p in enumerate(np.interp(t, *zip(*pit))):
        out[i] = core
        core += dt * (p - drop_f - core) / tau
    return np.interp(hours, t, out)


def lag_errors(cook: LoggedCook, z) -> np.ndarray:
    return lag_core([h for h, _ in cook.meat], cook.pit, cook.weight_lb, *z) - [f for _, f in cook.meat]


def fit_lag(cooks) -> np.ndarray:
    return least_squares(lambda z: np.concatenate([lag_errors(c, z) / np.sqrt(len(c.meat)) for c in cooks]),
                         [6.0, 20.0], x_scale=[1.0, 10.0]).x


WINDOW_TARGET_F = 195.0


def _mismatched_cook(args):
    """One synthetic cook, forecast at core 130, 155 and 175 F. Its real pit is off by 12 F (1 sd)."""
    family, seed = args
    rng = np.random.default_rng(seed)
    kamado = SMOKERS["kamado"]
    while True:
        lb, said = rng.uniform(5, 11), rng.uniform(235, 265)
        pit = said + rng.normal(0, 12)
        if family == "lag":
            t = np.arange(0.0, 45.0, 0.02)
            c = lag_core(t, ((0, pit), (45, pit)), lb, 6.0 * np.exp(rng.normal(0, .15)), rng.normal(30, 6))
        else:                                         # more water: plateaus, then recovers
            meat = replace(PORK, perm=PORK.perm * np.exp(rng.uniform(0, np.log(4))), dry_exp=rng.uniform(1, 2.2),
                           shape=PORK.shape * np.exp(rng.normal(0, .07)))
            s = replace(kamado, h_conv=kamado.h_conv * np.exp(rng.normal(0, .25)),
                        emissivity=min(1.0, .9 * np.exp(rng.normal(-.1, .15))))
            r = simulate(lb, pit, s, meat=meat, stop_f=WINDOW_TARGET_F + 1, max_h=45)
            t, c = r.t_h, r.core_f
        if c.max() >= WINDOW_TARGET_F:
            break
    end, rows = t[np.argmax(c >= WINDOW_TARGET_F)], []
    for at in (130, 155, 175):
        now = t[np.argmax(c >= at)]
        seen = [(h, float(np.interp(h, t, c) + rng.normal(0, 1.5))) for h in np.arange(.5, now + .01, .5)]
        f = forecast(lb, said, kamado, seen, target_f=WINDOW_TARGET_F, max_h=50)
        rows.append((family, at, (f.early_h or 99) <= end <= (f.late_h or 99), abs((f.median_h or 50) - end), end - now))
    return rows


def check_window(n: int = 40, seed0: int = 1000) -> None:
    with ProcessPoolExecutor() as ex:
        rows = [x for r in ex.map(_mismatched_cook, [(f, seed0 + s) for f in ("plateau", "lag") for s in range(n)]) for x in r]
    print(f"\nForecast window, {n} synthetic cooks of each kind (target 80%):")
    for fam in ("plateau", "lag"):
        for at in (130, 155, 175):
            q = [x for x in rows if x[:2] == (fam, at)]
            print(f"  {fam:8s} core {at} F: held the truth {np.mean([x[2] for x in q]):.0%}, "
                  f"mean miss {np.mean([x[3] for x in q]):.1f} h with {np.mean([x[4] for x in q]):.1f} h to go")


def report(rows) -> None:
    allerr = []
    for c, e in rows:
        allerr += list(e)
        print(f"  {c.id:12s} {c.weight_lb:4.1f} lb x{c.pieces}  "
              + "  ".join(f"{t:g} h: {f:.0f} F ({d:+.0f})" for (t, f), d in zip(c.meat, e)))
    a = np.array(allerr)
    print(f"  mean abs error {np.abs(a).mean():.1f} F, bias {a.mean():+.1f} F, {len(a)} readings")


def main() -> None:
    print("Measured core temperature (model minus measured):")
    report([(c, errors(c)) for c in COOKS])
    z = fit_lag(COOKS)
    print(f"\nBaseline with no water in it: lag {z[0]:.1f} h at 8 lb, {z[1]:.0f} F below the pit, fitted to these cooks:")
    report([(c, lag_errors(c, z)) for c in COOKS])
    print("baseline, leave-one-out:")
    report([(c, lag_errors(c, fit_lag([o for o in COOKS if o is not c]))) for c in COOKS])
    print("\nLater readings, predicted after correcting with the first one (uncorrected error in brackets):")
    for c in COOKS:
        if len(c.meat) < 2:
            continue
        s = SMOKERS[c.smoker]
        s = replace(s, pan_water_kg_h=s.pan_water_kg_h if c.pan else 0.0)
        f = forecast(c.weight_lb, c.pit, s, c.meat[:1], target_f=400.0, samples=1, pieces=c.pieces,
                     max_h=c.meat[-1][0] + 0.1)
        raw = errors(c)
        print(f"  {c.id:12s}" + "  ".join(f"{t:g} h: {float(f.cook.core_at(t)) - y:+.0f} F ({e:+.0f})"
                                           for (t, y), e in zip(c.meat[1:], raw[1:])))
    if "--fit" in sys.argv:
        meat, hm, z = fit(COOKS)
        print("\nrefit:", {k: float(f"{getattr(meat, k):.3g}") for k in NAMES}, f"h_mult {hm:.2f}")
        report([(c, errors(c, meat, hm)) for c in COOKS])
        print("\nleave-one-out:")
        rows = []
        for c in COOKS:
            m, h, _ = fit([o for o in COOKS if o is not c], z)
            rows.append((c, errors(c, m, h)))
        report(rows)


    if "--window" in sys.argv:
        check_window()


if __name__ == "__main__":
    main()
