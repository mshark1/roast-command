"""FastAPI app + Hub: a CookSession per active cook, browsers over HTTP/WebSocket (docs/VIEW_STATE.md)."""
from __future__ import annotations

import asyncio
import json
import logging
import shutil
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

from .. import device_models, notices as notices_mod
from .. import planner, profiles
from ..alerts import STEP_PHASES, Kitchen, active_alarm
from ..archive import is_imported, own_cooks
from ..cli import PHASE_CMDS, parse_clock
from ..cookers import CookerExists, CookerStore, cooker_to_dict, cookers_dir
from ..engine import CookEngine, unsafe_pull_note
from ..limits import check_cook, check_serve_temp, check_when
from ..models import CookPlan, Phase, Reading, Roast
from ..radio import ASSIGNMENTS, UNASSIGNED, ProbeAssignments, RadioError, RadioService, radio_dir
from ..session import PROBES, CookSession, RealClock
from ..store import CookStore, event_to_dict, plan_to_dict, reading_to_dict, roast_from_dict
from .awards_routes import add_awards_routes
from .debrief_routes import add_debrief_routes
from .notices_routes import add_notices_routes
from .archive_routes import add_archive_routes
from .launch import unfinished_cooks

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


class CookLookupError(LookupError):
    """A request named no cook, or a cook that is not active. `status` is the HTTP status."""

    def __init__(self, message: str, cook_ids: list[str], status: int):
        super().__init__(message)
        self.message, self.cook_ids, self.status = message, cook_ids, status


class ProbeConflict(ValueError):
    """A new cook names a probe another active cook holds, without saying to move or share it."""


def _ids(v: Any, field: str) -> list[str]:
    if v is None:
        return []
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise ValueError(f"{field} must be a list of probe ids")
    return list(dict.fromkeys(v))


class Slot:
    """One active cook in the hub: its session and its own push and forecast schedule, so a slow
    forecast for one cook never holds up another."""

    def __init__(self, session: CookSession):
        self.session = session
        self.cid = session.cid
        self.name = cook_name(session)
        self.readings: list = []
        self.dirty = True
        self.predict_now = True
        self.predicting = False
        self.steps_failed = False
        self.pushing = False
        self.last_pred_real = 0.0
        self.last_pred_virtual: datetime | None = None
        self.last_state = 0.0
        self.last_readings = 0.0
        self.headline: dict[str, Any] | None = None  # last overview entry, used while the cook is busy
        self.attention: dict[str, Any] | None = None  # newest alarm or warning: {"level", "id", "t"}, for the overview


def cook_name(s: CookSession) -> str:
    """A short name for notices and the overview: the profile's name, else the cut's, else the id."""
    info = profiles.display_info(s.eng.roast, s.eng.plan)
    name = info.get("name") or info.get("cut_name") or s.cid
    return name.removesuffix(" (changed)")


class Client:
    """A browser socket. `cook` is the cook id it asked for, or None for a bare /ws."""

    def __init__(self, ctl: bool, cook: str | None):
        self.q: asyncio.Queue = asyncio.Queue(maxsize=1000)
        self.ctl, self.cook = ctl, cook
        self.close_code = 1000


