"""The third explanation: the oven was turned up or down and nobody logged it. Only for a roast without an oven probe.

The old check (check.py, not changed) looks at the 15 minutes since the fit. An oven change needs longer than that to reach the middle, and
by then the fit has bent to follow it. So here all the readings since the roast went in are judged at once. The fitted settings (size, surface
heat, start temperature, oven offset, depth of each probe) are uncertain by the app's own priors. Three explanations are compared:

* every probe is in place and the oven did as the log says,
* one or more probes moved, each by some amount over some time (the same moves as in check.py),
* the oven was set to another temperature at some minute. The app's oven and heat models give what every probe would then read."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import minimize
from scipy.special import logsumexp, ndtr
from scipy.stats import norm

from check import LAG, OFF_F, PRIOR, RAMPS, REFIT, RHO_STEP, SIZE_SD, engine_at, warmed
from cooks import Cook
from roastcmd.fit import NFIX, PRIOR_SD_LOG_H, PRIOR_SD_LOG_R, PRIOR_SD_OVEN_C, PRIOR_SD_RHO, RHO_MAX, t0_prior
from roastcmd.models import ProbeRole
from roastcmd.oven import OvenSchedule, nominal_air
from roastcmd.physics import c2f, simulate, temp_at

OVEN_PRIOR = .01                      # chance that the oven was changed without a word in the log
OVEN_SD = 60.0                        # typical size of a change, F
SIZES = (-120, -90, -60, -30, 30, 60, 90, 120)
SOONER = (0, .15, .3)                 # the oven's effect may come as at a spot this much nearer the surface (share of the radius), see below
STEP = 5                              # minutes between the starts tried, and the width of the older bins
RECENT = 20                           # the last minutes, taken one by one


@dataclass
class Model:
    """What the heat model says about all the minutes up to `last`, from one fit."""
    cut: int
    mid: np.ndarray         # (probes, minutes 1 ..) F
    J: np.ndarray           # (settings, probes, minutes): what one prior spread of each setting does, F
    mean: np.ndarray        # the settings' prior means, in prior spreads from the fit
    oven: np.ndarray        # (sooner, starts, sizes, probes, minutes): what each oven change does, F
    starts: np.ndarray


_AIR: dict = {}


def air_changes(c: Cook, s0: OvenSchedule, N: int) -> np.ndarray:
    """(starts, sizes, minutes) F: how much hotter the oven's air is if it was set d F higher at minute s, until the next change in the
    log. By the app's oven model. Kept for the cook, because it depends only on the log."""
    key = (c.name, tuple(s0.setpoints), tuple(s0.doors), s0.preheated)
    if key not in _AIR or _AIR[key].shape[2] < N:
        n, out = max(N, c.pull + REFIT), []
        plain = nominal_air(s0, n, walls=True)
        for s in range(0, n, STEP):
            t = c.at(s)
            for d in SIZES:
                sps = sorted([*s0.setpoints, (t, float(np.clip(s0.setpoint_at(t) + d, 150, 500)))], key=lambda x: x[0])
                out.append(nominal_air(OvenSchedule(s0.t_in, sps, s0.doors, [], s0.preheated), n, walls=True) - plain)
        _AIR.clear()
        _AIR[key] = np.array(out).reshape(-1, len(SIZES), n)
    return _AIR[key][:, :, :N]


