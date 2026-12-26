"""Build the dashboard fixtures from the real engine.

    python web/fixtures/make_fixtures.py             (from the project root)
    python web/fixtures/make_fixtures.py --overview  (only overview.json, from the state.json there)

Writes
  web/fixtures/state.json          one mid-cook `State` (docs/VIEW_STATE.md), readings included
  web/fixtures/profiles.json       the profile list, as GET /api/profiles returns it
  web/fixtures/cook_timeline.json  {"messages": [{"at": iso, "msg": <ws message>}, ...]}
                                   a whole cook from "no cook" through done, as the WebSocket
                                   would send it: snapshot, then readings / state / notice messages.
  web/fixtures/overview.json       GET /api/overview with two cooks: the state.json cook and a made-up
                                   top loin in a second oven, one resumable cook, and a spare probe
                                   that no cook holds. The loin's numbers are typed in, not computed.

Readings are synthetic (cold-start oven at 250 F, two meat probes + oven air, one reading a
minute); predictions come from `CookEngine.predict()`, so `prediction` is exactly
`Prediction.to_dict()`.
"""
from __future__ import annotations

import json
import math
import sys
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from roastcmd.engine import CookEngine  # noqa: E402
from roastcmd.models import Phase, PhaseEvent, ProbeRole, Reading, Roast  # noqa: E402
from roastcmd.profiles import catalog, display_info, plan_for  # noqa: E402
from roastcmd.store import plan_to_dict, reading_to_dict  # noqa: E402

TZ = timezone(timedelta(hours=-8))
DAY = datetime(2026, 12, 24, tzinfo=TZ)
OUT = Path(__file__).resolve().parent


def at(h, m=0, s=0):
    return DAY.replace(hour=h, minute=m, second=s)


SETUP_T = at(13, 25)
IN_T = at(13, 40)
START_F = 38.0
roast = Roast(weight_lb=9.6, length_in=9.5, girth_in=23.0, bone_in=True, ribs=4, start_temp_f=START_F)
plan = plan_for(dinner_time=at(19, 0), buffer_min=20.0)   # a cook that set a buffer: the profile's own is 0
COOK_ID = "2026-12-24_1340_xmas"
SP_CHANGE = at(16, 20)   # user acknowledges "raise to 275" recommendation (exercise setpoint events)


def oven_air(t: datetime, phase_sp: float) -> float:
    m = (t - IN_T).total_seconds() / 60
    if m < 0:
        return 68.0
    base = 68 + (250 - 68) * (1 - math.exp(-m / 11))
    ms = (t - SP_CHANGE).total_seconds() / 60
    if ms > 0:
        base += (phase_sp - 250) * (1 - math.exp(-ms / 8))
    return base + 7 * math.sin(m / 13 * 2 * math.pi)


def jit(i, k):
    return k * math.sin(i * 12.9898) * math.cos(i * 4.1414)


# core: lag model, cold start; rate bumps after the set-point change
def core_f(t: datetime) -> float:
    m = max(0.0, (t - IN_T).total_seconds() / 60)
    eff = 205.0
    tau = 400.0
    v = START_F + (eff - START_F) * (1 - math.exp(-max(0, m - 18) / tau))
    ms = (t - SP_CHANGE).total_seconds() / 60
    if ms > 0:
        v += 0.06 * ms * (1 - math.exp(-ms / 40))
    return v


# find the pull (core hits 118)
t = IN_T
while core_f(t) < plan.pull_temp_f:
    t += timedelta(seconds=30)
PULL_T = t.replace(second=0) + timedelta(minutes=1)
REST_END = PULL_T + timedelta(minutes=plan.rest_min)
SEAR_T = REST_END + timedelta(minutes=16)
DONE_T = SEAR_T + timedelta(minutes=plan.sear_min)
END_T = DONE_T + timedelta(minutes=5)
CORE_AT_PULL = core_f(PULL_T)


