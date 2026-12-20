"""EXPERIMENTAL: coupled heat + water model of a smoked pork shoulder. Not used by the app.

``physics.py`` (prime rib) is linear heat conduction. For most of a shoulder cook the heat arriving
at the surface goes into evaporating water, so this model follows the water too:

* Proteins set at a rate that climbs steeply with temperature (about 1 h at 67 C / 153 F). Set meat
  holds less water (``held_water``) and squeezes out the rest.
* Freed juice reaches the surface two ways: slowly through the meat (Darcy flow), and along the seams
  between muscles, which wets patches of the surface. While that lasts the center stalls; when it
  runs out the center climbs again.
* Bark: where the outside dries, its pores open. Water then evaporates below the surface and has to
  diffuse out through the bark, which also conducts heat poorly and seals up as it sets.
* Wrapping in foil cuts the heat and vapour exchange.
* Shrinkage as water leaves, and pit humidity from a water balance on the pit air.
* Elevation: thinner air boils water cooler, lets vapour diffuse faster and carries less heat.

At 225-250 F the center slows to a crawl near 155-165 F and then speeds up again, as real shoulders do.
At 275 F a real shoulder stalled too, and the model only slows down. It is calibrated on few cooks, none on a kamado. See docs/STALL.md.

Limits: one spherical piece per model (several equal pieces may share the pit), no bone or fat
cap, no spritzing, pit up to 350 F, elevation up to 10,000 ft. Not a food-safety tool.

Internal units are SI / deg C; the public functions take and return deg F and pounds.
"""
from __future__ import annotations

import math
import warnings
from dataclasses import dataclass, field, replace
from typing import Sequence

import numpy as np
from scipy.linalg import solve_banded
from scipy.optimize import least_squares

LB = 0.45359237
P_ATM = 101325.0         # Pa at sea level, where the Smoker values below apply
MAX_ELEVATION_FT = 10000.0
MAX_PIT_F = 350.0        # hotter than this the fixed time step loses track of the heat
CW = 4180.0              # J/kg K, water
CP_AIR = 1010.0
SIGMA = 5.670e-8
LEWIS = 0.85 ** (-2 / 3)  # heat/mass transfer analogy, water vapour in air
BARK_X = 0.6             # kg water per kg dry lean below which meat counts as bark (jerky: ~0.3-0.4)
C_RAW = 0.75             # water fraction of raw lean
FAT_CP, SOLID_CP = 2000.0, 1600.0


@dataclass(frozen=True)
class Smoker:
    """What the physics needs to know about a cooker. Values are engineering estimates, not
    measurements; h_conv and emissivity for the bullet and pellet smokers
    are calibrated by ``shoulder_check --fit``. Still air gives about 5 W/m2K
    (natural convection, 1.32 (dT/L)^0.25, for a shoulder 45 C cooler than the pit)."""
    id: str
    name: str
    air_kg_h: float             # fresh air drawn through the pit
    h_conv: float               # convection coefficient at the meat, W/m2K
    fuel_water_kg_h: float      # water made by burning the fuel
    pan_water_kg_h: float = 0.0  # evaporation from a water pan
    emissivity: float = 0.9     # effective, meat to walls
    air_hold_kg: float = 0.12   # air in the pit


def pressure_pa(elevation_ft: float) -> float:
    """Air pressure at elevation_ft in the standard atmosphere. Weather moves it by 1-2%."""
    if not -1500.0 <= elevation_ft <= MAX_ELEVATION_FT:
        raise ValueError(f"elevation must be between -1500 and {MAX_ELEVATION_FT:,.0f} ft")
    return P_ATM * (1 - 2.25577e-5 * elevation_ft * 0.3048) ** 5.25588


def thinner_air(smoker: Smoker, p: float) -> Smoker:
    """The same cooker at air pressure p. Its values are for sea level. Convection, natural or a
    laminar breeze, goes as the air density to the power 0.5 (h ~ Gr^1/4 or Re^1/2). Vents and fans
    move about the same volume, so the mass of air through the pit and in it goes as the density.
    Radiation and the fuel's water do not change."""
    r = p / P_ATM
    return replace(smoker, h_conv=smoker.h_conv * r ** 0.5, air_kg_h=smoker.air_kg_h * r,
                   air_hold_kg=smoker.air_hold_kg * r)


