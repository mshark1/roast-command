"""Demo and replay drivers: feed a timeline of readings and phase events into a CookSession
on a virtual clock, as if they were arriving from the radio and the cook."""
from __future__ import annotations

import math
import threading
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from ..engine import CookEngine
from ..models import Phase, PhaseEvent, ProbeRole, Reading
from ..profiles import plan_for
from ..session import CookSession, VirtualClock
from ..sim import make_cook
from ..spikes import drop_spikes
from ..store import CookStore

DEMO_PROBES = {"tp08s-1": ("meat", "probe 1"), "tp08s-2": ("meat", "probe 2"),
               "tp07s-1": ("ambient", "oven air")}


def demo_timeline(seed: int, start: datetime):
    """Synthetic 4-rib, cold-start, 250 F reverse sear. Returns (roast, plan, items)."""
    c = make_cook(seed, oven_sp_f=250.0, ribs=4, two_probes=True, ambient=True)
    rng = np.random.default_rng(seed + 1000)
    plan = plan_for()
    roast = c.roast
    t_in = start + timedelta(minutes=3)
    lag = 10.0              # cold oven: the meat sits still while the oven comes up to heat
    truth = c.info["truth_min"] or 180.0
    pull_min = 3 + lag + truth  # minutes from start
    pull_t = start + timedelta(minutes=pull_min)
    sear_t = pull_t + timedelta(minutes=max(plan.rest_min, plan.sear_preheat_min))
    done_t = sear_t + timedelta(minutes=plan.sear_min)
    end_t = done_t + timedelta(minutes=20)
    ready = sear_t + timedelta(minutes=plan.sear_min + plan.buffer_min + 10)
    plan.dinner_time = ready.replace(second=0, microsecond=0) + timedelta(minutes=(-ready.minute) % 15)

    series = {"tp08s-1": c.true_probe_f["sim-meat-1"], "tp08s-2": c.true_probe_f["sim-meat-2"]}
    minutes = np.arange(len(series["tp08s-1"]), dtype=float)
    offset = float(c.info["offset_f"])
    start_f = float(roast.start_temp_f or 38.0)
    at_pull = {pid: float(np.interp(truth, minutes, s)) for pid, s in series.items()}

    def meat(pid: str, m: float) -> float | None:
        if m < 3 + lag:
            return start_f
        if m <= pull_min:
            return float(np.interp(m - 3 - lag, minutes, series[pid]))
        dt = m - pull_min
        if start + timedelta(minutes=m) >= sear_t:
            return None  # probe pulled for the sear
        return at_pull[pid] + 7.5 * (1 - math.exp(-dt / 7.0)) - 0.06 * dt

    def ambient(m: float) -> float:
        if m < 3:
            return 69.0
        if m <= pull_min:
            tgt = 250 + offset + 8 * math.sin(2 * math.pi * m / 11.0)
            return 69 + (tgt - 69) * (1 - math.exp(-(m - 3) / 7.0))
        a0 = 250 + offset
        dt = m - pull_min
        tdone = (done_t - start).total_seconds() / 60
        hot = a0 + (550 + 0.5 * offset - a0) * (1 - math.exp(-dt / 6.0))
        return hot if m <= tdone else 69 + (hot - 69) * math.exp(-(m - tdone) / 25.0)

    items: list[tuple[datetime, object]] = []
    total = (end_t - start).total_seconds()
    for pid in ("tp08s-1", "tp08s-2"):
        s = rng.uniform(0, 12)
        while s <= total:
            m = s / 60
            v = meat(pid, m)
            if v is not None:
                items.append((start + timedelta(seconds=s), Reading(
                    start + timedelta(seconds=s), pid, ProbeRole.MEAT, round(v + rng.normal(0, 0.15), 1), "sim")))
            s += 12 + rng.uniform(-0.5, 0.5)
    s = rng.uniform(0, 15)
    while s <= total:
        if rng.random() > 0.15:  # the TP-07S is weak: some packets get lost
            items.append((start + timedelta(seconds=s), Reading(
                start + timedelta(seconds=s), "tp07s-1", ProbeRole.AMBIENT,
                round(ambient(s / 60) + rng.normal(0, 0.4), 1), "sim")))
        s += 15
    items += [(t_in, PhaseEvent(t_in, Phase.LOW_ROAST, oven_setpoint_f=250.0)),
              (pull_t, PhaseEvent(pull_t, Phase.REST)),
              (pull_t + timedelta(minutes=2),
               PhaseEvent(pull_t + timedelta(minutes=2), Phase.SEAR_PREHEAT, oven_setpoint_f=plan.sear_oven_f)),
              (sear_t, PhaseEvent(sear_t, Phase.SEAR, oven_setpoint_f=plan.sear_oven_f)),
              (done_t, PhaseEvent(done_t, Phase.DONE))]
    items.sort(key=lambda x: x[0])
    return roast, plan, items


