"""Check the shoulder model against published cooks: ``python -m roastcmd.shoulder_check``.

* no option: the model and a two-constant lag with no water in it, on the same cooks.
* ``--fit``: recalibrate (about 2 minutes). ``--fit --loo``: also refit with each cook left out, the
  honest test of how well an unseen cook is predicted (about 10 minutes).
* ``--window``: how often the forecast's 10-90% window holds the truth, on synthetic cooks that come
  from different physics than the model ships with (several minutes).

TRACES are continuous curves read off published graphs, good to about 2 F. COOKS are published
Virtual Weber Bullet cooks with one to three readings, read off a lid thermometer and a hand-held probe in several spots, so
differences of 5-10 F are within their own noise.
"""
from __future__ import annotations

import sys
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, replace

import numpy as np
from scipy.optimize import least_squares

from .shoulder import PORK, SMOKERS, WRAPS, Wrap, forecast, simulate

TVWB = "https://www.virtualweberbullet.com/"


PROBE_3LB, PROBE_TW, SIZE_TW = 0.66, 0.44, 1.11     # from --fit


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
)


@dataclass(frozen=True)
class Trace:
    """A continuous curve. probe: where the probe seems to sit, as a share of the way from center to
    surface; size: shape relative to an average piece. Both are fitted, since neither was published."""
    id: str
    source: str
    weight_lb: float
    pieces: int
    pit: tuple[tuple[float, float], ...]
    meat: tuple[tuple[float, float], ...]
    windows: tuple[tuple[float, float], ...]  # (from, to) hours over which to compare the heating rate
    wrap: tuple[float, str] | None = None
    probe: float = 0.0
    size: float = 1.0


# Blonder, via amazingribs.com: two 3 lb shoulders together in a 230 F pellet smoker, no water pan. One was
# foiled at 5 h. The lid opening then is assumed to be a 15 minute dip.
_BLONDER = "https://amazingribs.com/wp-content/uploads/2020/10/stall-2-ways.jpg"
_THERMO = "https://blog.thermoworks.com/how-to-cook-bbq-pork-butt-a-guide/"
_THERMO_PIT = ((0, 120), (.25, 275), (.85, 275), (1.0, 150), (1.4, 130), (1.9, 275), (4.9, 275), (4.95, 190), (5.1, 190),
               (5.3, 275))
_BLONDER_PIT = ((0, 230), (4.95, 230), (5, 170), (5.1, 170), (5.4, 230))
TRACES = (
    Trace("blonder-bare", _BLONDER, 3.0, 2, _BLONDER_PIT,
          ((.5, 62), (1, 88), (1.5, 106), (2, 117), (2.5, 125), (3, 133.3), (3.5, 141.4), (4, 147), (4.5, 151.4),
           (5, 151), (5.5, 150.1), (6, 151.8), (6.5, 154.8), (7, 159), (7.5, 162.1), (8, 164.9), (8.5, 167.9),
           (9, 169.9), (9.5, 171.5), (10, 174.5), (10.5, 174.3), (11, 175.9), (11.5, 177), (12, 176.5), (12.5, 180.2),
           (13, 186), (13.5, 189.4), (14, 192)),
          ((4.5, 6), (6, 8), (8, 10), (10, 12.25), (12.25, 14)), probe=PROBE_3LB),
    Trace("blonder-foil", _BLONDER, 3.0, 2, _BLONDER_PIT,
          ((5.5, 158), (6, 166), (6.5, 173), (7, 178), (7.5, 182), (8, 185.5), (8.5, 188.5), (9, 190)),
          (), wrap=(5, "foil"), probe=PROBE_3LB),
    # ThermoWorks, "naked" and foiled butts in a 275 F pellet smoker. Weight is not stated (8-10 lb mentioned; 8.5 used).
    # The graph skips three stretches of about an hour, put back here from its clock labels, so times are
    # good to about 0.2 h. Pit dips (out of pellets at 1 h, lid open at 5 h) are described, but their
    # depth is assumed.
    Trace("thermo-bare", _THERMO, 8.5, 4, _THERMO_PIT,
          ((.3, 40), (.7, 47), (1, 52), (1.3, 57), (1.7, 61), (2, 67), (2.3, 74), (2.5, 77), (2.7, 87), (3.9, 123),
           (4.3, 138), (5.7, 145), (6.1, 152), (6.4, 157), (6.7, 161), (7.2, 162), (7.7, 163), (8.1, 164), (9.5, 174),
           (9.8, 178), (10.2, 182), (10.5, 186), (10.8, 189), (11.2, 191), (11.5, 194), (11.8, 195), (12.2, 197),
           (12.5, 198)),
          ((5.7, 6.7), (6.7, 8.1), (8.1, 9.5), (9.5, 10.5), (10.5, 12.5)), probe=PROBE_TW, size=SIZE_TW),
    Trace("thermo-foil", _THERMO, 8.5, 4, _THERMO_PIT,
          ((3.75, 112), (3.92, 119), (4.25, 129), (5.56, 137.5), (5.89, 140), (6.22, 146), (6.56, 151), (6.89, 158.5),
           (7.22, 164.5), (7.39, 168), (8.06, 183), (9.35, 200)),
          (), wrap=(5, "foil"), probe=PROBE_TW, size=SIZE_TW),
)
LOSS = 0.34        # typical water loss at 200 F: 60-65% yield, less some rendered fat