class Hub:
    """Holds a CookSession per active cook and fans their events out to browsers."""

    def __init__(self, store: CookStore, mode: str = "live", key: str | None = None, clock=None,
                 radio: dict | None = None):
        self.store = store
        self.mode = mode
        self.key = key or secrets.token_urlsafe(9)
        self.clock = clock or RealClock()
        self.radio_cfg = radio  # {"exe", "probes", "gain"} (tests: also "args", "max_restarts") or None
        self.radio: RadioService | None = None
        self.radio_dir = radio_dir(store)
        self.cookers = CookerStore(cookers_dir(store))
        self.assignments = ProbeAssignments(None)
        self.radio_last: dict[str, Reading] = {}  # every mapped probe's last reading, assigned or not
        if radio:
            self.radio = RadioService(radio["exe"], radio["probes"], radio.get("gain"), folder=self.radio_dir,
                                      notice=self._radio_notice, args=radio.get("args"),
                                      max_restarts=radio.get("max_restarts"))
            self.assignments = ProbeAssignments(self.radio_dir / ASSIGNMENTS)
        self.slots: dict[str, Slot] = {}  # cook id -> Slot, in the order they were started
        self.driver = None  # demo / replay driver (has .stop())
        self._mx = threading.RLock()
        self._notices: list[dict] = []
        self._notice_writer = notices_mod.NoticeWriter(store)   # saves alerts off the server loop
        self._roster_changed = True  # cooks added or closed: settle the sockets in the push loop
        self._empty_state = 0.0
        self.clients: dict[Any, Client] = {}

    # ------------------------------------------------------------------ sessions
    def now(self) -> datetime:
        return self.clock.now()

    @property
    def speed(self) -> float:
        return float(self.clock.speed)

    @property
    def sessions(self) -> list[CookSession]:
        with self._mx:
            return [sl.session for sl in self.slots.values()]

    def cook_ids(self) -> list[str]:
        with self._mx:
            return list(self.slots)

    @property
    def session(self) -> CookSession | None:
        """The active cook's session when there is exactly one, else None."""
        with self._mx:
            return next(iter(self.slots.values())).session if len(self.slots) == 1 else None

    def find(self, cid: str) -> CookSession | None:
        with self._mx:
            sl = self.slots.get(cid)
            return sl.session if sl else None

    def resolve(self, cid: str | None) -> str | None:
        """The cook a request means: `cid` if it is active; with no id, the only active cook (None
        when there is none). Never guesses between several."""
        with self._mx:
            ids = list(self.slots)
        if cid is None:
            if len(ids) > 1:
                raise CookLookupError(f"{len(ids)} cooks are active: name one ({', '.join(ids)})", ids, 409)
            return ids[0] if ids else None
        if cid not in ids:
            raise CookLookupError(f"no active cook {cid!r}", ids, 404)
        return cid

    def add_session(self, s: CookSession) -> None:
        """Make `s` an active cook. It replaces a session of the same cook, and cooks already
        done are closed, as starting a new cook did when the server held one."""
        self._insert(s)
        self._settle_new(s)

    def _settle_new(self, s: CookSession) -> None:
        """After `_insert`, outside the hub lock: it takes cooks' locks."""
        if self.radio is not None:
            self.start_radio()
            self._refresh_probes(s.cid)

    def _insert(self, s: CookSession) -> None:
        with self._mx:
            now = self.now()
            for cid, sl in list(self.slots.items()):
                if cid == s.cid:
                    self._drop(cid)
                elif sl.session.eng.phase_at(now) == Phase.DONE:
                    # its pages lose the cook: say why before they are sent to the list of cooks
                    self._cook_notice(sl, f"{sl.name} is done and was closed because another cook started. "
                                          "Resume it to see it again.")
                    self._drop(cid)
            sl = Slot(s)
            s.add_listener(lambda ev, sl=sl: self._on_event(sl, ev))  # before readings can be routed to it
            s.kitchen = lambda sl=sl: self._kitchen(sl)
            self.slots[s.cid] = sl
            self._roster_changed = True

    def _kitchen(self, sl: Slot) -> Kitchen:
        """What this cook's step alerts say about the other active cooks. Called with the cook's lock held, so it
        takes no lock: the list is copied in one step."""
        slots = list(self.slots.values())

        def which(x: Slot) -> str:
            """Tells apart cooks with the same name: by weight, else by cook id. "" when the name is enough."""
            same = [y for y in slots if y is not x and y.name == x.name]
            if not same:
                return ""
            lb = f"{x.session.eng.roast.weight_lb:g} lb"
            return f"{lb} roast" if all(f"{y.session.eng.roast.weight_lb:g} lb" != lb for y in same) else f"Cook {x.cid}"

        def air(x: Slot) -> set[str]:
            return {pid for pid, role in list(x.session.radio_expected.items()) if role == "ambient"}

        roasting = []
        for x in slots:
            if x is sl or x.session.eng.phase_at(x.session.now()) != Phase.LOW_ROAST:
                continue
            if air(sl) and air(x) and not air(sl) & air(x):
                continue   # each has its own oven probe: another oven
            roasting.append(f"{x.name} ({which(x)})" if which(x) else x.name)
        return Kitchen(which(sl), tuple(roasting))

    def _drop(self, cid: str) -> CookSession | None:
        """Take a cook out of the hub (call with `_mx` held). Since the radio moved to the hub, a
        session has nothing of its own to stop; the radio is stopped only at shutdown."""
        sl = self.slots.pop(cid, None)
        if sl is None:
            return None
        sl.session.listeners.clear()
        self._roster_changed = True
        return sl.session

    ATTENTION_FOR = timedelta(minutes=10)   # how long an alarm or warning keeps its cook flagged in the overview

    def _flag(self, sl: Slot, level: str, nid: str, t: Any) -> None:
        """Remember the newest alarm or warning of a cook, so the overview can point at it. Caller holds `_mx`."""
        if level in ("alarm", "warn"):
            sl.attention = {"level": level, "id": nid, "t": t}

    def _attention(self, sl: Slot) -> dict[str, Any] | None:
        a = sl.attention
        if a is not None and self.now() - a["t"] > self.ATTENTION_FOR:
            sl.attention = a = None
        return dict(a) if a else None

    def _cook_notice(self, sl: Slot, text: str, level: str = "info", **extra: Any) -> None:
        with self._mx:
            nid, now = f"{sl.cid}/h{time.monotonic_ns()}", self.now()     # one id and one time: the flag and the notice are the same event
            self._flag(sl, level, nid, now)
            self._notices.append({"type": "notice", "id": nid, "level": level,
                                  "text": text, "t": now, "cook_id": sl.cid, "cook_name": sl.name,
                                  **extra})

    def close(self, cid: str) -> str:
        """Stop holding a cook. Its files stay, and it can be resumed."""
        with self._mx:
            if cid not in self.slots:
                raise CookLookupError(f"no active cook {cid!r}", list(self.slots), 404)
            self._drop(cid)
        return f"closed {cid}"

    def set_session(self, s: CookSession | None) -> None:
        """Close every cook, then hold `s` alone (None: no cook)."""
        with self._mx:
            for cid in list(self.slots):
                self._drop(cid)
            self._roster_changed = True
        if s is not None:
            self.add_session(s)

    # ------------------------------------------------------------------ radio
    def start_radio(self) -> None:
        """Start the one rtl_433 if it is not running. A failure is a notice: manual entry still works."""
        if self.radio is None or (self.radio.running and self.radio.check()):
            return
        try:
            self.radio.start(self._on_radio_reading, on_watch=self._check_probes)
        except (RadioError, OSError) as e:
            self.notice(f"radio: {e}", "alarm")
            return
        for cid in self.cook_ids():
            self._refresh_probes(cid)

    def _radio_notice(self, text: str, level: str, probe_ids: list[str] | None = None,
                      relink: dict | None = None) -> None:
        """A notice from the radio. One about probes (`probe_ids`) goes once to each active cook
        holding any of them; with none held, or about no probe, it is the hub's own."""
        extra = {"relink": relink} if relink else {}
        with self._mx:
            held = {c for p in probe_ids or () for c in self.assignments.holders(p)}
            to = [sl for cid, sl in self.slots.items() if cid in held]
            for sl in to:
                self._cook_notice(sl, text, level, **extra)
            if not to:
                self._notices.append({"type": "notice", "id": f"h{time.monotonic_ns()}", "level": level,
                                      "text": text, "t": self.now(), "cook_id": None, "cook_name": None,
                                      **extra})
            for sl in self.slots.values():
                sl.dirty = True  # radio.running or the open questions may have changed
            self._empty_state = 0.0  # and the no-cook State too

    def _on_radio_reading(self, r: Reading) -> None:
        """From the radio thread: to every active cook holding the probe, else to unassigned.jsonl."""
        self.radio_last[r.probe_id] = r
        with self._mx:
            to = [self.slots[c].session for c in self.assignments.holders(r.probe_id) if c in self.slots]
        if not to:
            try:
                self.radio_dir.mkdir(parents=True, exist_ok=True)
                with open(self.radio_dir / UNASSIGNED, "a", encoding="utf-8") as f:
                    f.write(json.dumps(reading_to_dict(r)) + "\n")
            except OSError:
                pass
            return
        for s in to:  # one cook failing must not cost the next cook sharing an air probe its reading
            try:
                s.ingest_reading(r)
            except Exception as e:
                print(f"  ! radio reading for {s.cid}: {type(e).__name__}: {e}")

    def _check_probes(self) -> None:
        # the radio first: a cook's own check failing must not keep the radio notice from coming
        if self.radio is not None:
            try:
                with self._mx:
                    started = [self.slots[c].session.radio_started for c in self._active_others()
                               if self.assignments.probes_of(c) and self.slots[c].session.radio_started is not None]
                self.radio.check_silence(min(started) if started else None)
            except Exception:
                logging.getLogger("roastcmd.server").exception("radio silence check failed")
        for s in self.sessions:
            s.check_probes()

    def _refresh_probes(self, cid: str) -> None:
        """Tell a cook which radio probes it holds now."""
        s = self.find(cid)
        if s is None or self.radio is None:
            return
        roles = self.radio.roles()
        held = {p: roles[p] for p in roles if p in set(self.assignments.probes_of(cid))}
        s.expect_probes(held, self.radio.labels(), self.now() if self.radio.running else None,
                        self.assignments.released(cid))

    def _active_others(self, cid: str | None = None) -> set[str]:
        """Active cooks other than `cid` that are not done (a done cook is closed when one starts)."""
        now = self.now()
        return {c for c, sl in self.slots.items() if c != cid and sl.session.eng.phase_at(now) != Phase.DONE}

    def _probe_claims(self, body: dict) -> list[tuple[str, str]]:
        """[(probe_id, how)] for a new cook, how = "take" | "move" | "share". With no `probes`, the
        only cook gets every mapped probe; with other cooks running it must name them."""
        names, move, share = body.get("probes"), _ids(body.get("move"), "move"), _ids(body.get("share"), "share")
        if self.radio is None:
            if names or move or share:
                raise ValueError("probes: the radio is off (start the server with --radio)")
            return []
        roles = self.radio.roles()
        others = self._active_others()
        if names is None:
            if others:
                raise ValueError(f"probes: another cook is running ({', '.join(sorted(others))}): name this "
                                 f"cook's probes ({', '.join(roles) or 'none mapped'}), or [] for none")
            names = list(roles)
        names = _ids(names, "probes")
        for pid in [*names, *move, *share]:
            if pid not in roles:
                raise ValueError(f"probes: unknown probe {pid!r} (data/probes.json has "
                                 f"{', '.join(roles) or 'none'})")
        if not set(move) | set(share) <= set(names):
            raise ValueError("move and share may only name probes that are in probes")
        claims = []
        for pid in names:
            held = [c for c in self.assignments.holders(pid) if c in others]
            if not held:
                claims.append((pid, "take"))
            elif pid in move:
                claims.append((pid, "move"))
            elif pid in share and roles[pid] == "ambient":
                claims.append((pid, "share"))
            elif pid in share:
                raise ValueError(f"probes: {pid} is a meat probe and is in cook {held[0]}: a meat probe can "
                                 "be in one cook only (move it instead)")
            else:
                raise ProbeConflict(f"probes: {pid} is in cook {held[0]}: say to move it, or for an oven air "
                                    "probe to share it")
        return claims

    def _give(self, pid: str, cid: str, how: str, t: datetime) -> list[str]:
        """Assign a probe to a cook; returns the cooks that lost it. "share" keeps other active holders."""
        lost = [c for c in self.assignments.holders(pid) if c != cid and (how != "share" or c not in self.slots)]
        for c in lost:
            self.assignments.set(pid, c, False, t)
        self.assignments.set(pid, cid, True, t)
        return lost

    def assign_probe(self, pid: str, cid: str | None, action: str) -> tuple[str, list[str]]:
        """Move, share or remove one probe during a cook. Readings already logged stay where they are.
        Returns (message, the active cooks holding it now)."""
        if self.radio is None:
            raise ValueError("the radio is off (start the server with --radio)")
        roles = self.radio.roles()
        if pid not in roles:
            raise ValueError(f"unknown probe {pid!r} (data/probes.json has {', '.join(roles) or 'none'})")
        if action not in ("move", "share", "remove"):
            raise ValueError("action must be move, share or remove")
        t = self.now()
        with self._mx:
            before = self.assignments.holders(pid)
            if action == "remove":
                if cid is not None and cid not in before:
                    raise ValueError(f"{pid} is not in cook {cid}")
                for c in [cid] if cid else before:
                    self.assignments.set(pid, c, False, t)
            else:
                if cid is None:
                    raise ValueError(f"{action} needs a cook_id")
                self.resolve(cid)
                if action == "share" and roles[pid] != "ambient":
                    held = [c for c in before if c in self.slots and c != cid]
                    if held:
                        raise ValueError(f"{pid} is a meat probe and is in cook {held[0]}: a meat probe can be "
                                         "in one cook only (move it instead)")
                self._give(pid, cid, action, t)
            now_held = [c for c in self.assignments.holders(pid) if c in self.slots]
        for c in set(before) | set(now_held):
            self._refresh_probes(c)
        msg = f"{pid} now in {', '.join(now_held)}" if now_held else f"{pid} is unassigned"
        for c in [c for c in before if c not in self.assignments.holders(pid) and c in self.slots]:
            note = self._tell_moved(c, pid, now_held[0] if now_held else None)
            if action == "remove" and roles[pid] == "meat":
                msg += ". " + note
        return msg, now_held

    def _tell_moved(self, cid: str, pid: str, to: str | None) -> str:
        """A notice on the cook that lost a probe, so the person watching it knows why it went quiet."""
        with self._mx:
            sl = self.slots.get(cid)
            other = self.slots.get(to).name if to in self.slots else to
            meat = self.radio is not None and self.radio.roles().get(pid) == "meat"
        where = f"moved to {other}" if to else "was removed"
        text = f"{pid} {where}. " + (f"{sl.name if sl else cid}'s pull no longer waits for that probe: check that spot "
                                    "by hand before you pull." if meat else "This cook no longer gets its readings.")
        if sl is not None:
            self._cook_notice(sl, text, "warn" if meat else "info")
        return text

    def _on_event(self, sl: Slot, ev: dict) -> None:
        with self._mx:
            if ev["type"] == "readings":
                sl.readings.extend(ev["readings"])
                if any(r.source == "manual" for r in ev["readings"]):
                    sl.predict_now = True   # a typed reading may answer an alarm: don't let it sound on until the next forecast
            elif ev["type"] == "notice":
                extra = {k: ev[k] for k in ("pull_alarm", "step_alert") if k in ev}
                self._flag(sl, ev["level"], f"{sl.cid}/{ev['id']}", ev["t"])
                self._notices.append({"type": "notice", "id": f"{sl.cid}/{ev['id']}", "level": ev["level"],
                                      "text": ev["text"], "t": ev["t"], "cook_id": sl.cid, "cook_name": sl.name, **extra})
                if STEP_PHASES.get(extra.get("step_alert"), (None,))[0] == Phase.REST:
                    sl.dirty = sl.predict_now = True   # the pages' text and the rest note change with the alarm, not up to 30 s later
            elif ev["type"] == "alarm_over":
                self._notices.append({**ev, "cook_id": sl.cid})
            else:
                sl.dirty = True
                if ev.get("reason") in ("event", "plan", "undo"):
                    sl.predict_now = True

    def heard(self, full: bool = False) -> dict[str, Any]:
        """The devices the radio hears that send a temperature, ours first (#114). Without the control key only our own
        are listed, with a count of the others, because their ids are the neighbors' (as in the raw log export).
        Without a radio the list is empty and says so."""
        r = self.radio
        rows = r.heard_devices() if r is not None else []
        ours = [d for d in rows if d["ours"]]
        missing = r.not_heard(ours) if r is not None else []

        def with_probes(d: dict) -> dict:
            """The probes each of our transmitters feeds, with what they read and who holds them."""
            d["probes"] = [
                {"probe_id": a.probe_id, "probe": a.probe, "label": a.label, "role": a.role.value,
                 "cook_ids": self.assignments.holders(a.probe_id),
                 "temp_f": self.radio_last[a.probe_id].temp_f if a.probe_id in self.radio_last else None,
                 "read_at": self.radio_last[a.probe_id].t.isoformat() if a.probe_id in self.radio_last else None}
                for a in (r.probe_map.assignments if d["ours"] and r.probe_map is not None else ())
                if a.model == d["model"] and (a.id is None or str(a.id) == d["device_id"])]
            return d
        for d in rows:
            d["probes"] = []
        for d in (*ours, *missing):
            with_probes(d)
        # worst first: a mapped transmitter never heard, then lost, weak, connected; among equals one with a hint
        rank = {"not_heard": 0, "lost": 1, "weak": 2, "connected": 3}
        cands = [*missing, *ours]
        worst = min(cands, key=lambda d: (rank[d["status"]], d["hint"] is None, -d["seconds_since"]), default=None)
        return {"radio": r is not None, "running": bool(r and r.running), "full": full,
                "devices": rows if full else [*ours],
                # for the dashboard card. `ours` counts the transmitters in the probe map, heard or not; "connected" means the
                # transmitter is heard, not that a probe is plugged in. `radio_silent`: rtl_433 itself has printed nothing.
                "summary": {"ours": len(cands), "others": len(rows) - len(ours),
                            **{k: sum(1 for d in cands if d["status"] == k) for k in rank},
                            "radio_silent": bool(r and r.silent_since),
                            "receiver_error": getattr(r, "receiver_error", None),   # the USB receiver can't be used (#274)
                            "worst": None if worst is None else {k: worst[k] for k in ("transport", "model", "device_id", "name", "status", "hint")}},
                "unheard": missing,
                "others": len(rows) - len(ours)}

    def answer_relink(self, body: dict) -> str:
        """Answer the radio's question after a battery change: {model, old_id, new_id, accept}.
        ValueError for a bad body; LookupError when the radio is off or the question is not open."""
        if not isinstance(body.get("accept"), bool):
            raise ValueError("accept must be true or false")
        ids = {k: body.get(k) for k in ("model", "old_id", "new_id")}
        if not all(isinstance(v, (str, int)) and str(v) for v in ids.values()):
            raise ValueError("model, old_id and new_id are required")
        if self.radio is None:
            raise LookupError("the radio is off")
        try:  # not under _mx: the relinker calls back into the hub while holding its own lock
            return self.radio.answer_relink(body["accept"], str(ids["model"]), str(ids["old_id"]),
                                            str(ids["new_id"]))
        finally:
            with self._mx:
                for sl in self.slots.values():
                    sl.dirty = True  # the open questions in State changed

    def notice(self, text: str, level: str = "info", cook_id: str | None = None) -> None:
        s = self.find(cook_id) if cook_id else None
        if s is not None:
            s.notice(text, level)
            return
        with self._mx:
            self._notices.append({"type": "notice", "id": f"h{time.monotonic_ns()}", "level": level,
                                  "text": text, "t": self.now(), "cook_id": None, "cook_name": None})

    # ------------------------------------------------------------------ state
    def _base_state(self, include_readings: bool) -> dict[str, Any]:
        radio = self._radio_block()
        base = {"now": self.now(), "speed": self.speed, "mode": self.mode, "can_control": False,
                "cook_id": None, "cook_name": None, "phase": Phase.SETUP.value, "oven_setpoint_f": None,
                "roast": None, "plan": None, "profile": None, "events": [], "prediction": None,
                "prediction_history": [], "probes": [], "schedule": [], "radio": radio, "peak_temp_f": None,
                "pull_alarm": None, "step_alerts": [], "rest_oven": None, "cookers": {}}
        if include_readings:
            base["readings"] = []
        return base

    def state(self, include_readings: bool = True, cook_id: str | None = None) -> dict[str, Any]:
        """A cook's State. With no id: the only active cook's, or the no-cook State when there is
        none; CookLookupError with two or more."""
        cid = self.resolve(cook_id)
        with self._mx:
            sl = self.slots.get(cid) if cid else None
        base = self._base_state(include_readings)
        if sl is None:
            return jsonable(base)
        s, radio = sl.session, base["radio"]
        imported = is_imported(self.store, sl.cid)   # its oven ids are another computer's: never name a local oven for them
        radio["relink"] = self._questions(sl.cid)
        with s.lock:
            now = s.now()
            eng = s.eng
            phase = eng.phase_at(now)
            pred = s.prediction
            radio.update(last_packet=s.radio_last_packet)
            base.update(
                now=now, cook_id=s.cid, cook_name=sl.name, phase=phase.value,
                oven_setpoint_f=self._setpoint(eng, now, phase),
                roast=asdict(eng.roast), plan=plan_to_dict(eng.plan),
                profile=profiles.display_info(eng.roast, eng.plan),
                events=[event_to_dict(e) for e in eng.events],
                prediction=pred.to_dict() if pred else None,
                prediction_history=list(s.prediction_history),
                probes=s.probes(now), schedule=schedule_for(eng, pred),
                peak_temp_f=(pred.fitted_params.get("peak_temp_f") if pred else None),
                pull_alarm=active_alarm(s.pull_alarms), step_alerts=sorted(s.steps_up),
                rest_oven=eng.rest_oven(now), cookers={} if imported else self.cookers.for_plan(eng.plan.cookers))
            if include_readings:
                base["readings"] = [reading_to_dict(r) for r in eng.readings]
        return jsonable(base)

    def _radio_block(self, cook_id: str | None = None) -> dict[str, Any]:
        """The radio, with its open battery-change questions (see `_questions`)."""
        r = self.radio
        return {"enabled": r is not None, "running": bool(r and r.running),
                "gain": r.gain if r else None, "last_packet": r.last_packet if r else None,
                "silent_since": r.silent_since if r else None,
                "relink": self._questions(cook_id)}

    def _questions(self, cook_id: str | None) -> list[dict[str, Any]]:
        """Open battery-change questions. For a cook: those about probes it holds, and those about
        probes no active cook holds. Without one: all."""
        if self.radio is None:
            return []
        qs = self.radio.pending()  # before _mx: the relinker's lock comes first
        if cook_id is None or not qs:
            return qs
        with self._mx:
            def held_by(q):
                return {c for p in q["probe_ids"] for c in self.assignments.holders(p) if c in self.slots}
            return [q for q in qs if not held_by(q) or cook_id in held_by(q)]

    @staticmethod
    def _setpoint(eng: CookEngine, now: datetime, phase: Phase) -> float | None:
        sp = eng.plan.low_oven_f if phase == Phase.SETUP else None
        for e in eng.events:
            if e.t <= now and e.oven_setpoint_f is not None:
                sp = e.oven_setpoint_f
        return sp

    def _headline(self, sl: Slot) -> dict[str, Any]:
        s = sl.session
        with s.lock:
            now = s.now()
            eng, pred = s.eng, s.prediction
            phase = eng.phase_at(now)
            probes = s.probes(now)
            meat = [p["last_temp_f"] for p in probes if p["role"] == "meat" and not p["stale"]
                    and p["last_temp_f"] is not None]
            oven = [p["last_temp_f"] for p in probes if p["role"] == "ambient" and not p["stale"]
                    and p["last_temp_f"] is not None]
            return jsonable({
                "cook_id": s.cid, "name": sl.name, "phase": phase.value,
                "profile": profiles.display_info(eng.roast, eng.plan),
                "meat_f": min(meat) if meat else None, "oven_f": oven[-1] if oven else None,
                "oven_setpoint_f": self._setpoint(eng, now, phase), "pull_temp_f": eng.plan.pull_temp_f,
                "status": pred.status if pred else None,
                "pull_time": pred.pull_time if pred else None,
                "pull_due": pred.fitted_params.get("pull_due") if pred and phase == Phase.LOW_ROAST else None,
                "dinner_ready_time": pred.dinner_ready_time if pred else None,
                "probe_ids": list(s.radio_expected)})

    def overview(self, busy_wait_s: float = 0.5) -> dict[str, Any]:
        """Active cooks with their headline numbers, and unfinished cooks that could be resumed.
        A cook busy forecasting for longer than `busy_wait_s` shows its last numbers."""
        with self._mx:
            slots = list(self.slots.values())
        cooks = []
        for sl in slots:
            if sl.session.lock.acquire(timeout=busy_wait_s):
                try:
                    sl.headline = self._headline(sl)
                finally:
                    sl.session.lock.release()
            with self._mx:
                attention = self._attention(sl)
            cooks.append({**(sl.headline or {  # busy since it started: nothing measured to show yet
                "cook_id": sl.cid, "name": sl.name, "phase": None, "profile": None, "meat_f": None,
                "oven_f": None, "oven_setpoint_f": None, "pull_temp_f": None, "status": None,
                "pull_time": None, "pull_due": None, "dinner_ready_time": None, "probe_ids": []}), "attention": jsonable(attention)})
        active = {sl.cid for sl in slots}
        probes = []
        if self.radio is not None:
            labels = self.radio.labels()
            for pid, role in self.radio.roles().items():
                last = self.radio_last.get(pid)
                probes.append({"probe_id": pid, "role": role, "label": labels.get(pid, ""),
                               "cook_ids": [c for c in self.assignments.holders(pid) if c in active],
                               "last_seen": last.t if last else None,
                               "last_temp_f": last.temp_f if last else None})
        return jsonable({"now": self.now(), "speed": self.speed, "mode": self.mode, "can_control": False,
                         "radio": self._radio_block(), "probes": probes, "cooks": cooks,
                         "resumable": [c for c in unfinished_cooks(self.store, self.now()) if c not in active]})

    # ------------------------------------------------------------------ push loop
    def broadcast(self, payload_by_ctl: dict[bool, str], cook: str | None = None, everyone: bool = False) -> None:
        """Queue a message for the sockets of `cook` (plus bare sockets while it is the only cook);
        with `everyone`, for every socket; with neither, for bare sockets."""
        single = len(self.slots) == 1 and cook in self.slots
        for ws, c in list(self.clients.items()):
            if everyone or c.cook == cook or (c.cook is None and single):
                try:
                    c.q.put_nowait(payload_by_ctl[c.ctl])
                except asyncio.QueueFull:
                    self.clients.pop(ws, None)

    def catch_up(self, c: Client) -> None:
        """A page that reconnects gets State for its own cook only. For the others, name every step alert that is not
        up, in case the page still shows one that ended while it was away."""
        with self._mx:
            others = [sl for sl in self.slots.values() if sl.cid != c.cook]
        if c.cook is None:   # the only cook's page, or about to be sent away
            return
        for sl in others:
            for kind in sorted(set(STEP_PHASES) - sl.session.steps_up):
                c.q.put_nowait(dumps({"type": "alarm_over", "step_alert": kind, "cook_id": sl.cid}))

    def _send_away(self, c: Client, ws, text: str, code: int) -> None:
        """Tell a socket which cooks there are, then close it."""
        m = dumps({"type": "cooks", "cook_ids": self.cook_ids(), "message": text})
        self.clients.pop(ws, None)
        c.close_code = code
        try:
            c.q.put_nowait(m)
            c.q.put_nowait(None)  # None: the sender closes the socket
        except asyncio.QueueFull:  # a stuck client: close it now rather than leave it open, silent
            asyncio.get_running_loop().create_task(self._close_ws(ws, code))

    @staticmethod
    async def _close_ws(ws, code: int) -> None:
        try:
            await ws.close(code=code)
        except Exception:  # already gone
            pass

    def _settle_roster(self) -> None:
        """After cooks were added or closed: sockets of a closed cook, and bare sockets once two
        or more cooks are active, get the list of cooks and are closed."""
        with self._mx:
            self._roster_changed = False
            ids = set(self.slots)
        for ws, c in list(self.clients.items()):
            if c.cook is None and len(ids) > 1:
                self._send_away(c, ws, f"{len(ids)} cooks are active: open one", 4409)
            elif c.cook is not None and c.cook not in ids:
                self._send_away(c, ws, f"cook {c.cook} is no longer active", 4404)
        if not ids:
            self._empty_state = 0.0  # push the no-cook State to bare sockets now

    async def _push_state(self, sl: Slot) -> None:
        try:
            sl.dirty = False
            sl.last_state = time.monotonic()
            st = await asyncio.to_thread(self.state, False, sl.cid)
            if self.slots.get(sl.cid) is not sl:
                return
            out = {}
            for ctl in (False, True):
                st["can_control"] = ctl
                out[ctl] = dumps({"type": "state", "state": st})
            self.broadcast(out, cook=sl.cid)
        except CookLookupError:
            pass
        finally:
            sl.pushing = False

    def _push_empty(self) -> None:
        self._empty_state = time.monotonic()
        st = self._base_state(False)
        out = {}
        for ctl in (False, True):
            st["can_control"] = ctl
            out[ctl] = dumps({"type": "state", "state": st})
        self.broadcast(out)

    def _predict_due(self, sl: Slot) -> bool:
        s = sl.session
        if sl.predicting:
            return False
        if sl.predict_now:
            return True
        if s.eng.phase_at(s.now()) == Phase.DONE and not s.eng.rest_rising(s.now()):
            return False
        if self.mode == "live":
            return time.monotonic() - sl.last_pred_real >= LIVE_PREDICT_EVERY_S
        return sl.last_pred_virtual is None or s.now() - sl.last_pred_virtual >= VIRTUAL_PREDICT_EVERY

    async def _predict(self, sl: Slot) -> None:
        try:
            await asyncio.to_thread(sl.session.predict)
        except Exception as e:  # engine trouble must not kill the server
            self.notice(f"prediction failed: {type(e).__name__}: {e}", "warn", sl.cid)
        finally:
            sl.predicting = False

    def _tick(self) -> None:
        with self._mx:
            notices, self._notices = self._notices, []
            roster = self._roster_changed
            slots = list(self.slots.values())
        for n in notices:
            m = dumps(n)
            self.broadcast({False: m, True: m}, everyone=True)
            if n["type"] == "notice":   # not `alarm_over`: that takes an alert down, it is not one
                self._notice_writer.submit(n)   # kept for the debrief and the Notifications page, off this loop: a slow disk must not delay an alarm
        if roster:
            self._settle_roster()
        if not slots and time.monotonic() - self._empty_state >= STATE_HEARTBEAT_S:
            self._push_empty()
        for sl in slots:
            if sl.readings and time.monotonic() - sl.last_readings >= READINGS_EVERY_S:
                sl.last_readings = time.monotonic()
                with self._mx:
                    rs, sl.readings = sl.readings, []
                m = dumps({"type": "readings", "readings": [reading_to_dict(r) for r in rs]})
                self.broadcast({False: m, True: m}, cook=sl.cid)
            self._check_steps(sl)
            if self._predict_due(sl):
                sl.predicting, sl.predict_now = True, False
                sl.last_pred_real, sl.last_pred_virtual = time.monotonic(), sl.session.now()
                asyncio.create_task(self._predict(sl))
            if not sl.pushing and (sl.dirty or time.monotonic() - sl.last_state >= STATE_HEARTBEAT_S):
                sl.pushing = True
                asyncio.create_task(self._push_state(sl))

    def _check_steps(self, sl: Slot) -> None:
        """The alerts after the pull, on every tick: they must not wait for the next forecast or reading."""
        try:
            sl.session.check_steps(wait=False)
        except Exception as e:  # one cook's trouble must not stop the others; say so once, not on every tick
            if not sl.steps_failed:
                sl.steps_failed = True
                self.notice(f"the rest and sear alerts are not working: {type(e).__name__}: {e}. Watch the times "
                            "on the screen.", "warn", sl.cid)

    async def run(self) -> None:
        while True:
            await asyncio.sleep(TICK_S)
            try:
                self._tick()
            except Exception as e:  # keep pushing whatever happens
                print(f"  ! push loop: {type(e).__name__}: {e}")

    # ------------------------------------------------------------------ commands
    def command(self, cmd: str, args: dict, t: datetime | None, cook_id: str | None = None) -> str:
        cid = self.resolve(cook_id)
        s = self.find(cid) if cid else None
        if s is None and cid is not None:  # closed between the two lookups
            raise CookLookupError(f"no active cook {cid!r}", self.cook_ids(), 404)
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
        if cmd == "silence":
            return s.silence_alarm(str(args["pull_alarm"]))
        raise ValueError(f"unknown command {cmd!r}")

    def new_cook(self, body: dict) -> str:
        """Start a cook alongside any already active."""
        now = self.now()
        plan = plan_from_body(body.get("plan") or {}, now)
        p = profiles.get_profile(plan.profile)
        roast = roast_from_dict({"cut": p.cut, "bone_in": p.bone_in, **(body.get("roast") or {})})
        profiles.check_cut(roast.cut)
        check_cook(roast, plan, [c.id for c in self.cookers.list()] if plan.cookers else ())
        eng = CookEngine(roast, plan)  # rejects a bad roast, so build it before anything is on disk
        # One hub lock from the probe check to the assignment, so no other cook can claim the probes in
        # between, and the cook is in `slots` before it holds them: no reading falls in a gap.
        with self._mx:
            claims = self._probe_claims(body)
            cid = self.store.create(roast, plan, now, str(body.get("label") or ""))
            try:
                s = CookSession(self.store, cid, eng, clock=self.clock)
            except Exception:
                shutil.rmtree(self.store.path(cid), ignore_errors=True)  # no half-made cook to resume
                raise
            self._insert(s)
            lost = [(pid, c) for pid, how in claims for c in self._give(pid, cid, how, now)]
            if self.radio is not None:
                self.assignments.choose(cid, [pid for pid, _ in claims], now)
        # Outside the hub lock: it takes cooks' locks, and a cook's lock is never held while waiting for it.
        self._settle_new(s)
        for pid, c in lost:
            if c in self.slots:
                self._tell_moved(c, pid, cid)
        for c in {c for _, c in lost}:
            self._refresh_probes(c)
        return cid

    def resume(self, cid: str | None) -> str:
        return self.resume_cook(cid)[0]

    def resume_cook(self, cid: str | None) -> tuple[str, list[str]]:
        """Make a saved cook active again, alongside any others. A cook that is already active is left
        as it is: a second session would write to the same folder. Returns (cook id, notes about
        probes it does not get back because another active cook holds them now)."""
        cooks = self.store.list_cooks()
        cid = cid or next(reversed(own_cooks(self.store)), None)
        if not cid:
            raise ValueError("no cooks to resume")
        if cid not in cooks:
            # The id arrives in a request body. Joined to the store root unchecked, "../x" or an
            # absolute path would load, and then log readings into, a directory outside it.
            raise FileNotFoundError(f"No cook {cid!r} in {self.store.root}")
        if self.find(cid) is not None:
            return cid, []
        eng = self.store.load_engine(cid)
        notes: list[str] = []
        with self._mx:
            now = self.now()
            if self.radio is not None and not self.assignments.ever_assigned(cid) and not self._active_others(cid):
                # a cook from before probes were assigned, resumed on its own: it gets every probe.
                # Any other cook gets back exactly the probes it holds in the log, even none.
                for pid in self.radio.roles():
                    self._give(pid, cid, "take", now)
            if self.radio is not None:
                roles = self.radio.roles()
                for pid in self.assignments.probes_of(cid):
                    held = [c for c in self.assignments.holders(pid) if c != cid and c in self.slots]
                    if held and roles.get(pid) != "ambient":  # a meat probe is in one cook only
                        self.assignments.set(pid, cid, False, now)
                        notes.append(f"{pid} is in cook {held[0]} now, so this cook goes on without it. "
                                     "Move it back if it belongs here.")
                for pid, t in self.assignments.released(cid).items():
                    held = [c for c in self.assignments.holders(pid) if c in self.slots]
                    if held and not any(pid in n for n in notes):
                        notes.append(f"{pid} is in cook {held[0]} now, so this cook goes on without it.")
            s = CookSession(self.store, cid, eng, clock=self.clock)
            self._insert(s)
        self._settle_new(s)
        for text in notes:
            s.notice(text, "warn")
        return cid, notes

    def shutdown(self) -> None:
        self._notice_writer.flush(3.0)
        self._notice_writer.stop()
        if self.driver is not None:
            self.driver.stop()
        if self.radio is not None:
            self.radio.stop()


