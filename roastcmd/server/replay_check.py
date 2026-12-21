"""Replay one recorded cook through two server paths and compare every prediction.

    python -m roastcmd.server.replay_check COOK_ID [--data data/cooks] [--every 5] [--probes FILE]

* single: the cook alone in the hub, its readings fed straight into its session, as the
  one-cook replay (`--replay`) does.
* multi: the same cook next to a second, simulated cook (`demo_timeline`, top loin) on one
  clock. Their radio readings go through the hub's radio routing (`Hub._on_radio_reading`) by
  probe assignment, as with the shared radio; manual readings and phase events go to the cook.

The companion is also run alone. Both cooks predict at the same times on every path (every
`--every` minutes from the first item to 30 min after the last). Each cook's predictions must be
the same alone and side by side: for the recorded cook, and for the companion, which is the
direction that would catch a recorded cook's readings leaking into a live one. Nothing is written to the source cook: each
path works in its own temp folder.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from ..engine import CookEngine
from ..models import CookPlan, PhaseEvent, Reading, Roast
from ..session import CookSession
from ..store import CookStore
from .app import Hub
from .demo import SimRadio, demo_timeline, replay_timeline

RADIO_SOURCES = ("rtl_433", "sim")
COMPANION_IDS = {"meat1": "companion-1", "meat2": "companion-2", "air": "companion-air"}


class StepClock:
    """A clock that only moves when told to, so both paths see the same times."""
    speed = 1.0

    def __init__(self, t: datetime):
        self.t = t

    def now(self) -> datetime:
        return self.t


@dataclass
class PathResult:
    predictions: list[dict]
    readings: int    # readings in the replayed cook's engine at the end
    events: int


def predict_times(items, every_min: float) -> list[datetime]:
    t, end = items[0][0], items[-1][0] + timedelta(minutes=30)
    out = []
    while t <= end:
        out.append(t)
        t += timedelta(minutes=every_min)
    return out


def _feed(sessions: list[CookSession], items, times, deliver, clock: StepClock) -> list[list[dict]]:
    """items: (t, cook index, Reading | PhaseEvent). Each cook's predictions at each time."""
    i, preds = 0, [[] for _ in sessions]
    for now in times:
        while i < len(items) and items[i][0] <= now:
            t, k, it = items[i]
            i += 1
            clock.t = t
            if isinstance(it, Reading):
                deliver(k, it)
            else:
                sessions[k].add_event(it.phase, it.t, it.oven_setpoint_f, it.note)
        clock.t = now
        for k, s in enumerate(sessions):
            preds[k].append(s.predict(now).to_dict())
    return preds


def companion_timeline(start: datetime, seed: int = 11):
    """The simulated second cook: a top loin on probes that no recorded cook uses."""
    return demo_timeline(seed, start, "top-loin-low-slow", 2, COMPANION_IDS)


def run_single(roast: Roast, plan: CookPlan, items, times, folder: Path, label: str = "replay") -> PathResult:
    """One cook alone in the hub, its readings fed straight into its session (as `--replay`)."""
    clock = StepClock(times[0])
    store = CookStore(folder)
    hub = Hub(store, mode="replay", clock=clock)
    cid = store.create(roast, plan, times[0], label)
    s = CookSession(store, cid, CookEngine(roast, plan), clock=clock)
    hub.add_session(s)
    preds = _feed([s], [(t, 0, it) for t, it in items], times, lambda k, r: s.ingest_reading(r), clock)
    return PathResult(preds[0], len(s.eng.readings), len(s.eng.events))


def run_multi(roast: Roast, plan: CookPlan, items, companion, times, folder: Path) -> tuple[PathResult, PathResult]:
    """The cook and the companion side by side, radio readings routed by the hub.
    Returns (the cook, the companion)."""
    clock = StepClock(times[0])
    store = CookStore(folder)
    hub = Hub(store, mode="replay", clock=clock)
    c_roast, c_plan, c_items = companion
    roles = {r.probe_id: r.role.value for _, r in items if isinstance(r, Reading) and r.source in RADIO_SOURCES}
    clash = set(roles) & set(COMPANION_IDS.values())
    if clash:
        raise ValueError(f"the cook uses the companion's probe ids {sorted(clash)}")
    roles |= {COMPANION_IDS["meat1"]: "meat", COMPANION_IDS["meat2"]: "meat", COMPANION_IDS["air"]: "ambient"}
    radio = SimRadio(roles, {})
    hub.radio, hub.radio_dir = radio, folder / "radio"
    sessions = []
    own = [pid for pid in roles if pid not in COMPANION_IDS.values()]
    for r, p, label, probes in ((roast, plan, "replay", own),
                                (c_roast, c_plan, "companion", list(COMPANION_IDS.values()))):
        cid = store.create(r, p, times[0], label)
        with hub._mx:
            for pid in probes:
                hub._give(pid, cid, "take", times[0])
        s = CookSession(store, cid, CookEngine(r, p), clock=clock)
        hub.add_session(s)
        sessions.append(s)
    assert hub.radio.running, "the hub should have started the simulated radio"

    def deliver(k: int, r: Reading) -> None:
        if r.source in RADIO_SOURCES:
            radio.deliver(r)  # routed by the hub to whichever cook holds the probe
        else:
            sessions[k].ingest_reading(r)

    merged = sorted([(t, 0, it) for t, it in items] + [(t, 1, it) for t, it in c_items],
                    key=lambda x: (x[0], x[1]))
    preds = _feed(sessions, merged, times, deliver, clock)
    out = [PathResult(preds[k], len(s.eng.readings), len(s.eng.events)) for k, s in enumerate(sessions)]
    return out[0], out[1]


