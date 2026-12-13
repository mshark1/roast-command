"""Generate the mock data embedded in the Roast Command mock-ups.

Builds real `roastcmd.models` objects (so the mock JSON is exactly what
`Prediction.to_dict()` would emit) plus the extra context the UI needs that is
not in `Prediction` today (readings history, phase events, plan, planner
answer, prediction history). The bundle is written into every mock-up between

    <script id="mock-data" type="application/json"> ... </script>

Run from the project root:  python mockups/tools/make_mock_data.py
Scenario: Christmas 2026, 4-bone 9.6 lb prime rib, in at 1:40 PM at 200 F,
dinner target 7:00 PM, "now" = 4:12 PM, running 12 min behind.
"""
from __future__ import annotations

import json
import math
import re
import sys
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from roastcmd.models import (  # noqa: E402
    CookPlan, Phase, PhaseEvent, Prediction, ProbeRole, Reading,
    Recommendation, Roast, Status,
)

TZ = timezone(timedelta(hours=-8))  # US Pacific (the mock-ups render in the browser's local time)
D = datetime(2026, 12, 25, tzinfo=TZ)


def at(h: int, m: int, s: int = 0) -> datetime:
    return D.replace(hour=h, minute=m, second=s)


PUT_IN = at(13, 40)
NOW = at(16, 12)
PULL = at(18, 19)
PULL_LO, PULL_HI = at(18, 7), at(18, 33)
T_TOTAL = (PULL - PUT_IN).total_seconds() / 60  # 279 min at the current set point
START_F, PULL_F = 38.0, 118.0


def core_f(t: datetime) -> float:
    """Mock center temperature: fast early rise flattening to ~8 F/h at pull."""
    x = max(0.0, (t - PUT_IN).total_seconds() / 60 / T_TOTAL)
    a = 0.45
    f = a * x + (1 - a) * (1 - (1 - min(x, 1.0)) ** 2) if x <= 1 else 1 + a * (x - 1)
    return START_F + (PULL_F - START_F) * f


def oven_f(t: datetime) -> float:
    m = (t - PUT_IN).total_seconds() / 60
    dip = -32 * math.exp(-m / 6)  # door opened at put-in
    cycle = 6 * math.sin(m / 14 * 2 * math.pi)
    return 203 + dip + cycle


def jitter(i: int, k: float) -> float:
    return k * math.sin(i * 12.9898) * math.cos(i * 4.1414)


roast = Roast(weight_lb=9.6, length_in=14.0, girth_in=23.0, bone_in=True, ribs=4,
              start_temp_f=START_F)
plan = CookPlan(pull_temp_f=PULL_F, dinner_time=at(19, 0), low_oven_f=200.0)

readings: list[Reading] = []
t, i = PUT_IN, 0
while t <= NOW:
    c = core_f(t)
    readings.append(Reading(t, "tp08s-1", ProbeRole.MEAT, round(c + jitter(i, 0.3), 1), "rtl_433"))
    readings.append(Reading(t, "tp08s-2", ProbeRole.MEAT,
                            round(START_F + (c - START_F) * 1.115 + jitter(i + 7, 0.3), 1), "rtl_433"))
    readings.append(Reading(t, "tp07s-1", ProbeRole.AMBIENT, round(oven_f(t) + jitter(i + 3, 1.0), 1), "rtl_433"))
    t += timedelta(minutes=2)
    i += 1

events = [
    PhaseEvent(at(12, 55), Phase.SETUP, None, "Measured: 9.6 lb, 14 in, 23 in girth, 4 ribs"),
    PhaseEvent(PUT_IN, Phase.LOW_ROAST, 200.0, "In the oven"),
]

core_now = next(r.temp_f for r in reversed(readings) if r.probe_id == "tp08s-1")  # center = coldest probe
surface_now = 168.0
profile = [(round(d, 2), round(core_now + (surface_now - core_now) * (1 - d) ** 2.2, 1))
           for d in [k / 20 for k in range(21)]]

forecast = []
t = NOW
while t <= PULL:
    forecast.append((t, round(core_f(t), 1)))
    t += timedelta(minutes=5)
if forecast[-1][0] != PULL:
    forecast.append((PULL, PULL_F))

rest, pre, sear = plan.rest_min, plan.sear_preheat_min, plan.sear_min
ready = PULL + timedelta(minutes=rest + pre + sear)
minutes_vs = (plan.dinner_time - ready).total_seconds() / 60