def plan_from_body(d: dict, now: datetime) -> CookPlan:
    names = {f.name for f in fields(CookPlan)}
    kw = {k: v for k, v in d.items() if k in names and v is not None}
    if isinstance(kw.get("dinner_time"), str):
        kw["dinner_time"] = parse_dinner(kw["dinner_time"], now)
    if "cookers" in kw:   # {"low_roast": "top-oven"}, as plan.json has it
        if not isinstance(kw["cookers"], dict) or not all(isinstance(v, str) for v in kw["cookers"].values()):
            raise ValueError("cookers must give a cooker id for each phase")
        kw["cookers"] = tuple((Phase(k), v) for k, v in kw["cookers"].items())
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
def _prior(roast_key: tuple, plan_key: tuple, oven_f: float, steered: bool):
    roast = Roast(**dict(roast_key))
    plan = CookPlan(**dict(plan_key))
    prior = planner.prior_cook_minutes(roast, plan, oven_f)
    return prior, planner.setup_range_minutes(roast, plan, oven_f, prior, steered)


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
                           for f in fields(CookPlan) if f.name in q and f.name != "cookers"}, now)   # no estimate depends on the cooker
    if plan.serve_temp_f is not None:
        check_serve_temp(roast.cut, plan.serve_temp_f)
    rk = tuple(sorted(asdict(roast).items()))
    pk = tuple(sorted((k, v) for k, v in asdict(plan).items() if k != "dinner_time"))
    tgt = planner.target_pull_time(plan)

    def row(oven_f: float) -> dict[str, Any]:
        # The app only gives oven advice for a cook with a dinner time. The put-in time doesn't count on it.
        (_, p50, slow), (p10, p90) = _prior(rk, pk, float(oven_f), tgt is not None)
        put = tgt - timedelta(minutes=planner.slow_side_minutes(p50, slow)) if tgt else None
        return {"oven_f": oven_f, "p10": round(p10, 1), "p50": round(p50, 1), "p90": round(p90, 1),
                "put_in_by": put}
    main = row(plan.low_oven_f)
    table = [row(float(f)) for f in range(int(plan.oven_min_f), int(plan.oven_max_f) + 1, 10)]
    unsafe = unsafe_pull_note(roast.cut, plan.pull_temp_f) if plan.serve_temp_f is None else None
    return jsonable({"prior_minutes": {k: main[k] for k in ("p10", "p50", "p90")},
                     "put_in_by": main["put_in_by"], "table": table, "notes": [unsafe] if unsafe else []})


