"""Check the shoulder model against published cooks: ``python -m roastcmd.shoulder_check``.

``--fit`` recalibrates and also reports leave-one-out errors (each cook predicted by a model fitted
without it). Everything here is a home cook's log, read off a lid thermometer and a hand-held probe
in several spots, so differences of 5-10 F are within the data's own noise.
"""
from __future__ import annotations

import sys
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


if __name__ == "__main__":
    main()
