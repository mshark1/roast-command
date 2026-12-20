"""Replay one recorded cook through two server paths and compare every prediction.

    python -m roastcmd.server.replay_check COOK_ID [--data data/cooks] [--every 5] [--probes FILE]

* single: the cook alone in the hub, its readings fed straight into its session, as the
  one-cook replay (`--replay`) does.
* multi: the same cook next to a second, simulated cook (`demo_timeline`, top loin) on one
  clock. Their radio readings go through the hub's radio routing (`Hub._on_radio_reading`) by
  probe assignment, as with the shared radio; manual readings and phase events go to the cook.

Both paths predict at the same times (every `--every` minutes from the first item to 30 min
after the last). The predictions must be the same. Nothing is written to the source cook: each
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


def _feed(sessions: list[CookSession], items, times, deliver, clock: StepClock) -> list[dict]:
    """items: (t, cook index, Reading | PhaseEvent). Predictions of cook 0 at each time."""
    i, preds = 0, []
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
            p = s.predict(now)
            if k == 0:
                preds.append(p.to_dict())
    return preds


def run_single(roast: Roast, plan: CookPlan, items, times, folder: Path) -> PathResult:
    clock = StepClock(times[0])
    store = CookStore(folder)
    hub = Hub(store, mode="replay", clock=clock)
    cid = store.create(roast, plan, times[0], "replay")
    s = CookSession(store, cid, CookEngine(roast, plan), clock=clock)
    hub.add_session(s)
    preds = _feed([s], [(t, 0, it) for t, it in items], times, lambda k, r: s.ingest_reading(r), clock)
    return PathResult(preds, len(s.eng.readings), len(s.eng.events))


def run_multi(roast: Roast, plan: CookPlan, items, times, folder: Path, companion_seed: int = 11) -> PathResult:
    clock = StepClock(times[0])
    store = CookStore(folder)
    hub = Hub(store, mode="replay", clock=clock)
    c_roast, c_plan, c_items = demo_timeline(companion_seed, times[0], "top-loin-low-slow", 2, COMPANION_IDS)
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
    s = sessions[0]
    return PathResult(preds, len(s.eng.readings), len(s.eng.events))


def compare(roast: Roast, plan: CookPlan, items, every_min: float = 5.0,
            folder: Path | None = None) -> tuple[PathResult, PathResult, list[str]]:
    """Run both paths; returns (single, multi, differences)."""
    items = sorted(items, key=lambda x: x[0])
    times = predict_times(items, every_min)
    root = Path(folder or tempfile.mkdtemp(prefix="roastcmd-replaycheck-"))
    a = run_single(roast, plan, items, times, root / "single" / "cooks")
    b = run_multi(roast, plan, items, times, root / "multi" / "cooks")
    diffs = []
    if (a.readings, a.events) != (b.readings, b.events):
        diffs.append(f"engine holds {a.readings} readings / {a.events} events alone, "
                     f"{b.readings} / {b.events} next to another cook")
    for pa, pb in zip(a.predictions, b.predictions):
        if pa != pb:
            keys = [k for k in pa if pa.get(k) != pb.get(k)]
            diffs.append(f"{pa['computed_at']}: {', '.join(keys)} differ")
    if len(a.predictions) != len(b.predictions):
        diffs.append(f"{len(a.predictions)} predictions alone, {len(b.predictions)} next to another cook")
    return a, b, diffs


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
    single, multi, diffs = compare(roast, plan, items, a.every)
    pulls = [p["pull_time"] for p in single.predictions if p.get("pull_time")]
    print(f"  {len(single.predictions)} predictions on each path (every {a.every:g} min); the cook's engine "
          f"holds {single.readings} readings and {single.events} events alone, {multi.readings} and "
          f"{multi.events} next to the other cook")
    if pulls:
        print(f"  last predicted pull: {pulls[-1]}")
    if diffs:
        print(f"  DIFFERENT ({len(diffs)}):")
        for d in diffs[:20]:
            print(f"    {d}")
        return 1
    print("  same predictions alone and next to another cook")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass
    raise SystemExit(main())
