"""The Bayesian check under trial, and its two rivals: the drift sum and today's rules.

Every REFIT minutes the heat model is fitted to the meat readings up to LAG minutes ago. It then gives, for each minute since and
for all the probes together, a middle forecast and a covariance. The check compares two explanations of the readings since:
every probe is in place, or one or more of them has moved by some amount over some time."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import minimize
from scipy.special import logsumexp
from scipy.stats import norm

from roastcmd.engine import DISAGREE_F, STALE_AFTER, CookEngine
from roastcmd.fit import NFIX, RHO_MAX
from roastcmd.models import ProbeRole, Reading
from roastcmd.physics import c2f, temp_at
from roastcmd.spikes import moved_probes

from cooks import Cook

LAG, REFIT, START = 15, 5, 35
PRIOR, SIZE_SD = .01, 15.0            # chance that a given probe has moved in a window; typical size of a move, F
RAMPS = (0.01, 2, 5, 10, 20, 40)      # minutes a move takes
WARM_F = 10.0                         # F a probe must have warmed by the end of the fit before it is judged
RHO_STEP = 1.0                        # spreads of a probe's depth to step when its effect on the forecast is worked out
OFF_F, SURE = 3.0, 0.9                # the check flags a probe when P(it is off by more than OFF_F) passes SURE


@dataclass
class Forecast:
    cut: int                # last minute of meat readings the fit has seen
    mid: np.ndarray         # (probes, minutes cut+1 ...) F
    cov: np.ndarray         # (probes * minutes) squared, F^2, from the fitted settings only


def minute_means(c: Cook, rs: list[Reading], ids: list[str], last: int) -> np.ndarray:
    """(probes, last + 1): the temperature in the middle of each minute that ends then. NaN with fewer than two readings.

    With lost packets the readings of a minute are not centered on it, and a warming probe is then a little off. So the mean is moved
    to the middle of the minute by the rise since the one before, using nothing later than that minute."""
    tot, when, n = (np.zeros((len(ids), last + 1)) for _ in range(3))
    row = {p: i for i, p in enumerate(ids)}
    for r in rs:
        if r.role == ProbeRole.MEAT and r.probe_id in row:
            t = c.minute(r.t)
            m = int(np.ceil(t))
            if 0 <= m <= last:
                i = row[r.probe_id]
                tot[i, m], when[i, m], n[i, m] = tot[i, m] + r.temp_f, when[i, m] + t, n[i, m] + 1
    out = np.full(tot.shape, np.nan)
    for i in range(len(ids)):
        have = np.flatnonzero(n[i] >= 2)
        y, t = tot[i, have] / n[i, have], when[i, have] / n[i, have]
        slope = np.zeros(len(have))
        if len(have) > 1:
            slope[1:] = np.where(np.diff(have) <= 5, np.diff(y) / np.diff(t), 0)
        out[i, have] = y + slope * (have - .5 - t)
    return out


def warmed(y: np.ndarray, cut: int) -> np.ndarray:
    """For each probe, whether the fit had seen it warm by WARM_F by then. Before that nothing says how deep it is, and so how
    fast it will warm: no forecast of it is worth judging it by."""
    v = y[:, 1:cut + 1]
    return np.array([bool(np.isfinite(p).any()) and np.nanmax(p) - np.nanmin(p) >= WARM_F for p in v])


def engine_at(c: Cook, rs: list[Reading], now: int, cut: int) -> CookEngine:
    e = CookEngine(c.roast, c.plan)
    e.events = [x for x in c.events if x.t <= c.at(now)]
    e.readings = [r for r in rs if r.t <= (c.at(cut) if r.role == ProbeRole.MEAT else c.at(now))]
    return e


def forecast(c: Cook, rs: list[Reading], ids: list[str], now: int) -> Forecast | None:
    cut = now - LAG
    e = engine_at(c, rs, now, cut)
    fc = e._build(c.at(now))
    if any(p not in fc.fit.probe_ids for p in ids):
        return None
    fc.air_c = fc.air_c[:now + REFIT + 1]
    cols = [NFIX + fc.fit.probe_ids.index(p) for p in ids]
    use = [0, 1, 2, 3, *cols]
    th0, sd = fc.fit.theta, np.sqrt(np.diag(fc.fit.cov))

    def f(th):
        fld = e._simulate(fc, th)[1]
        v = np.array([c2f(temp_at(fld, float(np.clip(th[j], 0, RHO_MAX)))) for j in cols])
        return ((v[:, 1:] + v[:, :-1]) / 2)[:, cut:now + REFIT - 1]      # the mean over each minute, like the readings
    mid, J = f(th0), []
    for i in use:
        # A probe at the middle: a small step in its depth changes nothing, but a full spread away does. A small step there
        # made the forecast far too sure of itself early on.
        h = (RHO_STEP if i >= NFIX else .2) * sd[i]
        h = -h if i >= NFIX and th0[i] + h > RHO_MAX else h
        t2 = th0.copy()
        t2[i] += h
        J.append(((f(t2) - mid) / h).ravel())
    J = np.array(J).T
    return Forecast(cut, mid, J @ fc.fit.cov[np.ix_(use, use)] @ J.T)


def forecasts(c: Cook, rs: list[Reading], ids: list[str], first: int, last: int) -> list[Forecast]:
    out = [forecast(c, rs, ids, m) for m in range(first, last + 1, REFIT)]
    return [f for f in out if f is not None]


# ---- the width of the forecast -------------------------------------------------------------------------------------------
def widen(C: np.ndarray, P: int, n: int, w: np.ndarray) -> np.ndarray:
    """Add what the fit does not know: a steady rate error, one that wanders (both partly shared by the probes), and noise.
    w: logs of rate F/min, wander, noise F, and the logit of the shared part."""
    b, q, s = np.exp(w[:3])
    share = 1 / (1 + np.exp(-w[3]))
    t = np.arange(1, n + 1, dtype=float)
    lo, hi = np.minimum.outer(t, t), np.maximum.outer(t, t)
    rate = b * b * np.outer(t, t) + q * q * lo ** 2 * (3 * hi - lo) / 6
    return C + np.kron(share + (1 - share) * np.eye(P), rate) + s * s * np.eye(P * n)


def windows(y: np.ndarray, fs: list[Forecast], last: int, ends_only: bool = False):
    """(minute, misses, covariance, which (probe, minute) were read) for each minute judged."""
    P = len(y)
    for f in fs:
        N, ok = f.mid.shape[1], warmed(y, f.cut)[:, None]
        if not ok.any():
            continue
        for m in range(f.cut + LAG, min(last, f.cut + LAG + REFIT - 1) + 1):
            if ends_only and m != f.cut + LAG:
                break
            n = m - f.cut
            r = np.where(ok, y[:, f.cut + 1:m + 1] - f.mid[:, :n], np.nan)
            pick = (np.arange(P)[:, None] * N + np.arange(n)).ravel()
            yield m, r.ravel(), f.cov[np.ix_(pick, pick)], n


def learn_width(cooks: list[tuple[np.ndarray, list[Forecast], int]]) -> np.ndarray:
    """The width that makes the misses of these normal cooks most likely."""
    data = [(len(y), n, r, C) for y, fs, last in cooks for m, r, C, n in windows(y, fs, last, True)]

    def loss(w):
        s = .5 * (w[3] / 2) ** 2                # keeps the shared part off 0 and 1 when few cooks have two probes
        for P, n, r, C in data:
            ok = np.isfinite(r)
            L = np.linalg.cholesky(widen(C, P, n, w)[np.ix_(ok, ok)])
            z = np.linalg.solve(L, r[ok])
            s += .5 * z @ z + np.log(np.diag(L)).sum()
        return s
    x0 = np.array([*np.log([.1, .02, .1]), 0.])
    simplex = np.vstack([x0, x0 + np.diag([.5, .5, -.8, 1.5])])
    return minimize(loss, x0, method="Nelder-Mead", options=dict(maxiter=260, xatol=.03, fatol=.3, initial_simplex=simplex)).x


# ---- the check -----------------------------------------------------------------------------------------------------------
def ramps(n: int) -> np.ndarray:
    """(ways, minutes): each way of moving, as a share of its full size."""
    t = np.arange(1, n + 1, dtype=float)
    starts = [s for s in range(n) if n <= 20 or s >= n - 15 or s % 4 == 0]
    return np.array([np.clip((t - s) / d, 0, 1) for d in RAMPS for s in starts])


def posterior(r: np.ndarray, S: np.ndarray, P: int, n: int, off_f: float = OFF_F) -> tuple[np.ndarray, np.ndarray]:
    """For each probe: (P(it reads more than off_f wrong now), how far off it is expected to be if it moved, F).

    r: misses, S: their covariance if every probe is in place. Each probe moves or not on its own, so with two probes there are
    four cases: neither, either one, or both."""
    ok = np.isfinite(r)
    L = np.linalg.cholesky(S[np.ix_(ok, ok)])
    z = np.linalg.solve(L, r[ok])
    X = ramps(n)
    K, now = len(X), X[:, -1]
    G = []
    for p in range(P):
        full = np.zeros((P * n, K))
        full[p * n:(p + 1) * n] = X.T
        G.append(np.linalg.solve(L, full[ok]))
    t2 = SIZE_SD ** 2
    off = lambda a, sd, x: norm.sf((off_f / x - a) / sd) + norm.cdf((-off_f / x - a) / sd)
    prec = [1 / t2 + (g * g).sum(0) for g in G]
    gz = [g.T @ z for g in G]
    lo_in, lo_out = np.log1p(-PRIOR), np.log(PRIOR)
    logs, hit, far = [P * lo_in], [np.zeros(P)], [np.zeros(P)]
    for p in range(P):                                             # only probe p moved
        v = 1 / prec[p]
        a, l = gz[p] * v, .5 * gz[p] ** 2 * v - .5 * np.log(prec[p] * t2) - np.log(K)
        w = np.exp(l - logsumexp(l))
        h, d = np.zeros(P), np.zeros(P)
        h[p], d[p] = w @ off(a, np.sqrt(v), now), w @ (a * now)
        logs.append((P - 1) * lo_in + lo_out + logsumexp(l))
        hit.append(h)
        far.append(d)
    if P == 2:                                                     # both moved, each in its own way
        c = G[0].T @ G[1]
        A, B = prec[0][:, None], prec[1][None, :]
        det = A * B - c * c
        g0, g1 = gz[0][:, None], gz[1][None, :]
        a0, a1 = (B * g0 - c * g1) / det, (A * g1 - c * g0) / det
        l = .5 * (g0 * a0 + g1 * a1) - .5 * np.log(det * t2 * t2) - 2 * np.log(K)
        w = np.exp(l - logsumexp(l))
        n0, n1 = np.broadcast_to(now[:, None], det.shape), np.broadcast_to(now[None, :], det.shape)
        hit.append(np.array([(w * off(a0, np.sqrt(B / det), n0)).sum(), (w * off(a1, np.sqrt(A / det), n1)).sum()]))
        far.append(np.array([(w * a0 * n0).sum(), (w * a1 * n1).sum()]))
        logs.append(2 * lo_out + logsumexp(l))
    w = np.exp(np.array(logs) - logsumexp(logs))
    return w @ np.array(hit), (w[1:] @ np.array(far[1:])) / max(w[1:].sum(), 1e-300)


def bayes_path(y: np.ndarray, fs: list[Forecast], last: int, width: np.ndarray, first: int = 0) -> dict[int, np.ndarray]:
    """{minute: P(off) for each probe}. A probe is only judged in a minute it was heard in."""
    P, out = len(y), {}
    for m, r, C, n in windows(y, fs, last):
        if m < first or not np.isfinite(r.reshape(P, n)[:, -1]).any():
            continue
        p, _ = posterior(r, widen(C, P, n, width), P, n)
        out[m] = np.where(np.isfinite(r.reshape(P, n)[:, -1]), p, 0.0)
    return out


# ---- the rivals ----------------------------------------------------------------------------------------------------------
def drift_path(y: np.ndarray, fs: list[Forecast], last: int, k: float) -> dict[int, tuple[float, float]]:
    """{minute: (largest upward sum, largest downward sum over the probes)}: how much faster, or slower, than the model's
    rise each probe has moved, less k F a minute. Minutes without readings are filled in, as in the pilot."""
    ok = [np.flatnonzero(np.isfinite(v)) for v in y]
    up, dn, out = np.zeros(len(y)), np.zeros(len(y)), {}
    raw = y
    y = np.array([np.interp(np.arange(len(v)), i, v[i]) for v, i in zip(y, ok)])
    for f in fs:
        w = warmed(raw, f.cut)
        for m in range(f.cut + LAG, min(last, f.cut + LAG + REFIT - 1) + 1):
            j = m - f.cut - 1
            d = np.where(w, y[:, m] - y[:, m - 1] - (f.mid[:, j] - f.mid[:, j - 1]), 0)
            up, dn = np.maximum(0, up + d - k), np.maximum(0, dn - d - k)
            out[m] = float(up.max()), float(dn.max())
    return out


def todays_rules(c: Cook, rs: list[Reading], ids: list[str], first: int, last: int) -> dict[str, set[int]]:
    """{rule: minutes its message is up}, minute by minute; the two notes from the fit are looked at every REFIT minutes."""
    meat = [r for r in rs if r.role == ProbeRole.MEAT and 0 <= c.minute(r.t) <= last]
    on: dict[str, set[int]] = {k: set() for k in ("moved", "stale", "poor fit", "runs hot", "disagree")}
    for mv in moved_probes(meat)[1].values():
        on["moved"] |= set(range(max(first, int(np.ceil(c.minute(mv.t)))), last + 1))
    by = {p: [r for r in meat if r.probe_id == p] for p in ids}
    for m in range(first, last + 1):
        now = c.at(m)
        latest = [max((r for r in v if r.t <= now), key=lambda r: r.t, default=None) for v in by.values()]
        latest = [r for r in latest if r is not None]
        if any(now - r.t > STALE_AFTER for r in latest):
            on["stale"].add(m)
        fresh = [r.temp_f for r in latest if now - r.t <= STALE_AFTER]
        if len(fresh) > 1 and max(fresh) - min(fresh) > DISAGREE_F:
            on["disagree"].add(m)
    for m in range(first + (-(first - START)) % REFIT, last + 1, REFIT):
        fit = engine_at(c, rs, m, m)._build(c.at(m)).fit
        up = set(range(m, min(last, m + REFIT - 1) + 1))
        if fit.chi2_red > 6 and fit.n_points >= 4:
            on["poor fit"] |= up
        if np.exp(fit.theta[1]) > 2.2:
            on["runs hot"] |= up
    return on


