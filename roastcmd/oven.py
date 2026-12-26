"""Oven air-temperature model: set-point schedule -> air temperature over time.

Used when there is no (or only sparse) ambient-probe data, and for the future part of every
forecast. Captures the things that matter at minute resolution:

* preheated oven at the set point when the roast goes in, with a door-opening dip,
* finite heating rate when the set point is raised, slow passive cooling when lowered,
* door openings (dip + recovery),
* a constant oven calibration offset estimated from ambient readings when available
  (thermostat cycling averages out over the roast's long time constant).

All temperatures here are deg F.
"""
from __future__ import annotations

import math
from bisect import bisect_left
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np

from .models import CookPlan, ProbeRole, Reading

ROOM_F = 70.0
HEAT_RATE_F_PER_MIN = 12.0       # typical electric/gas oven climbing at low temps
COOL_TAU_MIN = 60.0              # passive cooling toward room with door closed
DOOR_DIP_FRAC = 0.30             # fraction of (oven - room) lost when door is opened ~30 s
MAX_OFFSET_F = 60.0
OFFSET_WINDOW_MIN = 45.0         # several thermostat cycles (they run 5 to 20 min)
# Cold start (roast in a cold oven, then switched on): air climbs ~15 F/min (70 -> 250 F in
# ~12 min) but the walls, which supply about half the heat by radiation, lag behind.
COLD_HEAT_RATE_F_PER_MIN = 15.0
WALL_TAU_MIN = 30.0
WALL_SHARE = 0.45

# Is the oven what the plan assumes, before the roast goes in (#49)? On the first real cook the air climbed
# about 17 F/min, then mostly stayed within 20 F of the set point as the thermostat cycled. So a climbing
# oven crosses this band in about 3 min, and one that stays in it for 5 is holding.
READY_BAND_F = 25.0
READY_HOLD_MIN = 5.0
# The forecast for a preheated oven assumes the walls are hot too (nominal_air), and they heat far more slowly
# than the air (WALL_TAU_MIN). So after the air has held for READY_HOLD_MIN the check says the air is up to
# temperature and to give the walls longer, and only calls the oven ready (and chimes) once the air has held this
# long. Reasoned from the model and common preheat advice, not measured: the next real preheat should check it.
WALLS_HOLD_MIN = 15.0
# Holding also means it has stopped moving: a slow climb (a lagging probe, a slow oven) or a slow cool can sit in a
# 25 F span for 10 min. The drift is fitted over 20 min so that thermostat cycles (5 to 20 min) mostly average out.
HOLDING_SLOPE_F_PER_MIN = 0.75
HOLDING_SLOPE_WINDOW_MIN = 20.0
COLD_MAX_F = 100.0               # a cold start from warmer than this heats the roast sooner than forecast
OFF_TARGET_MIN = 10.0            # holding this long outside the band: it will not get there by waiting
CHECK_STALE_MIN = {"manual": 10.0}   # a typed-in reading counts for longer than a radio one
CHECK_STALE_DEFAULT_MIN = 3.0
SEAR_OVEN_BAND_F = 15.0          # this close below the sear temperature counts as there
SEAR_SEEN_MIN = 10.0             # reached within this long still counts: the thermostat cycles, and doors get opened
# ...but not once the latest reading is this far below the sear temperature: the oven is off or was left open. A
# judgment value, not fitted to any cook, meant to be wide enough for thermostat cycling and a door opening.
SEAR_LOST_F = 75.0


@dataclass
class OvenSchedule:
    t_in: datetime                                        # roast in (preheated) / oven switched on (cold start)
    setpoints: list[tuple[datetime, float]] = field(default_factory=list)  # sorted (t, sp_f)
    doors: list[datetime] = field(default_factory=list)
    ambient: list[tuple[datetime, float]] = field(default_factory=list)    # sorted (t, f)
    preheated: bool = True                                # False = cold-oven start

    def setpoint_at(self, t: datetime) -> float:
        sp = self.setpoints[0][1] if self.setpoints else 200.0
        for ts, v in self.setpoints:
            if ts <= t:
                sp = v
            else:
                break
        return sp

    def with_future_setpoint(self, t: datetime, sp: float) -> "OvenSchedule":
        pts = [(a, b) for a, b in self.setpoints if a < t] + [(t, sp)]
        return OvenSchedule(self.t_in, pts, list(self.doors), list(self.ambient), self.preheated)