def model(c: Cook, rs, ids: list[str], now: int) -> Model | None:
    cut = now - LAG
    e = engine_at(c, rs, now, cut)
    fc = e._build(c.at(now))
    if any(p not in fc.fit.probe_ids for p in ids):
        return None
    N = now + REFIT - 1
    air = fc.air_c[:N]
    cols = [NFIX + fc.fit.probe_ids.index(p) for p in ids]
    th0, post = fc.fit.theta, np.sqrt(np.diag(fc.fit.cov))
    near = [r.temp_f for r in rs if r.role == ProbeRole.MEAT and -45 <= c.minute(r.t) <= 8]
    t0s = t0_prior(c.roast.start_temp_f, near[0] if near else None)[1]
    prior = np.concatenate(([PRIOR_SD_LOG_R, PRIOR_SD_LOG_H, t0s, PRIOR_SD_OVEN_C], np.full(len(th0) - NFIX, PRIOR_SD_RHO)))

    def f(th):
        fld = e._simulate(fc, th, air)[1]
        v = np.array([c2f(temp_at(fld, float(np.clip(th[j], 0, RHO_MAX)))) for j in cols])
        return (v[:, 1:] + v[:, :-1]) / 2
    mid, J = f(th0), []
    for i in [*range(NFIX), *cols]:
        h = (RHO_STEP if i >= NFIX else .2) * post[i]
        h = -h if i >= NFIX and th0[i] + h > RHO_MAX else h
        t2 = th0.copy()
        t2[i] += h
        J.append((f(t2) - mid) / h * prior[i])
    mean = np.concatenate(((fc.fit.prior_mean[:NFIX] - th0[:NFIX]) / prior[:NFIX], np.zeros(len(cols))))
    # What a degree more in the oven for one minute does later on. The heat model is linear in the oven's temperature, so this is enough.
    kick = simulate(fc.fit.params(e.base, th0), 0.0, np.eye(1, N)[0], evap=False)
    # Real roasts felt a change 5 to 15 min sooner than this model of a round log says, so SOONER lets the effect come sooner.
    v = np.array([[temp_at(kick, float(np.clip(th0[j] + x, 0, 1))) for j in cols] for x in SOONER])
    v = (v[..., 1:] + v[..., :-1]) / 2
    late = np.arange(N)[:, None] - np.arange(N)
    H = np.where(late >= 0, v[..., np.maximum(late, 0)], 0)               # (sooner, probes, minute, minute of the oven's degree)
    starts = np.arange(0, now, STEP)
    oven = np.einsum("xpmk,sdk->xsdpm", H, air_changes(c, fc.sched, N)[:len(starts)], optimize=True)
    return Model(cut, mid, np.array(J), mean, oven, starts)


def models(c: Cook, rs, ids: list[str], first: int, last: int) -> list[Model]:
    out = [model(c, rs, ids, m) for m in range(first, last + 1, REFIT)]
    return [m for m in out if m is not None]


def bins(y: np.ndarray, m: int) -> np.ndarray:
    """(bins, minutes 1 .. m) weights: single minutes lately, STEP-minute means before."""
    rows = [(a, a + 1) for a in range(max(0, m - RECENT), m)]
    rows = [(max(0, b - STEP), b) for b in range(m - RECENT, 0, -STEP)][::-1] + rows
    A = np.zeros((len(rows), m))
    for i, (a, b) in enumerate(rows):
        A[i, a:b] = 1
    return A


@dataclass
class View:
    """The readings up to minute m, binned, with their covariance if nothing went wrong."""
    r: np.ndarray
    S: np.ndarray
    A: np.ndarray           # (kept bins of all probes, probes * minutes)
    m: int


def view(y: np.ndarray, M: Model, m: int, w: np.ndarray) -> View | None:
    P, ok = len(y), warmed(y, M.cut)
    if not ok.any():
        return None
    A0, rows, r, noise = bins(y, m), [], [], []
    for p in range(P):
        v = y[p, 1:m + 1]
        have = np.isfinite(v)
        for a in A0:
            n = (a * have).sum()
            if n and ok[p]:
                row = np.zeros(P * m)
                row[p * m:(p + 1) * m] = a * have / n
                rows.append(row)
                r.append(row[p * m:(p + 1) * m] @ np.where(have, v - M.mid[p, :m], 0))
                noise.append(1 / n)
    A = np.array(rows)
    J = M.J[:, :, :m].reshape(len(M.J), -1) @ A.T
    r = np.array(r) - M.mean @ J
    minute = np.tile(np.arange(1, m + 1.), P)
    # the bins are short, so the error is taken at their middles
    tb, who = A @ minute, (A @ np.repeat(np.arange(P), m)).round().astype(int)
    b, a, len_, s = np.exp(w[:4])
    share = 1 / (1 + np.exp(-w[4]))
    d = np.sqrt(5) * np.abs(np.subtract.outer(tb, tb)) / len_
    K = (share + (1 - share) * (who[:, None] == who)) * (b * b * np.outer(tb, tb) + a * a * (1 + d + d * d / 3) * np.exp(-d))
    return View(r, J.T @ J + K + s * s * np.diag(noise), A, m)


def loglik(v: View) -> float:
    L = np.linalg.cholesky(v.S)
    z = np.linalg.solve(L, v.r)
    return float(-.5 * z @ z - np.log(np.diag(L)).sum())