# ---------------------------------------------------------------------- app

def create_app(hub: Hub, web_dir: Path = WEB_DIR, assets_dir: Path = ASSETS_DIR) -> FastAPI:
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(hub.run())
        await asyncio.to_thread(hub.start_radio)  # listen from the start: the overview shows unassigned probes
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
        # bytes, not str: compare_digest raises TypeError on a str with a non-ASCII character, which was a 500 (#260)
        return bool(req_key) and secrets.compare_digest(req_key.encode("utf-8", "surrogatepass"), hub.key.encode("utf-8", "surrogatepass"))

    def key_of(request: Request) -> str | None:
        return request.headers.get("x-roast-key") or request.query_params.get("key")

    def j(obj: Any, status: int = 200) -> Response:
        return Response(dumps(obj), status_code=status, media_type="application/json")

    def not_found(e: CookLookupError) -> Response:
        return j({"ok": False, "message": e.message, "cook_ids": e.cook_ids}, e.status)

    async def state_response(request: Request, cook_id: str | None) -> Response:
        try:
            st = await asyncio.to_thread(hub.state, True, cook_id)
        except CookLookupError as e:
            return not_found(e)
        st["can_control"] = has_key(key_of(request))
        return j(st)

    @app.get("/api/state")
    async def get_state(request: Request):
        return await state_response(request, None)

    @app.get("/api/cooks/{cook_id}/state")
    async def get_cook_state(request: Request, cook_id: str):
        return await state_response(request, cook_id)

    @app.get("/api/overview")
    async def get_overview(request: Request):
        ov = await asyncio.to_thread(hub.overview)
        ov["can_control"] = has_key(key_of(request))
        return j(ov)

    async def body_of(request: Request) -> dict:
        try:
            b = await request.json()
            return b if isinstance(b, dict) else {}
        except Exception:
            return {}

    async def command_response(request: Request, cook_id: str | None) -> Response:
        if not has_key(key_of(request)):
            return j({"ok": False, "message": "control key required"}, 403)
        try:
            cook_id = hub.resolve(cook_id)
        except CookLookupError as e:
            return not_found(e)
        b = await body_of(request)
        cmd = str(b.get("cmd", "")).strip().lower()
        try:
            t = datetime.fromisoformat(b["t"]) if b.get("t") else None
            msg = await asyncio.to_thread(hub.command, cmd, b.get("args") or {}, t, cook_id)
        except CookLookupError as e:  # closed while the command waited
            return not_found(e)
        except (ValueError, KeyError, TypeError) as e:
            text = f"{cmd}: {e}"
            hub.notice(f"command failed: {text}", "warn", cook_id)
            return j({"ok": False, "message": text})
        return j({"ok": True, "message": msg})

    @app.post("/api/command")
    async def post_command(request: Request):
        return await command_response(request, None)

    @app.post("/api/cooks/{cook_id}/command")
    async def post_cook_command(request: Request, cook_id: str):
        return await command_response(request, cook_id)

    @app.post("/api/cooks/{cook_id}/close")
    async def post_close(request: Request, cook_id: str):
        if not has_key(key_of(request)):
            return j({"ok": False, "message": "control key required"}, 403)
        try:
            msg = await asyncio.to_thread(hub.close, cook_id)
        except CookLookupError as e:
            return not_found(e)
        return j({"ok": True, "message": msg})

    @app.post("/api/cook")
    async def post_cook(request: Request):
        if not has_key(key_of(request)):
            return j({"ok": False, "message": "control key required"}, 403)
        try:
            cid = await asyncio.to_thread(hub.new_cook, await body_of(request))
        except (ValueError, KeyError, TypeError) as e:
            return j({"ok": False, "message": str(e)}, 409 if isinstance(e, ProbeConflict) else 400)
        return j({"ok": True, "message": f"new cook {cid}", "cook_id": cid,
                  "probe_ids": list(hub.assignments.probes_of(cid))})

    @app.post("/api/probes/assign")
    async def post_assign(request: Request):
        if not has_key(key_of(request)):
            return j({"ok": False, "message": "control key required"}, 403)
        b = await body_of(request)
        pid, cid = b.get("probe_id"), b.get("cook_id")
        if not isinstance(pid, str) or not (cid is None or isinstance(cid, str)):
            return j({"ok": False, "message": "probe_id (text) and cook_id (text or null) are required"}, 400)
        try:
            msg, held = await asyncio.to_thread(hub.assign_probe, pid, cid, str(b.get("action", "move")))
        except CookLookupError as e:
            return not_found(e)
        except ValueError as e:
            return j({"ok": False, "message": str(e)}, 400)
        return j({"ok": True, "message": msg, "cook_ids": held})

    @app.post("/api/cook/resume")
    async def post_resume(request: Request):
        if not has_key(key_of(request)):
            return j({"ok": False, "message": "control key required"}, 403)
        b = await body_of(request)
        try:
            cid, notes = await asyncio.to_thread(hub.resume_cook, b.get("cook_id"))
        except json.JSONDecodeError as e:  # a ValueError, so it must come before the not-found case
            return j({"ok": False, "message": f"cook could not be loaded: {e}"}, 400)
        except (ValueError, FileNotFoundError) as e:
            return j({"ok": False, "message": str(e)}, 404)
        except (TypeError, KeyError) as e:  # the cook's files are there but do not load
            return j({"ok": False, "message": f"cook could not be loaded: {e}"}, 400)
        return j({"ok": True, "message": " ".join([f"resumed {cid}.", *notes]) if notes else f"resumed {cid}",
                  "cook_id": cid, "probe_notes": notes})

    @app.get("/api/radio/heard")
    async def get_heard(request: Request):
        return j(await asyncio.to_thread(hub.heard, has_key(key_of(request))))

    @app.get("/api/radio/models")
    async def get_radio_models():
        return j(device_models.catalog())

    @app.post("/api/radio/relink")
    async def post_relink(request: Request):
        if not has_key(key_of(request)):
            return j({"ok": False, "message": "control key required"}, 403)
        try:
            msg = await asyncio.to_thread(hub.answer_relink, await body_of(request))
        except LookupError as e:
            return j({"ok": False, "message": str(e)}, 404)
        except ValueError as e:
            return j({"ok": False, "message": str(e)}, 400)
        return j({"ok": True, "message": msg})

    @app.get("/api/profiles")
    async def get_profiles():
        return j(profiles.catalog())

    @app.get("/api/cookers")
    async def get_cookers():
        return j({"cookers": [cooker_to_dict(c) for c in await asyncio.to_thread(hub.cookers.list)]})

    @app.post("/api/cookers")
    async def post_cooker(request: Request):
        if not has_key(key_of(request)):
            return j({"ok": False, "message": "control key required"}, 403)
        try:
            c = await asyncio.to_thread(hub.cookers.add_oven, (await body_of(request)).get("name"))
        except ValueError as e:
            return j({"ok": False, "message": str(e)}, 409 if isinstance(e, CookerExists) else 400)
        except OSError as e:
            return j({"ok": False, "message": f"the oven could not be saved: {e.strerror}"}, 500)
        return j({"ok": True, "message": f"saved {c.name}", "cooker": cooker_to_dict(c)})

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
        cook = ws.query_params.get("cook") or None
        try:
            st = await asyncio.to_thread(hub.state, True, cook)
        except CookLookupError as e:
            await ws.send_text(dumps({"type": "cooks", "cook_ids": e.cook_ids, "message": e.message}))
            await ws.close(code=4409 if e.status == 409 else 4404)
            return
        st["can_control"] = ctl
        await ws.send_text(dumps({"type": "snapshot", "state": st}))
        c = Client(ctl, cook)
        hub.clients[ws] = c
        hub.catch_up(c)
        hub._roster_changed = True  # a cook may have started or closed since the snapshot

        async def sender():
            while True:
                m = await c.q.get()
                if m is None:
                    await ws.close(code=c.close_code)
                    return
                await ws.send_text(m)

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
    add_notices_routes(app, hub, j)
    add_awards_routes(app, hub, j)
    add_archive_routes(app, hub, lambda request: has_key(key_of(request)), j)

    assets_dir.mkdir(exist_ok=True)
    app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")
    app.mount("/", StaticFiles(directory=web_dir, html=True, check_dir=False), name="web")
    return app
