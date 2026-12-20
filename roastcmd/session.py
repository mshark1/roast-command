"""UI-agnostic cook session: engine + cook store + undo + radio + probe health.

Shared by the CLI (`roastcmd.cli.Session`) and the web server (`roastcmd.server`). No printing:
everything a UI needs to show is returned as text or sent to listeners as events:

    {"type": "readings", "readings": [Reading, ...]}
    {"type": "state", "reason": str}            # events / plan / prediction / probe health changed
    {"type": "notice", "id": str, "level": "info"|"warn"|"alarm", "text": str, "t": datetime}
        # plus "relink": {"model", "old_id", "new_id"} on the question after a battery change

Listeners are called from whatever thread caused the change (radio thread, demo driver, caller);
they must be quick and thread-safe. All session state is guarded by one RLock (`session.lock`).
"""
from __future__ import annotations

import itertools
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from .alerts import pull_alerts
from .engine import STALE_AFTER, CookEngine
from .limits import MINUTES, PULL_TEMP_F, SETPOINT_F, check_number
from .models import Phase, PhaseEvent, Prediction, ProbeRole, Reading
from .oven import oven_check, oven_ready_notice
from .planner import has_sear
from .profiles import safe_temp_f
from .spikes import SpikeFilter
from .store import CookStore, _dt, signal_to_dict

PROBES = {
    "m": ("manual-meat-1", ProbeRole.MEAT), "m1": ("manual-meat-1", ProbeRole.MEAT),
    "m2": ("manual-meat-2", ProbeRole.MEAT),
    "o": ("manual-ambient-1", ProbeRole.AMBIENT), "a": ("manual-ambient-1", ProbeRole.AMBIENT),
}
HISTORY_EVERY = timedelta(minutes=5)
HISTORY_KEYS = ("computed_at", "pull_time", "pull_time_lo", "pull_time_hi", "dinner_ready_time")

Listener = Callable[[dict[str, Any]], None]


def now_local() -> datetime:
    return datetime.now().astimezone()


def fmt_t(t: datetime | None) -> str:
    return "--:--" if t is None else t.strftime("%H:%M")


class RealClock:
    speed = 1.0

    def now(self) -> datetime:
        return now_local()


class VirtualClock:
    """Virtual time running `speed` times faster than real time from `start`."""

    def __init__(self, start: datetime, speed: float = 60.0):
        self.start, self.speed = start, float(speed)
        self._m0 = time.monotonic()

    def now(self) -> datetime:
        return self.start + timedelta(seconds=(time.monotonic() - self._m0) * self.speed)

    def sleep_virtual(self, seconds: float) -> float:
        """Real seconds that correspond to `seconds` of virtual time."""
        return seconds / self.speed


def _and(items: list[str]) -> str:
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


class RadioError(RuntimeError):
    pass


