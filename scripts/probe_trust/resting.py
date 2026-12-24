"""The same check in the rest, against the app's own rest model fitted at the pull. Solid cuts only: the app has no rest forecast for a bird.

The app's rest model takes one fixed surface heat loss and room temperature. Here both are uncertain, like the fitted settings, and the
forecast may start a little off. How far off is learned from simulated rests (profile_check.py's 3D block); the real rests only test it."""
from __future__ import annotations

import numpy as np
from scipy.optimize import minimize

from check import NFIX, RHO_MAX, RHO_STEP, Forecast, engine_at, posterior, widen
from cooks import Cook
from roastcmd import planner
from roastcmd.physics import c2f, f2c, simulate, temp_at, with_fit

LOSS_SD, ROOM_SD_F = .5, 4.0       # spread of the log of the surface heat loss in the rest, and of the room


def forecast(c: Cook, rs, ids: list[str], T: int) -> Forecast:
    e = engine_at(c, rs, c.pull, c.pull)
    fc = e._build(c.at(c.pull))
    fc.air_c = fc.air_c[:c.pull + 2]
    cols = [NFIX + fc.fit.probe_ids.index(p) for p in ids]
    use = [0, 1, 2, 3, *cols]
    n = len(fc.fit.theta)
    th0 = np.concatenate((fc.fit.theta, [0., 0.]))
    sd = np.concatenate((np.sqrt(np.diag(fc.fit.cov)), [LOSS_SD, ROOM_SD_F]))

    def f(th):
        p, fld = e._simulate(fc, th[:n])
        q = with_fit(planner._rest_params(p, c.plan.rest_uncovered), 1.0, float(np.exp(th[n])))
        r = simulate(q, fld[c.pull], np.full(T, f2c(planner.REST_ROOM_F + th[n + 1])))
        v = np.array([c2f(temp_at(r, float(np.clip(th[j], 0, RHO_MAX)))) for j in cols])
        return (v[:, 1:] + v[:, :-1]) / 2
    mid, J = f(th0), []
    for i in [*use, n, n + 1]:
        h = (RHO_STEP if NFIX <= i < n else .2) * sd[i]
        h = -h if NFIX <= i < n and th0[i] + h > RHO_MAX else h
        t2 = th0.copy()
        t2[i] += h
        J.append(((f(t2) - mid) / h).ravel())
    J, k = np.array(J).T, len(use)
    cov = np.zeros((k + 2, k + 2))
    cov[:k, :k] = fc.fit.cov[np.ix_(use, use)]
    cov[k, k], cov[k + 1, k + 1] = LOSS_SD ** 2, ROOM_SD_F ** 2
    return Forecast(0, mid, J @ cov @ J.T)


def spread(C: np.ndarray, P: int, n: int, w: np.ndarray) -> np.ndarray:
    """`widen`, and an offset at the start of each probe's forecast (w[4], log F)."""
    return widen(C, P, n, w[:4]) + np.kron(np.eye(P), np.full((n, n), np.exp(2 * w[4])))


def _cut(f: Forecast, y: np.ndarray, n: int):
    P, N = f.mid.shape
    pick = (np.arange(P)[:, None] * N + np.arange(n)).ravel()
    return (y[:, :n] - f.mid[:, :n]).ravel(), f.cov[np.ix_(pick, pick)], P


def learn(data: list[tuple[np.ndarray, Forecast]]) -> np.ndarray:
    def loss(w):
        s = .5 * (w[3] / 2) ** 2
        for y, f in data:
            r, C, P = _cut(f, y, y.shape[1])
            ok = np.isfinite(r)
            L = np.linalg.cholesky(spread(C, P, y.shape[1], w)[np.ix_(ok, ok)])
            z = np.linalg.solve(L, r[ok])
            s += .5 * z @ z + np.log(np.diag(L)).sum()
        return s
    x0 = np.array([*np.log([.05, .01, .05]), 0., np.log(.5)])
    simplex = np.vstack([x0, x0 + np.diag([.5, .5, .5, 1.5, .5])])
    return minimize(loss, x0, method="Nelder-Mead", options=dict(maxiter=300, xatol=.03, fatol=.3, initial_simplex=simplex)).x


def path(y: np.ndarray, f: Forecast, w: np.ndarray, first: int = 2, last: int | None = None) -> dict[int, np.ndarray]:
    """{minute of the rest: P(off) for each probe}. y: (probes, minutes 1 ...) of the rest."""
    out = {}
    for n in range(first, (last or y.shape[1]) + 1):
        r, C, P = _cut(f, y, n)
        heard = np.isfinite(y[:, n - 1])
        if heard.any():
            out[n] = np.where(heard, posterior(r, spread(C, P, n, w), P, n)[0], 0.0)
    return out


def sigmas(y: np.ndarray, f: Forecast, w: np.ndarray, at=(5, 10, 15, 30, 45, 60)) -> dict[int, list[float]]:
    """How many spreads each probe is from its forecast, at a few minutes."""
    out = {}
    for n in at:
        if n <= y.shape[1]:
            r, C, P = _cut(f, y, n)
            S = np.sqrt(np.diag(spread(C, P, n, w)))
            out[n] = [round(float(r[i] / S[i]), 1) for i in range(n - 1, len(r), n)]
    return out


def drift(y: np.ndarray, f: Forecast, k: float, last: int | None = None) -> dict[int, tuple[float, float]]:
    """`check.drift_path` for the rest."""
    y = np.array([np.interp(np.arange(len(v)), np.flatnonzero(np.isfinite(v)), v[np.isfinite(v)]) for v in y])
    up, dn, out = np.zeros(len(y)), np.zeros(len(y)), {}
    for j in range(1, last or y.shape[1]):
        d = y[:, j] - y[:, j - 1] - (f.mid[:, j] - f.mid[:, j - 1])
        up, dn = np.maximum(0, up + d - k), np.maximum(0, dn - d - k)
        out[j + 1] = float(up.max()), float(dn.max())
    return out
