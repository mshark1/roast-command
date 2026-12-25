"""UI-agnostic cook session: engine + cook store + undo + probe health.

Shared by the CLI (`roastcmd.cli.Session`) and the web server (`roastcmd.server`). No printing:
everything a UI needs to show is returned as text or sent to listeners as events:

    {"type": "readings", "readings": [Reading, ...]}
    {"type": "state", "reason": str}            # events / plan / prediction / probe health changed
    {"type": "notice", "id": str, "level": "info"|"warn"|"alarm", "text": str, "t": datetime}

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

from .alerts import (BY_CLOCK, FIRST_READING, PULL_SOON, PULL_WARN_MIN, Kitchen, PullAlarm, ReadingRequests, active_alarm,
                     ended_steps, first_reading_request, moved_alerts, no_meat_reading, possible_steps, pull_alerts,
                     step_alerts)
from .engine import STALE_AFTER, CookEngine
from .limits import MINUTES, PULL_TEMP_F, SETPOINT_F, check_number
from .models import Phase, PhaseEvent, Prediction, ProbeRole, Reading
from .oven import oven_check, oven_ready_notice
from .planner import has_sear
from .profiles import safe_temp_f
from .radio import RadioError  # noqa: F401  (was defined here; the radio itself is in radio.py)
from .spikes import SpikeFilter
from .store import CookStore, _dt, signal_to_dict

PROBES = {
    "m": ("manual-meat-1", ProbeRole.MEAT), "m1": ("manual-meat-1", ProbeRole.MEAT),
    "m2": ("manual-meat-2", ProbeRole.MEAT),
    "o": ("manual-ambient-1", ProbeRole.AMBIENT), "a": ("manual-ambient-1", ProbeRole.AMBIENT),
}
PULL_SAVE_F = 0.5   # a pull temp worked out from a serving temperature is saved again when it has moved this far
RESUME_STEPS_WITHIN = timedelta(minutes=30)  # a cook step that came due while the app was down is still told this long after
RESUME_STEPS_WAIT = timedelta(seconds=20)    # and only once the pages have had time to connect again (they retry within 15 s)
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
        # the radio probes this cook holds; the radio itself belongs to the hub or CLI (radio.py)
        self.radio_started: datetime | None = None  # listening for this cook's probes since
        self.radio_last_packet: datetime | None = None
        self.radio_expected: dict[str, str] = {}  # probe_id -> role
        self.radio_labels: dict[str, str] = {}
        self.radio_dropped: set[str] = set()
        self.radio_released: set[str] = set()  # moved to another cook: not shown any more (eng.released)
        # predictions
        self.prediction: Prediction | None = None
        self.prediction_history: list[dict[str, Any]] = []
        self.alerts_fired: set[str] = set()  # pull alerts already raised (alerts.pull_alerts)
        self.pull_alarms: dict[str, PullAlarm] = {}  # the pull alarms that repeat until silenced
        self.reading_requests = ReadingRequests()  # requests for a first meat reading (alerts.first_reading_request)
        self.steps_fired: dict[str, datetime] = {}  # alerts after the pull, and when raised (alerts.step_alerts)
        self.steps_up: frozenset[str] = frozenset()  # kinds of step alert (alerts.STEP_PHASES) raised and still holding
        self.kitchen: Callable[[], Kitchen] = Kitchen  # what the other active cooks are doing; the server sets it
        self._last_alive: datetime | None = None    # when the app last ran this cook, from its logs
        self._steps_from: datetime | None = None    # no step alerts before this (just after a resume)
        self._restore_history()
        for r in eng.readings:
            self.probe_last[r.probe_id] = r
        self.spikes = SpikeFilter(eng.readings)
        self._saved_pull_f = eng.plan.pull_temp_f
        self._skip_old_steps()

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
        self._saved_pull_f = self.eng.plan.pull_temp_f
        self.changed("plan")

    def set_dinner(self, dt: datetime) -> str:
        with self.lock:
            self.eng.plan.dinner_time = dt
            self._save_plan()
        return f"dinner target {dt:%a %H:%M}"

    def set_pull_temp(self, f: float) -> str:
        check_number("pull temp", f, PULL_TEMP_F)
        with self.lock:
            cleared = self.eng.plan.serve_temp_f is not None
            self.eng.plan.pull_temp_f = float(f)
            self.eng.plan.serve_temp_f = None   # a typed pull temp is meant to stay
            self._save_plan()
        return f"pull temp {float(f):.0f} F" + (" (no longer planned from a serving temperature)" if cleared else "")

    def silence_alarm(self, alarm: str) -> str:
        """The cook has heard this pull alarm (its notice's `pull_alarm`): don't repeat it, on any screen."""
        with self.lock:
            for a in self.pull_alarms.values():
                if a.id == alarm:
                    a.silenced = True
                    return "alarm silenced"
        return "that alarm is already over"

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
            self._save_derived_pull(now)
            if log:
                try:
                    self.store.append_prediction(self.cid, p)
                except OSError:
                    pass
            self._add_history(vars(p))
            ringing = active_alarm(self.pull_alarms)
            pull_due = pull_alerts(p, self.eng.phase_at(now), self.alerts_fired, self.pull_alarms, self.eng.plan.pull_temp_f,
                                   no_meat_reading(self.eng, now))
            due = []
            ask, asked_before = None, FIRST_READING in self.steps_up
            if self._steps_from is None or now >= self._steps_from:   # just after a resume no page may be there to hear it
                ask = self._reading_request(now, p.pull_time, p.pull_time_lo)
                if ask:
                    self.steps_up |= {FIRST_READING}
            if self.eng.phase_at(now) in (Phase.LOW_ROAST, Phase.REST):
                due += moved_alerts(self.eng.probe_moves(now)[1], self.alerts_fired)
            if self.eng.phase_at(now) == Phase.SETUP:
                ready = oven_ready_notice(*oven_check(self.eng.plan, self.eng.readings, now), self.alerts_fired)
                if ready:
                    due.append(("warn", ready))
            over = ringing if active_alarm(self.pull_alarms) != ringing else None
            if any(alarm is None for *_, alarm in pull_due):
                self.steps_up |= {PULL_SOON}
        self.changed("prediction")
        if over is not None:   # answered, or replaced by another: the pages take it down
            self.emit({"type": "alarm_over", "pull_alarm": over})
        for level, text, alarm in pull_due:
            self.notice(text, level, **({"pull_alarm": alarm} if alarm else {"step_alert": PULL_SOON}))
        if ask:
            if asked_before:   # the new request replaces the old one
                self.emit({"type": "alarm_over", "step_alert": FIRST_READING})
            self.notice(ask, "warn", step_alert=FIRST_READING)
        for level, text in due:
            self.notice(text, level)
        self.check_steps(now)
        return p

    def _reading_request(self, now: datetime, pull: datetime | None, lo: datetime | None) -> str | None:
        """The request for a first meat reading that is due with this forecast, or None."""
        t_in = self.eng.t_in
        if t_in is None or self.eng.phase_at(now) != Phase.LOW_ROAST:
            return None
        if self.reading_requests.t_in != t_in:   # "in" was undone and pressed again: the requests start afresh
            self.reading_requests = ReadingRequests(t_in)
        return first_reading_request(now, t_in, pull, lo, no_meat_reading(self.eng, now), self.reading_requests)

    # ------------------------------------------------------------------ alerts after the pull
    def check_steps(self, now: datetime | None = None, wait: bool = True) -> None:
        """Raise the alerts for the steps after the pull that are due (preheat, sear in, sear out, rest over), and
        take down those that a new mark or a changed time has answered, with the warnings before the pull.

        Cheap, and apart from predict(), so that the server can call it on every tick: a sear is a few minutes
        and a forecast comes every 30 s. Needs no new readings. wait=False skips the check while something
        else (a slow forecast) holds the cook's lock."""
        if not self.lock.acquire(blocking=wait):
            return
        try:
            now = now or self.now()
            over = ended_steps(self.steps_up, self.eng, now, self.steps_fired)
            for kind in over:   # so that it is raised again if it holds again (the mark is undone)
                self.steps_fired.pop(kind, None)
            if "sear-in" in over:
                self.steps_fired.pop(BY_CLOCK, None)
            if PULL_SOON in over:
                self.alerts_fired -= {f"pull-{m}" for m in PULL_WARN_MIN}
            waiting = self._steps_from is not None and now < self._steps_from
            due = [] if waiting else step_alerts(self.eng, now, self.steps_fired, self.kitchen())
            again = {kind for *_, kind in due}
            over |= self.steps_up & again   # raised again while up: the new one replaces it
            self.steps_up = self.steps_up - over | again
        finally:
            self.lock.release()
        for kind in sorted(over):   # before the new ones: the pages take the old alarm down, then ring
            self.emit({"type": "alarm_over", "step_alert": kind})
        for level, text, kind in due:
            self.notice(text, level, step_alert=kind)

    def _skip_old_steps(self) -> None:
        """For a resumed cook: count the alerts that were due when the app last ran as raised already, so that
        they are not replayed. One that came due while the app was down was never heard: it is still raised,
        unless that was so long ago that it is no news."""
        now = self.now()
        self.steps_up = frozenset(possible_steps(self.eng, now))   # a page may still show one from before the restart
        seen = [t for t in (self._last_alive, *(r.t for r in self.eng.readings), *(e.t for e in self.eng.events))
                if t is not None and t <= now]
        if not seen:
            return
        step_alerts(self.eng, max(seen), self.steps_fired)
        if now - max(seen) > RESUME_STEPS_WITHIN:
            step_alerts(self.eng, now, self.steps_fired)
        self._steps_from = now + RESUME_STEPS_WAIT

    def _save_derived_pull(self, now: datetime) -> None:
        """Keep plan.json's pull temp near the one the engine works out from a serving temperature, and exact
        once the roast is out. No "plan" event: that would ask for a new prediction, and this follows one."""
        moved = abs(self.eng.plan.pull_temp_f - self._saved_pull_f)
        if moved >= PULL_SAVE_F or (moved and self.eng.phase_at(now) not in (Phase.SETUP, Phase.LOW_ROAST)):
            try:
                self.store.save_plan(self.cid, self.eng.plan)
                self._saved_pull_f = self.eng.plan.pull_temp_f
            except OSError:  # tried again after the next prediction
                pass

    def _add_history(self, p: dict[str, Any]) -> None:
        """Keep one point per HISTORY_EVERY. None once the cook is done: opening a finished cook
        predicts again, and that point would stretch the chart to today."""
        if p["pull_time"] is None or p["fitted_params"].get("phase") == Phase.DONE:
            return
        last = self.prediction_history[-1]["computed_at"] if self.prediction_history else None
        if last is None or p["computed_at"] - last >= HISTORY_EVERY:
            self.prediction_history.append({k: p[k] for k in HISTORY_KEYS})

    def _restore_history(self) -> None:
        """Refill the history of a resumed cook from its log, and count the requests for a first reading that those
        forecasts made, so that they are not repeated. Records that can't be used are skipped: a bad log must not
        stop a resume."""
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
                self._last_alive = max(self._last_alive or times["computed_at"], times["computed_at"])
                fitted = d.get("fitted_params") or {}
                self._add_history({**times, "fitted_params": fitted})
                self._reading_request(times["computed_at"], times["pull_time"], times["pull_time_lo"])
            except (AttributeError, KeyError, TypeError, ValueError):
                continue

    # ------------------------------------------------------------------ probe health
    def probes(self, now: datetime | None = None) -> list[dict[str, Any]]:
        with self.lock:
            now = now or self.now()
            ids = list(self.radio_expected) + [p for p in self.probe_last
                                               if p not in self.radio_expected and p not in self.radio_released]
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

    # ------------------------------------------------------------------ radio probes
    def expect_probes(self, expected: dict[str, str], labels: dict[str, str], since: datetime | None,
                      released: dict[str, datetime] | None = None) -> None:
        """The radio probes this cook holds (probe_id -> role), listened for since `since` (None:
        the radio is not running). `released`: probes it held before, with when it lost them; they
        stop being shown, and the pull stops waiting for them from then on."""
        released = {p: t for p, t in (released or {}).items() if p not in expected}
        with self.lock:
            self.radio_released = set(released)
            self.eng.released = released
            self.radio_expected = dict(expected)
            self.radio_labels = {p: labels[p] for p in expected if p in labels}
            self.radio_started = since
            self.radio_dropped &= set(expected)
        self.changed("probe")

    def check_probes(self, now: datetime | None = None) -> None:
        """Warn once about each of this cook's radio probes that has gone quiet."""
        now = now or self.now()
        with self.lock:
            quiet = []
            for pid in self.radio_expected:
                last = self.probe_last.get(pid)
                since = last.t if last else self.radio_started
                if since and (now - since) > STALE_AFTER and pid not in self.radio_dropped:
                    self.radio_dropped.add(pid)
                    quiet.append((pid, since))
        for pid, since in quiet:
            self.notice(f"nothing from {pid} for {int((now - since).total_seconds()) // 60} min "
                        "(out of range, probe unplugged, or batteries?). "
                        "After new batteries you'll be asked about the new transmitter.", "warn")
        if quiet:
            self.changed("probe")
