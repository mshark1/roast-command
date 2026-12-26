"""CookEngine: readings + events in, Prediction out.

    eng = CookEngine(roast, plan)
    eng.add_event(PhaseEvent(t, Phase.LOW_ROAST, oven_setpoint_f=200))
    eng.add_reading(Reading(t, "manual-meat-1", ProbeRole.MEAT, 41.0, "manual"))
    pred = eng.predict(now)

Event conventions (all expressible with models.PhaseEvent):
* A phase change is a PhaseEvent with that phase.
* A set-point change without a phase change: PhaseEvent(t, <current phase>, oven_setpoint_f=X,
  note="setpoint").
* A door opening: PhaseEvent(t, <current phase>, note="door").

Pull time / core_forecast refer to the temperature at the fitted position of the coolest
meat probe (what the cook will actually see hit the pull temp); with one well-placed probe
this is the roast center. profile is the fitted radial profile right now.

A plan with a serving temperature (CookPlan.serve_temp_f): predict() also updates plan.pull_temp_f, on every
call until the pull. It is never locked, because a late oven change moves the rise in the rest a lot.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta

import numpy as np

from . import planner
from .fit import NFIX, PRIOR_SD_OVEN_AMB_C, PRIOR_SD_OVEN_C, Fitter, FitResult, Obs, bin_readings, structural_sd_min, t0_prior
from .models import (CookPlan, Phase, PhaseEvent, Prediction, ProbeRole, Reading, Roast, Status)
from .oven import OvenSchedule, air_series, oven_check, sear_oven_state
from .profiles import fixed_carryover_f, safe_spot, safe_temp_f, two_spots
from .physics import (IN, c2f, default_params, depth_profile, f2c, first_crossing, gray_band_in, roast_geometry, simulate, temp_at)
from .safecheck import safe_result
from .spikes import ProbeMove, moved_probes

DT = 60.0
HORIZON_MIN = 14 * 60
ENSEMBLE = 40
DISAGREE_F = 5.0
# No ahead/behind call or oven advice until the coolest probe is this far from its start to the pull
# temp. Before that the forecast is mostly the prior: in 40 simulated radio cooks 60 of 355 oven
# changes advised earlier pointed the wrong way, against 1 of 559 later.
# One exception: a cook that is late even at the early end of the range (p10) is called behind sooner (#123).
# In 160 simulated cooks (forecasts every 5 min with radio probes, else at each manual reading) p10 was more
# than 10 min later than the true pull in 1 of 1226 such early forecasts.
SETTLED_RISE = 0.2
NOWCAST_W = 0.5
NOWCAST_GAP_F = 25.0
STALE_AFTER = timedelta(minutes=3)   # a probe silent for longer is stale: shown as such, and the pull stops waiting for it
MANUAL_STALE_AFTER = timedelta(minutes=10)   # a hand check is made once, so the pull waits for it longer
WELL_PAST_F = 5.0   # this far past the pull temp, "on track" or "ahead" of dinner is no longer true of the roast (#196)
PAST_CLEAR_F = 2.0  # the status keeps saying "due" or "well past" until the meat reads this far below the line, so it does not flip
# The expected peak in the rest follows the probe once it has this much to go on: the model's rest curve
# is scaled to the rise read since the pull. On the 2026-12-20 pork rib roast (local log) the model's rise
# 12 min in was 1.35 times the probe's; on the 2026-12-19 beef cook 0.84 times. The clamp keeps one
# bad reading from sending it anywhere.
# PROVISIONAL: these values come from those two cooks only, and neither was logged to its peak. Check them
# against a cook logged through its whole rest (#128).
LIVE_PEAK_MIN = 5.0
LIVE_PEAK_RISE_F = 2.0
LIVE_PEAK_SCALE = (0.3, 2.0)
PULL_READING_S = 120   # a probe reading this close to the pull is its temperature at the pull


def _note_kind(e: PhaseEvent) -> str:
    return (e.note or "").strip().lower().split(" ")[0] if e.note else ""


def _max_age(r: Reading) -> timedelta:
    return MANUAL_STALE_AFTER if r.source == "manual" else STALE_AFTER


def _check_as(m: ProbeMove) -> str:
    """Where a hand check goes: not on the line of the typed-in probe that is in doubt."""
    return "Meat 2" if m.probe_id == "manual-meat-1" else "Meat 1"


def unsafe_pull_note(cut: str, pull_f: float) -> str | None:
    """The warning for a chosen pull temperature that may never reach the cut's safe minimum, or None."""
    safe, fixed = safe_temp_f(cut), fixed_carryover_f(cut)
    if safe is None or fixed is None or pull_f + fixed >= safe:
        return None
    return (f"NOT SAFE: pulling at {pull_f:.0f} F may never reach {safe:.0f} F. "
            f"Raise the pull temp to at least {safe - fixed:.0f} F.")


@dataclass
class _Forecast:
    """Everything derived from one fit, reused by the planner."""
    fit: FitResult
    air_c: np.ndarray
    sched: OvenSchedule
    now_step: float
    rho_pull: float


