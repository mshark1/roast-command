"""One rtl_433 radio for every cook, and which probe belongs to which cook.

The radio belongs to whoever runs the cooks (the server's `Hub`, or the CLI for its one cook), not
to a cook. `RadioService` runs rtl_433 with the probe map and the battery-change relinker, keeps
the raw log under `data/radio/`, and hands every mapped reading to one callback, which routes it.

`ProbeAssignments` says which cook(s) hold each probe: an append-only log in
`data/radio/assignments.jsonl`, one line per change, so a probe can move during a cook without
rewriting history and the assignments come back after a restart:

    {"t": iso, "cook_id": "20261224-1340-rib", "probes": ["tp08s-1", "tp07s-1"]}   # the cook's choice at start
    {"t": iso, "probe_id": "tp07s-1", "cook_id": "20261224-1340-rib", "on": true}  # a change

A cook with no line at all is from before assignments existed.

Files under `data/radio/` (gitignored):
    assignments.jsonl          probe -> cook changes
    unassigned.jsonl           readings from mapped probes no active cook holds
    rtl433_raw-YYYY-MM-DD.jsonl   every JSON line from rtl_433, by the day it was received
"""
from __future__ import annotations

import json
import logging
import threading
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, TextIO

from .heard import HeardRegistry, Sighting
from .models import Reading
from .store import CookStore, _dt

ASSIGNMENTS = "assignments.jsonl"
UNASSIGNED = "unassigned.jsonl"
RAW_PREFIX = "rtl433_raw-"

# notice(text, level, probe_ids=None, relink=None): `probe_ids` names the probes a notice is
# about (the server shows it to the cooks holding them); `relink` marks the battery-change question.
Notice = Callable[..., None]


def _and(items: list[str]) -> str:
    items = list(items)
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1] if items else ""


def relink_question(model: str, old: str, new: str, detail: dict[str, Any]) -> str:
    """The question after a battery change, with each probe's last reading and the new id's."""
    names = detail.get("probe_ids") or [f"{model} id {old}"]
    silent = detail.get("silent_s")
    last_f, new_f = detail.get("last_f") or {}, detail.get("new_f") or {}
    pairs = []
    for pid in detail.get("probe_ids") or []:
        was = f"{pid} was {last_f[pid]:.0f} F" if pid in last_f else f"{pid} had no reading"
        pairs.append(f"{was}, new id {new} reads {new_f[pid]:.0f} F" if pid in new_f else was)
    return (f"{_and(names)} {'has' if len(names) == 1 else 'have'} been silent "
            f"{'since startup' if silent is None else f'{silent // 60} min'}, and a new transmitter, "
            f"id {new}, is on the air: {'; '.join(pairs) or 'no readings yet'}. Is it yours? "
            f"(It would replace {model} id {old}.) Answer relink yes or relink no.")


class RadioError(RuntimeError):
    pass


def radio_dir(store: CookStore) -> Path:
    """`data/radio/` next to `data/cooks/`."""
    return store.root.parent / "radio"


def raw_log_path(folder: Path, day: date) -> Path:
    return folder / f"{RAW_PREFIX}{day.isoformat()}.jsonl"


def raw_lines_between(folder: Path, start: datetime, end: datetime) -> Iterator[str]:
    """Raw rtl_433 lines received between `start` and `end`, by the packet's own time."""
    from .ingest.rtl433 import parse_time
    day = start.date() - timedelta(days=1)
    while day <= end.date() + timedelta(days=1):
        path = raw_log_path(folder, day)
        day += timedelta(days=1)
        if not path.exists():
            continue
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    t = parse_time(json.loads(line).get("time"))
                except (ValueError, AttributeError):
                    continue
                if t is not None and start <= t <= end:
                    yield line if line.endswith("\n") else line + "\n"