SMOKERS = {s.id: s for s in (
    Smoker("kamado", "Kamado", air_kg_h=4.0, h_conv=5.0, fuel_water_kg_h=0.03),
    Smoker("bullet", "Bullet / water smoker", air_kg_h=10.0, h_conv=5.4, fuel_water_kg_h=0.08,
           pan_water_kg_h=0.4, emissivity=0.92),
    Smoker("kettle", "Kettle", air_kg_h=10.0, h_conv=5.0, fuel_water_kg_h=0.08),
    Smoker("pellet", "Pellet", air_kg_h=20.0, h_conv=7.4, fuel_water_kg_h=0.25, emissivity=0.58),
    Smoker("offset", "Offset", air_kg_h=60.0, h_conv=10.0, fuel_water_kg_h=1.0, air_hold_kg=0.3),
    Smoker("electric", "Electric cabinet", air_kg_h=2.0, h_conv=5.0, fuel_water_kg_h=0.02),
)}


@dataclass(frozen=True)
class Meat:
    """Pork shoulder properties. The ones marked * are calibrated together by ``shoulder_check --fit``
    and rounded. The cooks pin down their combined effect, not each one by itself."""
    k: float = 0.45              # conductivity of moist meat, W/mK
    k_bark: float = 0.155        # * conductivity once dried out
    rho: float = 1050.0
    lean: float = 0.85           # lean share of the raw weight (the rest is fat)
    shape: float = 0.90          # 3 x volume / area vs a sphere of the same weight (8 x 7 x 4.5 in block: ~0.8)
    shrink: float = 0.81         # * share of the lost water's volume that closes up
    set_c: float = 67.0          # * deg C at which proteins set with a time constant of 1 h
    set_z: float = 2.5           # * deg C for that to go e times faster
    perm: float = 5.4e-17        # * permeability of set meat to liquid, m2
    perm_raw_ratio: float = 0.29 # * raw / set permeability
    dry_exp: float = 2.9         # * Corey exponent: flow falls as (water left / raw water) ** this
    diff: float = 2.2e-10        # * ordinary moisture diffusion, m2/s
    weep: float = 0.11           # * share per hour of the freed juice that runs out along seams
    film: float = 0.05           # * juice on the surface that wets half of it, kg/m2
    keep: float = 0.75           # * share of that juice that stays on the meat long enough to wet it
    bark_x: float = 0.85         # * kg water per kg dry lean below which pores open to vapour (raw: 3)
    bark_pores: float = 0.092    # * vapour diffusivity in fully dry bark / in open air
    seal: float = 0.70           # * how fast bark seals at 80 C, 1/h
    aw: float = 0.084            # * moisture (per dry lean) at which the surface is half as wet as water


PORK = Meat()


@dataclass(frozen=True)
class Wrap:
    """heat and vapor: share of the bare meat's heat and vapour exchange that gets through."""
    heat: float
    vapor: float


WRAPS = {"foil": Wrap(0.47, 0.012)}   # calibrated on two cooks; a little steam leaks out
BARE = Wrap(1.0, 1.0)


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


def held(T, cooked):
    """Water fraction held when only a share ``cooked`` of the protein has set so far."""
    return C_RAW - cooked * (C_RAW - held_water(T))


def stiffness(cooked):
    """Elastic modulus, Pa: the squeeze. 12 kPa raw to 83 kPa cooked (Tornberg 2005)."""
    return 12e3 + 71e3 * cooked


def water_viscosity(T):
    return 2.414e-5 * 10 ** (247.8 / (T + 133.15))


def latent_heat(T):
    return (2501.0 - 2.36 * T) * 1e3


def p_sat(T):
    return 610.94 * math.exp(17.625 * T / (T + 243.04))


def boiling_f(elevation_ft: float = 0.0) -> float:
    """Where water boils at elevation_ft, by this model's vapour pressure formula (210.7 F at sea
    level, about 1 F under the true value). Juicy meat cannot get much hotter than this."""
    g = math.log(pressure_pa(elevation_ft) / 610.94)
    return c2f(243.04 * g / (17.625 - g))


def humidity_ratio(dew_f: float, p_air: float = P_ATM) -> float:
    p = p_sat(f2c(dew_f))
    return 0.622 * p / (p_air - p)


def dew_point_f(w: float, p_air: float = P_ATM) -> float:
    g = math.log(max(p_air * w / (0.622 + w), 1.0) / 610.94)
    return c2f(243.04 * g / (17.625 - g))