# What --fit adjusts: (starting guess, 1 sd of its log). The first group are Meat fields.
PRIOR = dict(
    k_bark=(.15, .4), shrink=(.8, .2), set_c=(63, .06), set_z=(4, .5), perm=(1.6e-16, 1.2), perm_raw_ratio=(.3, .6),
    dry_exp=(2, .4), diff=(3e-10, 1), weep=(.3, 1), film=(.05, .8), keep=(.7, .25), bark_x=(1, .4), bark_pores=(.1, .8),
    seal=(.3, 1.5), aw=(.08, .7),
    pellet_h=(8.5, .25), pellet_em=(.7, .3), bullet_h=(5, .25), bullet_em=(.85, .15), foil_heat=(.4, .4), foil_leak=(.02, 1),
    probe_3lb=(.3, .5), probe_tw=(.2, .6), size_tw=(1, .08))
NAMES = tuple(PRIOR)
MEAT_NAMES = tuple(k for k in NAMES if k in PORK.__dataclass_fields__)
_MU, _SD = np.log([p[0] for p in PRIOR.values()]), np.array([p[1] for p in PRIOR.values()])


def values(z) -> dict:
    return dict(zip(NAMES, np.exp(_MU + _SD * np.asarray(z)).tolist()))


def simulate_cook(c, v: dict | None = None):
    """Simulate a Trace or LoggedCook with the shipped constants, or with the ones in ``v``."""
    meat, kind, foil = PORK, "pellet" if isinstance(c, Trace) else c.smoker, WRAPS["foil"]
    smoker, size = SMOKERS[kind], getattr(c, "size", 1.0)
    if v:
        meat = replace(PORK, **{k: min(v[k], 1.0) if k in ("shrink", "keep") else v[k] for k in MEAT_NAMES})
        smoker = replace(smoker, h_conv=v[kind + "_h"], emissivity=min(v[kind + "_em"], 1.0))
        foil = Wrap(min(v["foil_heat"], 1.0), v["foil_leak"])
        size = v["size_tw"] if size != 1.0 else 1.0
    if not getattr(c, "pan", False):
        smoker = replace(smoker, pan_water_kg_h=0.0)
    wrap = getattr(c, "wrap", None)
    return simulate(c.weight_lb, c.pit, smoker, pieces=c.pieces, meat=replace(meat, shape=meat.shape * size),
                    wrap=wrap and (wrap[0], foil), stop_f=400.0, max_h=c.meat[-1][0] + 0.1)


def curve(c, r, v: dict | None = None):
    """The simulated probe reading as a function of hours."""
    probe = getattr(c, "probe", 0.0)
    if v and probe:
        probe = v["probe_3lb" if c.weight_lb < 5 else "probe_tw"]
    y = r.at_depth(min(probe, 0.95))
    return lambda t: np.interp(t, r.t_h, y)


def errors(c, v: dict | None = None) -> np.ndarray:
    f = curve(c, simulate_cook(c, v), v)
    return np.array([f(t) - y for t, y in c.meat])


def rates(c: Trace, v: dict | None = None) -> np.ndarray:
    """Heating rate in each window, deg F/h: rows of (model, measured)."""
    f = curve(c, simulate_cook(c, v), v)
    g = lambda t: np.interp(t, *zip(*c.meat))
    return np.array([((f(b) - f(a)) / (b - a), (g(b) - g(a)) / (b - a)) for a, b in c.windows])


def _residual(args) -> np.ndarray:
    c, z = args
    v = values(z)
    if c is None:
        s = replace(SMOKERS["bullet"], h_conv=v["bullet_h"], emissivity=min(v["bullet_em"], 1.0))
        meat = replace(PORK, **{k: min(v[k], 1.0) if k in ("shrink", "keep") else v[k] for k in MEAT_NAMES})
        return np.array([(simulate(8, 235, s, meat=meat, stop_f=200).water_loss - LOSS) / 0.04])
    e = errors(c, v)
    if isinstance(c, LoggedCook):
        return e / 6.0 / np.sqrt(len(e))
    # neighbouring points on a curve err together: count each curve as about ten readings
    e = e / (4.0 if c.source == _THERMO else 3.0) / np.sqrt(max(len(e) / 10, 1))
    return np.concatenate((e, np.subtract(*rates(c, v).T))) if c.windows else e