def learn(data: list[tuple[np.ndarray, list[Model]]], every: int = 30) -> np.ndarray:
    """The width that makes these normal cooks most likely."""
    use = [(y, M) for y, Ms in data for M in Ms[::-1][::every // REFIT][:3] if warmed(y, M.cut).any()]

    def loss(w):
        # weak priors: they only matter when few cooks speak to a setting
        return .5 * (w[4] / 2) ** 2 + .5 * ((w[2] - np.log(25)) / .7) ** 2 - sum(loglik(view(y, M, min(M.cut + LAG, y.shape[1] - 1), w)) for y, M in use)
    x0 = np.array([*np.log([.02, .7, 25, .1]), 0.])
    simplex = np.vstack([x0, x0 + np.diag([.7, .7, .4, .7, 1.5])])
    return minimize(loss, x0, method="Nelder-Mead", options=dict(maxiter=250, xatol=.05, fatol=.5, initial_simplex=simplex)).x


def moves(m: int) -> np.ndarray:
    """(ways, minutes): each way a probe may move, as a share of its full size."""
    t = np.arange(1, m + 1.)
    starts = [s for s in range(m) if s >= m - 15 or s % 5 == 0]
    return np.array([np.clip((t - s) / d, 0, 1) for d in RAMPS for s in starts])


def explain(v: View, M: Model, P: int, oven_prior: float = OVEN_PRIOR) -> dict:
    """P(oven changed), P(each probe reads more than OFF_F wrong), P(any probe moved), and the oven change expected, F."""
    L = np.linalg.cholesky(v.S)
    z = np.linalg.solve(L, v.r)
    m, X = v.m, moves(v.m)
    K, now, t2 = len(X), X[:, -1], SIZE_SD ** 2
    G = []
    for p in range(P):
        full = np.zeros((P * m, K))
        full[p * m:(p + 1) * m] = X.T
        G.append(np.linalg.solve(L, v.A @ full))
    lo_in, lo_out, stay = np.log1p(-PRIOR), np.log(PRIOR), np.log1p(-oven_prior)
    off = lambda a, sd, x: ndtr((a - OFF_F / x) / sd) + ndtr((-OFF_F / x - a) / sd)
    prec, gz = [1 / t2 + (g * g).sum(0) for g in G], [g.T @ z for g in G]
    logs, hit = [P * lo_in + stay], [np.zeros(P)]
    for p in range(P):
        var = 1 / prec[p]
        l = .5 * gz[p] ** 2 * var - .5 * np.log(prec[p] * t2) - np.log(K)
        h = np.zeros(P)
        h[p] = np.exp(l - logsumexp(l)) @ off(gz[p] * var, np.sqrt(var), now)
        logs.append((P - 1) * lo_in + lo_out + logsumexp(l) + stay)
        hit.append(h)
    if P == 2:
        (G0, G1), (p0, p1), (y0, y1), x = G, prec, gz, now
        c = G0.T @ G1
        A, B = p0[:, None], p1[None, :]
        det = A * B - c * c
        g0, g1 = y0[:, None], y1[None, :]
        a0, a1 = (B * g0 - c * g1) / det, (A * g1 - c * g0) / det
        l = .5 * (g0 * a0 + g1 * a1) - .5 * np.log(det * t2 * t2) - 2 * np.log(len(x))
        q = np.exp(l - logsumexp(l))
        i, j = np.nonzero(q > 1e-7)                                # the rest cannot matter
        qq, dd = q[i, j], det[i, j]
        hit.append(np.array([qq @ off(a0[i, j], np.sqrt(p1[j] / dd), x[i]), qq @ off(a1[i, j], np.sqrt(p0[i] / dd), x[j])]))
        logs.append(2 * lo_out + logsumexp(l) + stay)
    # the oven: every start and size, one effect on all the probes
    use = M.starts < m
    n = len(SOONER)
    D = M.oven[:, use][..., :m].reshape(n * use.sum() * len(SIZES), -1) @ v.A.T
    g = np.linalg.solve(L, D.T)
    size, since = np.tile(SIZES, n * use.sum()), np.tile(np.repeat(M.starts[use], len(SIZES)), n)
    lp = norm.logpdf(size, 0, OVEN_SD)
    l = g.T @ z - .5 * (g * g).sum(0) + lp - logsumexp(lp)
    q = np.exp(l - logsumexp(l))
    logs.append(P * lo_in + np.log(oven_prior) + logsumexp(l))
    hit.append(np.zeros(P))
    w = np.exp(np.array(logs) - logsumexp(logs))
    return dict(oven=float(w[-1]), off=w @ np.array(hit), moved=float(w[1:-1].sum()), by=float(q @ size), since=float(q @ since))


def path(y: np.ndarray, Ms: list[Model], last: int, w: np.ndarray, first: int = 0, every: int = 1) -> dict[int, dict]:
    out = {}
    for M in Ms:
        for m in range(M.cut + LAG, min(last, M.cut + LAG + REFIT - 1) + 1, every):
            v = view(y, M, m, w) if m >= first and np.isfinite(y[:, m]).any() else None
            if v is not None:
                out[m] = explain(v, M, len(y))
    return out
