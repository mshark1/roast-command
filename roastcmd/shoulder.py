"""EXPERIMENTAL: coupled heat + water model of a smoked pork shoulder. Not used by the app.

``physics.py`` (prime rib) is linear heat conduction. For most of a shoulder cook the heat arriving
at the surface goes into evaporating water, so this model adds:

* heat carried outward by moving water,
* water release: heated proteins hold less water (``held_water``), and the excess is squeezed
  toward the surface by Darcy flow, which is easier through cooked meat than raw,
* evaporation at the surface by the heat/mass transfer analogy, limited by how wet the surface
  still is. A drying surface (bark) throttles the flow,
* shrinkage as water leaves,
* pit humidity from a water balance on the pit air. It sets the surface temperature early on but
  hardly moves the finish; smokers differ mostly by convection at the meat (``h_conv``).

With the shipped constants evaporation slows the center down, but the center never speeds up again,
so this does NOT yet reproduce a stall that ends. The equations can (about 3x the permeability), but
the cooks available so far do not support those constants, and a two-constant lag with no water in
it fits those cooks at least as well. See docs/STALL.md before relying on any of this.

Limits: one spherical piece per model (several equal pieces may share the pit), no bone or fat
cap, no wrapping, pit up to 350 F. Not a food-safety tool.

Internal units are SI / deg C; the public functions take and return deg F and pounds.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from typing import Sequence

import numpy as np
from scipy.linalg import solve_banded
from scipy.optimize import least_squares

LB = 0.45359237
P_ATM = 101325.0
MAX_PIT_F = 350.0        # hotter than this the fixed time step loses track of the heat
CW = 4180.0              # J/kg K, water
CP_AIR = 1010.0
SIGMA = 5.670e-8
LEWIS = 0.85 ** (-2 / 3)  # heat/mass transfer analogy, water vapour in air
C_RAW = 0.75             # water fraction of raw lean
FAT_CP, SOLID_CP = 2000.0, 1600.0


@dataclass(frozen=True)
class Smoker:
    """What the physics needs to know about a cooker. Values are engineering estimates, not
    measurements; h_conv is the one a live fit should adjust. Still air gives about 5 W/m2K
    (natural convection, 1.32 (dT/L)^0.25, for a shoulder 45 C cooler than the pit)."""
    id: str
    name: str
    air_kg_h: float             # fresh air drawn through the pit
    h_conv: float               # convection coefficient at the meat, W/m2K
    fuel_water_kg_h: float      # water made by burning the fuel
    pan_water_kg_h: float = 0.0  # evaporation from a water pan
    emissivity: float = 0.9     # effective, meat to walls
    air_hold_kg: float = 0.12   # air in the pit


SMOKERS = {s.id: s for s in (
    Smoker("kamado", "Kamado", air_kg_h=4.0, h_conv=5.0, fuel_water_kg_h=0.03),
    Smoker("bullet", "Bullet / water smoker", air_kg_h=10.0, h_conv=5.0, fuel_water_kg_h=0.08,
           pan_water_kg_h=0.4),
    Smoker("kettle", "Kettle", air_kg_h=10.0, h_conv=5.0, fuel_water_kg_h=0.08),
    Smoker("pellet", "Pellet", air_kg_h=20.0, h_conv=8.5, fuel_water_kg_h=0.25),
    Smoker("offset", "Offset", air_kg_h=60.0, h_conv=10.0, fuel_water_kg_h=1.0, air_hold_kg=0.3),
    Smoker("electric", "Electric cabinet", air_kg_h=2.0, h_conv=5.0, fuel_water_kg_h=0.02),
)}


@dataclass(frozen=True)
class Meat:
    """Pork shoulder properties. perm, perm_raw_ratio and dry_exp are rounded by hand from an early
    run of ``shoulder_check --fit``; they are not its current output, which is within its noise."""
    k: float = 0.45
    rho: float = 1050.0
    lean: float = 0.85           # lean share of the raw weight (the rest is fat)
    shape: float = 0.90          # 3 x volume / area vs a sphere of the same weight (8 x 7 x 4.5 in block: ~0.8)
    shrink: float = 0.8          # share of the lost water's volume that closes up
    perm: float = 1.7e-16        # permeability of cooked meat, m2
    perm_raw_ratio: float = 0.3  # raw / cooked permeability
    dry_exp: float = 1.95        # Corey exponent: flow falls as (water left / raw water) ** this
    diff: float = 3e-10          # ordinary moisture diffusion, m2/s


PORK = Meat()


def f2c(f):
    return (f - 32.0) / 1.8


def c2f(c):
    return c * 1.8 + 32.0


def _logistic(x):
    return 1.0 / (1.0 + np.exp(-np.clip(x, -60.0, 60.0)))


def held_water(T):
    """Water fraction lean pork shoulder can hold at T. Same form as van der Sman (2007), refitted
    to one piece of shoulder per temperature, 24 h at 57-74 C, taking 3 points of the weight loss as
    fat and gelatin (an assumption). Above 74 C (165 F) this is extrapolation."""
    return C_RAW - 0.16 * _logistic(0.152 * (T - 56.0))


def stiffness(T):
    """Elastic modulus, Pa: the squeeze. 12 kPa raw to 83 kPa cooked (Tornberg 2005)."""
    return 12e3 + 71e3 * _logistic(0.3 * (T - 60.0))


def water_viscosity(T):
    return 2.414e-5 * 10 ** (247.8 / (T + 133.15))


def latent_heat(T):
    return (2501.0 - 2.36 * T) * 1e3


def p_sat(T):
    return 610.94 * math.exp(17.625 * T / (T + 243.04))


def humidity_ratio(dew_f: float) -> float:
    p = p_sat(f2c(dew_f))
    return 0.622 * p / (P_ATM - p)


def dew_point_f(w: float) -> float:
    g = math.log(max(P_ATM * w / (0.622 + w), 1.0) / 610.94)
    return c2f(243.04 * g / (17.625 - g))


def wetness(x: float) -> float:
    """Water activity of drying meat with x water per dry lean: 1 when wet, 0 when bone dry."""
    return x / (x + 0.08)


def surface_flux(smoker: Smoker, pit_c: float, w: float, ts: float, wet: float) -> tuple[float, float]:
    """(heat in W/m2, water evaporated kg/m2s) at a surface at ts. Negative water = condensation."""
    ta, tk = pit_c + 273.15, ts + 273.15
    h_rad = smoker.emissivity * SIGMA * (ta * ta + tk * tk) * (ta + tk)
    film_k = (ta + tk) / 2
    h_m = smoker.h_conv / (P_ATM / (287.0 * film_k) * CP_AIR) * LEWIS
    pv = P_ATM * w / (0.622 + w)
    rho_s = p_sat(ts) / (461.5 * film_k)
    rho_a = pv / (461.5 * film_k)
    ev = h_m * (wet * rho_s - rho_a)
    if ev < 0:                                 # below the dew point wetness does not matter
        ev = min(0.0, h_m * (rho_s - rho_a))
    return (smoker.h_conv + h_rad) * (pit_c - ts), ev


def wet_surface_f(smoker: Smoker, pit_f: float, dew_f: float, wet: float = 1.0) -> float:
    """Temperature at which evaporation takes all the incoming heat (the surface's 'stall')."""
    w, pit = humidity_ratio(dew_f), f2c(pit_f)
    lo, hi = -5.0, pit
    for _ in range(50):
        m = (lo + hi) / 2
        q, ev = surface_flux(smoker, pit, w, m, wet)
        lo, hi = (m, hi) if q > latent_heat(m) * ev else (lo, m)
    return c2f((lo + hi) / 2)


@dataclass
class Smoke:
    """Result of a simulated cook (hours, deg F, fractions of the raw weight)."""
    t_h: np.ndarray
    core_f: np.ndarray
    surface_f: np.ndarray
    evaporated: np.ndarray
    dripped: np.ndarray
    pit_dew_f: np.ndarray
    reached: bool
    nodes_f: np.ndarray = field(repr=False, default=None)  # (time, shell), center first
    water_left: float = 0.0   # at the end, as a fraction of the raw weight
    heat_error: float = 0.0   # heat unaccounted for, as a fraction of the heat taken in

    @property
    def water_loss(self) -> float:
        return float(self.evaporated[-1] + self.dripped[-1])

    def core_at(self, hours):
        return np.interp(hours, self.t_h, self.core_f)

    def hours_to(self, temp_f: float) -> float | None:
        hit = np.nonzero(self.core_f >= temp_f)[0]
        if not len(hit):
            return None
        i = hit[0]
        if i == 0:
            return float(self.t_h[0])
        return float(np.interp(temp_f, self.core_f[i - 1:i + 1], self.t_h[i - 1:i + 1]))

    def rate_at(self, temp_f: float) -> float | None:
        """Heating rate of the center, deg F/h, averaged over the 5 F either side of temp_f."""
        a, b = self.hours_to(temp_f - 5), self.hours_to(temp_f + 5)
        return None if a is None or b is None else 10.0 / (b - a)

    def stall(self, recovery: float = 1.2) -> tuple[float, float] | None:
        """(core temperature, deg F/h) where the climb is slowest, if it later speeds up by at least
        ``recovery``. None if the center only ever slows down: easing toward the pit temperature
        is not a stall."""
        temps = np.arange(120.0, self.core_f[-1] - 5, 1.0)
        rates = [self.rate_at(t) for t in temps]
        best = None
        for i, v in enumerate(rates[:-1]):
            if max(rates[i + 1:]) >= recovery * v and (best is None or v < best[1]):
                best = (float(temps[i]), v)
        return best


def radius_m(weight_lb: float, meat: Meat = PORK) -> float:
    return meat.shape * (3 * weight_lb * LB / meat.rho / (4 * math.pi)) ** (1 / 3)


def simulate(weight_lb: float, pit_f: float | Sequence[tuple[float, float]], smoker: Smoker,
             *, pieces: int = 1, start_f: float = 40.0, stop_f: float = 203.0, room_dew_f: float = 50.0,
             meat: Meat = PORK, max_h: float = 40.0, n: int = 24, dt: float = 60.0) -> Smoke:
    """Cook an unwrapped shoulder of weight_lb until its center reaches stop_f.

    pit_f: constant, or (hour, deg F) points joined by straight lines.
    pieces: equal shoulders sharing the pit (they share its humidity).

    Numerics: shells that carry their own dry meat and shrink, stepped with a linearised implicit
    (backward Euler) scheme, water then heat. Water is conserved to rounding error, and the result
    varies smoothly with the parameters, which a fit needs.
    """
    if weight_lb <= 0 or pieces < 1:
        raise ValueError("weight and number of pieces must be positive")
    if np.max(np.asarray(pit_f, float)[..., -1] if np.ndim(pit_f) else pit_f) > MAX_PIT_F:
        raise ValueError(f"pit temperature above {MAX_PIT_F:g} F is outside what this model handles")
    pts = [(0.0, float(pit_f))] if np.ndim(pit_f) == 0 else [(float(a), float(b)) for a, b in pit_f]
    steps = int(math.ceil(max_h * 3600 / dt))
    pit = np.interp((np.arange(steps) + 1) * dt, [a * 3600 for a, _ in pts], [f2c(b) for _, b in pts])

    edge = radius_m(weight_lb, meat) * (1 - (1 - np.linspace(0, 1, n + 1)) ** 2)  # thin at the surface
    V0 = (edge[1:] ** 3 - edge[:-1] ** 3) / 3                  # per steradian
    solid = meat.rho * meat.lean * (1 - C_RAW)                 # dry lean per raw volume
    dry = V0 * solid
    X0 = C_RAW / (1 - C_RAW)
    m0 = meat.rho * V0.sum()
    to_pit = pieces * weight_lb * LB / m0                      # this model sphere -> everything in the pit
    w_room = humidity_ratio(room_dew_f)
    air = smoker.air_kg_h / 3600
    w_src = (smoker.fuel_water_kg_h + smoker.pan_water_kg_h) / 3600
    fixed_cap = V0 * meat.rho * ((1 - meat.lean) * FAT_CP + meat.lean * (1 - C_RAW) * SOLID_CP)
    wick = solid * meat.diff

    T, X = np.full(n, f2c(start_f)), np.full(n, X0)
    w, ts, evap, drip = w_room + w_src / air, f2c(start_f), 0.0, 0.0
    out = [(0.0, T, ts, evap, drip, w)]
    stop, reached = f2c(stop_f), False
    ab = np.zeros((3, n))

    def stored():
        return float(((fixed_cap + dry * X * CW) * T).sum())
    heat0, heat_in, heat_out = stored(), 0.0, 0.0

    for s in range(steps):
        V = V0 * (1 - meat.shrink * solid * (X0 - X) / 1000.0)
        r = np.cbrt(3 * np.concatenate(([0.0], np.cumsum(V))))
        rc = (r[1:] + r[:-1]) / 2
        A, d, As = r[1:-1] ** 2, np.diff(rc), r[-1] ** 2

        # --- surface temperature: pit heat = evaporation + conduction inward
        g = meat.k / (r[-1] - rc[-1])
        tn, wet = T[-1], wetness(X[-1])

        def balance(x):
            q, ev = surface_flux(smoker, pit[s], w, x, wet)
            return q - ev * latent_heat(x) - g * (x - tn)
        lo, hi = min(tn, 0.0) - 5.0, max(pit[s], tn) + 60.0
        for _ in range(60):
            f = balance(ts)
            slope = (balance(ts + 1e-3) - f) / 1e-3
            lo, hi = (ts, hi) if f > 0 else (lo, ts)
            new = ts - f / slope
            if not lo < new < hi:
                new = (lo + hi) / 2
            ts, move = new, abs(new - ts)
            if move < 1e-7:
                break
        q, ev = surface_flux(smoker, pit[s], w, ts, wet)
        resist = 1.0 / (1.0 / g + 1.0 / max(-slope - g, 1e-6))  # d(heat in)/d(T[-1]), negated

        # --- water
        held = held_water(T)
        squeeze = X / (1 + X) - held                           # swelling pressure / stiffness
        dsq = 1 / (1 + X) ** 2
        perm = meat.perm * (meat.perm_raw_ratio + (1 - meat.perm_raw_ratio) * _logistic(0.3 * (T - 60.0)))
        mob = (1000.0 * perm * stiffness(T) / water_viscosity(T)
               * np.minimum(X / X0, 1.0) ** meat.dry_exp)
        mob = (mob[1:] + mob[:-1]) / 2 * A / d
        dif = wick * A / d
        J0 = -mob * np.diff(squeeze) - dif * np.diff(X)        # outward
        a, b = mob * dsq[:-1] + dif, mob * dsq[1:] + dif       # J = J0 + a dX[i] - b dX[i+1]
        ev_out = max(ev, 0.0) * As
        # evaporation falls to nothing as the surface dries, whatever the step
        dev = ev_out / max(wet, 1e-9) * (1 - wet) / X[-1]
        for runs in ((True, False) if squeeze[-1] > 0 else (False,)):  # excess beads and runs off
            drip0, ddrip = (0.2 * squeeze[-1] * As, 0.2 * dsq[-1] * As) if runs else (0.0, 0.0)
            ab[:] = 0.0
            ab[1] = dry / dt
            ab[1, :-1] += a
            ab[1, 1:] += b
            ab[0, 1:] = -b
            ab[2, :-1] = -a
            ab[1, -1] += dev + ddrip
            rhs = np.concatenate(([0.0], J0)) - np.concatenate((J0, [ev_out + drip0]))
            dX = solve_banded((1, 1), ab, rhs, check_finite=False, overwrite_b=True)
            run_off = drip0 + ddrip * dX[-1]
            if run_off >= 0:                                   # else it dried within the step
                break
        ev_out += dev * dX[-1]
        J = J0 + a * dX[:-1] - b * dX[1:]
        X = np.maximum(X + dX, 1e-4)

        # --- heat: conduction, and water arriving at its neighbour's temperature
        cap = (fixed_cap + dry * X * CW) / dt
        G = meat.k * A / d
        up, down = np.maximum(J, 0.0) * CW, np.maximum(-J, 0.0) * CW
        ab[:] = 0.0
        ab[1] = cap
        ab[1, :-1] += G + down
        ab[1, 1:] += G + up
        ab[0, 1:] = -(G + down)
        ab[2, :-1] = -(G + up)
        rhs = cap * T
        ab[1, -1] += resist * As
        rhs[-1] += As * (g * (ts - tn) + resist * tn)
        T = solve_banded((1, 1), ab, rhs, check_finite=False, overwrite_b=True)

        # --- heat ledger, kept apart from the solve so it can catch the solve being wrong
        steam = ev_out if ev > 0 else ev * As
        heat_in += q * As * dt
        heat_out += (steam * latent_heat(ts) + (ev_out + run_off) * CW * T[-1]) * dt

        # --- pit air
        w = (w + dt / smoker.air_hold_kg * (w_src + steam * to_pit + air * w_room)) / (1 + dt * air / smoker.air_hold_kg)
        evap += ev_out * dt
        drip += run_off * dt
        out.append(((s + 1) * dt, T, ts, evap, drip, w))
        if T[0] >= stop:
            reached = True
            break

    t, nodes, surf, e, dr, hum = zip(*out)
    nodes = c2f(np.array(nodes))
    return Smoke(np.array(t) / 3600, nodes[:, 0], c2f(np.array(surf)), np.array(e) / m0, np.array(dr) / m0,
                 np.array([dew_point_f(v) for v in hum]), reached, nodes, float((dry * X).sum() / m0),
                 (heat_in - heat_out - (stored() - heat0)) / heat_in)


# --- correcting the model with probe readings during the cook

# 1 sd of log(size), log(permeability), log(h_conv), log(emissivity): how much one shoulder or
# cooker differs from the average. Judgement: there are too few logged cooks to estimate them.
PRIOR_SD = np.array([0.07, 0.5, 0.25, 0.2])
PIT_SD_F = 12.0          # pit reading vs the air at the meat, when nobody has checked the grate
# Model error in the finish time, 1 sd: hours + share of the time still to go. Set with
# ``shoulder_check --window``.
STRUCT_SD_H = (0.5, 0.15)


@dataclass
class Forecast:
    """Hours since the meat went on at which the center reaches the target; None = not within max_h."""
    median_h: float | None
    early_h: float | None      # 10th percentile
    late_h: float | None       # 90th percentile
    cook: Smoke = field(repr=False)
    meat: Meat = PORK
    smoker: Smoker | None = None


def forecast(weight_lb: float, pit_f, smoker: Smoker, readings: Sequence[tuple[float, float]] = (), *,
             target_f: float = 203.0, meat: Meat = PORK, reading_sd_f: float = 4.0,
             pit_sd_f: float = PIT_SD_F, samples: int = 40,
             max_h: float = 40.0, **cook) -> Forecast:
    """When will it be done, given core readings (hour, deg F) so far?

    Adjusts the meat's size and permeability, the pit's convection and emissivity, and a constant
    pit-temperature error (pit_sd_f, 1 sd; about 4 with a probe at the grate) toward the readings,
    as far as the priors allow. The window adds STRUCT_SD_H for what the model gets wrong. reading_sd_f covers probe placement and model error as well as noise.
    Readings closer than an hour apart share one hour's weight, because the model's errors drift
    slowly: a probe logging every minute is not 60 times the evidence.
    """
    prior = np.append(PRIOR_SD, pit_sd_f)
    pit = [(0.0, float(pit_f))] if np.ndim(pit_f) == 0 else pit_f
    obs = np.array(sorted(readings), float).reshape(-1, 2)
    hours = np.floor(obs[:, 0])
    sd = reading_sd_f * np.sqrt(np.array([(hours == h).sum() for h in hours], float))

    def tuned(z):
        f = np.exp(PRIOR_SD * z[:4])
        return (replace(meat, shape=meat.shape * float(f[0]), perm=meat.perm * float(f[1])),
                replace(smoker, h_conv=smoker.h_conv * float(f[2]),
                        emissivity=min(smoker.emissivity * float(f[3]), 1.0)))

    def run(z, stop_f, until):
        m, s = tuned(z)
        shifted = [(h, min(f + prior[4] * z[4], MAX_PIT_F)) for h, f in pit]
        return simulate(weight_lb, shifted, s, meat=m, stop_f=stop_f, max_h=until, **cook)

    def resid(z):
        if not len(obs):
            return np.asarray(z, float)
        r = run(z, 1000.0, max(obs[-1, 0], 0.1))
        return np.concatenate(((r.core_at(obs[:, 0]) - obs[:, 1]) / sd, z))

    def jac(z):
        r0 = resid(z)
        return np.column_stack([(resid(z + 0.05 * e) - r0) / 0.05 for e in np.eye(5)])

    z, cov = np.zeros(5), np.eye(5)
    if len(obs):
        sol = least_squares(resid, z, jac=jac, xtol=1e-3, ftol=1e-3, max_nfev=15)
        z, cov = sol.x, np.linalg.inv(sol.jac.T @ sol.jac)
    rng = np.random.default_rng(7)
    draws = rng.multivariate_normal(z, cov, samples)
    ends = [run(d, target_f, max_h).hours_to(target_f) for d in draws]
    ends = np.array([np.inf if e is None else e for e in ends])
    now = float(obs[-1, 0]) if len(obs) else 0.0
    sd_h = STRUCT_SD_H[0] + STRUCT_SD_H[1] * np.maximum(ends - now, 0.0)
    ok = np.isfinite(ends)
    ends[ok] = np.maximum(ends[ok] + sd_h[ok] * rng.standard_normal(samples)[ok], now)
    best = run(z, target_f, max_h)

    def hour(v):
        return float(v) if np.isfinite(v) else None
    m, s = tuned(z)
    lo, hi = np.percentile(ends, [10, 90], method="nearest")
    return Forecast(best.hours_to(target_f), hour(lo), hour(hi), best, m, s)
