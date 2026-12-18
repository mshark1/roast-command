"""Online Bayesian (MAP + Laplace) fit of the roast heat model to meat-probe readings.

Parameters (theta):
    0  log_r   log multiplier on the effective radius (thermal time-scale ~ R^2)
    1  log_h   log multiplier on the surface coefficient h
    2  T0_c    initial (uniform) core temperature, deg C
    3  oven_c  oven offset vs the assumed air temperature, deg C (unknown dial calibration)
    4+ rho_p   radial position of each meat probe (0 = center, 1 = surface)

Priors come from the roast measurements (geometry, start temp). Being a proper Gaussian
MAP fit, the prior dominates when there are few/uninformative points (early on, the center
barely moves) and the data dominate later. Uncertainty: Laplace approximation from the
Jacobian at the optimum, inflated by the reduced chi-square, sampled into an ensemble that
is pushed through the simulator to get pull-time percentiles, plus a structural-error
term that scales with the time remaining.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy.optimize import least_squares

from .physics import ThermalParams, f2c, simulate, temp_at, with_fit

PRIOR_SD_LOG_R = 0.13
PRIOR_SD_LOG_H = 0.30
PRIOR_SD_RHO = 0.15
PRIOR_SD_OVEN_C = 15 * 5 / 9     # no ambient probe: ovens are often +/-25 F off
PRIOR_SD_OVEN_AMB_C = 4 * 5 / 9  # ambient readings already set the offset
NFIX = 4
RHO_MAX = 0.75
OBS_SD_C = 1.5 * 5 / 9          # 1.5 F: manual-entry noise + model misfit
OUTLIER_SIGMA = 10.0             # ~8 F off the fitted curve
FORGET_TAU_S: float | None = None  # exponential forgetting (s); tested 60-120 min: no gain
BIN_S = 300.0                   # readings averaged into 5-minute bins per probe


@dataclass
class Obs:
    """Meat-probe observations, seconds since roast went in, deg C."""
    probe_ids: list[str]
    t_s: list[np.ndarray]
    temp_c: list[np.ndarray]

    @property
    def n(self) -> int:
        return int(sum(len(t) for t in self.t_s))


@dataclass
class FitResult:
    theta: np.ndarray
    cov: np.ndarray
    probe_ids: list[str]
    chi2_red: float
    n_points: int
    prior_mean: np.ndarray
    names: list[str] = field(default_factory=list)

    def params(self, base: ThermalParams, theta: np.ndarray | None = None) -> ThermalParams:
        th = self.theta if theta is None else theta
        return with_fit(base, float(np.exp(th[0])), float(np.exp(th[1])))

    def rho(self, theta: np.ndarray | None = None) -> np.ndarray:
        th = self.theta if theta is None else theta
        return np.clip(th[NFIX:], 0.0, RHO_MAX)

    def samples(self, k: int, seed: int = 7) -> np.ndarray:
        """Ensemble of parameter vectors (first row = MAP)."""
        rng = np.random.default_rng(seed)
        try:
            L = np.linalg.cholesky(self.cov + 1e-12 * np.eye(len(self.theta)))
        except np.linalg.LinAlgError:
            L = np.diag(np.sqrt(np.clip(np.diag(self.cov), 0, None)))
        z = rng.standard_normal((k, len(self.theta)))
        z[0] = 0.0
        out = self.theta + z @ L.T
        if out.shape[1] > NFIX:
            out[:, NFIX:] = np.clip(out[:, NFIX:], 0.0, RHO_MAX)
        return out


def bin_readings(t_s: np.ndarray, temp_c: np.ndarray, width: float = BIN_S) -> tuple[np.ndarray, np.ndarray]:
    """Average readings into time bins so dense radio data doesn't swamp the prior."""
    if len(t_s) == 0:
        return t_s, temp_c
    order = np.argsort(t_s)
    t_s, temp_c = t_s[order], temp_c[order]
    keys = np.floor(t_s / width).astype(int)
    ut, idx = np.unique(keys, return_inverse=True)
    if len(ut) == len(t_s):
        return t_s, temp_c
    tb = np.bincount(idx, weights=t_s) / np.bincount(idx)
    yb = np.bincount(idx, weights=temp_c) / np.bincount(idx)
    return tb, yb