def wetness(x, aw=0.08):
    """Water activity of drying meat with x water per dry lean: 1 when wet, 0 when bone dry."""
    return x / (x + aw)


def surface_flux(smoker: Smoker, pit_c: float, w: float, ts: float, wet: float,
                 p_air: float = P_ATM) -> tuple[float, float]:
    """(heat in W/m2, water evaporated kg/m2s) at a surface at ts. Negative water = condensation.
    smoker is already at air pressure p_air (see thinner_air)."""
    ta, tk = pit_c + 273.15, ts + 273.15
    h_rad = smoker.emissivity * SIGMA * (ta * ta + tk * tk) * (ta + tk)
    film_k = (ta + tk) / 2
    h_m = smoker.h_conv / (p_air / (287.0 * film_k) * CP_AIR) * LEWIS
    pv = p_air * w / (0.622 + w)
    rho_s = p_sat(ts) / (461.5 * film_k)
    rho_a = pv / (461.5 * film_k)
    ev = h_m * (wet * rho_s - rho_a)
    if ev < 0:                                 # below the dew point wetness does not matter
        ev = min(0.0, h_m * (rho_s - rho_a))
    return (smoker.h_conv + h_rad) * (pit_c - ts), ev


def wet_surface_f(smoker: Smoker, pit_f: float, dew_f: float, wet: float = 1.0, elevation_ft: float = 0.0) -> float:
    """Temperature at which evaporation takes all the incoming heat (the surface's 'stall')."""
    p_air = pressure_pa(elevation_ft)
    smoker = thinner_air(smoker, p_air)
    w, pit = humidity_ratio(dew_f, p_air), f2c(pit_f)
    lo, hi = -5.0, pit
    for _ in range(50):
        m = (lo + hi) / 2
        q, ev = surface_flux(smoker, pit, w, m, wet, p_air)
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
    bark_in: np.ndarray = field(repr=False, default=None)  # depth of meat drier than BARK_X, inches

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

    def at_depth(self, share: float) -> np.ndarray:
        """Temperature of a probe ``share`` of the way from the center (0) to the surface (1)."""
        n = self.nodes_f.shape[1]
        edge = 1 - (1 - np.linspace(0, 1, n + 1)) ** 2
        mid = (edge[1:] + edge[:-1]) / 2
        i = int(np.clip(np.searchsorted(mid, share), 1, n - 1))
        u = np.clip((share - mid[i - 1]) / (mid[i] - mid[i - 1]), 0.0, 1.0)
        return self.nodes_f[:, i - 1] * (1 - u) + self.nodes_f[:, i] * u

    def rate_at(self, temp_f: float) -> float | None:
        """Heating rate of the center, deg F/h, averaged over the 5 F either side of temp_f: from the
        last time it was at or below temp_f - 5 to the first time it reached temp_f + 5. None if it never
        reached temp_f + 5, or was never at or below temp_f - 5 before that (the meat started hotter)."""
        lo, hi = temp_f - 5, temp_f + 5
        up = np.nonzero(self.core_f >= hi)[0]
        if not len(up):
            return None
        below = np.nonzero(self.core_f[:up[0]] <= lo)[0]
        if not len(below):
            return None
        # a center that starts warm first dips as the surface cools, so take its last climb past lo
        i = below[-1]
        a = float(np.interp(lo, self.core_f[i:i + 2], self.t_h[i:i + 2]))
        return 10.0 / (self.hours_to(hi) - a)

    def stall(self, recovery: float = 1.2) -> tuple[float, float] | None:
        """(core temperature, deg F/h) where the climb is slowest, if it later speeds up by at least
        ``recovery``. None if the center only ever slows down: easing toward the pit temperature
        is not a stall. Searched from 120 F; temperatures without a rate (see rate_at) are skipped."""
        temps = np.arange(120.0, self.core_f[-1] - 5, 1.0)
        found = [(float(t), v) for t in temps if (v := self.rate_at(t)) is not None]
        best = None
        for i, (t, v) in enumerate(found[:-1]):
            if max(r for _, r in found[i + 1:]) >= recovery * v and (best is None or v < best[1]):
                best = (t, v)
        return best


def radius_m(weight_lb: float, meat: Meat = PORK) -> float:
    return meat.shape * (3 * weight_lb * LB / meat.rho / (4 * math.pi)) ** (1 / 3)