def meat_after_pull(t: datetime, off: float) -> float:
    m = (t - PULL_T).total_seconds() / 60
    rise = 8.5 * (1 - math.exp(-m / 12)) - 0.10 * max(0, m - 20)   # carryover, uncovered
    v = CORE_AT_PULL + off + rise
    if t >= SEAR_T:
        v += 0.5 * (t - SEAR_T).total_seconds() / 60
    return v


def phase_at(t: datetime) -> Phase:
    if t < IN_T:
        return Phase.SETUP
    if t < PULL_T:
        return Phase.LOW_ROAST
    if t < REST_END:
        return Phase.REST
    if t < SEAR_T:
        return Phase.SEAR_PREHEAT
    if t < DONE_T:
        return Phase.SEAR
    return Phase.DONE


def sp_at(t: datetime) -> float | None:
    ph = phase_at(t)
    if ph == Phase.SETUP:
        return None
    if ph == Phase.LOW_ROAST:
        return 285.0 if t >= SP_CHANGE else 250.0
    if ph in (Phase.REST, Phase.DONE):
        return None
    return plan.sear_oven_f


DROP_A, DROP_B = at(15, 2), at(15, 9)  # probe 2 silent (stale) window


def readings_between(a: datetime, b: datetime) -> list[Reading]:
    out = []
    t = a
    while t < b:
        i = int((t - IN_T).total_seconds() // 60)
        ph = phase_at(t)
        if ph != Phase.SETUP:
            if ph == Phase.LOW_ROAST:
                c = core_f(t)
                c2 = START_F + (c - START_F) * 1.13
            else:
                c = meat_after_pull(t, 0)
                c2 = meat_after_pull(t, 5.0)
            out.append(Reading(t, "tp08s-1", ProbeRole.MEAT, round(c + jit(i, .3), 1), "rtl_433"))
            if not (DROP_A <= t < DROP_B):
                out.append(Reading(t + timedelta(seconds=4), "tp08s-2", ProbeRole.MEAT, round(c2 + jit(i + 7, .3), 1), "rtl_433"))
            if ph == Phase.LOW_ROAST:
                o = oven_air(t, sp_at(t))
            elif ph == Phase.REST:
                o = 255 - 3 * (t - PULL_T).total_seconds() / 60 + 6 * math.sin(i / 5)
                o = max(o, 120)
            elif ph == Phase.SEAR_PREHEAT:
                m = (t - REST_END).total_seconds() / 60
                o = 160 + (560 - 160) * (1 - math.exp(-m / 6))
            else:
                o = 545 + 8 * math.sin(i / 3)
            out.append(Reading(t + timedelta(seconds=9), "tp07s-1", ProbeRole.AMBIENT, round(o + jit(i + 3, 1.0), 1), "rtl_433"))
        t += timedelta(minutes=1)
    return out


events_all = [
    PhaseEvent(SETUP_T, Phase.SETUP, None, "Measured: 9.6 lb, 9.5 in, 23 in girth, 4 ribs"),
    PhaseEvent(IN_T, Phase.LOW_ROAST, 250.0, "In the cold oven, oven on"),
    PhaseEvent(at(14, 55), Phase.LOW_ROAST, None, "door"),
    PhaseEvent(SP_CHANGE, Phase.LOW_ROAST, 285.0, "setpoint"),
    PhaseEvent(PULL_T, Phase.REST, None, "Pulled, resting uncovered"),
    PhaseEvent(REST_END, Phase.SEAR_PREHEAT, plan.sear_oven_f, ""),
    PhaseEvent(SEAR_T, Phase.SEAR, plan.sear_oven_f, ""),
    PhaseEvent(DONE_T, Phase.DONE, None, "Served"),
]


def iso(v):
    return v.isoformat() if isinstance(v, datetime) else v


def dc(o) -> dict:
    return {k: (iso(v) if not hasattr(v, "value") else v.value) for k, v in asdict(o).items()}


ALL_READ = readings_between(IN_T, END_T)
PREDICT_CACHE: dict[datetime, dict] = {}


def engine_at(now: datetime) -> CookEngine:
    eng = CookEngine(roast, plan)
    for e in events_all:
        if e.t <= now:
            eng.add_event(e)
    for r in ALL_READ:
        if r.t <= now:
            eng.add_reading(r)
    return eng


def predict(now: datetime) -> dict | None:
    if now in PREDICT_CACHE:
        return PREDICT_CACHE[now]
    if now < SETUP_T:
        return None
    p = engine_at(now).predict(now).to_dict()
    PREDICT_CACHE[now] = p
    return p


def history(now: datetime) -> list[dict]:
    out = []
    t = IN_T + timedelta(minutes=30)
    while t <= min(now, PULL_T - timedelta(minutes=1)):
        p = predict(t)
        if p and p.get("pull_time"):
            out.append({k: p[k] for k in ("computed_at", "pull_time", "pull_time_lo", "pull_time_hi", "dinner_ready_time")})
        t += timedelta(minutes=10)
    return out


LABELS = {"tp08s-1": "Meat 1", "tp08s-2": "Meat 2", "tp07s-1": "Oven air"}


def probes(now: datetime) -> list[dict]:
    out = []
    for pid, role in (("tp08s-1", "meat"), ("tp08s-2", "meat"), ("tp07s-1", "ambient")):
        rs = [r for r in ALL_READ if r.probe_id == pid and r.t <= now]
        last = rs[-1] if rs else None
        out.append({"probe_id": pid, "role": role, "label": LABELS[pid], "source": "rtl_433",
                    "last_seen": iso(last.t) if last else None,
                    "last_temp_f": last.temp_f if last else None,
                    "stale": bool(last and (now - last.t).total_seconds() > 180), "signal": None})
    return out


def schedule(now: datetime, pred: dict | None) -> list[dict]:
    if phase_at(now) == Phase.SETUP:
        return []
    pull = PULL_T if now >= PULL_T else (datetime.fromisoformat(pred["pull_time"]) if pred and pred.get("pull_time") else None)
    rows = [{"phase": "low_roast", "start": iso(IN_T), "estimated": False}]
    if pull is None:
        return rows
    # like the server: the sear preheat overlaps the rest (starts at the pull)
    pre = pull if now < REST_END else REST_END
    done = datetime.fromisoformat(pred["dinner_ready_time"]) if now < DONE_T else DONE_T
    sear = done - timedelta(minutes=plan.sear_min) if now < SEAR_T else SEAR_T
    rows += [{"phase": "rest", "start": iso(pull), "estimated": now < PULL_T},
             {"phase": "sear_preheat", "start": iso(pre), "estimated": now < REST_END},
             {"phase": "sear", "start": iso(sear), "estimated": now < SEAR_T},
             {"phase": "done", "start": iso(done), "estimated": now < DONE_T}]
    return rows


def state(now: datetime, with_readings=True, cook=True, **over) -> dict:
    if not cook:
        s = {"now": iso(now), "speed": 1, "mode": "demo", "can_control": True, "cook_id": None,
             "cook_name": None, "phase": None, "oven_setpoint_f": None, "roast": None, "plan": None, "profile": None, "events": [],
             "prediction": None, "prediction_history": [], "probes": [], "schedule": [],
             "radio": {"enabled": True, "running": False, "gain": 30, "last_packet": None},
             "peak_temp_f": None, "pull_alarm": None, "step_alerts": [], "rest_oven": None, "cookers": {}}
        if with_readings:
            s["readings"] = []
        return s
    pred = predict(now)
    ph = phase_at(now)
    meat_since_pull = [r.temp_f for r in ALL_READ if r.role == ProbeRole.MEAT and PULL_T <= r.t <= now and r.probe_id == "tp08s-1"]
    peak = None
    if ph in (Phase.REST, Phase.SEAR_PREHEAT, Phase.SEAR, Phase.DONE):
        peak = round(max(meat_since_pull), 1) if meat_since_pull else None
    elif ph == Phase.LOW_ROAST and now > IN_T + timedelta(hours=1):
        peak = None
    last_pkt = [r for r in ALL_READ if r.t <= now]
    s = {
        "now": iso(now), "speed": 1, "mode": "demo", "can_control": True, "cook_id": COOK_ID,
        "cook_name": display_info(roast, plan)["name"], "phase": ph.value, "oven_setpoint_f": sp_at(now),
        "roast": dc(roast), "plan": plan_to_dict(plan), "profile": display_info(roast, plan),
        "events": [dc(e) for e in events_all if e.t <= now],
        "prediction": pred,
        "prediction_history": history(now),
        "probes": probes(now),
        "schedule": schedule(now, pred),
        "radio": {"enabled": True, "running": ph != Phase.SETUP, "gain": 30,
                  "last_packet": iso(last_pkt[-1].t) if last_pkt else None},
        "peak_temp_f": peak, "pull_alarm": None, "step_alerts": [], "rest_oven": engine_at(now).rest_oven(now), "cookers": {},
    }
    if with_readings:
        s["readings"] = [reading_to_dict(r) for r in ALL_READ if r.t <= now]
    s.update(over)
    return s


def overview(st: dict) -> dict:
    """GET /api/overview for the overview page's fixture: the cook in `st`, plus a second, synthetic cook."""
    p, probes = st["prediction"] or {}, st["probes"]
    meat = [x["last_temp_f"] for x in probes if x["role"] == "meat" and not x["stale"]]
    air = [x["last_temp_f"] for x in probes if x["role"] == "ambient" and not x["stale"]]
    rib = {"cook_id": st["cook_id"], "name": st["cook_name"], "phase": st["phase"], "profile": st["profile"],
           "meat_f": min(meat) if meat else None, "oven_f": air[-1] if air else None,
           "oven_setpoint_f": st["oven_setpoint_f"], "pull_temp_f": st["plan"]["pull_temp_f"],
           "status": p.get("status"), "pull_time": p.get("pull_time"), "pull_due": None,
           "dinner_ready_time": p.get("dinner_ready_time"),
           "probe_ids": [x["probe_id"] for x in probes]}
    now = datetime.fromisoformat(st["now"])
    loin_id = "2026-12-24_1455_loin"
    loin = {"cook_id": loin_id, "name": "Top loin, low and slow", "phase": "low_roast",
            "profile": {"id": "top-loin-low-slow", "name": "Top loin, low and slow", "cut": "top_loin",
                        "cut_name": "top loin roast", "safe_temp_f": None, "visual": "top_loin"},
            "meat_f": 104.3, "oven_f": 226.0, "oven_setpoint_f": 225.0, "pull_temp_f": 125.0, "status": "behind",
            "pull_time": iso(now + timedelta(minutes=118)), "pull_due": None, "dinner_ready_time": iso(now + timedelta(minutes=148)),
            "probe_ids": ["tp08s-3", "tp08s-4", "tp07s-2"]}
    seen = {x["probe_id"]: x for x in probes}
    out_probes = [{"probe_id": x["probe_id"], "role": x["role"], "label": x["label"], "cook_ids": [st["cook_id"]],
                   "last_seen": x["last_seen"], "last_temp_f": x["last_temp_f"]} for x in seen.values()]
    out_probes += [
        {"probe_id": "tp08s-3", "role": "meat", "label": "Loin center", "cook_ids": [loin_id],
         "last_seen": iso(now - timedelta(seconds=20)), "last_temp_f": 104.3},
        {"probe_id": "tp08s-4", "role": "meat", "label": "Loin end", "cook_ids": [loin_id],
         "last_seen": iso(now - timedelta(seconds=35)), "last_temp_f": 111.8},
        {"probe_id": "tp07s-2", "role": "ambient", "label": "Oven B air", "cook_ids": [loin_id],
         "last_seen": iso(now - timedelta(seconds=40)), "last_temp_f": 226.0},
        {"probe_id": "tp07s-3", "role": "ambient", "label": "Spare air", "cook_ids": [],
         "last_seen": iso(now - timedelta(minutes=6)), "last_temp_f": 68.0}]
    return {"now": st["now"], "speed": st["speed"], "mode": st["mode"], "can_control": True,
            "radio": st["radio"], "probes": out_probes, "cooks": [rib, loin], "resumable": ["2026-12-23_1700_chicken"]}


def write_overview(st: dict) -> None:
    (OUT / "overview.json").write_text(json.dumps(overview(st), indent=1), encoding="utf-8")


def main():
    if "--overview" in sys.argv[1:]:
        write_overview(json.loads((OUT / "state.json").read_text(encoding="utf-8")))
        return
    (OUT / "profiles.json").write_text(json.dumps(catalog(), indent=1), encoding="utf-8")
    mid = at(16, 12)
    st = state(mid)
    (OUT / "state.json").write_text(json.dumps(st, indent=1), encoding="utf-8")
    write_overview(st)

    frames = [at(13, 15), SETUP_T + timedelta(minutes=2), IN_T + timedelta(minutes=5)]
    t = IN_T + timedelta(minutes=20)
    while t < PULL_T - timedelta(minutes=5):
        frames.append(t)
        t += timedelta(minutes=17)
    frames += [PULL_T - timedelta(minutes=3), PULL_T + timedelta(minutes=2), PULL_T + timedelta(minutes=18),
               REST_END + timedelta(minutes=5), SEAR_T + timedelta(minutes=3), DONE_T + timedelta(minutes=3)]
    msgs = []
    prev = None
    for i, f in enumerate(frames):
        if i == 0:
            msgs.append({"at": iso(f), "msg": {"type": "snapshot", "state": state(f, cook=False)}})
        elif i == 1:
            msgs.append({"at": iso(f), "msg": {"type": "snapshot", "state": state(f)}})
        else:
            rs = [reading_to_dict(r) for r in ALL_READ if prev < r.t <= f]
            if rs:
                msgs.append({"at": iso(f), "msg": {"type": "readings", "readings": rs}})
            msgs.append({"at": iso(f), "msg": {"type": "state", "state": state(f, with_readings=False)}})
        prev = f
    # make sure one frame shows a stale probe: add a state inside the dropout
    stale_t = DROP_A + timedelta(minutes=5)
    idx = next(i for i, m in enumerate(msgs) if datetime.fromisoformat(m["at"]) > stale_t)
    msgs.insert(idx, {"at": iso(stale_t), "msg": {"type": "state", "state": state(stale_t, with_readings=False)}})
    for nt, nid, lvl, txt in ((DROP_A + timedelta(minutes=3), "drop", "warn", "tp08s-2 silent for 3 min (radio dropout?)"),
                              (DROP_B + timedelta(seconds=30), "relink", "info", "Radio relinked tp08s-2 after a channel hop")):
        msgs.append({"at": iso(nt), "msg": {"type": "notice", "id": nid, "level": lvl, "text": txt, "t": iso(nt),
                                            "cook_id": COOK_ID, "cook_name": display_info(roast, plan)["name"]}})
    msgs.append({"at": iso(DONE_T + timedelta(minutes=3)), "msg": {"type": "notice", "id": "radio-stop", "level": "alarm",
                 "text": "Radio stopped: rtl_433 exited (dongle unplugged?)", "t": iso(DONE_T + timedelta(minutes=3)),
                 "cook_id": None, "cook_name": None}})
    # readings inside the stale window must be emitted in time order
    msgs.sort(key=lambda m: m["at"])
    (OUT / "cook_timeline.json").write_text(json.dumps({
        "_comment": "Generated by make_fixtures.py: WebSocket messages for one whole cook, 'at' = server time.",
        "messages": msgs}, separators=(",", ":")), encoding="utf-8")
    p = st["prediction"]
    print("pull", PULL_T.strftime("%H:%M"), "| mid status", p["status"], p["minutes_vs_target"],
          "| pred pull", p["pull_time"], "| rec", (p["recommendation"] or {}).get("action"),
          "| frames", len(frames), "| msgs", len(msgs))


if __name__ == "__main__":
    main()