def fit(cooks, pool, start=None) -> np.ndarray:
    """MAP fit of everything in PRIOR; returns z (see ``values``)."""
    jobs = [None, *cooks]

    def many(zs):
        parts = list(pool.map(_residual, [(c, z) for z in zs for c in jobs]))
        return [np.concatenate(parts[i * len(jobs):(i + 1) * len(jobs)] + [z]) for i, z in enumerate(zs)]

    def jac(z):     # fixed step: one relative to z would vanish at the prior, z = 0
        r = many([z, *(z + 0.05 * np.eye(len(z)))])
        return np.column_stack([(x - r[0]) / 0.05 for x in r[1:]])
    z0 = np.zeros(len(NAMES)) if start is None else start
    return least_squares(lambda z: many([z])[0], z0, jac=jac, max_nfev=40, xtol=1e-3, ftol=1e-3).x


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
        else:                                         # other juice, setting and bark than shipped
            juice = np.exp(rng.uniform(np.log(.3), np.log(5)))
            meat = replace(PORK, perm=PORK.perm * juice, weep=PORK.weep * juice, set_c=PORK.set_c + rng.normal(0, 3),
                           seal=PORK.seal * np.exp(rng.normal(0, .7)), bark_pores=PORK.bark_pores * np.exp(rng.normal(0, .5)),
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


def mean_error(rows) -> float:
    """Mean absolute error with every cook counting once, however many readings it has."""
    return float(np.mean([np.abs(e).mean() for _, e in rows]))


def check_traces() -> None:
    """Forecast the real unwrapped curves from their own first readings. The model was fitted to them, so
    this tests the forecast, not the model."""
    print("\nForecasts partway through the real curves (hours from the start: 10%, middle, 90%, actual):")
    for c in TRACES:
        if c.wrap:
            continue
        target = 190.0
        end = float(np.interp(target, [f for _, f in c.meat], [t for t, _ in c.meat]))
        for at in (130, 150, 165):
            seen = [(t, f) for t, f in c.meat if f <= at and t <= end]
            f = forecast(c.weight_lb, c.pit, SMOKERS["pellet"], seen, target_f=target, pieces=c.pieces, pit_sd_f=8)
            print(f"  {c.id} at {at} F: {f.early_h or 99:.1f}  {f.median_h or 99:.1f}  {f.late_h or 99:.1f}   actual {end:.1f}")


def report(rows) -> None:
    for c, e in rows:
        if isinstance(c, Trace):
            print(f"  {c.id:12s} {c.weight_lb:4.1f} lb x{c.pieces}  mean error {np.abs(e).mean():.1f} F, "
                  f"worst {e[np.abs(e).argmax()]:+.0f} F, at the end {e[-1]:+.0f} F ({len(e)} points)")
        else:
            print(f"  {c.id:12s} {c.weight_lb:4.1f} lb x{c.pieces}  "
                  + "  ".join(f"{t:g} h: {f:.0f} F ({d:+.0f})" for (t, f), d in zip(c.meat, e)))
    print(f"  mean error per cook {mean_error(rows):.1f} F")


def main() -> None:
    unwrapped = [c for c in (*TRACES, *COOKS) if not getattr(c, "wrap", None)]
    print("Model minus measured:")
    report([(c, errors(c)) for c in (*TRACES, *COOKS)])
    print("\nHeating rate, F/h (model / measured):")
    for c in TRACES:
        if c.windows:
            print(f"  {c.id:12s} " + "  ".join(f"{a:g}-{b:g} h: {m:.1f} / {o:.1f}" for (a, b), (m, o) in zip(c.windows, rates(c))))
    print("\nUnwrapped cooks only, model as shipped:", f"{mean_error([(c, errors(c)) for c in unwrapped]):.1f} F")
    z = fit_lag(unwrapped)
    print(f"Baseline with no water in it: lag {z[0]:.1f} h at 8 lb, {z[1]:.0f} F below the pit, fitted to the same cooks:")
    report([(c, lag_errors(c, z)) for c in unwrapped])
    print("baseline, each cook left out:")
    report([(c, lag_errors(c, fit_lag([o for o in unwrapped if o is not c]))) for c in unwrapped])
    if "--fit" in sys.argv:
        with ProcessPoolExecutor() as pool:
            everything = (*TRACES, *COOKS)
            z = fit(everything, pool)
            v = values(z)
            print("\nrefit:", {k: float(f"{x:.3g}") for k, x in v.items()})
            report([(c, errors(c, v)) for c in everything])
            if "--loo" in sys.argv:
                print("\neach cook left out (probe assumed at the center, average shape):")
                rows = []
                for c in unwrapped:
                    # bare and foiled pieces from one source are one cook
                    rest = [o for o in everything if o.source != c.source]
                    blind = replace(c, probe=0.0, size=1.0) if isinstance(c, Trace) else c
                    v = values(fit(rest, pool, z))
                    rows.append((c, errors(blind, v)))
                    if isinstance(c, Trace):
                        print(f"  {c.id} rates", np.round(rates(blind, v), 1).tolist())
                report(rows)
    if "--window" in sys.argv:
        check_window()
        check_traces()


if __name__ == "__main__":
    main()