class Fitter:
    def __init__(self, base: ThermalParams, dt: float = 60.0):
        self.base = base
        self.dt = dt

    def model_at(self, theta: np.ndarray, air_c: np.ndarray, obs: Obs) -> list[np.ndarray]:
        p = with_fit(self.base, float(np.exp(theta[0])), float(np.exp(theta[1])))
        field_ = simulate(p, theta[2], air_c + theta[3], self.dt)
        grid = np.arange(field_.shape[0]) * self.dt
        out = []
        for j, ts in enumerate(obs.t_s):
            series = temp_at(field_, float(np.clip(theta[NFIX + j], 0, RHO_MAX)))
            out.append(np.interp(ts, grid, series))
        return out

    def fit(self, obs: Obs, air_c: np.ndarray, t0_prior_c: float, t0_sd_c: float,
            warm: np.ndarray | None = None, log_r_prior: float = 0.0,
            oven_sd_c: float = PRIOR_SD_OVEN_C) -> FitResult:
        P = len(obs.probe_ids)
        mu = np.concatenate(([log_r_prior, 0.0, t0_prior_c, 0.0], np.zeros(P)))
        sd = np.concatenate(([PRIOR_SD_LOG_R, PRIOR_SD_LOG_H, t0_sd_c, oven_sd_c], np.full(P, PRIOR_SD_RHO)))
        lo = np.concatenate(([-1.0, -1.5, t0_prior_c - 8 * t0_sd_c, -4 * oven_sd_c], np.zeros(P)))
        hi = np.concatenate(([1.0, 1.5, t0_prior_c + 8 * t0_sd_c, 4 * oven_sd_c], np.full(P, RHO_MAX)))
        # only simulate up to the last observation
        last = max((ts.max() for ts in obs.t_s if len(ts)), default=0.0)
        nsteps = min(len(air_c), int(np.ceil(last / self.dt)) + 1)
        air = air_c[:nsteps]

        def obs_sd():
            # exponential forgetting: older points count less, so the forecast follows the
            # recent heating rate when the model form is imperfect
            if not FORGET_TAU_S:
                return [np.full(len(t), OBS_SD_C) for t in obs.t_s]
            return [OBS_SD_C * np.sqrt(1.0 + ((last - t) / FORGET_TAU_S) ** 2) for t in obs.t_s]

        sds = obs_sd()

        def resid(th):
            m = self.model_at(th, air, obs)
            r_data = np.concatenate([(y - mm) / s_ for y, mm, s_ in zip(obs.temp_c, m, sds)]) if P else np.zeros(0)
            return np.concatenate((r_data, (th - mu) / sd))

        def jac(th):
            # Forward differences with a step fixed per parameter (1e-3 prior sd). A step
            # relative to the value, as least_squares' diff_step is, shrinks to nothing for
            # a parameter near zero (log_r, log_h and the oven offset all start there): its
            # Jacobian column comes out zero and it stays frozen at the prior.
            r0 = resid(th)
            J = np.empty((len(r0), len(th)))
            for i, step in enumerate(1e-3 * sd):
                if th[i] + step > hi[i]:
                    step = -step
                t2 = th.copy()
                t2[i] += step
                J[:, i] = (resid(t2) - r0) / step
            return J

        x0 = mu.copy() if warm is None or len(warm) != len(mu) else np.clip(warm, lo + 1e-9, hi - 1e-9)
        x0[NFIX:] = np.clip(x0[NFIX:], 0.02, RHO_MAX - 0.01)  # avoid starting exactly on the bound
        x0 = np.clip(x0, lo + 1e-9, hi - 1e-9)
        if obs.n == 0:
            theta = mu.copy()
            cov = np.diag(sd ** 2)
            return FitResult(theta, cov, obs.probe_ids, 1.0, 0, mu, self._names(obs))
        sol = least_squares(resid, x0, bounds=(lo, hi), loss="soft_l1", f_scale=2.5,
                            x_scale=sd, jac=jac, max_nfev=60)
        n = obs.n
        # gross-outlier rejection (typos, probe pulled out): drop and refit once
        bad = np.abs(sol.fun[:n]) > OUTLIER_SIGMA
        if n >= 4 and bad.any() and bad.sum() <= max(1, n // 4):
            keep = ~bad
            splits = np.cumsum([len(t) for t in obs.t_s])[:-1]
            km = np.split(keep, splits)
            obs = Obs(obs.probe_ids, [t[k] for t, k in zip(obs.t_s, km)], [y[k] for y, k in zip(obs.temp_c, km)])
            P = len(obs.probe_ids)
            sds = obs_sd()
            sol = least_squares(resid, sol.x, bounds=(lo, hi), loss="soft_l1", f_scale=2.5,
                                x_scale=sd, jac=jac, max_nfev=60)
            n = obs.n
        J = sol.jac
        rd = sol.fun[:n]
        chi2_red = float(np.sum(rd ** 2) / max(1, n - 1)) if n > 2 else 1.0
        try:
            cov = np.linalg.inv(J.T @ J)
        except np.linalg.LinAlgError:
            cov = np.diag(sd ** 2)
        cov = cov * max(1.0, min(chi2_red, 9.0))
        # never claim more certainty about probe depth than physics can give
        return FitResult(sol.x, cov, obs.probe_ids, chi2_red, n, mu, self._names(obs))

    @staticmethod
    def _names(obs: Obs) -> list[str]:
        return ["log_r", "log_h", "T0_c", "oven_off_c"] + [f"rho[{p}]" for p in obs.probe_ids]


def structural_sd_min(remaining_min: float) -> float:
    """Model-form error (minutes, 1 sd) on top of parameter uncertainty."""
    return 1.5 + 0.06 * max(remaining_min, 0.0)


def t0_prior(start_temp_f: float | None, first_meat_f: float | None) -> tuple[float, float]:
    if first_meat_f is not None:
        return f2c(first_meat_f), 1.5 * 5 / 9
    if start_temp_f is not None:
        return f2c(start_temp_f), 3.0 * 5 / 9
    return f2c(38.0), 6.0 * 5 / 9