def door_recovery(sp_f: float) -> timedelta:
    """How long the model's oven, holding `sp_f`, takes to climb back after one door opening at the preheated
    heating rate: about 4.5 min at 250 F and 11 min at 500 F. A real oven can be slower or faster. nominal_air
    takes longer after openings close together (the dips add up) and with a slower fitted cold-start rate."""
    return timedelta(minutes=max(0.0, DOOR_DIP_FRAC * (sp_f - ROOM_F) / HEAT_RATE_F_PER_MIN))


def nominal_air(s: OvenSchedule, steps: int, dt_s: float = 60.0, walls: bool = False,
                heat_rate: float | None = None) -> np.ndarray:
    """Setpoint-driven air temperature for each step starting at s.t_in (deg F).

    walls=True returns the effective driving temperature (air blended with lagging wall
    temperature), which only differs from air for a cold start.
    """
    cold = not s.preheated
    rate = heat_rate or (COLD_HEAT_RATE_F_PER_MIN if cold else HEAT_RATE_F_PER_MIN)
    out = np.empty(steps)
    sp_times = np.array([(t - s.t_in).total_seconds() for t, _ in s.setpoints]) if s.setpoints else np.array([0.0])
    sp_vals = np.array([v for _, v in s.setpoints]) if s.setpoints else np.array([200.0])
    door_steps = {int(round((d - s.t_in).total_seconds() / dt_s)) for d in s.doors}
    sp0 = sp_vals[0]
    T = sp0 if s.preheated else ROOM_F
    if s.preheated:  # loading dip at t_in
        T = T - DOOR_DIP_FRAC * (T - ROOM_F)
    W = T
    wall_a = 1 - np.exp(-dt_s / 60.0 / WALL_TAU_MIN)
    dt_min = dt_s / 60.0
    j = 0
    for i in range(steps):
        tm = (i + 0.5) * dt_s
        while j + 1 < len(sp_times) and sp_times[j + 1] <= tm:
            j += 1
        sp = sp_vals[j] if sp_times[0] <= tm else sp0
        if i in door_steps and i > 0:
            T = T - DOOR_DIP_FRAC * (T - ROOM_F)
        if T < sp:
            T = min(sp, T + rate * dt_min)
        elif T > sp:
            T = max(sp, T - (T - ROOM_F) * (1 - np.exp(-dt_min / COOL_TAU_MIN)))
        if cold and walls:
            W = W + (T - W) * wall_a
            out[i] = (1 - WALL_SHARE) * T + WALL_SHARE * W
        else:
            out[i] = T
    return out