def _diff(name: str, a: PathResult, b: PathResult) -> list[str]:
    out = []
    if (a.readings, a.events) != (b.readings, b.events):
        out.append(f"{name}: engine holds {a.readings} readings / {a.events} events alone, "
                   f"{b.readings} / {b.events} next to the other cook")
    for pa, pb in zip(a.predictions, b.predictions):
        if pa != pb:
            keys = [k for k in pa if pa.get(k) != pb.get(k)]
            out.append(f"{name} {pa['computed_at']}: {', '.join(keys)} differ")
    if len(a.predictions) != len(b.predictions):
        out.append(f"{name}: {len(a.predictions)} predictions alone, {len(b.predictions)} next to the other cook")
    return out


def compare(roast: Roast, plan: CookPlan, items, every_min: float = 5.0, folder: Path | None = None,
            companion_seed: int = 11) -> tuple[dict[str, tuple[PathResult, PathResult]], list[str]]:
    """Run both cooks alone and side by side. Returns ({"replay": (alone, beside), "companion":
    (alone, beside)}, differences). The companion direction is the one that would catch a recorded
    cook's readings leaking into a live cook."""
    items = sorted(items, key=lambda x: x[0])
    times = predict_times(items, every_min)
    root = Path(folder or tempfile.mkdtemp(prefix="roastcmd-replaycheck-"))
    companion = companion_timeline(times[0], companion_seed)
    a = run_single(roast, plan, items, times, root / "single" / "cooks")
    c = run_single(*companion, times, root / "companion" / "cooks", label="companion")
    b, d = run_multi(roast, plan, items, companion, times, root / "multi" / "cooks")
    results = {"replay": (a, b), "companion": (c, d)}
    return results, [x for name, (alone, beside) in results.items() for x in _diff(name, alone, beside)]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m roastcmd.server.replay_check", description=__doc__.split("\n\n")[1])
    ap.add_argument("cook_id")
    ap.add_argument("--data", default="data/cooks", help="cooks directory (read only)")
    ap.add_argument("--probes", default="data/probes.json",
                    help="probe map, for old cooks whose radio readings are only in rtl433_raw.jsonl")
    ap.add_argument("--every", type=float, default=5.0, help="minutes between predictions")
    a = ap.parse_args(argv)
    probes = a.probes if Path(a.probes).exists() else None
    roast, plan, items = replay_timeline(CookStore(a.data), a.cook_id, probes)
    if not items:
        print(f"cook {a.cook_id} has no readings or events: nothing to compare")
        return 1
    n_r = sum(isinstance(it, Reading) for _, it in items)
    n_e = sum(isinstance(it, PhaseEvent) for _, it in items)
    print(f"cook {a.cook_id}: {n_r} readings, {n_e} events, {items[0][0]:%Y-%m-%d %H:%M} to {items[-1][0]:%H:%M}")
    results, diffs = compare(roast, plan, items, a.every)
    for name, (alone, beside) in results.items():
        pulls = [p["pull_time"] for p in alone.predictions if p.get("pull_time")]
        print(f"  {name}: {len(alone.predictions)} predictions on each path (every {a.every:g} min); engine "
              f"holds {alone.readings} readings and {alone.events} events alone, {beside.readings} and "
              f"{beside.events} next to the other cook" + (f"; last predicted pull {pulls[-1]}" if pulls else ""))
    if diffs:
        print(f"  DIFFERENT ({len(diffs)}):")
        for d in diffs[:20]:
            print(f"    {d}")
        return 1
    print("  same predictions alone and side by side, for both cooks")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass
    raise SystemExit(main())