pred = Prediction(
    computed_at=NOW,
    status=Status.BEHIND,
    pull_time=PULL, pull_time_lo=PULL_LO, pull_time_hi=PULL_HI,
    dinner_ready_time=ready,
    minutes_vs_target=minutes_vs,
    recommendation=Recommendation(
        oven_setpoint_f=225.0,
        action="Raise oven to 225 F now",
        reason="Projected 12 min behind the 7:00 PM dinner target. At 225 F the pull moves to about 6:05 PM.",
        gray_band_note="Costs about 1-2 mm of extra gray band under the crust.",
    ),
    core_forecast=forecast,
    profile=profile,
    fitted_params={"h_eff_w_m2k": 9.8, "alpha_m2_s": 1.32e-7, "oven_bias_f": 3.1,
                   "rmse_f": 0.42, "n_readings": len(readings)},
    notes=[
        "Meat probe 2 reads 6 F hotter than probe 1: likely off-center. Using probe 1 as the core.",
        "Oven air cycling +/-6 F around 203 F: normal thermostat swing.",
    ],
)

# Past predictions (from predictions.jsonl): the pull ETA band narrowing over time.
history = []
t = at(14, 10)
k = 0
while t <= NOW:
    frac = (t - at(14, 10)).total_seconds() / (NOW - at(14, 10)).total_seconds()
    med = at(17, 56) + timedelta(minutes=23 * frac ** 1.3 + 3 * math.sin(k * 1.7) * (1 - frac))
    half = 50 - 37 * frac ** 0.8
    history.append({"computed_at": t.isoformat(), "pull_time": med.isoformat(),
                    "pull_time_lo": (med - timedelta(minutes=half * 0.92)).isoformat(),
                    "pull_time_hi": (med + timedelta(minutes=half * 1.08)).isoformat()})
    t += timedelta(minutes=10)
    k += 1
history[-1].update(pull_time=PULL.isoformat(), pull_time_lo=PULL_LO.isoformat(),
                   pull_time_hi=PULL_HI.isoformat())


def iso(v):
    return v.isoformat() if isinstance(v, datetime) else v


def dc(o) -> dict:
    return {k: (iso(v) if not hasattr(v, "value") else v.value) for k, v in asdict(o).items()}


bundle = {
    "_comment": "Mock data. 'prediction' is exactly Prediction.to_dict(); every other key is "
                "context the UI needs that the contract does not push yet (see mockups/README.md).",
    "now": NOW.isoformat(),
    "prediction": pred.to_dict(),
    "roast": dc(roast),
    "plan": dc(plan),
    "events": [dc(e) for e in events],
    "readings": [dc(r) for r in readings],
    "prediction_history": history,
    "probes": [
        {"probe_id": "tp08s-1", "role": "meat", "label": "Meat 1", "where": "center, from the end",
         "last_seen": (NOW - timedelta(seconds=9)).isoformat(), "rssi_db": -61, "battery_ok": True},
        {"probe_id": "tp08s-2", "role": "meat", "label": "Meat 2", "where": "center, from the top",
         "last_seen": (NOW - timedelta(seconds=9)).isoformat(), "rssi_db": -61, "battery_ok": True},
        {"probe_id": "tp07s-1", "role": "ambient", "label": "Oven air", "where": "clipped at roast height",
         "last_seen": (NOW - timedelta(seconds=14)).isoformat(), "rssi_db": -74, "battery_ok": True},
    ],
    "planner": {
        "put_in_time": PUT_IN.isoformat(),
        "low_oven_f": 200.0,
        "low_roast_min_p10": 220, "low_roast_min_p50": 247, "low_roast_min_p90": 280,
        "planned_pull_time": at(17, 47).isoformat(),
        "latest_pull_time": at(18, 7).isoformat(),
        "schedule": [
            {"phase": "low_roast", "start": PUT_IN.isoformat()},
            {"phase": "rest", "start": at(17, 47).isoformat()},
            {"phase": "sear_preheat", "start": at(18, 17).isoformat()},
            {"phase": "sear", "start": at(18, 32).isoformat()},
            {"phase": "done", "start": at(18, 40).isoformat()},
        ],
    },
}

payload = json.dumps(bundle, separators=(",", ":"))
pat = re.compile(r'(<script id="mock-data" type="application/json">)(.*?)(</script>)', re.S)
for html in sorted((ROOT / "mockups").glob("*.html")):
    text = html.read_text(encoding="utf-8")
    if pat.search(text):
        html.write_text(pat.sub(lambda m: m.group(1) + payload + m.group(3), text), encoding="utf-8")
        print("updated", html.name)
print(f"core now {core_now:.1f} F, ready {ready:%H:%M}, vs target {minutes_vs:+.0f} min, "
      f"{len(readings)} readings, {len(payload)/1024:.0f} KB")