class CookSession:
    def __init__(self, store: CookStore, cid: str, eng: CookEngine, clock=None):
        self.store, self.cid, self.eng = store, cid, eng
        self.clock = clock or RealClock()
        self.lock = threading.RLock()
        self.listeners: list[Listener] = []
        self.undo_stack: list[tuple[str, object]] = []
        self._ids = itertools.count(1)
        # probe health, from every reading (radio, manual, sim)
        self.probe_last: dict[str, Reading] = {}
        # radio
        self.radio = None  # Rtl433Source
        self.radio_started: datetime | None = None
        self.radio_gain: float | None = None
        self.radio_running = False
        self.radio_last_packet: datetime | None = None
        self.radio_expected: dict[str, str] = {}  # probe_id -> role, from the probe map
        self.radio_labels: dict[str, str] = {}
        self.radio_dropped: set[str] = set()
        self._stop = threading.Event()
        # predictions
        self.prediction: Prediction | None = None
        self.prediction_history: list[dict[str, Any]] = []
        self.alerts_fired: set[str] = set()  # pull alerts already raised (alerts.pull_alerts)
        self._restore_history()
        for r in eng.readings:
            self.probe_last[r.probe_id] = r
        self.spikes = SpikeFilter(eng.readings)

    # ------------------------------------------------------------------ events
    def now(self) -> datetime:
        return self.clock.now()

    def add_listener(self, fn: Listener) -> None:
        self.listeners.append(fn)

    def emit(self, ev: dict[str, Any]) -> None:
        for fn in list(self.listeners):
            try:
                fn(ev)
            except Exception:  # a broken UI must not break the cook
                pass

    def notice(self, text: str, level: str = "info", **extra: Any) -> None:
        self.emit({"type": "notice", "id": f"n{next(self._ids)}", "level": level, "text": text,
                   "t": self.now(), **extra})

    def changed(self, reason: str) -> None:
        self.emit({"type": "state", "reason": reason})

    # ------------------------------------------------------------------ readings
    def ingest_reading(self, r: Reading) -> None:
        """A reading from the radio or a simulated source (not undoable). A radio reading that jumps
        is held until the probe's next one shows whether the jump is real (see spikes.py)."""
        with self.lock:
            if r.source == "rtl_433":
                self.radio_last_packet = r.t
            keep, spike = self.spikes.push(r)
            for x in keep:
                self.eng.add_reading(x)
                self.store.append_reading(self.cid, x)
                self.probe_last[x.probe_id] = x
            back = bool(keep) and r.probe_id in self.radio_dropped
            if keep:
                self.radio_dropped.discard(r.probe_id)
        if keep:
            self.emit({"type": "readings", "readings": keep})
        if spike is not None:
            self.notice(f"Ignored a bad reading from {spike.probe_id}: {spike.temp_f:.0f} F at "
                        f"{spike.t:%H:%M:%S}. The next one didn't back it up.")
        if back:
            self.notice(f"{r.probe_id} is back: {r.temp_f:.1f} F")
            self.changed("probe")

    add_radio_reading = ingest_reading

    def add_reading(self, key: str, val: float, t: datetime) -> str:
        """Manual reading (`m`, `m2`, `o`). Returns a warning text or ''."""
        pid, role = PROBES[key]
        if not (-20 <= val <= 700):
            raise ValueError(f"{val} F looks wrong")
        r = Reading(t=t, probe_id=pid, role=role, temp_f=val, source="manual")
        with self.lock:
            self.eng.add_reading(r)
            self.store.append_reading(self.cid, r)
            self.undo_stack.append(("reading", r))
            last = self.probe_last.get(pid)
            if last is None or last.t <= t:
                self.probe_last[pid] = r
            msg = ""
            prev = [x for x in self.eng.readings if x.probe_id == pid and x is not r and x.t <= t]
            if prev and abs(val - prev[-1].temp_f) > 25 and (t - prev[-1].t) <= timedelta(minutes=40):
                msg = (f"(that's a {val - prev[-1].temp_f:+.0f} F jump from {prev[-1].temp_f:.0f} F: "
                       "typo? type 'undo' to remove it)")
            if role == ProbeRole.MEAT and self.eng.phase_at(t) == Phase.SETUP:
                msg = "(roast not marked in the oven yet: this counts as the start temp. Type 'in' when it goes in.)"
        self.emit({"type": "readings", "readings": [r]})
        return msg

    # ------------------------------------------------------------------ events / plan
    def add_event(self, phase: Phase, t: datetime, sp: float | None = None, note: str = "") -> PhaseEvent:
        e = PhaseEvent(t=t, phase=phase, oven_setpoint_f=sp, note=note)
        with self.lock:
            self.eng.add_event(e)
            self.store.append_event(self.cid, e)
            self.undo_stack.append(("event", e))
        self.changed("event")
        return e

    def phase_change(self, phase: Phase, t: datetime, sp: float | None = None) -> list[str]:
        if sp is not None:
            check_number("set point", sp, SETPOINT_F)
        with self.lock:
            if phase in (Phase.SEAR_PREHEAT, Phase.SEAR) and not has_sear(self.eng.plan):
                raise ValueError("this cook has no sear: after the rest, mark it done")
            if phase == Phase.LOW_ROAST and sp is None:
                sp = self.eng.plan.low_oven_f
            if phase == Phase.SEAR_PREHEAT and sp is None:
                sp = self.eng.plan.sear_oven_f
            self.add_event(phase, t, sp)
            out = [f"ok: {phase.value} at {fmt_t(t)}" + (f", oven {sp:.0f} F" if sp else "")]
            if phase == Phase.REST and not has_sear(self.eng.plan):
                out.append(("Rest uncovered" if self.eng.plan.rest_uncovered else "Tent loosely with foil")
                           + f" for {self.eng.plan.rest_min:.0f} min. Keep the probe in to watch carryover.")
                safe = safe_temp_f(self.eng.roast.cut)
                if safe is not None:
                    out.append(f"Check that the thickest part reads {safe:.0f} F before carving.")
            elif phase == Phase.REST:
                if self.eng.plan.rest_uncovered:
                    out.append("Rest UNCOVERED in a warm spot, probe left in to watch carryover. "
                               f"Heat the oven to {self.eng.plan.sear_oven_f:.0f} F during the rest, then pull "
                               f"the probe and sear ~{self.eng.plan.sear_min:.0f} min.")
                else:
                    out.append("Tent loosely with foil. Keep a probe in to watch carryover. "
                               f"Heat the oven to {self.eng.plan.sear_oven_f:.0f} F during the rest.")
            return out

    def set_setpoint(self, sp: float, t: datetime) -> str:
        check_number("set point", sp, SETPOINT_F)
        with self.lock:
            ph = self.eng.phase_at(t)
            if ph == Phase.SETUP:
                self.eng.plan.low_oven_f = sp
                self.store.save_plan(self.cid, self.eng.plan)
                self.changed("plan")
                return f"planned low-oven set point now {sp:.0f} F"
            self.add_event(ph, t, sp, note="setpoint")
            return f"ok: oven set to {sp:.0f} F at {fmt_t(t)}"

    def door(self, t: datetime) -> str:
        with self.lock:
            self.add_event(self.eng.phase_at(t), t, None, note="door")
        return f"ok: door opened at {fmt_t(t)}"

    def _save_plan(self) -> None:
        self.store.save_plan(self.cid, self.eng.plan)
        self.changed("plan")

    def set_dinner(self, dt: datetime) -> str:
        with self.lock:
            self.eng.plan.dinner_time = dt
            self._save_plan()
        return f"dinner target {dt:%a %H:%M}"

    def set_pull_temp(self, f: float) -> str:
        check_number("pull temp", f, PULL_TEMP_F)
        with self.lock:
            self.eng.plan.pull_temp_f = float(f)
            self._save_plan()
        return f"pull temp {float(f):.0f} F"

    def set_rest_min(self, m: float) -> None:
        check_number("rest", m, MINUTES)
        with self.lock:
            self.eng.plan.rest_min = float(m)
            self._save_plan()

    def undo(self) -> str:
        with self.lock:
            if not self.undo_stack:
                return "nothing to undo (this session)"
            kind, obj = self.undo_stack.pop()
            if kind == "reading":
                self.eng.readings.remove(obj)
                self.store.rewrite_readings(self.cid, self.eng.readings)
                if self.probe_last.get(obj.probe_id) is obj:
                    prev = [r for r in self.eng.readings if r.probe_id == obj.probe_id]
                    if prev:
                        self.probe_last[obj.probe_id] = prev[-1]
                    else:
                        del self.probe_last[obj.probe_id]
                msg = f"removed reading {obj.probe_id} {obj.temp_f:.0f} F @ {fmt_t(obj.t)}"
            else:
                self.eng.events.remove(obj)
                self.store.rewrite_events(self.cid, self.eng.events)
                self.eng._warm = None
                msg = f"removed event {obj.phase.value} {obj.note} @ {fmt_t(obj.t)}"
        self.changed("undo")
        return msg

    # ------------------------------------------------------------------ prediction
    def predict(self, now: datetime | None = None, log: bool = True) -> Prediction:
        """Run the engine, log the prediction, keep the 5-min history, notify listeners."""
        with self.lock:
            now = now or self.now()
            p = self.eng.predict(now)
            self.prediction = p
            if log:
                try:
                    self.store.append_prediction(self.cid, p)
                except OSError:
                    pass
            self._add_history(vars(p))
            due = pull_alerts(p, self.eng.phase_at(now), self.alerts_fired)
            if self.eng.phase_at(now) == Phase.SETUP:
                ready = oven_ready_notice(*oven_check(self.eng.plan, self.eng.readings, now), self.alerts_fired)
                if ready:
                    due.append(("warn", ready))
        self.changed("prediction")
        for level, text in due:
            self.notice(text, level)
        return p

    def _add_history(self, p: dict[str, Any]) -> None:
        """Keep one point per HISTORY_EVERY. None once the cook is done: opening a finished cook
        predicts again, and that point would stretch the chart to today."""
        if p["pull_time"] is None or p["fitted_params"].get("phase") == Phase.DONE:
            return
        last = self.prediction_history[-1]["computed_at"] if self.prediction_history else None
        if last is None or p["computed_at"] - last >= HISTORY_EVERY:
            self.prediction_history.append({k: p[k] for k in HISTORY_KEYS})

    def _restore_history(self) -> None:
        """Refill the history of a resumed cook from its log. Records that can't be used are
        skipped: a bad log must not stop a resume."""
        try:
            records = self.store.load_predictions(self.cid)
        except (OSError, ValueError):  # unreadable, or not UTF-8
            return
        now = self.now()
        for d in records:
            try:
                times = {k: _dt(d[k]) for k in HISTORY_KEYS}
                if any(t is not None and t.tzinfo is None for t in times.values()):
                    continue
                if times["computed_at"] > now:  # e.g. a demo's clock; would block new points until then
                    continue
                self._add_history({**times, "fitted_params": d.get("fitted_params") or {}})
            except (AttributeError, KeyError, TypeError, ValueError):
                continue

    # ------------------------------------------------------------------ probe health
    def probes(self, now: datetime | None = None) -> list[dict[str, Any]]:
        with self.lock:
            now = now or self.now()
            ids = list(self.radio_expected) + [p for p in self.probe_last if p not in self.radio_expected]
            out, n_role = [], {"meat": 0, "ambient": 0}
            for pid in ids:
                last = self.probe_last.get(pid)
                role = self.radio_expected.get(pid) or (last.role.value if last else "meat")
                n_role[role] = n_role.get(role, 0) + 1
                label = self.radio_labels.get(pid) or (
                    f"probe {n_role[role]}" if role == "meat" else "oven air")
                if pid.startswith("manual-"):
                    label += " (manual)"
                since = last.t if last else (self.radio_started if pid in self.radio_expected else None)
                stale = bool(since is not None and now - since > STALE_AFTER) or (
                    last is None and pid in self.radio_expected and self.radio_started is None)
                out.append({"probe_id": pid, "role": role, "label": label,
                            "source": last.source if last else ("rtl_433" if pid in self.radio_expected else None),
                            "last_seen": last.t if last else None,
                            "last_temp_f": last.temp_f if last else None, "stale": stale,
                            "signal": signal_to_dict(last.signal) if last and last.signal else None})
            return out

    # ------------------------------------------------------------------ radio
    def start_radio(self, exe: str, probes_path: str, gain: float | None = None,
                    watch_every_s: float = 20.0) -> list[tuple[str, str]]:
        """Start rtl_433. Returns [(probe_id, role)]; raises RadioError with a user-facing text."""
        from .ingest.rtl433 import DEFAULT_ARGS, AutoRelinker, ProbeMap, Rtl433Source
        try:
            pm = ProbeMap.load(probes_path)
        except (OSError, ValueError, KeyError) as e:
            raise RadioError(f"can't load probe map {probes_path}: {e}\n"
                             "    run: python -m roastcmd.ingest.rtl433 discover --exe C:\\rtl_433\\rtl_433.exe") from e
        if not len(pm):
            raise RadioError(f"{probes_path} has no probes; run discover first")
        with self.lock:
            self.radio_expected = {a.probe_id: a.role.value for a in pm.assignments}
            self.radio_labels = {a.probe_id: a.label for a in pm.assignments if a.label}

        def relinked(model: str, old: str, new: str) -> None:
            self.notice(f"{model} id {new} now reads the probes of id {old}, as you confirmed; "
                        f"probe map updated. If id {old} comes back, its probes go back to it.")

        relinker = AutoRelinker(pm, save_path=probes_path, on_relink=relinked,
                                on_warning=lambda t: self.notice(t, "warn"),
                                on_propose=self._relink_proposed)
        args = list(DEFAULT_ARGS)
        if gain is not None:
            args[args.index("-g") + 1] = f"{gain:g}"
        self.radio_gain = gain if gain is not None else float(args[args.index("-g") + 1])
        self.radio = Rtl433Source(pm, exe=exe, args=args, relinker=relinker,
                                  raw_log_path=self.store.path(self.cid) / "rtl433_raw.jsonl",
                                  on_unmapped=None)
        self.radio_started = self.now()
        self._stop.clear()
        self.radio.start(self.ingest_reading)
        self.radio_running = True
        threading.Thread(target=self._radio_watch, args=(watch_every_s,), daemon=True,
                         name="radio-watch").start()
        self.changed("radio")
        return list(self.radio_expected.items())

    def _radio_watch(self, every_s: float) -> None:
        while not self._stop.wait(every_s):
            if not self.check_radio():
                return

    def check_radio(self) -> bool:
        """Dropout / crash check. Returns False once the radio has stopped."""
        now = self.now()
        thread = getattr(self.radio, "_thread", None)
        if thread is not None and not thread.is_alive():
            self.radio_running = False
            self.notice("radio stopped (rtl_433 missing or crashed?). Manual entry still works.", "alarm")
            self.changed("radio")
            return False
        for pid in self.radio_expected:
            last = self.probe_last.get(pid)
            since = last.t if last else self.radio_started
            if since and (now - since) > STALE_AFTER and pid not in self.radio_dropped:
                self.radio_dropped.add(pid)
                self.notice(f"nothing from {pid} for {int((now - since).total_seconds()) // 60} min "
                            "(out of range, probe unplugged, or batteries?). "
                            "After new batteries you'll be asked about the new transmitter.", "warn")
                self.changed("probe")
        return True

    # A new transmitter id after a battery change is only followed when the person says so
    # (decided by mshark1 on #102): AutoRelinker proposes, the person answers.
    def _relink_proposed(self, model: str, old: str, new: str, detail: dict[str, Any]) -> None:
        names = detail.get("probe_ids") or [f"{model} id {old}"]
        temps = [f"{v:.0f} F" for v in (detail.get("new_f") or {}).values()]
        silent = detail.get("silent_s")
        self.notice(f"{_and(names)} {'has' if len(names) == 1 else 'have'} been silent "
                    f"{'since startup' if silent is None else f'{silent // 60} min'}; a new transmitter "
                    f"{new} is reading {_and(temps) or 'nothing yet'}. Is it yours? (It would replace "
                    f"{model} id {old}.) Answer relink yes or relink no.", "alarm",
                    relink={"model": model, "old_id": old, "new_id": new})

    def relink_pending(self) -> list[dict[str, Any]]:
        relinker = getattr(self.radio, "relinker", None)
        return relinker.pending() if relinker is not None else []

    def answer_relink(self, accept: bool, model: str | None = None, old_id: str | None = None,
                      new_id: str | None = None) -> str:
        """Answer the question after a battery change. With no ids, the only open question.
        Raises LookupError when there is nothing to answer, ValueError when it is ambiguous."""
        relinker = getattr(self.radio, "relinker", None)
        if relinker is None:
            raise LookupError("the radio is off")
        open_ = [p for p in relinker.pending()
                 if (model is None or p["model"] == model) and (old_id is None or p["old_id"] == str(old_id))
                 and (new_id is None or p["new_id"] == str(new_id))]
        if not open_:
            raise LookupError("no open question about a new transmitter")
        if len(open_) > 1:
            raise ValueError("several open questions; name the new id: "
                             + ", ".join(f"{p['new_id']} (replacing {p['old_id']})" for p in open_))
        p = open_[0]
        names = _and(p["detail"].get("probe_ids") or [])
        try:
            if accept:
                n = relinker.accept(p["model"], p["old_id"], p["new_id"])
                return f"confirmed: id {p['new_id']} now reads {names}; {n} held readings added."
            n = relinker.reject(p["model"], p["old_id"], p["new_id"])
        except KeyError as e:  # answered from another page, or the old id came back meanwhile
            raise LookupError(str(e.args[0]) if e.args else "question no longer open") from e
        self.notice(f"Id {p['new_id']} ignored as not yours; {n} of its readings dropped. "
                    f"Still waiting for id {p['old_id']} on {names}.", "info")
        return f"id {p['new_id']} ignored as not yours; still waiting for id {p['old_id']} on {names}."

    def stop_radio(self) -> None:
        self._stop.set()
        if self.radio is not None:
            self.radio.stop(timeout=2)
        self.radio_running = False

    stop = stop_radio