class ProbeAssignments:
    """probe_id -> the cooks that hold it. An air probe can be held by several cooks (one oven)."""

    def __init__(self, path: Path | None):
        self.path = path
        self.lock = threading.Lock()
        self.records: list[dict[str, Any]] = []
        self._holders: dict[str, list[str]] = {}
        if path is not None and path.exists():
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                try:
                    d = json.loads(line)
                    if "probes" in d:
                        if not isinstance(d["probes"], list):
                            continue
                        str(d["cook_id"])
                    else:
                        self._apply(str(d["probe_id"]), str(d["cook_id"]), bool(d["on"]))
                    self.records.append(d)
                except (ValueError, KeyError, TypeError):
                    continue  # a half-written last line after a crash

    def _apply(self, pid: str, cid: str, on: bool) -> bool:
        hs = self._holders.setdefault(pid, [])
        if on == (cid in hs):
            return False
        hs.append(cid) if on else hs.remove(cid)
        return True

    def _write(self, d: dict[str, Any]) -> None:
        self.records.append(d)
        if self.path is not None:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(d) + "\n")

    def set(self, pid: str, cid: str, on: bool, t: datetime) -> None:
        with self.lock:
            if self._apply(pid, cid, on):
                self._write({"t": t.isoformat(), "probe_id": pid, "cook_id": cid, "on": on})

    def choose(self, cid: str, probes: list[str], t: datetime) -> None:
        """Record the probes a new cook chose, even none, so a resume knows it is not an old cook."""
        with self.lock:
            self._write({"t": t.isoformat(), "cook_id": cid, "probes": list(probes)})

    def released(self, cid: str) -> dict[str, datetime]:
        """Probes `cid` held and then lost, with when it lost them."""
        out: dict[str, datetime] = {}
        with self.lock:
            for d in self.records:
                if "probe_id" in d and d["cook_id"] == cid:
                    t = _dt(d["t"])
                    if d["on"]:
                        out.pop(d["probe_id"], None)
                    elif t is not None:
                        out[d["probe_id"]] = t
        return out

    def holders(self, pid: str) -> list[str]:
        with self.lock:
            return list(self._holders.get(pid, ()))

    def probes_of(self, cid: str) -> list[str]:
        with self.lock:
            return [p for p, hs in self._holders.items() if cid in hs]

    def ever_assigned(self, cid: str) -> bool:
        with self.lock:
            return any(d["cook_id"] == cid for d in self.records)

    def since(self, pid: str, cid: str) -> datetime | None:
        """When `cid` last got `pid`."""
        with self.lock:
            for d in reversed(self.records):
                if d.get("probe_id") == pid and d["cook_id"] == cid and d["on"]:
                    return _dt(d["t"])
        return None


class _RawByDay:
    """Appends raw rtl_433 lines to `rtl433_raw-<day>.jsonl`, starting a new file each day."""

    def __init__(self, folder: Path):
        self.folder = folder
        self._day: date | None = None
        self._f: TextIO | None = None

    def write(self, line: str, received: datetime) -> None:
        if not line.lstrip().startswith("{"):
            return
        day = received.astimezone().date()
        if day != self._day:
            self.close()
            self.folder.mkdir(parents=True, exist_ok=True)
            self._f, self._day = open(raw_log_path(self.folder, day), "a", encoding="utf-8"), day
        self._f.write(line if line.endswith("\n") else line + "\n")
        self._f.flush()

    def close(self) -> None:
        if self._f is not None:
            self._f.close()
            self._f, self._day = None, None


# No packet at all for this long while a cook expects probes: the receiver is the likely cause, not the probes.
# Less than a probe's own 3 min stale limit (engine.STALE_AFTER), so this notice comes before the per-probe ones.
SILENT_AFTER_S = 150.0
RECEIVER_WORDS = {   # kind -> (the notice, the hint on a transmitter nothing was heard from)
    "busy": ("The USB receiver could not be opened. Another program may be using it (for example an rtl_433 left running from an earlier start), or its driver or permissions are wrong.",
             "The USB receiver could not be opened, so nothing can be heard. Another program may be using it, or its driver or permissions are wrong."),
    "missing": ("No USB receiver was found. Is it plugged in?", "No USB receiver was found, so nothing can be heard. Is it plugged in?"),
    "other": ("rtl_433 keeps stopping right after it starts.", "rtl_433 keeps stopping right after it starts, so nothing can be heard."),
}
RECEIVER_FAILS = 2   # rtl_433 runs in a row that end at once without a line, before the receiver is called unusable