def replay_timeline(src: CookStore, cid: str, probes_path: str | None = None):
    roast, plan, readings, events = src.load(cid)
    raw = src.path(cid) / "rtl433_raw.jsonl"
    if raw.exists() and not any(r.source == "rtl_433" for r in readings) and probes_path:
        from ..ingest.rtl433 import Deduper, ProbeMap, parse_line
        pm, dd = ProbeMap.load(probes_path), Deduper()
        parsed: list[Reading] = []
        for line in raw.read_text(encoding="utf-8").splitlines():
            try:
                parsed += parse_line(line, pm, deduper=dd)
            except Exception:
                continue
        readings += drop_spikes(parsed)
    items = [(r.t, r) for r in readings] + [(e.t, e) for e in events]
    items.sort(key=lambda x: x[0])
    return roast, plan, items


class TimelineDriver:
    """Feeds (t, Reading | PhaseEvent) items into a session when its virtual clock passes t."""

    def __init__(self, hub, store: CookStore, make, speed: float, label: str, loop: bool = False):
        self.hub, self.store, self.make, self.speed, self.label, self.loop = hub, store, make, speed, label, loop
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.session: CookSession | None = None
        self._new()

    def _new(self) -> None:
        roast, plan, items, start = self.make()
        self.items, self.i = items, 0
        clock = VirtualClock(start, self.speed)
        cid = self.store.create(roast, plan, start, self.label)
        s = CookSession(self.store, cid, CookEngine(roast, plan), clock=clock)
        pids = {it.probe_id: it.role.value for _, it in items if isinstance(it, Reading)}
        s.radio_expected = {p: DEMO_PROBES.get(p, (r,))[0] for p, r in pids.items()}
        s.radio_labels = {p: DEMO_PROBES[p][1] for p in pids if p in DEMO_PROBES}
        s.radio_started = start
        old, self.session = self.session, s
        self.hub.clock = clock
        if old is not None and self.hub.find(old.cid) is old:
            self.hub.close(old.cid)  # a looping demo replaces its own cook, not other cooks
        self.hub.add_session(s)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="demo-driver")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _run(self) -> None:
        while not self._stop.wait(0.05):
            s = self.session
            now = s.clock.now()
            while self.i < len(self.items) and self.items[self.i][0] <= now:
                _, it = self.items[self.i]
                self.i += 1
                if isinstance(it, Reading):
                    s.ingest_reading(it)
                else:
                    s.add_event(it.phase, it.t, it.oven_setpoint_f, it.note)
            if self.i >= len(self.items) and self.loop and self.items and \
                    now - self.items[-1][0] > timedelta(minutes=10):
                self._new()


def demo_driver(hub, store: CookStore, seed: int = 7, speed: float = 60.0, loop: bool = False,
                start: datetime | None = None) -> TimelineDriver:
    state = {"seed": seed}

    def make():
        st = start or datetime.now().astimezone().replace(hour=12, minute=30, second=0, microsecond=0)
        roast, plan, items = demo_timeline(state["seed"], st)
        state["seed"] += 1
        return roast, plan, items, st
    return TimelineDriver(hub, store, make, speed, "demo", loop)


def replay_driver(hub, store: CookStore, src: CookStore, cid: str, speed: float = 60.0,
                  probes_path: str | None = None, loop: bool = False) -> TimelineDriver:
    def make():
        roast, plan, items = replay_timeline(src, cid, probes_path)
        if not items:
            raise ValueError(f"cook {cid} has no readings or events")
        return roast, plan, items, items[0][0] - timedelta(minutes=1)
    return TimelineDriver(hub, store, make, speed, f"replay-{Path(cid).name}", loop)
