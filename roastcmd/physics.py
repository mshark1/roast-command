"""Heat-conduction model for a bone-in rib roast.

The roast is treated as a long cylinder (1D radial conduction) with:

* an effective radius derived from the tape girth *and* the weight/length (a flattened
  cross-section heats faster than its girth suggests: we use the "2 x area / perimeter"
  radius, clamped to a sane band around girth/2pi),
* a fitted shape factor (bones on one side shield it; non-circular section),
* a finite-length end correction (end faces speed up heating of short roasts),
* a combined convective + radiative surface coefficient ``h`` driven by a time-varying
  oven air temperature, minus an effective evaporative surface flux that decays as the
  surface dries.

Numerics: finite-volume radial grid, then an *exact modal exponential integrator* for the
resulting linear ODE system ``C dT/dt = K T + b(t)`` (generalized symmetric eigen-
decomposition). For a piecewise-constant oven temperature per step this is exact, hence
unconditionally stable at any timestep (minute steps are fine) and faster than stepping a
Crank-Nicolson solver. A Crank-Nicolson stepper is kept (``simulate_cn``) as an
independent reference used by the tests.

Internal units are SI / deg C. Convert at the edges with ``f2c`` / ``c2f``.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

import numpy as np
from scipy.linalg import eigh, solve_banded
from scipy.signal import lfilter

from .models import Roast
from .profiles import CUTS

# Beef (lean, raw) properties
K_BEEF = 0.45          # W/m K
RHO_BEEF = 1050.0      # kg/m3
CP_BEEF = 3500.0       # J/kg K
ALPHA_BEEF = K_BEEF / (RHO_BEEF * CP_BEEF)  # ~1.22e-7 m2/s

LB_PER_IN3 = 0.0375    # bulk density of a bone-in rib roast (meat ~0.038, fat/bone mix)
IN = 0.0254

# Default surface coefficients (W/m2 K), conv + linearized radiation.
# H_CONVENTIONAL is an effective value, evaporation included. It was 14, a textbook figure, which forecast all five
# logged roasts (3 cook days, 2026-12-19 to 22) 14-31 min early given their measured oven air. 10 is within 1 min on
# three and 9-11 early on two tri-tips (#158). Fitted roast by roast: about 6 to 10.5 (#83).
H_CONVENTIONAL = 10.0
H_CONVECTION = 30.0
H_REST_TENTED = 7.0
# Bare roast on the counter: more convection, radiation and evaporation. Was 10; the two tri-tips of 2026-12-22, the
# only uncovered rests logged past their peak, cooled about twice as fast.
H_REST_UNCOVERED = 20.0

# Calibrated prior shape factor on the effective radius (bone shielding etc.).
BONE_SHAPE_FACTOR = 1.12


def f2c(f):
    return (np.asarray(f, dtype=float) - 32.0) * 5.0 / 9.0 if not isinstance(f, (int, float)) else (f - 32.0) * 5.0 / 9.0


def c2f(c):
    return np.asarray(c, dtype=float) * 9.0 / 5.0 + 32.0 if not isinstance(c, (int, float)) else c * 9.0 / 5.0 + 32.0


@dataclass(frozen=True)
class Geometry:
    radius_m: float        # effective conduction radius (before fitted multiplier)
    length_m: float
    girth_radius_m: float  # girth / 2 pi
    area_radius_m: float   # sqrt(cross-section area / pi), from weight & length
    end_factor: float      # >=1, speed-up of the heating rate from the end faces

    def describe(self) -> str:
        return (f"R_eff {self.radius_m / IN:.2f} in (girth-R {self.girth_radius_m / IN:.2f} in, "
                f"area-R {self.area_radius_m / IN:.2f} in), end factor {self.end_factor:.2f}")


def roast_geometry(roast: Roast) -> Geometry:
    """Effective cylinder for a roast from tape measurements."""
    girth = max(roast.girth_in, 6.0)
    length = max(roast.length_in, 2.0)
    r_girth = girth / (2 * math.pi)
    area = roast.weight_lb / LB_PER_IN3 / length            # in^2
    r_area = math.sqrt(area / math.pi)
    # 2A/P: equals R for a circle, half-thickness for a slab. Clamp so a bad length or
    # weight entry cannot produce something silly.
    r_hyd = r_area ** 2 / r_girth
    r = min(max(r_hyd, 0.62 * r_girth), 1.0 * r_girth)
    if roast.bone_in:
        r *= BONE_SHAPE_FACTOR
    # finite-length correction: add the slab decay rate of the ends to the cylinder's
    # (product solution, large-Bi eigenvalues pi/2 and 2.405)
    end_factor = 1.0 + (math.pi / 2 / 2.405) ** 2 * (2 * r / length) ** 2
    # bone-in: the rib ends are partly bone/cut faces; damp the correction a bit
    end_factor = 1.0 + 0.8 * (end_factor - 1.0)
    return Geometry(radius_m=r * IN, length_m=length * IN, girth_radius_m=r_girth * IN,
                    area_radius_m=r_area * IN, end_factor=end_factor)


@dataclass(frozen=True)
class ThermalParams:
    radius_m: float
    h: float = H_CONVENTIONAL              # W/m2K
    k: float = K_BEEF
    rho_cp: float = RHO_BEEF * CP_BEEF
    end_factor: float = 1.0
    # Evaporative cooling of the (partly) wet surface, linearized: q_evap = beta*(Ts - T_wb)
    # with beta = evap_frac * h. Equivalent to a larger coefficient (h + beta) toward a
    # lower effective air temperature, so it stays linear and the fit absorbs errors in it.
    evap_frac: float = 0.0   # 0.6 tested: biased late vs the 2D drying-surface generator
    t_wb_c: float = 40.0                   # wet-bulb-ish surface sink temperature in a dry oven
    # optional extra constant-ish flux that decays as the surface dries (off by default)
    evap_wm2: float = 0.0
    evap_tau_s: float = 3 * 3600.0
    n: int = 24                            # radial cells

    @property
    def alpha(self) -> float:
        return self.k / self.rho_cp

    @property
    def h_total(self) -> float:
        return self.h * (1.0 + self.evap_frac)

    def drive(self, air_c):
        """Surface drive h*Ta + beta*T_wb (W/m2) for air temperature(s) air_c."""
        return self.h * np.asarray(air_c, float) + self.h * self.evap_frac * self.t_wb_c


def _fv_system(p: ThermalParams):
    """Finite-volume matrices per unit length: capacities C (diag), conductance K (sym tridiag).

    Nodes r_i = i*dr, i = 0..n, surface node at r = R. Includes surface h in K.
    Returns C, (diag, off) of K, surface area per length A_s, node radii.
    """
    n, R = p.n, p.radius_m
    dr = R / n
    r = np.arange(n + 1) * dr
    # control-volume boundaries
    rb = np.concatenate(([0.0], (r[:-1] + r[1:]) / 2, [R]))
    vol = math.pi * (rb[1:] ** 2 - rb[:-1] ** 2)
    # end_factor speeds up the whole field (product-solution approximation)
    C = p.rho_cp * vol / p.end_factor
    cond = p.k * 2 * math.pi * rb[1:-1] / dr          # between i and i+1, len n
    diag = np.zeros(n + 1)
    diag[:-1] -= cond
    diag[1:] -= cond
    A_s = 2 * math.pi * R
    diag[-1] -= p.h_total * A_s
    return C, diag, cond, A_s, r


class _Modal:
    """Cached eigen-decomposition for one ThermalParams."""

    def __init__(self, p: ThermalParams):
        C, diag, off, A_s, r = _fv_system(p)
        Kd = np.diag(diag) + np.diag(off, 1) + np.diag(off, -1)
        lam, V = eigh(-Kd, np.diag(C))         # V.T C V = I
        self.lam = np.maximum(lam, 1e-12)
        self.V = V
        self.C = C
        self.w = V[-1, :] * A_s                # input projection of surface flux
        self.r = r
        self.p = p


_CACHE: dict[ThermalParams, _Modal] = {}


def _modal(p: ThermalParams) -> _Modal:
    m = _CACHE.get(p)
    if m is None:
        if len(_CACHE) > 512:
            _CACHE.clear()
        m = _Modal(p)
        _CACHE[p] = m
    return m


def evap_flux(p: ThermalParams, t_s: np.ndarray) -> np.ndarray:
    return p.evap_wm2 * np.exp(-np.maximum(t_s, 0.0) / p.evap_tau_s)


def simulate(p: ThermalParams, T0_c, air_c: np.ndarray, dt: float = 60.0,
             t_offset_s: float = 0.0, evap: bool = True) -> np.ndarray:
    """Simulate the radial field.

    T0_c: scalar (uniform) or array of n+1 node temps (deg C), index 0 = center.
    air_c: oven air temperature held over each step (len = steps).
    t_offset_s: time since the roast went in at step 0 (for surface drying).
    Returns array (steps+1, n+1) of node temperatures at t = 0, dt, ..., steps*dt.
    """
    m = _modal(p)
    air_c = np.asarray(air_c, dtype=float)
    steps = len(air_c)
    n1 = len(m.r)
    T0 = np.full(n1, float(T0_c)) if np.ndim(T0_c) == 0 else np.asarray(T0_c, float)
    if steps == 0:
        return T0[None, :]
    u = p.drive(air_c) if evap else p.h_total * air_c
    if evap and p.evap_wm2:
        tm = t_offset_s + (np.arange(steps) + 0.5) * dt
        u = u - evap_flux(p, tm)
    z0 = m.V.T @ (m.C * T0)
    a = np.exp(-m.lam * dt)
    beta = (1 - a) / m.lam * m.w
    Z = np.empty((steps + 1, n1))
    Z[0] = z0
    for i in range(n1):
        if a[i] < 1e-12:   # infinitely fast mode: quasi-static
            Z[1:, i] = beta[i] * u
        else:
            Z[1:, i] = lfilter([beta[i]], [1.0, -a[i]], u, zi=[a[i] * z0[i]])[0]
    return Z @ m.V.T


def end_map(p: ThermalParams, air_c: np.ndarray, dt: float = 60.0) -> tuple[np.ndarray, np.ndarray]:
    """(M, c) with ``simulate(p, T0, air_c, dt)[-1] == M @ T0 + c`` for any field T0.

    The model is linear in its start field, so the end of the same rest from many different fields (one for
    every minute the roast could be pulled) is one matrix product instead of a simulation each.
    """
    m = _modal(p)
    M = (m.V * np.exp(-m.lam * dt * len(air_c))) @ (m.V.T * m.C)
    return M, simulate(p, 0.0, air_c, dt)[-1]


def simulate_cn(p: ThermalParams, T0_c, air_c: np.ndarray, dt: float = 60.0,
                t_offset_s: float = 0.0, evap: bool = True) -> np.ndarray:
    """Reference Crank-Nicolson stepper (same discretization). Used for tests."""
    C, diag, off, A_s, r = _fv_system(p)
    n1 = len(r)
    T = np.full(n1, float(T0_c)) if np.ndim(T0_c) == 0 else np.asarray(T0_c, float).copy()
    air_c = np.asarray(air_c, float)
    out = np.empty((len(air_c) + 1, n1))
    out[0] = T
    # A = C/dt - K/2 (banded), B = C/dt + K/2
    ab = np.zeros((3, n1))
    ab[0, 1:] = -off / 2
    ab[1] = C / dt - diag / 2
    ab[2, :-1] = -off / 2
    for s, ta in enumerate(air_c):
        rhs = (C / dt + diag / 2) * T
        rhs[:-1] += off / 2 * T[1:]
        rhs[1:] += off / 2 * T[:-1]
        q = float(p.drive(ta)) if evap else p.h_total * ta
        if evap and p.evap_wm2:
            q -= evap_flux(p, np.array([t_offset_s + (s + 0.5) * dt]))[0]
        rhs[-1] += A_s * q
        T = solve_banded((1, 1), ab, rhs)
        out[s + 1] = T
    return out


def temp_at(field: np.ndarray, rho: float) -> np.ndarray:
    """Temperature time-series at radial fraction rho (0=center, 1=surface)."""
    n = field.shape[1] - 1
    x = min(max(rho, 0.0), 1.0) * n
    i = min(int(x), n - 1)
    f = x - i
    return field[:, i] * (1 - f) + field[:, i + 1] * f


def depth_profile(field_row: np.ndarray, npts: int = 21) -> list[tuple[float, float]]:
    """(depth_fraction 0=surface..1=center, temp_f) from one row of node temps."""
    n = len(field_row) - 1
    out = []
    for d in np.linspace(0, 1, npts):
        rho = 1 - d
        x = rho * n
        i = min(int(x), n - 1)
        f = x - i
        tc = field_row[i] * (1 - f) + field_row[i + 1] * f
        out.append((round(float(d), 3), round(float(c2f(float(tc))), 1)))
    return out


def gray_band_in(peak_field_row_c: np.ndarray, radius_m: float, threshold_f: float = 140.0) -> float:
    """Depth (inches) from the surface whose peak temperature exceeded threshold."""
    thr = f2c(threshold_f)
    n = len(peak_field_row_c) - 1
    hot = np.where(peak_field_row_c >= thr)[0]
    if len(hot) == 0:
        return 0.0
    i = hot.min()  # innermost node above threshold (field is monotone-ish in r)
    # interpolate the crossing between i-1 and i
    if i > 0:
        a, b = peak_field_row_c[i - 1], peak_field_row_c[i]
        frac = (thr - a) / (b - a) if b != a else 0.0
        x = (i - 1) + frac
    else:
        x = 0.0
    depth_m = (1 - x / n) * radius_m
    return depth_m / IN


def first_crossing(times_s: np.ndarray, series_c: np.ndarray, target_c: float) -> float | None:
    """Linear-interpolated first time series reaches target (None if never)."""
    idx = np.nonzero(series_c >= target_c)[0]
    if len(idx) == 0:
        return None
    j = idx[0]
    if j == 0:
        return float(times_s[0])
    t0, t1 = times_s[j - 1], times_s[j]
    y0, y1 = series_c[j - 1], series_c[j]
    return float(t0 + (target_c - y0) / (y1 - y0) * (t1 - t0)) if y1 != y0 else float(t1)


def default_params(roast: Roast, convection: bool = False) -> ThermalParams:
    g = roast_geometry(roast)
    cut = CUTS.get(roast.cut)
    h = (cut.surface_h if cut else None) or H_CONVENTIONAL
    return ThermalParams(radius_m=g.radius_m, h=H_CONVECTION if convection else h,
                         end_factor=g.end_factor)


def with_fit(p: ThermalParams, r_mult: float = 1.0, h_mult: float = 1.0) -> ThermalParams:
    return replace(p, radius_m=p.radius_m * r_mult, h=p.h * h_mult)


def estimate_cook_minutes(roast: Roast, oven_f: float, pull_f: float = 118.0,
                          start_f: float | None = None, convection: bool = False,
                          max_hours: float = 16.0) -> float | None:
    """Uncalibrated (prior) time from putting the roast into a preheated oven to pull."""
    p = default_params(roast, convection)
    start = 38.0 if start_f is None and roast.start_temp_f is None else (start_f if start_f is not None else roast.start_temp_f)
    steps = int(max_hours * 60)
    air = np.full(steps, f2c(oven_f))
    field = simulate(p, f2c(start), air)
    t = np.arange(steps + 1) * 60.0
    tc = first_crossing(t, field[:, 0], f2c(pull_f))
    return None if tc is None else tc / 60.0
