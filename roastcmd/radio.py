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
import threading
from collections.abc import Callable, Iterator
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, TextIO

from .models import Reading
from .store import CookStore, _dt

ASSIGNMENTS = "assignments.jsonl"
UNASSIGNED = "unassigned.jsonl"
RAW_PREFIX = "rtl433_raw-"

Notice = Callable[[str, str], None]  # (text, level)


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


class RadioService:
    """One rtl_433 with the probe map and the relinker. Readings go to `on_reading`; notices
    (relinks, a stopped radio) to `notice`. `folder` is `data/radio/` (raw log); None keeps none."""

    def __init__(self, exe: str, probes_path: str, gain: float | None = None, folder: Path | None = None,
                 notice: Notice | None = None, clock=None, args: list[str] | None = None,
                 max_restarts: int | None = None, dwell_s: dict[str, float] | None = None):
        self.exe, self.probes_path, self.folder = exe, probes_path, folder
        self.dwell_s = dwell_s  # seconds per band when hopping; None: rtl433.HOP_DWELL_S
        self.notice = notice or (lambda text, level: None)
        self.clock = clock
        self._args, self._max_restarts = args, max_restarts
        self.gain = gain
        self.probe_map = None
        self.source = None
        self.running = False
        self.started: datetime | None = None
        self.last_packet: datetime | None = None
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

    def _start(self, on_reading, on_watch, watch_every_s: float) -> list[tuple[str, str]]:
        from .ingest.rtl433 import AutoRelinker, Rtl433Source, radio_args, relink_silence_s
        pm = self.load_map()
        # One band: today's arguments. 433 and 915 MHz probes in the map: hop between the bands.
        args = list(self._args) if self._args is not None else radio_args(pm, dwell_s=self.dwell_s,
                                                                          gain=self.gain)
        if self._args is None:
            self.gain = float(args[args.index("-g") + 1])

        def relinked(model: str, old: str, new: str) -> None:
            self.notice(f"{model} changed id {old} -> {new} (new batteries?). Following it; "
                        "probe map updated.", "info")

        relinker = AutoRelinker(pm, save_path=self.probes_path, on_relink=relinked,
                                on_warning=lambda t: self.notice(t, "warn"),
                                silence_s=relink_silence_s(args))
        raw = _RawByDay(self.folder) if self.folder is not None else None

        class Source(Rtl433Source):
            def iter_lines(self):
                try:
                    for line, received in super().iter_lines():
                        if raw is not None:
                            raw.write(line, received)
                        yield line, received
                finally:
                    if raw is not None:
                        raw.close()

        def deliver(r: Reading) -> None:
            self.last_packet = r.t
            on_reading(r)

        self.source = Source(pm, exe=self.exe, args=args, relinker=relinker, max_restarts=self._max_restarts)
        self.started = self.now()
        self._stop.clear()
        self.source.start(deliver)
        self.running = True
        threading.Thread(target=self._watch, args=(watch_every_s, on_watch), daemon=True,
                         name="radio-watch").start()
        return [(a.probe_id, a.role.value) for a in pm.assignments]

    def _watch(self, every_s: float, on_watch: Callable[[], None] | None) -> None:
        while not self._stop.wait(every_s):
            if not self.check():
                return
            if on_watch is not None:
                try:
                    on_watch()
                except Exception:  # a dropout check must not stop the watch
                    pass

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