class RadioService:
    """One rtl_433 with the probe map and the relinker. Readings go to `on_reading`; notices
    (relinks, a stopped radio) to `notice`. `folder` is `data/radio/` (raw log); None keeps none."""

    def __init__(self, exe: str, probes_path: str, gain: float | None = None, folder: Path | None = None,
                 notice: Notice | None = None, clock=None, args: list[str] | None = None,
                 max_restarts: int | None = None):
        self.exe, self.probes_path, self.folder = exe, probes_path, folder
        self.notice = notice or (lambda text, level, **_: None)
        self.clock = clock
        self._args, self._max_restarts = args, max_restarts
        self.gain = gain
        self.probe_map = None
        self.heard = HeardRegistry()   # every device heard, ours or not (#114)
        self.source = None
        self.relinker = None  # ingest.rtl433.AutoRelinker while the radio runs
        self.running = False
        self.started: datetime | None = None
        self.last_packet: datetime | None = None
        self.last_heard: datetime | None = None   # any line rtl_433 printed, usable or not (new id, probe unplugged)
        self.silent_since: datetime | None = None   # last_packet when the radio went silent; None = not silent
        self._wd_at_heard = 0   # source.watchdog_restarts when the last line came
        self.receiver_error: str | None = None   # set while rtl_433 keeps ending at once without a word (#274); what it said
        self.receiver_kind = ""                  # "busy", "missing" or "other" (see ingest.rtl433.receiver_error_of)
        self._stop = threading.Event()
        self._starting = threading.Lock()  # one rtl_433 per dongle, however many callers start it

    def now(self) -> datetime:
        return self.clock.now() if self.clock else datetime.now().astimezone()

    def load_map(self):
        """The probe map from `probes_path`; RadioError with a user-facing text."""
        from .ingest.rtl433 import ProbeMap
        if self.probe_map is not None:
            return self.probe_map
        try:
            pm = ProbeMap.load(self.probes_path)
        except (OSError, ValueError, KeyError) as e:
            raise RadioError(f"can't load probe map {self.probes_path}: {e}\n"
                             "    run: python -m roastcmd.ingest.rtl433 discover --exe C:\\rtl_433\\rtl_433.exe") from e
        if not len(pm):
            raise RadioError(f"{self.probes_path} has no probes; run discover first")
        self.probe_map = pm
        return pm

    def is_ours(self, transport: str, model: str, device_id: str) -> bool:
        """Is this heard device in the probe map?"""
        pm = self.probe_map
        return pm is not None and any(a.model == model and (a.id is None or a.id == device_id) for a in pm.assignments)

    def heard_devices(self) -> list[dict[str, Any]]:
        return self.heard.snapshot(self.now(), self.is_ours)

    def not_heard(self, heard_ours: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Transmitters in the probe map that nothing has been heard from since the server started, shaped like a heard
        device with status `not_heard`. (A flat battery at the start looks like this, and the heard list alone can't say it.)
        `heard_ours`: the rows of `heard_devices()` that are ours."""
        from . import device_models
        pm = self.probe_map
        if pm is None:
            return []
        seen = {(d["model"], d["device_id"]) for d in heard_ours}
        models = {m for m, _ in seen}
        out, done = [], set()
        for a in pm.assignments:
            dev = None if a.id is None else str(a.id)
            if (a.model, dev) in done:
                continue
            done.add((a.model, dev))
            if (a.model, dev) in seen or (dev is None and a.model in models):
                continue
            spec = device_models.lookup("rtl_433", a.model)
            out.append({"transport": "rtl_433", "model": a.model, "device_id": dev or "", "ours": True,
                        "name": spec.name if spec else None, "status": "not_heard", "seconds_since": 1e9,
                        "hint": (RECEIVER_WORDS.get(self.receiver_kind, RECEIVER_WORDS["other"])[1]
                                 if self.receiver_error is not None else
                                 "Not heard since the server started. Check its battery and that it is in range.")})
        return out

    def roles(self) -> dict[str, str]:
        """probe_id -> role, in probe-map order ({} when the map can't be loaded)."""
        try:
            return {a.probe_id: a.role.value for a in self.load_map().assignments}
        except RadioError:
            return {}

    def labels(self) -> dict[str, str]:
        try:
            return {a.probe_id: a.label for a in self.load_map().assignments if a.label}
        except RadioError:
            return {}

    def start(self, on_reading: Callable[[Reading], None], on_watch: Callable[[], None] | None = None,
              watch_every_s: float = 20.0) -> list[tuple[str, str]]:
        """Start rtl_433. Returns [(probe_id, role)]; raises RadioError with a user-facing text.
        `on_watch` runs every `watch_every_s` while the radio runs (dropout checks). A second call
        while it runs (say a cook started during server startup) starts nothing."""
        with self._starting:
            if self.running and self.check():
                return [(a.probe_id, a.role.value) for a in self.probe_map.assignments]
            return self._start(on_reading, on_watch, watch_every_s)

    # A new transmitter id after a battery change is only followed when the person says so
    # (decided by mshark1 on #102): AutoRelinker proposes, the person answers.
    def _proposed(self, model: str, old: str, new: str, detail: dict[str, Any]) -> None:
        self.notice(relink_question(model, old, new, detail), "alarm", probe_ids=list(detail.get("probe_ids") or []),
                    relink={"model": model, "old_id": old, "new_id": new})

    def pending(self) -> list[dict[str, Any]]:
        """Open battery-change questions: [{model, old_id, new_id, probe_ids, text}], oldest first."""
        if self.relinker is None:
            return []
        return [{"model": p["model"], "old_id": p["old_id"], "new_id": p["new_id"],
                 "probe_ids": list(p["detail"].get("probe_ids") or []),
                 "text": relink_question(p["model"], p["old_id"], p["new_id"], p["detail"])}
                for p in self.relinker.pending()]

    def answer_relink(self, accept: bool, model: str | None = None, old_id: str | None = None,
                      new_id: str | None = None) -> str:
        """Answer the question after a battery change. With no ids, the only open question.
        Raises LookupError when there is nothing to answer, ValueError when it is ambiguous."""
        relinker = self.relinker
        if relinker is None or not self.running:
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
        pids = list(p["detail"].get("probe_ids") or [])
        names = _and(pids)
        try:
            if accept:
                n = relinker.accept(p["model"], p["old_id"], p["new_id"])
                return f"confirmed: id {p['new_id']} now reads {names}; {n} held readings added."
            n = relinker.reject(p["model"], p["old_id"], p["new_id"])
        except KeyError as e:  # answered from another page, or the old id came back meanwhile
            raise LookupError(str(e.args[0]) if e.args else "question no longer open") from e
        self.notice(f"Id {p['new_id']} ignored as not yours; {n} of its readings dropped. "
                    f"Still waiting for id {p['old_id']} on {names}.", "info", probe_ids=pids)
        return f"id {p['new_id']} ignored as not yours; still waiting for id {p['old_id']} on {names}."

    def _relinked(self, model: str, old: str, new: str) -> None:
        pids = [a.probe_id for a in self.probe_map.assignments if a.model == model and a.id == new]
        self.notice(f"{model} id {new} now reads {_and(pids) or f'the probes of id {old}'}, as you "
                    f"confirmed; probe map updated. If id {old} comes back, its probes go back to it.",
                    "info", probe_ids=pids)

    def make_relinker(self, pm):
        """The battery-change relinker for `pm`, asking through `notice`."""
        from .ingest.rtl433 import AutoRelinker
        return AutoRelinker(pm, save_path=self.probes_path, on_relink=self._relinked,
                            on_warning=lambda t: self.notice(t, "warn"), on_propose=self._proposed)

    def _start(self, on_reading, on_watch, watch_every_s: float) -> list[tuple[str, str]]:
        from .ingest.rtl433 import DEFAULT_ARGS, Rtl433Source
        pm = self.load_map()
        relinker = self.relinker = self.make_relinker(pm)
        if self._args is not None:
            args = list(self._args)
        else:
            args = list(DEFAULT_ARGS)
            if self.gain is not None:
                args[args.index("-g") + 1] = f"{self.gain:g}"
            self.gain = float(args[args.index("-g") + 1])
        raw = _RawByDay(self.folder) if self.folder is not None else None
        band = args[args.index("-f") + 1] if "-f" in args and args.index("-f") + 1 < len(args) else None

        service = self

        class Source(Rtl433Source):
            def iter_lines(self):
                try:
                    for line, received in super().iter_lines():
                        service.last_heard = received
                        service._wd_at_heard = getattr(service.source, "watchdog_restarts", 0)
                        if raw is not None:
                            raw.write(line, received)
                        service._heard(line, received, band)
                        yield line, received
                finally:
                    if raw is not None:
                        raw.close()

        def deliver(r: Reading) -> None:
            self.last_packet = r.t
            on_reading(r)

        self.source = Source(pm, exe=self.exe, args=args, relinker=relinker, max_restarts=self._max_restarts)
        self.started = self.now()
        self.silent_since = None
        self._stop.clear()
        self.receiver_error, self.receiver_kind = None, ""   # a new rtl_433: nothing is known about the receiver yet
        self.source.start(deliver)
        self.running = True
        threading.Thread(target=self._watch, args=(watch_every_s, on_watch), daemon=True,
                         name="radio-watch").start()
        return [(a.probe_id, a.role.value) for a in pm.assignments]

    def _watch(self, every_s: float, on_watch: Callable[[], None] | None) -> None:
        while not self._stop.wait(every_s):
            if not self.check():
                return
            self.check_receiver()
            if on_watch is not None:
                try:
                    on_watch()
                except Exception:  # a dropout check must not stop the watch
                    pass

    def _heard(self, line: str, received: datetime, band: str | None) -> None:
        """Note the device a line came from, also when it is not one of ours."""
        from .ingest.rtl433 import parse_message
        try:
            msg = parse_message(line)
            if msg is None:
                return
            sig = msg.signal
            self.heard.observe(Sighting("rtl_433", msg.model, msg.id, received, sig.rssi_db if sig else None,
                                        sig.snr_db if sig else None, sig.scale if sig else None, band))
        except Exception:   # noting what was heard must never stop the radio
            logging.getLogger("roastcmd.radio").debug("heard: could not note a line", exc_info=True)

    def check_silence(self, waiting_since: datetime | None) -> None:
        """Say once when rtl_433 has printed nothing at all for SILENT_AFTER_S, and once when it prints again.
        `waiting_since`: when the earliest cook that is waiting on probes began (None: no cook is). Silence is
        counted from the later of that and the last line heard, so a cook started before its probes were switched
        on is not told about the time before it began. rtl_433 prints nothing when no probe is on, so a radio that
        has printed nothing this run, or one nobody is waiting on, says nothing."""
        if not self.running or self.last_heard is None or self.started is None or self.last_heard < self.started:
            return
        if self.silent_since is not None:
            if self.last_heard > self.silent_since:
                self.silent_since = None
                self.notice("The radio hears probes again.", "info")
            return
        if waiting_since is None:
            return
        since = max(self.last_heard, waiting_since)
        age = (self.now() - since).total_seconds()
        if age > SILENT_AFTER_S:
            self.silent_since = since
            restarted = getattr(self.source, "watchdog_restarts", 0) - self._wd_at_heard
            self.notice(f"The radio has heard nothing for {max(1, round(age / 60))} min. "
                        + (f"rtl_433 was restarted {restarted} time{'s' if restarted != 1 else ''} in case it had hung, "
                           "and still hears nothing. " if restarted else "")
                        + "Check the USB receiver, or that a probe is on."
                        # a receiver that cannot be opened has its own notice (#274); switching probes would mislead
                        + ("" if self.receiver_error is not None else
                           " If that does not help, switch each transmitter off and on, a minute apart."), "warn")

    def check_receiver(self) -> None:
        """Say once when rtl_433 keeps ending at once without printing, which is what it does when another program holds
        the USB receiver (#274), and once when that is over. A radio that is merely quiet does not exit, so this is not
        the silence check. The notice says what is likely wrong; the cook should not be sent to look at batteries."""
        src = self.source
        if not self.running or src is None:
            return
        bad = getattr(src, "failed_starts", 0) >= RECEIVER_FAILS
        if bad and self.receiver_error is None:
            self.receiver_kind = getattr(src, "error_kind", "other")
            self.receiver_error = getattr(src, "last_error", "") or "rtl_433 exited without saying why"
            self.notice(f"{RECEIVER_WORDS.get(self.receiver_kind, RECEIVER_WORDS["other"])[0]} No probe can be heard until that is fixed. "
                        f"rtl_433 said: {self.receiver_error}", "warn")
        elif not bad and self.receiver_error is not None:
            self.receiver_error = None
            self.notice("The USB receiver is open again.", "info")

    def check(self) -> bool:
        """Crash check. Returns False once the radio has stopped (and says so once)."""
        thread = getattr(self.source, "_thread", None)
        if self.running and thread is not None and not thread.is_alive():
            self.running = False
            self.notice("radio stopped (rtl_433 missing or crashed?). Manual entry still works.", "alarm")
            return False
        return self.running

    def stop(self) -> None:
        self._stop.set()
        if self.source is not None:
            self.source.stop(timeout=2)
        self.running = False
