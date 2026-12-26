"""Demo and replay drivers: feed a timeline of readings and phase events into a CookSession
on a virtual clock, as if they were arriving from the radio and the cook."""
from __future__ import annotations

import math
import tempfile
import threading
from dataclasses import replace
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np

from ..engine import CookEngine
from ..models import Phase, PhaseEvent, ProbeRole, Reading
from ..profiles import get_profile, plan_for
from ..radio import ProbeAssignments
from ..session import CookSession, VirtualClock
from ..sim import make_cook
from ..spikes import drop_spikes
from ..store import CookStore

DEMO_PROBES = {"tp08s-1": ("meat", "probe 1"), "tp08s-2": ("meat", "probe 2"),
               "tp07s-1": ("ambient", "oven air")}
DEMO_IDS = {"meat1": "tp08s-1", "meat2": "tp08s-2", "air": "tp07s-1"}


def demo_timeline(seed: int, start: datetime, profile_id: str | None = None, ribs: int = 4,
                  probe_ids: dict[str, str] | None = None, air: bool = True, **plan_changes):
    """Synthetic cook, simulated by `sim.make_cook`. Returns (roast, plan, items).

    The default is the original demo: a 4-rib prime rib, cold start, 250 F reverse sear, with
    probes `tp08s-1`, `tp08s-2` and `tp07s-1`. `profile_id` and `plan_changes` pick another
    plan; a boneless profile turns the simulated roast into that cut (the simulation itself is
    still a rib-shaped cross-section). `probe_ids` renames the probes (keys `meat1`, `meat2`,
    `air`), and `air=False` leaves out the oven air readings (an oven shared with another cook)."""
    ids = {**DEMO_IDS, **(probe_ids or {})}
    m1, m2, a1 = ids["meat1"], ids["meat2"], ids["air"]
    plan = plan_for(profile_id, **plan_changes)
    oven_f, sear_f = plan.low_oven_f, plan.sear_oven_f
    c = make_cook(seed, oven_sp_f=oven_f, pull_f=plan.pull_temp_f, ribs=ribs, two_probes=True, ambient=True)
    rng = np.random.default_rng(seed + 1000)
    roast = c.roast
    p = get_profile(plan.profile)
    if not p.bone_in:
        roast = replace(roast, bone_in=False, ribs=None, cut=p.cut)
    t_in = start + timedelta(minutes=3)
    lag = 10.0 if plan.cold_start else 0.0  # cold oven: the meat sits still while the oven comes up to heat
    truth = c.info["truth_min"] or 180.0
    pull_min = 3 + lag + truth  # minutes from start
    pull_t = start + timedelta(minutes=pull_min)
    sear_t = pull_t + timedelta(minutes=max(plan.rest_min, plan.sear_preheat_min))
    done_t = sear_t + timedelta(minutes=plan.sear_min)
    end_t = done_t + timedelta(minutes=20)
    ready = sear_t + timedelta(minutes=plan.sear_min + plan.buffer_min + 10)
    plan.dinner_time = ready.replace(second=0, microsecond=0) + timedelta(minutes=(-ready.minute) % 15)

    series = {m1: c.true_probe_f["sim-meat-1"], m2: c.true_probe_f["sim-meat-2"]}
    minutes = np.arange(len(series[m1]), dtype=float)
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
        if m <= pull_min:
            tgt = oven_f + offset + 8 * math.sin(2 * math.pi * m / 11.0)
            if not plan.cold_start:  # preheated: a dip when the door opens for the roast, then back up
                return tgt - (0.3 * (oven_f - 69) * math.exp(-(m - 3) / 6.0) if m >= 3 else 0.0)
            if m < 3:
                return 69.0
            return 69 + (tgt - 69) * (1 - math.exp(-(m - 3) / 7.0))
        a0 = oven_f + offset
        dt = m - pull_min
        tdone = (done_t - start).total_seconds() / 60
        hot = a0 + (sear_f + 0.5 * offset - a0) * (1 - math.exp(-dt / 6.0))
        return hot if m <= tdone else 69 + (hot - 69) * math.exp(-(m - tdone) / 25.0)

    items: list[tuple[datetime, object]] = []
    total = (end_t - start).total_seconds()
    for pid in (m1, m2):
        s = rng.uniform(0, 12)
        while s <= total:
            m = s / 60
            v = meat(pid, m)
            if v is not None:
                items.append((start + timedelta(seconds=s), Reading(
                    start + timedelta(seconds=s), pid, ProbeRole.MEAT, round(v + rng.normal(0, 0.15), 1), "sim")))
            s += 12 + rng.uniform(-0.5, 0.5)
    s = rng.uniform(0, 15)
    while air and s <= total:
        if rng.random() > 0.15:  # the TP-07S is weak: some packets get lost
            items.append((start + timedelta(seconds=s), Reading(
                start + timedelta(seconds=s), a1, ProbeRole.AMBIENT,
                round(ambient(s / 60) + rng.normal(0, 0.4), 1), "sim")))
        s += 15
    items += [(t_in, PhaseEvent(t_in, Phase.LOW_ROAST, oven_setpoint_f=oven_f)),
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


# ---------------------------------------------------------------------- several cooks

class SimRadio:
    """Stands in for `radio.RadioService` when the readings are simulated: the same `roles()`,
    `labels()`, `start()`, `stop()` and (empty) `pending()`, so the hub routes each reading to the cook holding its
    probe exactly as it does for rtl_433. The demo driver hands readings in with `deliver`."""

    def __init__(self, roles: dict[str, str], labels: dict[str, str]):
        self._roles, self._labels = dict(roles), dict(labels)
        self.gain: float | None = None
        self.running = False
        self.started: datetime | None = None
        self.last_packet: datetime | None = None
        self.silent_since: datetime | None = None   # a simulated radio never goes silent
        self.receiver_error: str | None = None      # nor does it lose its receiver
        self._on = None

    def check_silence(self, waiting_since) -> None:
        pass

    def heard_devices(self) -> list[dict]:
        return []   # nothing is received, so nothing is heard

    def not_heard(self, heard_ours: list[dict]) -> list[dict]:
        return []   # the simulated cooks' probes are delivered, not received, so none can be missing

    def roles(self) -> dict[str, str]:
        return dict(self._roles)

    def labels(self) -> dict[str, str]:
        return dict(self._labels)

    def start(self, on_reading, on_watch=None, watch_every_s: float = 20.0) -> list[tuple[str, str]]:
        self._on, self.running = on_reading, True
        return list(self._roles.items())

    def check(self) -> bool:
        return self.running

    def pending(self) -> list[dict]:
        return []  # simulated transmitters never change id

    def answer_relink(self, accept: bool, model=None, old_id=None, new_id=None) -> str:
        raise LookupError("no open question about a new transmitter")

    def stop(self) -> None:
        self.running = False

    def deliver(self, r: Reading) -> bool:
        """Hand one reading to the hub, as a received packet. False while the radio is stopped."""
        if not self.running or self._on is None:
            return False
        self.last_packet = r.t
        self._on(r)
        return True


# (label, profile id, ribs, probe id prefix, what the labels call it). Pork rib and loin profiles
# are not on this branch yet, so the demo uses a prime rib and a top loin.
DEMO_COOKS = (("demo-rib", "prime-rib-cold-start", 4, "rib", "rib roast"),
              ("demo-loin", "top-loin-low-slow", 2, "loin", "top loin"))
SHARED_AIR = "oven-air"


def demo_probe_map(shared_oven: bool = False) -> tuple[list[dict[str, str]], dict[str, str], dict[str, str]]:
    """For each demo cook its probe ids ({meat1, meat2, air}), then the radio's roles and labels."""
    ids, roles, labels = [], {}, {}
    for _, _, _, prefix, name in DEMO_COOKS:
        d = {"meat1": f"{prefix}-1", "meat2": f"{prefix}-2",
             "air": SHARED_AIR if shared_oven else f"{prefix}-air"}
        ids.append(d)
        roles |= {d["meat1"]: "meat", d["meat2"]: "meat", d["air"]: "ambient"}
        labels |= {d["meat1"]: f"{name} probe 1", d["meat2"]: f"{name} probe 2",
                   d["air"]: "oven air" if shared_oven else f"{name} oven air"}
    return ids, roles, labels


class MultiDemoDriver:
    """Two simulated cooks on one virtual clock (`--demo --cooks 2`). Each cook holds its own
    probes on a simulated radio, and every reading goes through the hub's radio routing, so the
    overview shows which cook holds which probe. Two ovens by default; with `shared_oven` both
    cooks hold one oven air probe, which carries the first cook's oven."""

    def __init__(self, hub, store: CookStore, seed: int = 7, speed: float = 60.0, loop: bool = False,
                 shared_oven: bool = False, start: datetime | None = None):
        self.hub, self.store, self.seed, self.speed = hub, store, seed, speed
        self.loop, self.shared_oven, self.start_at = loop, shared_oven, start
        self.probe_ids, roles, labels = demo_probe_map(shared_oven)
        self.radio = SimRadio(roles, labels)
        hub.radio = self.radio
        hub.assignments = ProbeAssignments(None)  # in memory: a demo leaves nothing in data/radio/
        hub.radio_dir = Path(tempfile.mkdtemp(prefix="roastcmd-radio-"))  # unassigned.jsonl, if any
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.sessions: list[CookSession] = []
        self._new()

    def _timelines(self, st: datetime):
        out = []
        for i, (_, profile_id, ribs, _, _) in enumerate(DEMO_COOKS):
            changes = {}
            if self.shared_oven and i:  # one oven: the same set point and start as the first cook
                first = plan_for(DEMO_COOKS[0][1])
                changes = {"low_oven_f": first.low_oven_f, "cold_start": first.cold_start}
            out.append(demo_timeline(self.seed + 500 * i, st, profile_id, ribs, self.probe_ids[i],
                                     air=not (self.shared_oven and i), **changes))
        return out

    def _new(self) -> None:
        st = self.start_at or datetime.now().astimezone().replace(hour=12, minute=30, second=0, microsecond=0)
        timelines = self._timelines(st)
        self.seed += 1
        clock = VirtualClock(st, self.speed)
        hub = self.hub
        hub.clock = clock
        for old in self.sessions:  # a looping demo replaces its own cooks, not other cooks
            if hub.find(old.cid) is old:
                hub.close(old.cid)
        self.sessions, merged = [], []
        for i, (roast, plan, items) in enumerate(timelines):
            cid = self.store.create(roast, plan, st, DEMO_COOKS[i][0])
            s = CookSession(self.store, cid, CookEngine(roast, plan), clock=clock)
            with hub._mx:
                for key in ("meat1", "meat2", "air"):
                    pid = self.probe_ids[i][key]
                    hub._give(pid, cid, "share" if key == "air" and self.shared_oven and i else "take", st)
            hub.add_session(s)  # starts the simulated radio and tells the cook its probes
            self.sessions.append(s)
            merged += [(t, i, it) for t, it in items]
        merged.sort(key=lambda x: (x[0], x[1]))
        self.items, self.i = merged, 0

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="demo-driver")
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def step(self, now: datetime) -> None:
        """Deliver everything due by `now`: readings through the radio, events to their cook."""
        while self.i < len(self.items) and self.items[self.i][0] <= now:
            _, k, it = self.items[self.i]
            self.i += 1
            if isinstance(it, Reading):
                self.radio.deliver(it)
            else:
                self.sessions[k].add_event(it.phase, it.t, it.oven_setpoint_f, it.note)

    def _run(self) -> None:
        while not self._stop.wait(0.05):
            now = self.hub.clock.now()
            self.step(now)
            if self.i >= len(self.items) and self.loop and self.items and \
                    now - self.items[-1][0] > timedelta(minutes=10):
                self._new()


def multi_demo_driver(hub, store: CookStore, seed: int = 7, speed: float = 60.0, loop: bool = False,
                      shared_oven: bool = False, start: datetime | None = None) -> MultiDemoDriver:
    return MultiDemoDriver(hub, store, seed, speed, loop, shared_oven, start)