def _cell(T, X, meat: Meat, cooked, seal, p_air: float = P_ATM):
    """Properties of meat at temperature(s) T and moisture X, stacked: what the fluxes need."""
    moist = X / (X + 0.25)                                     # 0 bone dry, 0.92 raw
    k = meat.k_bark + (meat.k - meat.k_bark) * np.minimum(moist / 0.9, 1.0)
    squeeze = X / (1 + X) - held(T, cooked)                    # swelling pressure / stiffness
    mob = (1000.0 * meat.perm * (meat.perm_raw_ratio + (1 - meat.perm_raw_ratio) * cooked) * stiffness(cooked)
           / water_viscosity(T) * np.minimum(X * (1 - C_RAW) / C_RAW, 1.0) ** meat.dry_exp)
    ps = 610.94 * np.exp(17.625 * T / (T + 243.04))
    pv = wetness(X, meat.aw) * ps
    tk = T + 273.15
    # vapour drifts as well as diffuses once it is a large share of the gas (Stefan flow);
    # diffusion through a gas goes as 1 / pressure
    open_ = np.maximum(1 - X / meat.bark_x, 0.0) ** 1.5
    dv = (meat.bark_pores * 2.1e-5 * (tk / 273.15) ** 1.8 * (P_ATM / p_air) * open_
          / np.maximum(1 - pv / p_air, 0.05))
    dv = dv / (1 + seal)
    return np.stack((T, X, k, squeeze, mob, pv / (461.5 * tk), dv))


def _face(a, b, d, wick):
    """(liquid, vapour, heat) flowing outward per m2 from cells a to cells b, a distance d apart."""
    liquid = ((a[4] + b[4]) / 2 * (a[3] - b[3]) + wick * (a[1] - b[1])) / d
    vapour = (a[6] + b[6]) / 2 * (a[5] - b[5]) / d
    heat = (2 * a[2] * b[2] / (a[2] + b[2]) * (a[0] - b[0]) / d
            + CW * (np.maximum(liquid, 0.0) * a[0] + np.minimum(liquid, 0.0) * b[0])
            + vapour * (2.501e6 + 1820.0 * (a[0] + b[0]) / 2))
    return liquid + vapour, heat


