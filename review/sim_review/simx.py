"""Synthetic cook generator for honest backtests.

The generator deliberately does NOT use the engine's model. It runs a 2D finite-difference
simulation of an elliptical cross-section with:

* rib bones along the bottom (different properties, shielded surface where the roast
  stands on its bones), a fat cap on top with lower conductivity,
* randomly perturbed beef properties,
* a nonlinear, drying evaporative surface flux (not the engine's linear wet-bulb term),
* axial (end-face) losses as a separate relaxation term,
* a real oven: calibration offset +/-25 F, thermostat cycling, loading dip, random door
  openings,
* probes placed near, but not exactly at, the thermal center (optionally a second probe
  well off-center), +/-1 F noise, integer display rounding, manual entry every 10-30 min,
  optional sparse manual ambient readings.

Truth = first time the coolest (noise-free) meat probe reaches the pull temperature.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np
OVR={}

from roastcmd.models import CookPlan, Phase, PhaseEvent, ProbeRole, Reading, Roast

IN = 0.0254


def f2c(f):
    return (np.asarray(f, float) - 32) * 5 / 9


def c2f(c):
    return np.asarray(c, float) * 9 / 5 + 32


@dataclass
class SynthCook:
    roast: Roast
    plan: CookPlan
    t_in: datetime
    events: list[PhaseEvent]
    readings: list[Reading]
    truth_pull: datetime | None
    true_probe_f: dict[str, np.ndarray] = field(default_factory=dict)  # minute-resolution truth
    info: dict = field(default_factory=dict)


def _ellipse_perimeter(a: float, b: float) -> float:
    h = ((a - b) / (a + b)) ** 2
    return math.pi * (a + b) * (1 + 3 * h / (10 + math.sqrt(4 - 3 * h)))


def make_cook(seed: int, oven_sp_f: float = 200.0, pull_f: float = 118.0,
              t_in: datetime | None = None, ribs: int | None = None,
              two_probes: bool | None = None, ambient: bool | None = None,
              dx_m: float = 0.004, dt_s: float = 15.0,
              evap_tau_h: tuple[float, float] = (1.0, 4.0)) -> SynthCook:
    rng = np.random.default_rng(seed)
    t_in = t_in or datetime(2026, 12, 13, 12, 0).astimezone()
    ribs = ribs or int(rng.integers(2, 8))
    weight = ribs * rng.uniform(2.0, 2.6)
    length = ribs * rng.uniform(1.8, 2.4) + 1.0
    area = weight / 0.0375 / length                    # in^2
    aspect = rng.uniform(1.0, 1.45)                    # width / height
    b = math.sqrt(area / (math.pi * aspect))
    a = aspect * b
    girth_true = _ellipse_perimeter(a, b)
    girth_meas = girth_true + rng.uniform(-0.5, 1.5)   # string over the bones reads long
    start_f = rng.uniform(35, 44)
    start_f = OVR.get('start_f', start_f)
    offset_f = rng.uniform(-25, 25)
    offset_f = OVR.get('offset_f', offset_f)
    cyc_amp = rng.uniform(5, 20)
    cyc_amp = OVR.get('cyc_amp', cyc_amp)
    cyc_per = rng.uniform(6, 16)                       # minutes
    k_meat = rng.uniform(0.40, 0.50)
    k_meat = OVR.get('k_meat', k_meat)
    rcp = rng.uniform(3.35e6, 3.85e6)
    rcp = OVR.get('rcp', rcp)
    h_conv = rng.uniform(9, 20)                        # conv + rad, W/m2K
    h_conv = OVR.get('h_conv', h_conv)
    bone_h_frac = rng.uniform(0.4, 0.8)
    bone_h_frac = OVR.get('bone_h_frac', bone_h_frac)
    evap0 = rng.uniform(50, 300)                       # W/m2 initial evaporative flux
    evap0 = OVR.get('evap0', evap0)
    evap_tau = rng.uniform(*evap_tau_h) * 3600
    evap_tau = OVR.get('evap_tau', evap_tau)
    n_doors = int(rng.integers(0, 4))
    two_probes = bool(rng.random() < 0.6) if two_probes is None else two_probes
    ambient = bool(rng.random() < 0.5) if ambient is None else ambient

    # ---- grid
    A, B = a * IN, b * IN
    nx = int(math.ceil(2 * A / dx_m)) + 3
    ny = int(math.ceil(2 * B / dx_m)) + 3
    xs = (np.arange(nx) - (nx - 1) / 2) * dx_m
    ys = (np.arange(ny) - (ny - 1) / 2) * dx_m
    X, Y = np.meshgrid(xs, ys, indexing="ij")
    inside = (X / A) ** 2 + (Y / B) ** 2 <= 1.0
    bone_th = rng.uniform(0.7, 1.2) * IN
    fat_th = rng.uniform(0.15, 0.5) * IN
    bone = inside & (Y < -B + bone_th)
    fat = inside & (Y > 0) & ((X / A) ** 2 + (Y / B) ** 2 > ((1 - fat_th / B) ** 2))
    k = np.where(bone, 0.35, np.where(fat, 0.21, k_meat)) * inside
    cap = np.where(bone, 2.6e6, np.where(fat, 1.9e6, rcp))
    # face conductances between neighbours (harmonic mean), and boundary faces
    def face(k1, k2):
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.where((k1 > 0) & (k2 > 0), 2 * k1 * k2 / (k1 + k2), 0.0)
    kxp = face(k, np.roll(k, -1, 0)); kxp[-1, :] = 0
    kyp = face(k, np.roll(k, -1, 1)); kyp[:, -1] = 0
    out = ~inside
    nb_out = (np.roll(out, 1, 0).astype(int) + np.roll(out, -1, 0) + np.roll(out, 1, 1) + np.roll(out, -1, 1)) * inside
    hface = np.where(Y < -B + bone_th, h_conv * bone_h_frac, h_conv)
    # series conductance: surface film + half cell
    gb = nb_out / (1 / hface + dx_m / 2 / np.maximum(k, 1e-6)) * inside
    wet = nb_out * inside * (~bone)  # evaporating faces (meat/fat)
    alpha_ax = k_meat / rcp * (math.pi / (length * IN * 1.15)) ** 2  # end-face relaxation

    # ---- oven
    total_min = 16 * 60
    tmin = np.arange(0, total_min * 60, dt_s) / 60.0
    air_f = oven_sp_f + offset_f + cyc_amp * (2 * np.abs(((tmin / cyc_per) + rng.random()) % 1 - 0.5) * 2 - 1) / 1
    # loading dip
    air_f -= 0.35 * (oven_sp_f - 70) * np.exp(-tmin / rng.uniform(4, 9))
    door_times = sorted(rng.uniform(20, 200, n_doors)) if n_doors else []
    for d in door_times:
        m = tmin >= d
        air_f[m] -= 0.3 * (oven_sp_f - 70) * np.exp(-(tmin[m] - d) / 5.0)
    air_c = f2c(air_f)

    # ---- integrate (explicit)
    T = np.where(inside, f2c(start_f), 0.0)
    T += inside * rng.normal(0, 0.2, T.shape)  # not perfectly uniform
    dt = dt_s
    if OVR.get('temper_min'):
        for _ in range(int(OVR['temper_min']*60/dt_s)):
            dxp = np.roll(T, -1, 0) - T; dyp = np.roll(T, -1, 1) - T
            fx = kxp * dxp; fy = kyp * dyp
            lap = fx - np.roll(fx, 1, 0) + fy - np.roll(fy, 1, 1)
            hr = gb*(8.0/h_conv)
            T = T + (lap + hr*dx_m*(21.0 - T))/(cap*dx_m**2)*dt*inside
    assert dt * 4 * 1.6e-7 / dx_m ** 2 < 1, "dt too large for explicit scheme"
    boundary = nb_out > 0
    pull_c = f2c(pull_f)
    # thermal center ~ the coldest point mid-cook: find from a pre-pass below; probes defined after
    EV=[0.0]; EVT=[]
    rec = []        # (minute, T copy at whole minutes)
    steps_per_min = int(round(60 / dt))
    coldest_track = []
    for s in range(len(tmin)):
        Ta = air_c[s]
        tsec = s * dt
        q_evap = evap0 * math.exp(-tsec / evap_tau) * (1 + 0.02 * max(0.0, float(T[inside].max()) - 40))
        lap = np.zeros_like(T)
        dxp = np.roll(T, -1, 0) - T
        dyp = np.roll(T, -1, 1) - T
        fx = kxp * dxp
        fy = kyp * dyp
        lap += fx - np.roll(fx, 1, 0) + fy - np.roll(fy, 1, 1)
        if OVR.get('evap_model')=='wb':
            qe = OVR['wb_frac']*h_conv*np.maximum(T - OVR.get('twb',40.0),0)*OVR.get('wb_decay',1.0)**(tsec/3600)
            flux = lap + gb * dx_m * (Ta - T) - wet * qe * dx_m
            EV[0]+=float((wet*qe).sum())*dx_m*dt; EVT.append((tsec, float((wet*qe).sum())/max(float(wet.sum()),1)))
        elif OVR.get('evap_model')=='psat':
            Ts=T; ps=np.exp(16.3872-3885.7/(Ts+230.17)) # kPa approx (Antoine), mass-transfer ~ h
            pa=OVR.get('pa',2.0)
            qe = OVR['wb_frac']*h_conv*16.5*np.maximum(ps-pa,0)  # Lewis: hm*hfg ~ h*16.5 K/kPa
            flux = lap + gb * dx_m * (Ta - T) - wet * qe * dx_m
            EV[0]+=float((wet*qe).sum())*dx_m*dt; EVT.append((tsec, float((wet*qe).sum())/max(float(wet.sum()),1)))
        else:
            flux = lap + gb * dx_m * (Ta - T) - wet * q_evap * dx_m
            EV[0]+=float((wet*q_evap).sum())*dx_m*dt; EVT.append((tsec, q_evap))
        dT = flux / (cap * dx_m ** 2) * dt * inside
        T_end = float(T[boundary].mean())  # end faces sit at about the side-surface temperature
        dT += alpha_ax * (T_end - T) * dt * inside
        T = T + dT
        if s % steps_per_min == 0:
            rec.append(T.copy())
            cmin = T[inside].min()
            coldest_track.append(cmin)
            if cmin > pull_c + 4 and len(rec) > 30:
                break
    rec = np.array(rec)  # (minutes, nx, ny)
    nmin = rec.shape[0]
    # thermal center = argmin at the time the coldest point passes ~100 F
    j = int(np.searchsorted(np.array(coldest_track), f2c(100.0)))
    j = min(j, nmin - 1)
    snap = np.where(inside, rec[j], np.inf)
    ci, cj = np.unravel_index(np.argmin(snap), snap.shape)
    cx, cy = xs[ci], ys[cj]

    def probe_series(px, py):
        fi = (px - xs[0]) / dx_m
        fj = (py - ys[0]) / dx_m
        i0, j0 = int(np.floor(fi)), int(np.floor(fj))
        u, v = fi - i0, fj - j0
        s = (rec[:, i0, j0] * (1 - u) * (1 - v) + rec[:, i0 + 1, j0] * u * (1 - v) +
             rec[:, i0, j0 + 1] * (1 - u) * v + rec[:, i0 + 1, j0 + 1] * u * v)
        return c2f(s)

    def place(sd_in, min_in=0.0):
        for _ in range(100):
            ang = rng.uniform(0, 2 * math.pi)
            rr = abs(rng.normal(0, sd_in)) + min_in
            px, py = cx + rr * IN * math.cos(ang), cy + rr * IN * math.sin(ang)
            if (px / A) ** 2 + (py / B) ** 2 < 0.55:
                return px, py, rr
        return cx, cy, 0.0

    probes = {}
    px, py, r1 = place(0.3)
    probes["sim-meat-1"] = probe_series(px, py)
    offs = {"sim-meat-1": r1}
    if two_probes:
        px, py, r2 = place(0.4, rng.uniform(0.3, 1.0))
        probes["sim-meat-2"] = probe_series(px, py)
        offs["sim-meat-2"] = r2
    minutes = np.arange(nmin, dtype=float)
    coolest = np.min(np.vstack(list(probes.values())), axis=0)
    idx = np.nonzero(coolest >= pull_f)[0]
    truth = None
    if len(idx):
        i = idx[0]
        tmn = minutes[i - 1] + (pull_f - coolest[i - 1]) / (coolest[i] - coolest[i - 1]) if i > 0 else 0.0
        truth = t_in + timedelta(minutes=float(tmn))

    # ---- manual readings
    readings: list[Reading] = []
    t = 0.0
    end = (truth - t_in).total_seconds() / 60 + 10 if truth else nmin - 1
    first = True
    while t <= min(end, nmin - 1):
        for pid, ser in probes.items():
            if not first and pid == "sim-meat-2" and rng.random() < 0.25:
                continue  # user doesn't always log both
            val = float(np.interp(t, minutes, ser)) + rng.normal(0, 0.5) + OVR.get('pbias',{}).get(pid,0.0)
            readings.append(Reading(t_in + timedelta(minutes=t + OVR.get('lag',0.0)), pid, ProbeRole.MEAT, float(round(val)), "sim"))
        if ambient and (first or rng.random() < 0.5):
            i = min(int(t * 60 / dt_s), len(air_f) - 1)
            readings.append(Reading(t_in + timedelta(minutes=t + 0.5), "sim-ambient-1", ProbeRole.AMBIENT,
                                    float(round(air_f[i] + OVR.get('amb_bias',0.0))), "sim"))
        first = False
        t += float(rng.uniform(10, 30))
    roast = Roast(weight_lb=round(weight, 1), length_in=round(length + rng.uniform(-0.5, 0.5), 1),
                  girth_in=round(girth_meas, 1), bone_in=True, ribs=ribs, start_temp_f=float(round(start_f)))
    plan = CookPlan(pull_temp_f=pull_f, low_oven_f=oven_sp_f,
                    dinner_time=(truth or t_in + timedelta(hours=5)) + timedelta(minutes=73 + rng.uniform(-40, 40)))
    events = [PhaseEvent(t_in, Phase.LOW_ROAST, oven_setpoint_f=oven_sp_f)]
    for d in door_times:
        events.append(PhaseEvent(t_in + timedelta(minutes=float(d)), Phase.LOW_ROAST, note="door"))
    info = dict(evap_g=EV[0]*length*IN/2.4e6*1000, evt=EVT, surf_track=None, ribs=ribs, weight=weight, a_in=a, b_in=b, offset_f=offset_f, h=h_conv, evap0=evap0,
                k=k_meat, probe_off_in=offs, n_doors=n_doors, ambient=ambient,
                truth_min=(truth - t_in).total_seconds() / 60 if truth else None)
    return SynthCook(roast, plan, t_in, events, readings, truth, probes, info)