def ambient_offset(s: OvenSchedule, nominal: np.ndarray, dt_s: float = 60.0, recent: int = 10,
                   window_min: float = OFFSET_WINDOW_MIN) -> float | None:
    """Robust oven calibration offset (ambient minus nominal), ignoring door dips.

    Uses the last `recent` readings, or everything in the last `window_min` if that is more. Radio
    probes send 5 readings a minute: 10 of them see one point of the thermostat cycle, not its mean.
    """
    if not s.ambient:
        return None
    since = s.ambient[-1][0] - timedelta(minutes=window_min)
    start = max(0, min(len(s.ambient) - recent, bisect_left(s.ambient, since, key=lambda x: x[0])))
    diffs = []
    for t, f in s.ambient[start:]:
        i = int((t - s.t_in).total_seconds() // dt_s)
        if i < 0:
            continue
        i = min(i, len(nominal) - 1)
        d = f - nominal[i]
        if (t - s.t_in).total_seconds() < 30 * 60 and not s.preheated:
            continue           # still ramping from cold: handled by cold_ramp_rate
        if d > -30.0:          # big negative = door open / probe touching something cold
            diffs.append(d)
    if not diffs:
        return None
    return float(np.clip(np.median(diffs), -MAX_OFFSET_F, MAX_OFFSET_F))


def cold_ramp_rate(s: OvenSchedule, dt_s: float = 60.0) -> float | None:
    """Heating rate implied by ambient readings taken during a cold-start ramp, if any."""
    if s.preheated or not s.ambient or not s.setpoints:
        return None
    sp = s.setpoints[0][1]
    rates = []
    for t, f in s.ambient:
        m = (t - s.t_in).total_seconds() / 60.0
        if 2.0 <= m <= 40.0 and f < sp - 10:
            rates.append((f - ROOM_F) / m)
    if not rates:
        return None
    return float(np.clip(np.median(rates), 3.0, 25.0))


def air_series(s: OvenSchedule, steps: int, dt_s: float = 60.0, now: datetime | None = None) -> tuple[np.ndarray, float]:
    """Best-estimate oven air temp per step (deg F), and the offset used.

    Past: dense ambient readings (radio) are used directly; sparse ones (manual) only set
    the calibration offset. Future: nominal + offset.
    """
    rate = cold_ramp_rate(s, dt_s)
    nom_air = nominal_air(s, steps, dt_s, heat_rate=rate)
    off = ambient_offset(s, nom_air, dt_s) or 0.0
    air = nominal_air(s, steps, dt_s, walls=True, heat_rate=rate) + off
    if len(s.ambient) >= 10:
        ts = np.array([(t - s.t_in).total_seconds() for t, _ in s.ambient])
        vs = np.array([v for _, v in s.ambient])
        gaps = np.diff(ts)
        if len(gaps) and np.median(gaps) <= 180:
            centers = (np.arange(steps) + 0.5) * dt_s
            lo, hi = max(ts[0], 0.0), ts[-1]
            m = (centers >= lo) & (centers <= hi)
            if m.any():
                # 5-minute running median to knock out single glitches
                k = 5
                pad = np.pad(vs, (k // 2, k // 2), mode="edge")
                med = np.array([np.median(pad[i:i + k]) for i in range(len(vs))])
                air[m] = np.interp(centers[m], ts, med)
    return air, off


def oven_check(plan: CookPlan, readings: list[Reading], now: datetime) -> tuple[str, str]:
    """(state, sentence) comparing the oven probe with the start the plan assumes, before the roast goes in.

    States: "unknown" (no recent reading), "cold" and "warm" for a cold start; "heating", "warming" (the air
    is up to temperature, the walls not yet), "ready" and "off_target" (holding, but not at the set point) for
    a preheated one. ``readings`` is sorted by time.
    The pages show a note with the word "hot" or "colder" as a warning (docs/VIEW_STATE.md), so only the
    states that need action use those words.
    """
    sp = plan.low_oven_f
    amb = [r for r in readings if r.role == ProbeRole.AMBIENT and r.t <= now]
    last = amb[-1] if amb else None
    if last is None or _min(now - last.t) > CHECK_STALE_MIN.get(last.source, CHECK_STALE_DEFAULT_MIN):
        want = "is off and cool" if plan.cold_start else f"has held {sp:.0f} F for {WALLS_HOLD_MIN:.0f} min or so"
        return "unknown", f"No recent oven probe reading. Check by hand that the oven {want} before the roast goes in."
    if plan.cold_start:
        if last.temp_f <= COLD_MAX_F:
            return "cold", (f"Oven air is {last.temp_f:.0f} F, right for a cold start. Probes in, roast in, "
                            "then turn the oven on.")
        return "warm", (f"The oven is already hot ({last.temp_f:.0f} F) but the plan is a cold start, so the roast "
                        "would cook sooner than forecast. Let the oven cool first. If the roast is already in, "
                        "mark it as in the oven.")
    recent = [r for r in amb if _min(last.t - r.t) <= OFF_TARGET_MIN]
    held = last
    for r in reversed(amb):
        if abs(r.temp_f - sp) > READY_BAND_F:
            break
        held = r
    held_min = _min(last.t - held.t)
    if abs(last.temp_f - sp) <= READY_BAND_F and held_min >= WALLS_HOLD_MIN:
        return "ready", f"Oven ready: the air has held near {sp:.0f} F for {held_min:.0f} min (now {last.temp_f:.0f} F)."
    if abs(last.temp_f - sp) <= READY_BAND_F and held_min >= READY_HOLD_MIN:
        wait = max(1.0, math.ceil(WALLS_HOLD_MIN - held_min))
        return "warming", (f"Oven air is up to temperature: it has held near {sp:.0f} F for {held_min:.0f} min "
                           f"(now {last.temp_f:.0f} F). The walls heat more slowly, so give them about {wait:.0f} "
                           "more min before the roast goes in.")
    temps = [r.temp_f for r in recent]
    steady = (_min(last.t - recent[0].t) >= 0.8 * OFF_TARGET_MIN and max(temps) - min(temps) <= READY_BAND_F
              and abs(_slope([r for r in amb if _min(last.t - r.t) <= HOLDING_SLOPE_WINDOW_MIN])) < HOLDING_SLOPE_F_PER_MIN)
    side = {t > sp for t in temps}
    if steady and len(side) == 1 and min(abs(t - sp) for t in temps) > READY_BAND_F and last.temp_f > COLD_MAX_F:
        mean = float(np.mean(temps))
        return "off_target", (f"The oven is holding about {mean:.0f} F, {abs(mean - sp):.0f} F "
                              f"{'hotter' if mean > sp else 'colder'} than the {sp:.0f} F set point. Check the dial, and "
                              "that the probe is at roast height and not touching metal. If you turned the dial on "
                              "purpose, set the new set point in the app too.")
    return "heating", (f"Oven air is {last.temp_f:.0f} F, set for {sp:.0f} F. The forecast assumes it holds near "
                       f"{sp:.0f} F for {WALLS_HOLD_MIN:.0f} min or so before the roast goes in, so the walls heat up too.")


def sear_oven_state(readings: list[Reading], since: datetime, target_f: float, now: datetime) -> tuple[str, float | None]:
    """("hot" | "low" | "unknown", last reading) of the oven probe against the sear temperature, from readings
    (sorted by time) since `since`. "hot" is reached in the last SEAR_SEEN_MIN and not lost since (SEAR_LOST_F).
    "unknown" is no reading, or none lately."""
    last, reached = None, False
    since = max(since, now - timedelta(minutes=SEAR_SEEN_MIN))
    for r in reversed(readings):
        if r.t < since:
            break
        if r.role != ProbeRole.AMBIENT or r.t > now:
            continue
        if last is None:
            last = r
        reached = reached or r.temp_f >= target_f - SEAR_OVEN_BAND_F
    if last is None or now - last.t > timedelta(minutes=CHECK_STALE_MIN.get(last.source, CHECK_STALE_DEFAULT_MIN)):
        return "unknown", None
    return ("hot" if reached and last.temp_f >= target_f - SEAR_LOST_F else "low"), last.temp_f


def oven_ready_notice(state: str, text: str, fired: set[str]) -> str | None:
    """The text to announce when a preheated oven becomes ready, once. Announced again if it leaves the band
    and comes back (the set point was changed, or the door was open). Updates ``fired`` in place."""
    if state in ("heating", "off_target"):
        fired.discard("oven-ready")
    elif state == "ready" and "oven-ready" not in fired:
        fired.add("oven-ready")
        return text
    return None


def _slope(rs: list[Reading]) -> float:
    """Least-squares drift of the readings, F per minute (0 for fewer than two)."""
    if len(rs) < 2:
        return 0.0
    m = np.array([_min(r.t - rs[0].t) for r in rs])
    if np.ptp(m) == 0:
        return 0.0
    return float(np.polyfit(m, [r.temp_f for r in rs], 1)[0])


def _min(d: timedelta) -> float:
    return d.total_seconds() / 60