def simulate(weight_lb: float, pit_f: float | Sequence[tuple[float, float]], smoker: Smoker,
             *, pieces: int = 1, start_f: float = 40.0, stop_f: float = 203.0, room_dew_f: float = 50.0,
             wrap: tuple[float, str | Wrap] | None = None, meat: Meat = PORK, max_h: float = 40.0, n: int = 24,
             dt: float = 300.0, elevation_ft: float = 0.0) -> Smoke:
    """Cook a shoulder of weight_lb until its center reaches stop_f.

    pit_f: constant, or (hour, deg F) points joined by straight lines, hours in order (a repeated
    hour is a step). 0 to MAX_PIT_F deg F.
    pieces: equal shoulders sharing the pit (they share its humidity).
    wrap: (hour, a name in WRAPS such as "foil", or a Wrap), or None for an unwrapped cook.
    elevation_ft: where the cook is. smoker holds sea-level values; thinner_air adjusts them.
    Nothing boils inside the meat in this model, so the center can climb past boiling_f(elevation_ft).
    That only happens up high (at sea level boiling is above any target) and is untested.

    Numerics: shells that carry their own dry meat and shrink, 0.1-0.2 mm thick at the surface so the bark
    is resolved. Temperature and water are solved together (backward Euler, Newton), so evaporation
    inside the bark cannot get out of step with the heat that drives it. Water and heat are conserved
    to the Newton tolerance, and the result varies smoothly with the parameters, which a fit needs.
    """
    if weight_lb <= 0 or pieces < 1:
        raise ValueError("weight and number of pieces must be positive")
    pts = [(0.0, float(pit_f))] if np.ndim(pit_f) == 0 else [(float(a), float(b)) for a, b in pit_f]
    if not pts:
        raise ValueError("the pit schedule is empty")
    if max(b for _, b in pts) > MAX_PIT_F:
        raise ValueError(f"pit temperature above {MAX_PIT_F:g} F is outside what this model handles")
    if min(b for _, b in pts) < 0:
        raise ValueError("pit temperature below 0 F")
    if any(h1 < h0 for (h0, _), (h1, _) in zip(pts, pts[1:])):
        raise ValueError("pit schedule hours must be in order")
    if wrap and isinstance(wrap[1], str) and wrap[1] not in WRAPS:
        raise ValueError(f"unknown wrap {wrap[1]!r}; known: {', '.join(WRAPS)}")
    steps = int(math.ceil(max_h * 3600 / dt))
    pit = np.interp((np.arange(steps) + 1) * dt, [a * 3600 for a, _ in pts], [f2c(b) for _, b in pts])
    wrap_s, wrapped = (wrap[0] * 3600, WRAPS.get(wrap[1], wrap[1])) if wrap else (math.inf, BARE)
    p_air = pressure_pa(elevation_ft)
    smoker = thinner_air(smoker, p_air)

    edge = radius_m(weight_lb, meat) * (1 - (1 - np.linspace(0, 1, n + 1)) ** 2)  # thin at the surface
    V0 = (edge[1:] ** 3 - edge[:-1] ** 3) / 3                  # per steradian
    solid = meat.rho * meat.lean * (1 - C_RAW)                 # dry lean per raw volume
    dry = V0 * solid
    X0 = C_RAW / (1 - C_RAW)
    m0 = meat.rho * V0.sum()
    to_pit = pieces * weight_lb * LB / m0                      # this model sphere -> everything in the pit
    w_room = humidity_ratio(room_dew_f, p_air)
    air = smoker.air_kg_h / 3600
    w_src = (smoker.fuel_water_kg_h + smoker.pan_water_kg_h) / 3600
    fixed_cap = V0 * meat.rho * ((1 - meat.lean) * FAT_CP + meat.lean * (1 - C_RAW) * SOLID_CP)
    wick = solid * meat.diff

    T, X = np.full(n, f2c(start_f)), np.full(n, X0)
    w, evap, drip = w_room + w_src / air, 0.0, 0.0
    out = [(0.0, T, evap, drip, w, 0.0)]
    stop, reached = f2c(stop_f), False
    eT, eX = 1e-4, 1e-6
    cooked, seal = np.zeros(n), np.zeros(n)                    # share of protein set; how sealed the bark is
    film = film_heat = 0.0                                     # juice on the surface, kg/m2
    As = edge[-1] ** 2                                         # skin area per steradian
    ab = np.zeros((7, 2 * n))                                  # unknowns T0 X0 T1 X1 ..., 3 bands each side

    def stored(T, X):
        return (fixed_cap + dry * X * CW) * T
    heat0, heat_in = float(stored(T, X).sum()), 0.0
    heat_out = 0.0

    def skin(t, x, p, w, cover, film):
        """Per m2 of surface: (steam from the meat itself, drip, heat leaving, pit heat in, all steam,
        film left at the end of the step, dew)."""
        q, ev = surface_flux(smoker, p, w, t, wetness(x, meat.aw), p_air)
        # (near boiling the steam blows itself off a bare surface; through a wrap it only seeps)
        if cover is BARE:
            ev /= max(1 - wetness(x, meat.aw) * p_sat(t) / p_air, 0.05)
        q, ev = q * cover.heat, max(ev, 0.0) * cover.vapor
        # patches wet with juice evaporate like open water, the rest through the bark
        wet_ev = surface_flux(smoker, p, w, t, 1.0, p_air)[1] * cover.vapor
        if cover is BARE:
            wet_ev /= max(1 - p_sat(t) / p_air, 0.05)
        dew, wet_ev = min(wet_ev, 0.0), max(wet_ev, 0.0)       # dew warms cold meat, then runs off
        b = meat.film - film + dt * wet_ev                     # film at the end of the step, solved exactly
        left = (math.sqrt(b * b + 4 * film * meat.film) - b) / 2
        patch = left / (left + meat.film)
        ev = ev * (1 - patch) + wet_ev * patch
        # Water at the surface beyond what the meat can hold runs off, kg/m2/s per unit of excess
        # water fraction. The 0.2 is a guess, not calibrated or fitted: no logged cook measures the
        # drip from the surface cell alone. Seam flow (meat.weep) is fitted; this term is not.
        off = 0.2 * max(x / (1 + x) - held(t, cooked[-1]), 0.0)
        heat = (ev + dew) * (2.501e6 + 1820.0 * t) + (off - dew) * CW * t - q + CW * left * t / dt
        return ev - wet_ev * patch, off, heat, q, ev, left, dew

    for s in range(steps):
        cover = wrapped if (s + 1) * dt > wrap_s else BARE
        V = V0 * (1 - meat.shrink * solid * (X0 - X) / 1000.0)
        r = np.cbrt(3 * np.concatenate(([0.0], np.cumsum(V))))
        A, d = r[1:-1] ** 2, np.diff((r[1:] + r[:-1]) / 2)
        film *= As / r[-1] ** 2                                # shrinking skin, same juice
        As = r[-1] ** 2
        cooked = 1 - (1 - cooked) * np.exp(-dt / 3600 * np.exp(np.minimum((T - meat.set_c) / meat.set_z, 20.0)))
        # juice set free runs out along the seams to the surface, part of it straight off the meat
        hw = held(T, cooked)
        loose = (1 - math.exp(-meat.weep * dt / 3600)) * np.maximum(X - hw / (1 - hw), 0.0)
        X = X - loose
        h_old, x_old = stored(T, X), X
        seep = dry * loose                                     # kg per steradian, from each shell
        lost = (1 - meat.keep) * seep.sum()
        shed = lost * CW * T[-1]
        film_heat += float((seep * CW * T).sum()) - shed
        film += (seep.sum() - lost) / As
        for _ in range(12):
            c = _cell(np.stack((T, T + eT, T)), np.stack((X, X, X + eX)), meat, cooked, seal, p_air)
            base, dT, dX = c[:, 0], c[:, 1], c[:, 2]
            # each face: as is, then nudging T and X on its inner and outer side
            L = np.stack((base, dT, dX, base, base), 1)[..., :-1]
            R = np.stack((base, base, base, dT, dX), 1)[..., 1:]
            J, Q = _face(L, R, d, wick)
            J, Q = J * A, Q * A
            s0, sT, sX = (skin(*tx, pit[s], w, cover, film) for tx in
                          ((T[-1], X[-1]), (T[-1] + eT, X[-1]), (T[-1], X[-1] + eX)))
            rw, rh = dry * (X - x_old) / dt, (stored(T, X) - h_old) / dt
            rw[:-1] += J[0]; rw[1:] -= J[0]; rh[:-1] += Q[0]; rh[1:] -= Q[0]
            rw[-1] += (s0[0] + s0[1]) * As
            rh[-1] += s0[2] * As - film_heat / dt
            g = np.stack(((Q[1] - Q[0]) / eT, (Q[2] - Q[0]) / eX, (J[1] - J[0]) / eT, (J[2] - J[0]) / eX,
                          (Q[3] - Q[0]) / eT, (Q[4] - Q[0]) / eX, (J[3] - J[0]) / eT, (J[4] - J[0]) / eX))
            hT, hX = (fixed_cap + dry * X * CW) / dt, dry * CW * T / dt     # heat eq. wrt own T, X
            wT, wX = np.zeros(n), dry / dt
            for acc, i, j in ((hT, 0, 4), (hX, 1, 5), (wT, 2, 6), (wX, 3, 7)):
                acc[:-1] += g[i]
                acc[1:] -= g[j]
            hT[-1] += (sT[2] - s0[2]) / eT * As
            hX[-1] += (sX[2] - s0[2]) / eX * As
            wT[-1] += (sT[0] + sT[1] - s0[0] - s0[1]) / eT * As
            wX[-1] += (sX[0] + sX[1] - s0[0] - s0[1]) / eX * As
            # banded storage: ab[3 + row - col, col]; heat rows even, water rows odd
            ab[3, 0::2], ab[2, 1::2], ab[4, 0::2], ab[3, 1::2] = hT, hX, wT, wX
            ab[1, 2::2], ab[0, 3::2], ab[2, 2::2], ab[1, 3::2] = g[4], g[5], g[6], g[7]
            ab[5, 0:-2:2], ab[4, 1:-2:2], ab[6, 0:-2:2], ab[5, 1:-2:2] = -g[0], -g[1], -g[2], -g[3]
            rhs = np.empty(2 * n)
            rhs[0::2], rhs[1::2] = -rh, -rw
            step = solve_banded((3, 3), ab, rhs, check_finite=False, overwrite_b=True)
            stepT, stepX = np.clip(step[0::2], -15.0, 15.0), step[1::2]
            T, X = T + stepT, np.maximum(X + stepX, 0.2 * X)
            if np.abs(stepT).max() < 1e-4 and np.abs(stepX).max() < 1e-5:
                break
        seal = seal + dt / 3600 * meat.seal * np.maximum(1 - X / meat.bark_x, 0) * np.exp(0.07 * (T - 80.0))
        _, off, _, q, steam, film, dew = skin(T[-1], X[-1], pit[s], w, cover, film)
        spill = max(film - 3 * meat.film, 0.0) * (1 - math.exp(-dt / 600))   # a thick film drips
        film -= spill
        film_heat = film * As * CW * T[-1]
        into_air = steam + dew                                 # dew forming on cold meat dries the air
        # --- heat ledger, kept apart from the solve so it can catch the solve being wrong
        heat_in += q * As * dt
        heat_out += (into_air * (2.501e6 + 1820.0 * T[-1]) + (off - dew) * CW * T[-1]) * As * dt
        heat_out += spill * As * CW * T[-1] + shed
        # --- pit air
        w = ((w + dt / smoker.air_hold_kg * (w_src + into_air * As * to_pit + air * w_room))
             / (1 + dt * air / smoker.air_hold_kg))
        evap += steam * As * dt
        drip += off * As * dt + spill * As + lost
        out.append(((s + 1) * dt, T, evap, drip, w, float((np.diff(r) * (X < BARK_X)).sum())))
        if T[0] >= stop:
            reached = True
            break

    t, nodes, e, dr, hum, bark = zip(*out)
    nodes = c2f(np.array(nodes))
    return Smoke(np.array(t) / 3600, nodes[:, 0], nodes[:, -1], np.array(e) / m0, np.array(dr) / m0,
                 np.array([dew_point_f(v, p_air) for v in hum]), reached, nodes, float(((dry * X).sum() + film * As) / m0),
                 (heat_in - heat_out - (float(stored(T, X).sum()) + film_heat - heat0)) / heat_in, np.array(bark) / 0.0254)


