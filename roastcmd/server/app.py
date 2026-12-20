"""FastAPI app + Hub: one CookSession, browsers over HTTP/WebSocket (docs/VIEW_STATE.md)."""
from __future__ import annotations

import asyncio
import json
import math
import secrets
import threading
import time
from dataclasses import asdict, fields, is_dataclass
from datetime import datetime, timedelta
from enum import Enum
from functools import lru_cache
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles

from .. import planner, profiles
from ..archive import own_cooks
from ..cli import PHASE_CMDS, parse_clock
from ..engine import CookEngine
from ..limits import check_cook, check_when
from ..models import CookPlan, Phase, Roast
from ..session import PROBES, CookSession, RadioError, RealClock
from ..store import CookStore, event_to_dict, plan_to_dict, reading_to_dict, roast_from_dict
from .debrief_routes import add_debrief_routes
from .archive_routes import add_archive_routes

ROOT = Path(__file__).resolve().parents[2]
WEB_DIR = ROOT / "web"
ASSETS_DIR = ROOT / "assets"

LIVE_PREDICT_EVERY_S = 30.0       # real seconds
VIRTUAL_PREDICT_EVERY = timedelta(minutes=1)
READINGS_EVERY_S = 1.0
STATE_HEARTBEAT_S = 60.0
TICK_S = 0.2


