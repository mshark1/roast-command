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

from dataclasses import dataclass, field
from datetime import datetime

import numpy as np

ROOM_F = 70.0
HEAT_RATE_F_PER_MIN = 12.0       # typical electric/gas oven climbing at low temps
COOL_TAU_MIN = 60.0              # passive cooling toward room with door closed
DOOR_DIP_FRAC = 0.30             # fraction of (oven - room) lost when door is opened ~30 s
MAX_OFFSET_F = 60.0


@dataclass
class OvenSchedule:
    t_in: datetime                                        # roast went in (oven assumed preheated)
    setpoints: list[tuple[datetime, float]] = field(default_factory=list)  # sorted (t, sp_f)
    doors: list[datetime] = field(default_factory=list)
    ambient: list[tuple[datetime, float]] = field(default_factory=list)    # sorted (t, f)
    preheated: bool = True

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


def nominal_air(s: OvenSchedule, steps: int, dt_s: float = 60.0) -> np.ndarray:
    """Setpoint-driven air temperature for each step starting at s.t_in (deg F)."""
    out = np.empty(steps)
    sp_times = np.array([(t - s.t_in).total_seconds() for t, _ in s.setpoints]) if s.setpoints else np.array([0.0])
    sp_vals = np.array([v for _, v in s.setpoints]) if s.setpoints else np.array([200.0])
    door_steps = {int(round((d - s.t_in).total_seconds() / dt_s)) for d in s.doors}
    sp0 = sp_vals[0]
    T = sp0 if s.preheated else ROOM_F
    # loading dip at t_in
    T = T - DOOR_DIP_FRAC * (T - ROOM_F)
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
            T = min(sp, T + HEAT_RATE_F_PER_MIN * dt_min)
        elif T > sp:
            T = max(sp, T - (T - ROOM_F) * (1 - np.exp(-dt_min / COOL_TAU_MIN)))
        out[i] = T
    return out


def ambient_offset(s: OvenSchedule, nominal: np.ndarray, dt_s: float = 60.0, recent: int = 10) -> float | None:
    """Robust oven calibration offset (ambient minus nominal), ignoring door dips."""
    if not s.ambient:
        return None
    diffs = []
    for t, f in s.ambient[-recent:]:
        i = int((t - s.t_in).total_seconds() // dt_s)
        if i < 0:
            continue
        i = min(i, len(nominal) - 1)
        d = f - nominal[i]
        if d > -30.0:          # big negative = door open / probe touching something cold
            diffs.append(d)
    if not diffs:
        return None
    return float(np.clip(np.median(diffs), -MAX_OFFSET_F, MAX_OFFSET_F))


def air_series(s: OvenSchedule, steps: int, dt_s: float = 60.0, now: datetime | None = None) -> tuple[np.ndarray, float]:
    """Best-estimate oven air temp per step (deg F), and the offset used.

    Past: dense ambient readings (radio) are used directly; sparse ones (manual) only set
    the calibration offset. Future: nominal + offset.
    """
    nom = nominal_air(s, steps, dt_s)
    off = ambient_offset(s, nom, dt_s) or 0.0
    air = nom + off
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