# --- correcting the model with probe readings during the cook

# 1 sd of log(size), log(juice flow), log(h_conv), log(emissivity): how much one shoulder or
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
             max_h: float = 40.0, elevation_ft: float = 0.0, **cook) -> Forecast:
    """When will it be done, given core readings (hour, deg F) so far?

    Adjusts the meat's size and how fast its juice flows, the pit's convection and emissivity, and a constant
    pit-temperature error (pit_sd_f, 1 sd; about 4 with a probe at the grate) toward the readings,
    as far as the priors allow. The window adds STRUCT_SD_H for what the model gets wrong. reading_sd_f covers
    probe placement and model error as well as noise.
    Readings in the same clock hour since the meat went on (0-1 h, 1-2 h, ...) share one hour's
    weight, because the model's errors drift slowly: a probe logging every minute is not 60 times
    the evidence. Readings at 0.9 h and 1.1 h fall in different hours and count separately.

    None of the three times is earlier than the last reading, so a cook that the model puts past
    target_f already reads as done at the last reading.
    elevation_ft: where the cook is; the smoker returned in the Forecast still holds sea-level values.
    Warns if target_f is at or above the boiling point there, which the model has not been tested to.
    """
    if target_f >= boiling_f(elevation_ft):
        warnings.warn(f"target {target_f:g} F is at or above where water boils at {elevation_ft:,.0f} ft "
                      f"({boiling_f(elevation_ft):.0f} F in this model); the forecast is untested there",
                      stacklevel=2)
    prior = np.append(PRIOR_SD, pit_sd_f)
    pit = [(0.0, float(pit_f))] if np.ndim(pit_f) == 0 else pit_f
    obs = np.array(sorted(readings), float).reshape(-1, 2)
    hours = np.floor(obs[:, 0])
    sd = reading_sd_f * np.sqrt(np.array([(hours == h).sum() for h in hours], float))

    def tuned(z):
        f = np.exp(PRIOR_SD * z[:4])
        return (replace(meat, shape=meat.shape * float(f[0]), perm=meat.perm * float(f[1]), weep=meat.weep * float(f[1])),
                replace(smoker, h_conv=smoker.h_conv * float(f[2]),
                        emissivity=min(smoker.emissivity * float(f[3]), 1.0)))

    def run(z, stop_f, until):
        m, s = tuned(z)
        shifted = [(h, min(f + prior[4] * z[4], MAX_PIT_F)) for h, f in pit]
        return simulate(weight_lb, shifted, s, meat=m, stop_f=stop_f, max_h=until, elevation_ft=elevation_ft, **cook)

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
    median = best.hours_to(target_f)
    if median is not None:
        median = max(median, now)      # the window is clamped the same way above
    return Forecast(median, hour(lo), hour(hi), best, m, s)