def jsonable(v: Any) -> Any:
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, Enum):
        return v.value
    if isinstance(v, dict):
        return {str(k): jsonable(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    if is_dataclass(v) and not isinstance(v, type):
        return jsonable(asdict(v))
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if hasattr(v, "item"):  # numpy scalar
        return jsonable(v.item())
    if hasattr(v, "tolist"):
        return jsonable(v.tolist())
    return v


def dumps(v: Any) -> str:
    return json.dumps(jsonable(v), separators=(",", ":"))


def _aware(t: datetime) -> datetime:
    try:
        return t if t.tzinfo else t.astimezone()
    except (OSError, OverflowError):  # Windows has no local time zone for years before 1970
        raise ValueError(f"can't use the date {t:%Y-%m-%d}") from None


def schedule_for(eng: CookEngine, pred) -> list[dict[str, Any]]:
    """Phase starts: actual where the event exists, else estimated from the predicted pull.
    The post-pull estimates are the engine's, so they agree with prediction.dinner_ready_time."""
    actual = {ph: eng.phase_start(ph) for ph in Phase}
    out = []

    def put(ph: Phase, est: datetime | None) -> datetime | None:
        t = actual.get(ph) or est
        if t is not None:
            out.append({"phase": ph.value, "start": t, "estimated": actual.get(ph) is None})
        return t

    put(Phase.LOW_ROAST, None)
    pull = put(Phase.REST, pred.pull_time if pred else None)
    if pull is None:
        return out
    pre, sear, done = eng.post_pull_times(pull, pred.computed_at if pred else pull)
    put(Phase.SEAR_PREHEAT, pre)   # pre and sear are None for a cook without a sear
    put(Phase.SEAR, sear)
    put(Phase.DONE, done)
    return out


class Hub:
    """Owns the active CookSession and fans its events out to browsers."""

    def __init__(self, store: CookStore, mode: str = "live", key: str | None = None, clock=None,
                 radio: dict | None = None):
        self.store = store
        self.mode = mode
        self.key = key or secrets.token_urlsafe(9)
        self.clock = clock or RealClock()
        self.radio_cfg = radio  # {"exe", "probes", "gain"} or None
        self.session: CookSession | None = None
        self.driver = None  # demo / replay driver (has .stop())
        self._mx = threading.Lock()
        self._readings: list = []
        self._notices: list[dict] = []
        self._dirty = True
        self._predict_now = False
        self._last_pred_real = 0.0
        self._last_pred_virtual: datetime | None = None
        self._last_state = 0.0
        self._predicting = False
        self.clients: dict[Any, tuple[asyncio.Queue, bool]] = {}
        self.radio_notice: dict | None = None

    # ------------------------------------------------------------------ session
    def now(self) -> datetime:
        return (self.session.clock if self.session else self.clock).now()

    @property
    def speed(self) -> float:
        return float((self.session.clock if self.session else self.clock).speed)

    def set_session(self, s: CookSession | None) -> None:
        old, self.session = self.session, s
        if old is not None:
            old.listeners.clear()
            old.stop()
        with self._mx:
            self._readings.clear()
        if s is not None:
            s.add_listener(self._on_event)
            self._last_pred_virtual = None
            if self.radio_cfg:
                try:
                    s.start_radio(self.radio_cfg["exe"], self.radio_cfg["probes"], self.radio_cfg.get("gain"))
                except (RadioError, OSError) as e:
                    s.notice(f"radio: {e}", "alarm")
        self._predict_now = s is not None
        self._dirty = True

    def _on_event(self, ev: dict) -> None:
        with self._mx:
            if ev["type"] == "readings":
                self._readings.extend(ev["readings"])
            elif ev["type"] == "notice":
                self._notices.append({k: ev[k] for k in ("type", "id", "level", "text", "t")})
            else:
                self._dirty = True
                if ev.get("reason") in ("event", "plan", "undo"):
                    self._predict_now = True

    def notice(self, text: str, level: str = "info") -> None:
        if self.session:
            self.session.notice(text, level)
        else:
            self._on_event({"type": "notice", "id": f"h{time.monotonic_ns()}", "level": level,
                            "text": text, "t": self.now()})

    # ------------------------------------------------------------------ state
    def state(self, include_readings: bool = True) -> dict[str, Any]:
        s = self.session
        radio = {"enabled": bool(self.radio_cfg), "running": False,
                 "gain": self.radio_cfg.get("gain") if self.radio_cfg else None, "last_packet": None}
        base = {"now": self.now(), "speed": self.speed, "mode": self.mode, "can_control": False,
                "cook_id": None, "phase": Phase.SETUP.value, "oven_setpoint_f": None, "roast": None,
                "plan": None, "profile": None, "events": [], "prediction": None, "prediction_history": [],
                "probes": [], "schedule": [], "radio": radio, "peak_temp_f": None}
        if include_readings:
            base["readings"] = []
        if s is None:
            return base
        with s.lock:
            now = s.now()
            eng = s.eng
            phase = eng.phase_at(now)
            sp = eng.plan.low_oven_f if phase == Phase.SETUP else None
            for e in eng.events:
                if e.t <= now and e.oven_setpoint_f is not None:
                    sp = e.oven_setpoint_f
            pred = s.prediction
            radio.update(running=bool(s.radio_running), last_packet=s.radio_last_packet,
                         gain=s.radio_gain if s.radio_gain is not None else radio["gain"])
            base.update(
                now=now, cook_id=s.cid, phase=phase.value, oven_setpoint_f=sp,
                roast=asdict(eng.roast), plan=plan_to_dict(eng.plan),
                profile=profiles.display_info(eng.roast, eng.plan),
                events=[event_to_dict(e) for e in eng.events],
                prediction=pred.to_dict() if pred else None,
                prediction_history=list(s.prediction_history),
                probes=s.probes(now), schedule=schedule_for(eng, pred),
                peak_temp_f=(pred.fitted_params.get("peak_temp_f") if pred else None))
            if include_readings:
                base["readings"] = [reading_to_dict(r) for r in eng.readings]
        return jsonable(base)

    # ------------------------------------------------------------------ push loop
    async def broadcast(self, payload_by_ctl: dict[bool, str]) -> None:
        for ws, (q, ctl) in list(self.clients.items()):
            try:
                q.put_nowait(payload_by_ctl[ctl])
            except asyncio.QueueFull:
                self.clients.pop(ws, None)

    async def push_state(self) -> None:
        self._dirty = False
        self._last_state = time.monotonic()
        st = await asyncio.to_thread(self.state, False)
        out = {}
        for ctl in (False, True):
            st["can_control"] = ctl
            out[ctl] = dumps({"type": "state", "state": st})
        await self.broadcast(out)

    def _predict_due(self) -> bool:
        s = self.session
        if s is None or self._predicting:
            return False
        if self._predict_now:
            return True
        if s.eng.phase_at(s.now()) == Phase.DONE:
            return False
        if self.mode == "live":
            return time.monotonic() - self._last_pred_real >= LIVE_PREDICT_EVERY_S
        return self._last_pred_virtual is None or s.now() - self._last_pred_virtual >= VIRTUAL_PREDICT_EVERY

    async def _predict(self, s: CookSession) -> None:
        try:
            await asyncio.to_thread(s.predict)
        except Exception as e:  # engine trouble must not kill the server
            self.notice(f"prediction failed: {type(e).__name__}: {e}", "warn")
        finally:
            self._predicting = False

    async def run(self) -> None:
        last_readings = 0.0
        while True:
            await asyncio.sleep(TICK_S)
            try:
                with self._mx:
                    notices, self._notices = self._notices, []
                for n in notices:
                    m = dumps(n)
                    await self.broadcast({False: m, True: m})
                if self._readings and time.monotonic() - last_readings >= READINGS_EVERY_S:
                    last_readings = time.monotonic()
                    with self._mx:
                        rs, self._readings = self._readings, []
                    m = dumps({"type": "readings", "readings": [reading_to_dict(r) for r in rs]})
                    await self.broadcast({False: m, True: m})
                if self._predict_due():
                    s = self.session
                    self._predicting, self._predict_now = True, False
                    self._last_pred_real, self._last_pred_virtual = time.monotonic(), s.now()
                    asyncio.create_task(self._predict(s))
                if self._dirty or time.monotonic() - self._last_state >= STATE_HEARTBEAT_S:
                    await self.push_state()
            except Exception as e:  # keep pushing whatever happens
                print(f"  ! push loop: {type(e).__name__}: {e}")

    # ------------------------------------------------------------------ commands
    def command(self, cmd: str, args: dict, t: datetime | None) -> str:
        s = self.session
        if s is None:
            raise ValueError("no active cook (start one on the setup page)")
        now = s.now()
        t = _aware(t) if t else now
        check_when(t, now)
        sp = args.get("setpoint_f")
        sp = None if sp is None else float(sp)
        if cmd in PHASE_CMDS:
            return " ".join(s.phase_change(PHASE_CMDS[cmd], t, sp))
        if cmd == "setpoint":
            if sp is None:
                raise ValueError("setpoint needs setpoint_f")
            return s.set_setpoint(sp, t)
        if cmd == "door":
            return s.door(t)
        if cmd == "reading":
            key = str(args.get("probe", "m"))
            if key not in PROBES:
                raise ValueError(f"unknown probe {key!r} (m, m2 or o)")
            msg = s.add_reading(key, float(args["temp_f"]), t)
            return "ok" + (f" {msg}" if msg else "")
        if cmd == "dinner":
            raw = str(args["time"])
            try:
                dt = _aware(datetime.fromisoformat(raw))
            except ValueError:
                dt = parse_clock(raw, now)
            return s.set_dinner(dt)
        if cmd == "pulltemp":
            return s.set_pull_temp(float(args["temp_f"]))
        if cmd == "undo":
            return s.undo()
        raise ValueError(f"unknown command {cmd!r}")

    def new_cook(self, body: dict) -> str:
        now = self.now()
        plan = plan_from_body(body.get("plan") or {}, now)
        p = profiles.get_profile(plan.profile)
        roast = roast_from_dict({"cut": p.cut, "bone_in": p.bone_in, **(body.get("roast") or {})})
        profiles.check_cut(roast.cut)
        check_cook(roast, plan)
        eng = CookEngine(roast, plan)  # rejects a bad roast, so build it before anything is on disk
        cid = self.store.create(roast, plan, now, str(body.get("label") or ""))
        self.set_session(CookSession(self.store, cid, eng, clock=self.clock))
        return cid

    def resume(self, cid: str | None) -> str:
        cooks = self.store.list_cooks()
        cid = cid or next(reversed(own_cooks(self.store)), None)
        if not cid:
            raise ValueError("no cooks to resume")
        if cid not in cooks:
            # The id arrives in a request body. Joined to the store root unchecked, "../x" or an
            # absolute path would load, and then log readings into, a directory outside it.
            raise FileNotFoundError(f"No cook {cid!r} in {self.store.root}")
        eng = self.store.load_engine(cid)
        self.set_session(CookSession(self.store, cid, eng, clock=self.clock))
        return cid

    def shutdown(self) -> None:
        if self.driver is not None:
            self.driver.stop()
        if self.session is not None:
            self.session.stop()


def plan_from_body(d: dict, now: datetime) -> CookPlan:
    names = {f.name for f in fields(CookPlan)}
    kw = {k: v for k, v in d.items() if k in names and v is not None}
    if isinstance(kw.get("dinner_time"), str):
        kw["dinner_time"] = parse_dinner(kw["dinner_time"], now)
    return profiles.plan_for(kw.pop("profile", None), **kw)


def parse_dinner(raw: str | None, now: datetime) -> datetime | None:
    if not raw:
        return None
    try:
        return _aware(datetime.fromisoformat(raw))
    except ValueError:
        dt = parse_clock(raw, now)
        return dt + timedelta(days=1) if dt < now else dt


@lru_cache(maxsize=64)
def _prior(roast_key: tuple, plan_key: tuple, oven_f: float):
    roast = Roast(**dict(roast_key))
    plan = CookPlan(**dict(plan_key))
    return planner.prior_cook_minutes(roast, plan, oven_f)


def _flag(v: str) -> bool:
    return v.strip().lower() in ("1", "true", "yes", "y", "on")


def plan_preview(q: dict[str, str], now: datetime) -> dict[str, Any]:
    """Setup-page numbers. Takes any Roast / CookPlan field, with the same defaults as POST /api/cook."""
    q = {k: v for k, v in q.items() if v != ""}

    def num(k, default=None):
        v = q.get(k)
        return default if v is None else float(v)
    weight, length, girth = num("weight_lb"), num("length_in"), num("girth_in")
    if not (weight and length and girth):
        raise ValueError("weight_lb, length_in and girth_in are required")
    ribs = q.get("ribs")
    p = profiles.get_profile(q.get("profile"))
    roast = Roast(weight_lb=weight, length_in=length, girth_in=girth,
                  bone_in=_flag(q["bone_in"]) if "bone_in" in q else p.bone_in, cut=q.get("cut", p.cut),
                  ribs=int(float(ribs)) if ribs is not None else None,
                  start_temp_f=num("start_temp_f", 38.0))
    profiles.check_cut(roast.cut)
    flags = ("cold_start", "convection", "rest_uncovered")
    plan = plan_from_body({f.name: q[f.name] if f.name in ("dinner_time", "profile") else
                           _flag(q[f.name]) if f.name in flags else float(q[f.name])
                           for f in fields(CookPlan) if f.name in q}, now)
    rk = tuple(sorted(asdict(roast).items()))
    pk = tuple(sorted((k, v) for k, v in asdict(plan).items() if k != "dinner_time"))
    tgt = planner.target_pull_time(plan)

    def row(oven_f: float) -> dict[str, Any]:
        p10, p50, p90 = _prior(rk, pk, float(oven_f))
        put = tgt - timedelta(minutes=p50 + 0.5 * (p90 - p50)) if tgt else None
        return {"oven_f": oven_f, "p10": round(p10, 1), "p50": round(p50, 1), "p90": round(p90, 1),
                "put_in_by": put}
    main = row(plan.low_oven_f)
    table = [row(float(f)) for f in range(int(plan.oven_min_f), int(plan.oven_max_f) + 1, 10)]
    return jsonable({"prior_minutes": {k: main[k] for k in ("p10", "p50", "p90")},
                     "put_in_by": main["put_in_by"], "table": table})


# ---------------------------------------------------------------------- app

def create_app(hub: Hub, web_dir: Path = WEB_DIR, assets_dir: Path = ASSETS_DIR) -> FastAPI:
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(hub.run())
        if hub.driver is not None:
            hub.driver.start()
        yield
        task.cancel()
        await asyncio.to_thread(hub.shutdown)

    app = FastAPI(title="Roast Command", lifespan=lifespan)
    app.state.hub = hub

    @app.middleware("http")
    async def revalidate(request: Request, call_next):
        """Browsers must check for a newer file each time, so an update never runs with old scripts."""
        r = await call_next(request)
        r.headers.setdefault("Cache-Control", "no-cache")
        return r

    def has_key(req_key: str | None) -> bool:
        return bool(req_key) and secrets.compare_digest(req_key, hub.key)

    def key_of(request: Request) -> str | None:
        return request.headers.get("x-roast-key") or request.query_params.get("key")

    def j(obj: Any, status: int = 200) -> Response:
        return Response(dumps(obj), status_code=status, media_type="application/json")

    @app.get("/api/state")
    async def get_state(request: Request):
        st = await asyncio.to_thread(hub.state, True)
        st["can_control"] = has_key(key_of(request))
        return j(st)

    async def body_of(request: Request) -> dict:
        try:
            b = await request.json()
            return b if isinstance(b, dict) else {}
        except Exception:
            return {}

    @app.post("/api/command")
    async def post_command(request: Request):
        if not has_key(key_of(request)):
            return j({"ok": False, "message": "control key required"}, 403)
        b = await body_of(request)
        cmd = str(b.get("cmd", "")).strip().lower()
        try:
            t = datetime.fromisoformat(b["t"]) if b.get("t") else None
            msg = await asyncio.to_thread(hub.command, cmd, b.get("args") or {}, t)
        except (ValueError, KeyError, TypeError) as e:
            text = f"{cmd}: {e}"
            hub.notice(f"command failed: {text}", "warn")
            return j({"ok": False, "message": text})
        return j({"ok": True, "message": msg})

    @app.post("/api/cook")
    async def post_cook(request: Request):
        if not has_key(key_of(request)):
            return j({"ok": False, "message": "control key required"}, 403)
        try:
            cid = await asyncio.to_thread(hub.new_cook, await body_of(request))
        except (ValueError, KeyError, TypeError) as e:
            return j({"ok": False, "message": str(e)}, 400)
        return j({"ok": True, "message": f"new cook {cid}", "cook_id": cid})

    @app.post("/api/cook/resume")
    async def post_resume(request: Request):
        if not has_key(key_of(request)):
            return j({"ok": False, "message": "control key required"}, 403)
        b = await body_of(request)
        try:
            cid = await asyncio.to_thread(hub.resume, b.get("cook_id"))
        except (ValueError, FileNotFoundError) as e:
            return j({"ok": False, "message": str(e)}, 404)
        except (TypeError, KeyError) as e:  # the cook's files are there but do not load
            return j({"ok": False, "message": f"cook could not be loaded: {e}"}, 400)
        return j({"ok": True, "message": f"resumed {cid}", "cook_id": cid})

    @app.get("/api/profiles")
    async def get_profiles():
        return j(profiles.catalog())

    @app.get("/api/plan_preview")
    async def get_plan_preview(request: Request):
        try:
            out = await asyncio.to_thread(plan_preview, dict(request.query_params), hub.now())
        except (ValueError, TypeError) as e:
            return j({"ok": False, "message": str(e)}, 400)
        return j(out)

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        await ws.accept()
        ctl = has_key(ws.query_params.get("key"))
        q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        st = await asyncio.to_thread(hub.state, True)
        st["can_control"] = ctl
        await ws.send_text(dumps({"type": "snapshot", "state": st}))
        hub.clients[ws] = (q, ctl)

        async def sender():
            while True:
                await ws.send_text(await q.get())

        async def receiver():
            while True:
                await ws.receive_text()  # clients don't send anything we need; detects close

        tasks = [asyncio.create_task(sender()), asyncio.create_task(receiver())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        except WebSocketDisconnect:
            pass
        finally:
            hub.clients.pop(ws, None)
            for tk in tasks:
                tk.cancel()

    add_debrief_routes(app, hub, lambda request: has_key(key_of(request)), j)
    add_archive_routes(app, hub, lambda request: has_key(key_of(request)), j)

    assets_dir.mkdir(exist_ok=True)
    app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")
    app.mount("/", StaticFiles(directory=web_dir, html=True, check_dir=False), name="web")
    return app