class CookEngine:
    def __init__(self, roast: Roast, plan: CookPlan):
        self.roast = roast
        self.plan = plan
        self.readings: list[Reading] = []
        self.events: list[PhaseEvent] = []
        self.base = default_params(roast, plan.convection)
        self.geom = roast_geometry(roast)
        self.fitter = Fitter(self.base, DT)
        self._warm: np.ndarray | None = None
        self._warm_key: tuple | None = None
        self._last_rec_sp: float | None = None
        self._last_rec_from_sp: float | None = None
        self._surely_late = False  # called behind before the forecast settled
        # what the last low-roast forecast said of the pull, so that a wobble does not flip the status; a restart forgets it
        self._was_due = self._well_past = False
        self._peak_cache: tuple[tuple, tuple[str, float, np.ndarray]] | None = None  # (inputs, result)
        # probe_id -> when the probe left this cook (moved to another one). Its readings stay in the
        # fit and the chart, but from then on the pull no longer waits for it or warns about it.
        self.released: dict[str, datetime] = {}

    # ------------------------------------------------------------------ inputs
    def add_reading(self, r: Reading) -> None:
        if r.t.tzinfo is None:
            raise ValueError("Reading.t must be timezone-aware")
        self.readings.append(r)
        if len(self.readings) > 1 and self.readings[-2].t > r.t:
            self.readings.sort(key=lambda x: x.t)

    def add_event(self, e: PhaseEvent) -> None:
        if e.t.tzinfo is None:
            raise ValueError("PhaseEvent.t must be timezone-aware")
        self.events.append(e)
        self.events.sort(key=lambda x: x.t)

    # ------------------------------------------------------------------ state
    def probe_moves(self, now: datetime | None = None) -> tuple[list[Reading], dict[str, ProbeMove]]:
        """`spikes.moved_probes` for this cook since the roast went in. Worked out from the readings each
        time, so it is the same after a resume or an undo."""
        return moved_probes(self._readings_in_cook(now))

    def first_jumps(self, now: datetime | None = None) -> dict[str, datetime]:
        """The last reading before each meat probe's first jump, as `probe_moves` finds it, also if a hand check has
        cleared it since. Readings after this may be from partway through the slip."""
        rs = self._readings_in_cook(now)
        # one probe at a time: only another line's hand check can clear a jump
        moves = [moved_probes(r for r in rs if r.probe_id == pid)[1] for pid in {r.probe_id for r in rs}]
        return {pid: m.began for found in moves for pid, m in found.items()}

    def _readings_in_cook(self, now: datetime | None) -> list[Reading]:
        t_in = self.t_in
        return [] if t_in is None else [
            r for r in self.readings if r.t >= t_in and (now is None or r.t <= now)
            and not (r.probe_id in self.released and self.released[r.probe_id] <= r.t)]

    def phase_at(self, t: datetime) -> Phase:
        ph = Phase.SETUP
        for e in self.events:
            if e.t <= t and _note_kind(e) not in ("door", "setpoint"):
                ph = e.phase
        return ph

    def phase_start(self, phase: Phase) -> datetime | None:
        for e in self.events:
            if e.phase == phase and _note_kind(e) not in ("door", "setpoint"):
                return e.t
        return None

    @property
    def t_in(self) -> datetime | None:
        return self.phase_start(Phase.LOW_ROAST)

    def rest_rising(self, now: datetime) -> bool:
        """True while a roast that was pulled and not seared may still be rising in the rest: up to the
        end of the model's rest curve (planner.REST_CURVE_EXTRA_MIN past the rest). Marking a cook done early must
        not freeze its expected peak."""
        pull = self.phase_start(Phase.REST) or self.phase_start(Phase.SEAR_PREHEAT)
        sear = self.phase_start(Phase.SEAR)
        if pull is None or (sear is not None and sear <= now):
            return False
        return now < pull + timedelta(minutes=planner.rest_minutes(self.plan) + planner.REST_CURVE_EXTRA_MIN)

    def schedule(self, t_in: datetime) -> OvenSchedule:
        sps: list[tuple[datetime, float]] = []
        first = None
        for e in self.events:
            if e.phase == Phase.LOW_ROAST and e.oven_setpoint_f is not None:
                if e.t <= t_in:
                    first = e.oven_setpoint_f
                else:
                    sps.append((e.t, float(e.oven_setpoint_f)))
            # leaving the low roast ends the schedule we model
        sp0 = first if first is not None else self.plan.low_oven_f
        sps = [(t_in, float(sp0))] + sps
        doors = [e.t for e in self.events if _note_kind(e) == "door" and e.t > t_in]
        amb = [(r.t, r.temp_f) for r in self.readings if r.role == ProbeRole.AMBIENT and r.t >= t_in]
        return OvenSchedule(t_in=t_in, setpoints=sps, doors=doors, ambient=amb,
                            preheated=not self.plan.cold_start)

    def meat_probe_ids(self) -> list[str]:
        ids: list[str] = []
        for r in self.readings:
            if r.role == ProbeRole.MEAT and r.probe_id not in ids:
                ids.append(r.probe_id)
        return ids

    # ------------------------------------------------------------------ predict
    def predict(self, now: datetime) -> Prediction:
        phase = self.phase_at(now)
        if phase != Phase.LOW_ROAST:
            self._was_due = self._well_past = False   # a pull that is undone starts from the reading
        if phase == Phase.SETUP:
            return self._predict_setup(now)
        if phase == Phase.LOW_ROAST:
            return self._predict_low(now)
        return self._predict_post(now, phase)

    # --- phase: setup (roast not in yet) ---------------------------------------
    def _predict_setup(self, now: datetime) -> Prediction:
        plan, roast = self.plan, self.roast
        meat = [r for r in self.readings if r.role == ProbeRole.MEAT and r.t <= now]
        start_f = meat[-1].temp_f if meat else roast.start_temp_f
        serve = planner.serve_target_f(plan, roast.cut)
        if serve is not None:
            plan.pull_temp_f = round(planner.prior_pull_temp_f(roast, plan, plan.low_oven_f, start_f), 1)
        q = planner.prior_cook_minutes(roast, plan, plan.low_oven_f, start_f)
        tgt = planner.target_pull_time(plan)
        # Too late for the planned put-in time: the range for a steered cook counts on going in by then.
        steered = tgt is not None and now + timedelta(minutes=planner.slow_side_minutes(q[1], q[2])) <= tgt
        lo, hi = planner.setup_range_minutes(roast, plan, plan.low_oven_f, q, steered, start_f)
        notes = [f"Not in the oven yet. Uncalibrated estimate at {plan.low_oven_f:.0f} F "
                 f"({planner.oven_start_text(plan)}): "
                 f"{_hm(q[1])} (80% range {_hm(lo)}-{_hm(hi)}{' if you follow the oven advice' if steered else ''}) from start temp "
                 f"{(start_f if start_f is not None else 38):.0f} F.",
                 oven_check(plan, self.readings, now)[1]]
        if serve is not None:
            notes.append(f"Pull at about {plan.pull_temp_f:.0f} F to serve at about {serve:.0f} F. "
                         "This is worked out again all through the cook." + self._low_pull_text())
        pull = now + timedelta(minutes=q[1])
        rec = None
        mvt = None
        status = Status.INSUFFICIENT_DATA
        if tgt is not None:
            pi = planner.put_in_time(roast, plan, plan.low_oven_f)
            if pi:
                put = pi["put_in_at"]
                mvt = (tgt - pull).total_seconds() / 60.0
                lead = (put - now).total_seconds() / 60.0
                if lead >= 0:
                    action = (f"Put the roast in the cold oven and turn it on to {plan.low_oven_f:.0f} F at {put:%H:%M}"
                              if plan.cold_start else
                              f"Put the roast in at {put:%H:%M} at {plan.low_oven_f:.0f} F (preheated)")
                    allow = planner.slow_side_minutes(pi["cook_min_p50"], pi["cook_min_p90"])
                    reason = (f"Plans on the slow side of the estimate ({_hm(pi['cook_min_p50'])} median, "
                              f"allowing {_hm(allow)}) to pull by {tgt:%H:%M}.")
                    rec = planner.Recommendation(plan.low_oven_f, action, reason)
                else:
                    # The colder of the reading and the planned start temp: a probe still in room air reads warm, and
                    # would make a late cook look on time.
                    planned_f = roast.start_temp_f if roast.start_temp_f is not None else 38.0
                    o = planner.oven_for_start(roast, plan, now, planned_f if start_f is None else min(start_f, planned_f))
                    # the forecast shown does count the warmer reading, so say why this can differ from it
                    basis = (f", counting from the planned {planned_f:.0f} F start,"
                             if start_f is not None and start_f > planned_f else "")
                    if o and not o["late"]:
                        used = round(o["buffer_used_min"])
                        action = (f"Put the roast in the cold oven now and turn it on to {o['oven_f']:.0f} F"
                                  if plan.cold_start else f"Put the roast in now at {o['oven_f']:.0f} F (preheated)")
                        warning = ""
                        if o["no_margin"]:
                            # in the action too: a page that dismissed the calm advice shows it again when that changes
                            action += ": almost no margin left"
                            warning = f"About an even chance dinner is late if the oven stays at {o['oven_f']:.0f} F" + (
                                ", and the plan has no hotter oven to catch up with. "
                                if plan.oven_max_f - o["oven_f"] < planner.MIN_CHANGE_F else ". ")
                        rec = planner.Recommendation(
                            o["oven_f"], action,
                            f"{warning}It is past the planned put-in time ({put:%H:%M}), but the most likely "
                            f"time{basis} still makes dinner if it goes in by {o['latest_start']:%H:%M}."
                            + (f" Going in now uses {used} min of your {plan.buffer_min:.0f} min buffer." if used else ""))
                    elif o:
                        ok = "" if o["feasible"] else " (cannot fully make up the time; expect a late dinner or short rest)"
                        rec = planner.Recommendation(
                            o["oven_f"], f"Running late: put it in NOW at {o['oven_f']:.0f} F"
                            f"{' (turn the oven on now)' if plan.cold_start else ''}{ok}",
                            f"At {plan.low_oven_f:.0f} F it most likely had to go in by {o['latest_start']:%H:%M} to make "
                            f"dinner{basis.rstrip(',')}.",
                            "Hotter oven = thicker gray (overcooked) band under the crust."
                            if o["oven_f"] > plan.low_oven_f and planner.shows_gray_band(plan, self.roast.cut) else "")
        return Prediction(
            computed_at=now, status=status, pull_time=pull,
            pull_time_lo=now + timedelta(minutes=lo), pull_time_hi=now + timedelta(minutes=hi),
            dinner_ready_time=planner.dinner_ready_from_pull(plan, pull),
            minutes_vs_target=mvt, recommendation=rec, core_forecast=[],
            profile=[(d, float(start_f if start_f is not None else 38.0)) for d in np.linspace(0, 1, 11).round(2).tolist()],
            fitted_params={"phase": Phase.SETUP.value, "geometry": self.geom.describe()}, notes=notes)

    # --- phase: low roast ------------------------------------------------------
    def _build(self, now: datetime) -> _Forecast:
        t_in = self.t_in
        assert t_in is not None
        sched = self.schedule(t_in)
        now_step = max(0.0, (now - t_in).total_seconds() / DT)
        steps = int(np.ceil(now_step)) + HORIZON_MIN
        air_f, off = air_series(sched, steps, DT)
        self._oven_offset = off
        air_c = f2c(air_f)
        ids = self.meat_probe_ids()
        meat = [r for r in self.readings if r.role == ProbeRole.MEAT and r.t <= now]
        # start temp prior: a meat reading taken around the time it went in
        first = None
        for r in meat:
            dtm = (r.t - t_in).total_seconds() / 60.0
            if -45 <= dtm <= 8:
                first = r.temp_f
                if dtm >= -5:
                    break
        t0m, t0s = t0_prior(self.roast.start_temp_f, first)
        ts, ys, used = [], [], []
        for pid in ids:
            rs = [r for r in meat if r.probe_id == pid and r.t >= t_in]
            if not rs:
                continue
            t = np.array([(r.t - t_in).total_seconds() for r in rs])
            y = f2c(np.array([r.temp_f for r in rs]))
            t, y = bin_readings(t, y)
            ts.append(t)
            ys.append(y)
            used.append(pid)
        obs = Obs(used, ts, ys)
        key = tuple(used)
        warm = self._warm if self._warm_key == key else None
        # a few manual ambient readings catch random points of the thermostat cycle, so the
        # offset they give is only trusted as more of them come in
        n_amb = len(sched.ambient)
        oven_sd = (max(PRIOR_SD_OVEN_AMB_C, PRIOR_SD_OVEN_C / np.sqrt(n_amb)) if n_amb else PRIOR_SD_OVEN_C)
        fit = self.fitter.fit(obs, air_c, t0m, t0s, warm=warm, oven_sd_c=oven_sd)
        self._warm, self._warm_key = fit.theta.copy(), key
        rho = fit.rho()
        rho_pull = float(rho.min()) if len(rho) else 0.0
        return _Forecast(fit, air_c, sched, now_step, rho_pull)

    def _simulate(self, fc: _Forecast, theta: np.ndarray, air_c: np.ndarray | None = None):
        p = fc.fit.params(self.base, theta)
        air = fc.air_c if air_c is None else air_c
        return p, simulate(p, theta[2], air + theta[3], DT)

    def _crossing(self, p, fld: np.ndarray, rho: float, now_step: float) -> tuple[float | None, float]:
        """(minutes after now when the spot at rho can be pulled, pull temp F), searching from now."""
        tc, pull_f = planner.pull_step(p, fld, rho, self.plan, self.roast.cut, int(np.floor(now_step)))
        return None if tc is None else max(0.0, (tc - now_step) * DT / 60.0), pull_f

    def _low_pull_text(self) -> str:
        """For a serving temperature whose pull is below what a typed pull temp may be: when it is safe to eat."""
        safe, fixed = safe_temp_f(self.roast.cut), fixed_carryover_f(self.roast.cut)
        if safe is None or fixed is None or self.plan.pull_temp_f + fixed >= safe:
            return ""
        return (f" That pull is under {safe - fixed:.0f} F, so don't carve until the coolest probe has read "
                f"{safe:.0f} F in the rest.")

    def _derived_pull_f(self, fc: _Forecast, p, fld: np.ndarray, at_crossing_f: float,
                        coolest: Reading | None) -> float:
        """The pull temp for a serving temperature: the one at the forecast pull, until the coolest probe gets
        there. From then on it is the one for a pull right now, at that probe's own spot."""
        if coolest is None:
            return round(at_crossing_f, 1)
        i = int(min(len(fld) - 1, round(fc.now_step)))
        rho = dict(zip(fc.fit.probe_ids, fc.fit.rho())).get(coolest.probe_id, fc.rho_pull)
        now_f = round(float(planner.pull_temps_f(p, fld[i:i + 1], float(rho), self.plan, self.roast.cut)[0]), 1)
        return now_f if coolest.temp_f >= min(now_f, at_crossing_f) else round(at_crossing_f, 1)

    def _outcome_fn(self, fc: _Forecast, now: datetime, median_shift_min: float):
        cache: dict[float, planner.SetpointOutcome] = {}

        def outcome(sp: float) -> planner.SetpointOutcome:
            sp = float(sp)
            if sp in cache:
                return cache[sp]
            sched = fc.sched.with_future_setpoint(now, sp)
            air_f, _ = air_series(sched, len(fc.air_c), DT)
            p, fld = self._simulate(fc, fc.fit.theta, f2c(air_f))
            m, _ = self._crossing(p, fld, fc.rho_pull, fc.now_step)
            if m is None:
                o = planner.SetpointOutcome(sp, None, 0.0)
            else:
                m2 = max(0.0, m + median_shift_min)
                end = int(min(len(fld) - 1, np.ceil(fc.now_step + m * 60 / DT)))
                peak = fld[: end + 1].max(axis=0)
                o = planner.SetpointOutcome(sp, now + timedelta(minutes=m2), gray_band_in(peak, p.radius_m, planner.GRAY_BAND_THRESHOLD_F))
            cache[sp] = o
            return o
        return outcome

    def _predict_low(self, now: datetime) -> Prediction:
        plan = self.plan
        fc = self._build(now)
        fit = fc.fit
        notes: list[str] = []
        t_in = self.t_in
        elapsed_min = (now - t_in).total_seconds() / 60.0

        # ensemble
        thetas = fit.samples(ENSEMBLE)
        cross = []
        map_fld = map_p = None
        for i, th in enumerate(thetas):
            p, fld = self._simulate(fc, th)
            rho_i = float(np.clip(th[NFIX:], 0, 0.75).min()) if len(th) > NFIX else 0.0
            m, pull_f = self._crossing(p, fld, rho_i, fc.now_step)
            cross.append(np.nan if m is None else m)
            if i == 0:
                map_fld, map_p, map_pull_f = fld, p, pull_f
        cross = np.array(cross)
        horizon = HORIZON_MIN
        never = np.isnan(cross)
        cross = np.where(never, horizon, cross)
        map_min = cross[0]
        med0 = float(np.median(cross))
        rng = np.random.default_rng(11)
        jitter = rng.standard_normal((len(cross), 5)) * structural_sd_min(med0)
        allc = np.maximum(0.0, (cross[:, None] + jitter).ravel())
        p10, p50, p90 = np.percentile(allc, [10, 50, 90])
        median_shift = p50 - map_min

        # observed: already at pull temp?
        meat_now = [r for r in self.readings if r.role == ProbeRole.MEAT and r.t <= now and r.t >= t_in]
        latest: dict[str, Reading] = {}
        for r in meat_now:
            if not (r.probe_id in self.released and self.released[r.probe_id] <= now):
                latest[r.probe_id] = r
        newest = max(latest.values(), key=lambda r: r.t, default=None)
        fresh = any(now - r.t <= _max_age(r) for r in latest.values())
        latest, silent = self._split_silent(latest)
        pull_now = in_doubt = False
        serve = planner.serve_target_f(plan, self.roast.cut)
        coolest = min(latest.values(), key=lambda r: r.temp_f, default=None)
        if serve is not None:
            plan.pull_temp_f = self._derived_pull_f(fc, map_p, map_fld, map_pull_f, coolest)
        if latest:
            if coolest.temp_f >= plan.pull_temp_f:
                pull_now = True
                p10 = p50 = p90 = 0.0
                # the alarm still sounds for a probe that may have moved: a missed real one is bad too
                move = self.probe_moves(now)[1].get(coolest.probe_id)
                in_doubt = move is not None
                doubt = "" if move is None else (
                    f", but it jumped {move.to_f - move.from_f:.0f} F at {move.t:%H:%M} and may have moved. "
                    "Check the middle with another thermometer before you pull")
                notes.append(f"PULL NOW: coolest meat probe reads {coolest.temp_f:.0f} F "
                             f"(target {plan.pull_temp_f:.0f} F){doubt}.")
        # past due by the model: a forecast can only say "now" from here on, so say that it is overdue (#195)
        s_pull = temp_at(map_fld, fc.rho_pull)
        i_now = int(min(len(map_fld) - 1, round(fc.now_step)))
        est_f = float(c2f(float(s_pull[i_now])))
        check_now = est_f >= plan.pull_temp_f and not pull_now and not fresh
        if check_now:
            p10 = p50 = 0.0
            step = first_crossing(np.arange(i_now + 1.0), s_pull[:i_now + 1], f2c(plan.pull_temp_f))
            since = t_in + timedelta(seconds=step * DT)
            why = ("no meat reading yet" if newest is None else
                   f"no meat reading for {(now - newest.t).total_seconds() / 60:.0f} min")
            notes.append(f"CHECK NOW: {why}. By the model's estimate the roast reached its {plan.pull_temp_f:.0f} F pull at "
                         f"about {since:%H:%M} and is probably at about {est_f:.0f} F. Check it with a thermometer.")
        notes.extend(self._silent_notes(silent, now, pull_now))
        if not pull_now and not check_now and latest and NOWCAST_W > 0:
            shift = self._nowcast_shift(meat_now, min(latest.values(), key=lambda r: r.temp_f), now, float(p50))
            p10, p50, p90 = (max(0.0, float(x) + shift) for x in (p10, p50, p90))
        if never.mean() > 0.5 and not pull_now:
            notes.append("At the current oven setting the model never reaches pull temp. Check the oven.")

        pull = now + timedelta(minutes=float(p50))
        lo = now + timedelta(minutes=float(p10))
        hi = now + timedelta(minutes=float(p90))
        n_bins = fit.n_points
        enough = n_bins >= 2 and elapsed_min >= 20 and len(meat_now) >= 2
        start_f = float(c2f(float(fit.theta[2])))
        settle_f = start_f + SETTLED_RISE * (plan.pull_temp_f - start_f)
        settled = enough and (pull_now or coolest.temp_f >= settle_f)
        tgt = planner.target_pull_time(plan)
        mvt = (tgt - pull).total_seconds() / 60.0 if tgt else None
        # too early to trust the middle of the forecast, but even its early end misses the target: by the
        # on-track band to make the call, then by anything at all to keep it, so it does not come and go
        self._surely_late = (enough and not settled and tgt is not None and lo > tgt + timedelta(
            minutes=0.0 if self._surely_late else planner.status_tolerance_min(float(p10))))
        can_advise = settled or self._surely_late
        status = planner.classify(mvt, float(p50), can_advise)

        pull_due = None
        well_past = False
        if pull_now or check_now:
            read = coolest if pull_now else newest
            # an old reading, typed in or from a probe that died: the meat has gone on heating since
            guess = not pull_now or now - read.t > STALE_AFTER
            # a probe that may have moved says nothing certain about the meat: only the model does (#194)
            meat_f = est_f if not pull_now or in_doubt else max(est_f, read.temp_f) if guess else read.temp_f
            past_f = meat_f - plan.pull_temp_f
            well_past = past_f >= WELL_PAST_F - (PAST_CLEAR_F if self._well_past else 0.0)
            pull_due = {"reading": pull_now, "estimated": guess, "doubt": in_doubt, "past_f": round(past_f, 1), "estimate_f": round(est_f, 1),
                        "read_f": None if read is None else round(read.temp_f, 1),
                        "read_min": None if read is None else round((now - read.t).total_seconds() / 60.0, 1),
                        "read_at": None if read is None else read.t.isoformat(),
                        "since": since.isoformat() if check_now else None, "well_past": well_past}
            if well_past:   # late for the roast, whatever dinner says; and not by any number of dinner minutes
                status, mvt = Status.BEHIND, None
            elif in_doubt:   # neither "past it" nor "on track": it is not known until the probe is checked
                status, mvt = Status.INSUFFICIENT_DATA, None
            self._was_due = not in_doubt
        else:
            self._was_due = self._was_due and coolest is not None and coolest.temp_f >= plan.pull_temp_f - PAST_CLEAR_F
        self._well_past = well_past
        if self._was_due and status == Status.AHEAD:   # the roast is ready now: no time in hand, however late dinner is
            status, mvt = Status.ON_TRACK, None

        # recommendation
        current_sp = fc.sched.setpoint_at(now)
        if self._last_rec_from_sp is not None and current_sp != self._last_rec_from_sp:
            self._last_rec_sp = None  # user changed the oven: start fresh
        outcome = self._outcome_fn(fc, now, median_shift)
        rec = None if pull_now or check_now else planner.recommend(
            plan, now, current_sp, pull, float(p50), outcome, self._last_rec_sp, can_advise, cut=self.roast.cut,
            pull_due=est_f >= plan.pull_temp_f or p50 < 1.0)
        if rec is not None and rec.oven_setpoint_f != current_sp:
            self._last_rec_sp, self._last_rec_from_sp = rec.oven_setpoint_f, current_sp
        elif rec is not None:
            self._last_rec_sp = None
        if rec is not None and not rec.gray_band_note and planner.shows_gray_band(plan, self.roast.cut):
            o = outcome(current_sp)
            rec.gray_band_note = f"Est. gray band (>{planner.GRAY_BAND_THRESHOLD_F:.0f} F) at {current_sp:.0f} F: ~{o.gray_band_in:.2f} in."

        # forecast curve & profile (MAP)
        end_step = int(min(len(map_fld) - 1, np.ceil(fc.now_step + (map_min + 20) * 60 / DT)))
        core = []
        for i in range(i_now, end_step + 1, 5):
            core.append((t_in + timedelta(seconds=i * DT), round(float(c2f(float(s_pull[i]))), 1)))
        profile = depth_profile(map_fld[i_now])

        # carryover from the MAP state at pull
        i_pull = int(min(len(map_fld) - 1, round(fc.now_step + map_min * 60 / DT)))
        rest_min = plan.rest_min if serve is None else planner.rest_minutes(plan)
        co, co_peak, co_t = planner.carryover_f(map_p, map_fld[i_pull], fc.rho_pull, rest_min,
                                                uncovered=plan.rest_uncovered)
        fixed = fixed_carryover_f(self.roast.cut)
        if serve is not None:
            counted = float(planner.counted_rise_f(self.roast.cut, co))
            held = (plan.pull_temp_f <= planner.min_pull_f(self.roast.cut)
                    and plan.pull_temp_f + counted > serve + 0.5)
            if not held:
                counted = serve - plan.pull_temp_f
            text = (f"Pull at about {plan.pull_temp_f:.0f} F to serve at about {serve:.0f} F: counts on "
                    f"+{counted:.0f} F in the {rest_min:.0f} min rest.")
            if held:
                text += f" The pull is never set below {plan.pull_temp_f:.0f} F, so it may be served hotter."
            if fixed is not None:
                text += " A cautious guess, not a prediction: go by the probe."
            notes.append(text + self._low_pull_text())
            co = counted
        elif fixed is None:
            notes.append(f"Expected carryover: +{co:.0f} F by the end of a {plan.rest_min:.0f} min "
                         f"{'uncovered ' if plan.rest_uncovered else ''}rest "
                         f"(peak +{co_peak:.0f} F ~{co_t:.0f} min after pull).")
        else:
            co = fixed
            notes.append(f"Count on about +{co:.0f} F while it rests (rule of thumb, not a prediction). "
                         "Go by the probe.")
        safe = safe_temp_f(self.roast.cut)
        if serve is not None:  # its pull is below this check's limit by design: at least Cut.serve_min_pull_f
            if safe is not None and serve < safe:   # refused when entered (limits.check_serve_temp)
                notes.append(f"NOT SAFE: serving at {serve:.0f} F. It must reach {safe:.0f} F.")
        elif unsafe := unsafe_pull_note(self.roast.cut, plan.pull_temp_f):
            notes.append(unsafe)

        # probe sanity
        notes.extend(self._probe_notes(latest, fit))
        if not enough:
            notes.append("Early: estimate is mostly from the roast's measurements; it firms up after "
                         "a few readings and ~30-60 min of cooking.")
        elif self._surely_late:
            notes.append("Still learning how fast this roast heats, but even the early end of the estimate "
                         "misses the dinner target.")
        elif not settled:
            notes.append(f"Still learning how fast this roast heats. Oven advice starts when the coolest "
                         f"meat probe reaches about {settle_f:.0f} F.")
        if fit.chi2_red > 6 and fit.n_points >= 4:
            notes.append("Readings fit the model poorly (probe moved? oven changed without telling me?).")
        if self.base.h and np.exp(fit.theta[1]) > 2.2:
            notes.append("Heating much faster than expected: oven may run hot or probe is near the surface.")
        off = getattr(self, "_oven_offset", 0.0)
        if abs(off) >= 15:
            notes.append(f"Ambient probe says the oven runs {abs(off):.0f} F {'hot' if off > 0 else 'cool'} vs the dial.")

        fp = {
            "phase": Phase.LOW_ROAST.value,
            "elapsed_min": round(elapsed_min, 1),
            "radius_mult": round(float(np.exp(fit.theta[0])), 3),
            "effective_radius_in": round(map_p.radius_m / IN, 2),
            "h_w_m2k": round(map_p.h, 1),
            "start_temp_f": round(float(c2f(float(fit.theta[2]))), 1),
            "probe_depth_frac": {pid: round(float(1 - r), 2) for pid, r in zip(fit.probe_ids, fit.rho())},
            "pull_probe_rho": round(fc.rho_pull, 2),
            "n_points": fit.n_points,
            "chi2_red": round(fit.chi2_red, 2),
            "oven_offset_f": round(off + float(fit.theta[3]) * 9 / 5, 1),
            "oven_setpoint_f": current_sp,
            "carryover_f": round(co, 1),
            # nothing to add the rise to without a meat probe, or if the model never gets to pull temp;
            # no peak for a rule-of-thumb carryover either: it is not a prediction (see _carryover_peak)
            "peak_temp_f": (round(max(plan.pull_temp_f, coolest.temp_f) + co_peak, 1)
                            if latest and not never[0] and fixed is None else None),
            "target_pull_time": tgt.isoformat() if tgt else None,
            "pull_due": pull_due,
            "coolest_f": None if coolest is None else round(coolest.temp_f, 1),
            "geometry": self.geom.describe(),
        }
        return Prediction(computed_at=now, status=status, pull_time=pull, pull_time_lo=lo, pull_time_hi=hi,
                          dinner_ready_time=planner.dinner_ready_from_pull(plan, pull),
                          minutes_vs_target=None if mvt is None else round(mvt, 1),
                          recommendation=rec, core_forecast=core, profile=profile,
                          fitted_params=fp, notes=notes)

    def _nowcast_shift(self, meat_now: list[Reading], coolest: Reading, now: datetime, p50: float) -> float:
        """Near the end, blend in a local linear extrapolation of the coolest probe.

        The physics fit tends to run slightly late in the last stretch, a straight-line
        extrapolation slightly early (heating decelerates); a partial blend cancels most of
        both. Weight ramps from 0 at NOWCAST_GAP_F below pull to NOWCAST_W at pull.
        """
        pull_f = self.plan.pull_temp_f
        rs = [r for r in meat_now if r.probe_id == coolest.probe_id and r.t >= now - timedelta(minutes=50)]
        if len(rs) < 3 or (rs[-1].t - rs[0].t).total_seconds() < 20 * 60:
            return 0.0
        x = np.array([(r.t - now).total_seconds() / 60 for r in rs])
        y = np.array([r.temp_f for r in rs])
        slope, icpt = np.polyfit(x, y, 1)
        if slope <= 0.05:
            return 0.0
        t_lin = max(0.0, (pull_f - icpt) / slope)
        gap = pull_f - coolest.temp_f
        w = NOWCAST_W * float(np.clip(1 - gap / NOWCAST_GAP_F, 0.0, 1.0))
        return w * (t_lin - p50)

    @staticmethod
    def _split_silent(latest: dict[str, Reading]) -> tuple[dict[str, Reading], list[Reading]]:
        """(the readings that decide the pull, the ones too old to).

        An old reading is lower than the meat is now, so as "the coolest probe" it would hold back
        PULL NOW for good. Age counts from the newest meat reading, not from now: typed-in cooks have
        long gaps, and when every probe goes silent their last readings must still count, or the alarm
        would stop just then. A hand check of a colder spot isn't repeated every few seconds like a radio
        reading, so it counts for longer.
        """
        newest = max((r.t for r in latest.values()), default=None)
        fresh = {pid: r for pid, r in latest.items() if newest - r.t <= _max_age(r)}
        return fresh, [r for pid, r in latest.items() if pid not in fresh]

    def _silent_notes(self, silent: list[Reading], now: datetime, pull_now: bool) -> list[str]:
        """Name the probes the pull no longer waits for. A typed-in reading is a single check and not
        expected to repeat, so it is only mentioned when it could have held back the pull."""
        return [f"{r.probe_id} last read {r.temp_f:.0f} F {(now - r.t).total_seconds() / 60:.0f} min ago, so the pull "
                "no longer waits for it. That spot may be colder: check it by hand before you pull."
                for r in silent if r.source != "manual" or (pull_now and r.temp_f < self.plan.pull_temp_f)]

    def _probe_notes(self, latest: dict[str, Reading], fit: FitResult) -> list[str]:
        notes = []
        if len(latest) >= 2:
            items = sorted(latest.values(), key=lambda r: r.temp_f)
            cool, hot = items[0], items[-1]
            if abs((hot.t - cool.t).total_seconds()) <= 20 * 60 and hot.temp_f - cool.temp_f > DISAGREE_F:
                if two_spots(self.roast.cut):
                    return [f"{cool.probe_id} is the slower spot ({cool.temp_f:.0f} F, {hot.probe_id} "
                            f"{hot.temp_f:.0f} F): the pull waits for it."]
                notes.append(f"Meat probe {hot.probe_id} reads {hot.temp_f - cool.temp_f:.0f} F hotter than "
                             f"{cool.probe_id}: likely off-center. Using {cool.probe_id} (cooler = closer to "
                             f"center) for the pull. Consider re-seating {hot.probe_id}.")
        return notes

    # --- phases after the low roast ---------------------------------------------
    def sear_oven(self, now: datetime) -> tuple[str, float | None, float]:
        """("hot" | "low" | "unknown", last oven probe reading, sear temperature) since the preheat was marked,
        or since the pull if it was not, or if the oven was already hot at the mark: marking it must not make a
        hot oven look cold. The one check behind the forecast, the notes and alerts.step_alerts.
        The sear temperature is the set point logged with the preheat, else the plan's."""
        target = next((e.oven_setpoint_f for e in reversed(self.events) if e.phase == Phase.SEAR_PREHEAT and e.t <= now
                       and e.oven_setpoint_f is not None), self.plan.sear_oven_f)
        pre, pull = self.phase_start(Phase.SEAR_PREHEAT), self.phase_start(Phase.REST)
        since = pre or pull
        if since is None:
            return "unknown", None, target
        if pre and pull and pull < pre and sear_oven_state(self.readings, pull, target, pre)[0] == "hot":
            since = pull
        return *sear_oven_state(self.readings, since, target, now), target

    def rest_oven(self, now: datetime) -> dict[str, str | bool | float | None] | None:
        """What to do about the sear oven in the rest and the preheat, or None in any other phase and for a cook with no sear.

        The one answer behind the rest note and the pages (state `rest_oven`), from `sear_oven`. `step`:
        "in" (at sear temperature: roast in when the rest ends, or now if `rest_over`), "check" (the rest is over and so
        is the planned preheat, with no recent oven reading, so it may be there already), "heating" (not there, preheat
        marked; also with no oven reading until the planned preheat is over, as the alarm waits), "heat" (not there).
        """
        pull = self.phase_start(Phase.REST)
        if self.phase_at(now) not in (Phase.REST, Phase.SEAR_PREHEAT) or pull is None or not planner.has_sear(self.plan):
            return None
        over = now >= pull + timedelta(minutes=self.plan.rest_min)
        pre = self.phase_start(Phase.SEAR_PREHEAT)
        marked = pre is not None
        oven, oven_f, target = self.sear_oven(now)
        # with no oven reading the alarm and the note go by the clock: the rest and the planned preheat (alerts "heated")
        checked = over and (not marked or now >= pre + timedelta(minutes=self.plan.sear_preheat_min))
        step = "in" if oven == "hot" else "check" if oven == "unknown" and checked else "heating" if marked else "heat"
        return {"step": step, "rest_over": over, "marked": marked, "target_f": target, "oven_f": oven_f}

    def _rest_oven_note(self, now: datetime, pull: datetime) -> str:
        """The rest note of a cook with a sear. The action comes first: the event log cuts notes at 90 characters."""
        plan, ro = self.plan, self.rest_oven(now)
        end = pull + timedelta(minutes=plan.rest_min)
        step, over, target, oven_f = ro["step"], ro["rest_over"], ro["target_f"], ro["oven_f"]
        takes, sear = f"~{plan.sear_preheat_min:.0f} min", f"sear ~{plan.sear_min:.0f} min"
        reads = "" if oven_f is None else f" The oven probe now reads {oven_f:.0f} F."
        if step == "check":
            wait = "wait until it is" if ro["marked"] else f"heat it first ({takes})"
            return f"Rest is over: check the oven. If it is at {target:.0f} F, roast in now; if not, {wait}. Then {sear}."
        if step == "in" and over:
            return f"Rest is over: roast in now, and {sear}. The oven has reached sear temp (probe now {oven_f:.0f} F)."
        if step == "in":
            todo = f"oven reached sear temp: roast in when the rest ends at {end:%H:%M}, and {sear}."
        elif step == "heating" and over and oven_f is not None:   # as the "oven-late" alarm: an oven that levels off lower must not hold up the sear
            todo = f"keep the oven heating to {target:.0f} F, or sear now if it has stopped climbing. S{sear[1:]}."
        elif step == "heating":
            todo = f"keep the oven heating to {target:.0f} F, then {sear}."
        else:
            todo = f"heat the oven to {target:.0f} F now ({takes}), then {sear}."
        if over:
            return f"Rest is over: {todo}{reads}"
        # never "0 min left" while the rest is still running
        left = max(1.0, (end - now).total_seconds() / 60)
        return f"Resting: {left:.0f} min left. {todo[0].upper()}{todo[1:]}{reads}"

    def post_pull_times(self, pull: datetime, now: datetime) -> tuple[datetime | None, datetime | None, datetime]:
        """(preheat start, sear start, done): actual where logged, else estimated.

        The single source for "dinner ready" (predictions and the server's schedule). The oven
        preheats during the rest; a preheat that hasn't been logged can't start before `now`, but
        an oven probe that reads sear temperature means none is needed.
        Without a sear, preheat and sear are None and dinner is ready when the rest ends.
        """
        plan = self.plan
        if not planner.has_sear(plan):
            return None, None, (self.phase_start(Phase.DONE)
                                or max(pull + timedelta(minutes=plan.rest_min), now))
        pre, sear = self.phase_start(Phase.SEAR_PREHEAT), self.phase_start(Phase.SEAR)
        if pre is None:
            pre = pull if sear else max(pull, now)
        if sear is None:
            hot_at = now if self.sear_oven(now)[0] == "hot" else max(now, pre + timedelta(minutes=plan.sear_preheat_min))
            sear = max(pull + timedelta(minutes=plan.rest_min), hot_at)
        done = self.phase_start(Phase.DONE) or sear + timedelta(minutes=plan.sear_min)
        return pre, sear, done

    def _safe_note(self, pull: datetime, now: datetime, safe: float) -> str:
        """Has the coolest meat probe reached the safe temperature? The same rule as the debrief (`safecheck`): a low
        hand check from just before the pull counts too, until the rest shows that spot is safe (#235)."""
        # unlike the debrief, a reading in the sear counts: the probe comes out for it, so the first safe reading can
        # come from a hand check then
        trusted, moves = self.probe_moves(now)
        peaks, doubt, _ = safe_result([r for r in self.readings if r.t <= now], self.meat_probe_ids(), trusted, moves,
                                      self.first_jumps(now), pull, None, safe)
        if doubt is not None:
            return (f"NOT SAFE YET: {doubt.probe_id} jumped {doubt.to_f - doubt.from_f:.0f} F at {doubt.t:%H:%M} and may "
                    f"have moved, so it does not count. Check {safe_spot(self.roast.cut)} with another thermometer and "
                    f"enter it as {_check_as(doubt)}: it needs {safe:.0f} F.")
        low = min(peaks.values(), default=None)
        if low is not None and low < safe:
            lowest = min(peaks, key=peaks.__getitem__)
            hand = [r for r in self.readings if r.probe_id == lowest and r.source == "manual" and r.t <= now and r.temp_f == low]
            if hand and lowest.startswith("manual-meat-"):   # the low number is a hand check: say which, and where to enter the next
                return (f"NOT SAFE YET: your hand check read {low:.0f} F at {hand[-1].t:%H:%M}, needs {safe:.0f} F. Check "
                        f"{safe_spot(self.roast.cut)} again and enter it as Meat {lowest.rsplit('-', 1)[1]}.")
        if low is None or low < safe:
            seen = "no reading since the pull" if low is None else f"peak so far {low:.0f} F"
            return (f"NOT SAFE YET: {seen}, needs {safe:.0f} F. Check {safe_spot(self.roast.cut)} before "
                    "carving; if it stalls, put it back in the oven.")
        if len(peaks) > 1:
            return f"Reached {safe:.0f} F at all {len(peaks)} meat probes."
        return f"Reached {safe:.0f} F at the probe." + (" Check the thigh too before carving." if two_spots(self.roast.cut) else "")

    # scripts/post_roast.py also calls this: if you rename it or change what it returns, change it there too
    def _rest_model(self, pull: datetime) -> tuple[str, float, np.ndarray] | None:
        """(pull probe id, fitted temp F at that probe at the pull, model rise F a minute from the pull).

        Refits the low roast from what was logged up to the pull, so it is the same after a
        resume and is not disturbed by rest or sear readings. None if there is nothing to fit.
        """
        t_in = self.t_in
        before = [r for r in self.readings if r.t <= pull]
        if t_in is None or pull <= t_in or not any(r.role == ProbeRole.MEAT and r.t >= t_in for r in before):
            return None
        # one fit per pull: redo it only when something it depends on changed (undo, late entries, plan)
        events = [e for e in self.events if e.t <= pull]
        key = (pull, before, events, replace(self.plan))
        if self._peak_cache is None or self._peak_cache[0] != key:
            eng = CookEngine(self.roast, self.plan)
            eng.readings, eng.events = before, events
            fc = eng._build(pull)
            p, fld = eng._simulate(fc, fc.fit.theta)
            at_pull, rho = fld[round(fc.now_step)], fc.rho_pull
            rise = planner.rest_rise_f(p, at_pull, rho, planner.rest_minutes(self.plan),
                                       uncovered=self.plan.rest_uncovered)
            pid = fc.fit.probe_ids[int(np.argmin(fc.fit.rho()))]
            self._peak_cache = key, (pid, float(c2f(temp_at(at_pull[None, :], rho)[0])), rise)
        return self._peak_cache[1]

    def _carryover_peak(self, pull: datetime, now: datetime) -> tuple[str, float, datetime, bool] | None:
        """(pull probe id, predicted peak F, when, live) for a roast pulled at `pull`.

        live = the model's rest curve was scaled to the rise that probe has read since the pull, which
        needs LIVE_PEAK_MIN of rest and a rise of LIVE_PEAK_RISE_F. Readings from the sear on don't count.
        Before that the peak is the model's alone, which is None for a cut with a fixed carryover:
        the rule of thumb is there because the model's rise is not trusted. Never for a bird
        (two_spots): it is hollow, so the curve has the wrong shape and no scale fixes it.
        A silent probe keeps its last scale, whatever its age: the rest goes on without it. One that reads
        less than LIVE_PEAK_RISE_F above the pull again (out of the meat) is no longer followed.
        """
        if two_spots(self.roast.cut):
            return None
        model = self._rest_model(pull)
        if model is None:
            return None
        pid, fitted, rise = model
        end = min(now, self.phase_start(Phase.SEAR) or now)
        rs = [r for r in self.readings if r.probe_id == pid and r.role == ProbeRole.MEAT]
        # its own reading at the pull, the last one before it if there is one (after it, it has started to rise)
        near = [r for r in rs if abs((r.t - pull).total_seconds()) <= PULL_READING_S]
        near.sort(key=lambda r: (r.t > pull, abs((r.t - pull).total_seconds())))
        base = near[0].temp_f if near else fitted
        rest = [r for r in rs if pull < r.t <= end]
        minutes = np.array([(r.t - pull).total_seconds() / 60 for r in rest])
        y = np.array([r.temp_f - base for r in rest])
        live = bool(len(rest)) and minutes[-1] >= LIVE_PEAK_MIN and y[-1] >= LIVE_PEAK_RISE_F
        if live:
            m = np.interp(minutes, np.arange(len(rise)), rise)
            k = float(np.clip(m @ y / max(m @ m, 1e-9), *LIVE_PEAK_SCALE))
        elif fixed_carryover_f(self.roast.cut) is not None:
            return None
        else:
            k, base = 1.0, fitted
        i = int(np.argmax(rise))
        return pid, base + k * float(rise[i]), pull + timedelta(minutes=i), live

    def _predict_post(self, now: datetime, phase: Phase) -> Prediction:
        plan = self.plan
        logged_pull = self.phase_start(Phase.REST) or self.phase_start(Phase.SEAR_PREHEAT)
        pull = logged_pull or now
        notes: list[str] = []
        _, sear, ready = self.post_pull_times(pull, now)
        trusted, _ = self.probe_moves(now)
        meat = [r for r in trusted if r.t >= pull]
        safe = safe_temp_f(self.roast.cut)
        if safe is not None:
            # marked done with no pull logged: the pull is when it was marked, not now (now moves, and the note flipped
            # from "Reached" back to "NOT SAFE YET" when the last reading was 10 minutes old)
            notes.append(self._safe_note(logged_pull or self.phase_start(Phase.DONE) or now, now, safe))
        if phase == Phase.REST and not planner.has_sear(plan):
            rest_left = (pull + timedelta(minutes=plan.rest_min) - now).total_seconds() / 60
            notes.append(f"Resting: {max(0, rest_left):.0f} min left, probe left in. Then carve and serve.")
        elif phase == Phase.REST:
            if plan.rest_uncovered:
                notes.append("Rest uncovered in a warm spot, probe left in: the peak it reaches is the final "
                             "internal temp. Remove the probe before the sear.")
            notes.append(self._rest_oven_note(now, pull))
        elif phase == Phase.SEAR_PREHEAT:
            oven, _, target = self.sear_oven(now)
            if oven == "unknown" and sear <= now:   # as the alert: go by the clock, but look at the oven first
                notes.append(f"Check that the oven is at {target:.0f} F, then roast in! The rest and the planned "
                             "preheat are over, and there is no recent oven probe reading.")
            elif oven != "hot":
                ro = self.rest_oven(now)
                # the rest is over and the oven reads low: the same words as the pages and the "oven-late" alarm
                notes.append(self._rest_oven_note(now, pull) if ro and ro["rest_over"] and oven == "low"
                             else "Preheating for the sear.")
            elif sear > now:
                notes.append(f"Oven is at sear temp: roast in when the rest ends at {sear:%H:%M}.")
            else:
                notes.append("Oven is at sear temp: roast in!")
        elif phase == Phase.SEAR:
            notes.append(f"Searing: out at {ready:%H:%M}.")
        else:
            notes.append("Done. Enjoy!")
        mvt = None
        status = Status.ON_TRACK
        if plan.dinner_time:
            # + = ahead, as in the low roast, but of the dinner time itself: the buffer is slack for the
            # roast, and that is over (#243)
            mvt = (plan.dinner_time - ready).total_seconds() / 60.0
            status = planner.classify(mvt, 0.0, True)
        if meat:
            peak = max(r.temp_f for r in meat)
            notes.append(f"Meat peak since pull: {peak:.0f} F.")
        peak_f = None
        carry = self._carryover_peak(logged_pull, now) if logged_pull else None
        if carry:
            # never below what the same probe has already read in the rest; the sear is not carryover
            pid, peak_f, peak_t, live = carry
            sear_t = self.phase_start(Phase.SEAR)
            seen = [r.temp_f for r in meat if r.probe_id == pid and (sear_t is None or r.t < sear_t)]
            peak_f = round(max([peak_f] + seen), 1)
            if live and (sear_t is None or sear_t > now):
                when = f" around {peak_t:%H:%M}" if peak_t > now else ""
                notes.append(f"Expected peak ~{peak_f:.0f} F{when}, from how fast it has risen since the pull.")
        return Prediction(computed_at=now, status=status, pull_time=pull, pull_time_lo=pull, pull_time_hi=pull,
                          dinner_ready_time=ready, minutes_vs_target=None if mvt is None else round(mvt, 1),
                          recommendation=None, fitted_params={"phase": phase.value, "peak_temp_f": peak_f}, notes=notes)


def _hm(minutes: float) -> str:
    m = int(round(minutes))
    return f"{m // 60}h{m % 60:02d}m"
