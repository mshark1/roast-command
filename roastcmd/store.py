"""Cook persistence: data/cooks/<cook_id>/{roast,plan}.json + {readings,events,predictions}.jsonl."""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, fields
from datetime import datetime
from pathlib import Path
from typing import Any

from .models import CookPlan, Phase, PhaseEvent, Prediction, ProbeRole, Reading, Roast, Signal
from .spikes import drop_spikes

DEFAULT_ROOT = Path(__file__).resolve().parent.parent / "data" / "cooks"


def _dt(s: str | None) -> datetime | None:
    return None if s in (None, "") else datetime.fromisoformat(s)


def roast_to_dict(r: Roast) -> dict[str, Any]:
    return asdict(r)


def roast_from_dict(d: dict[str, Any]) -> Roast:
    names = {f.name for f in fields(Roast)}
    return Roast(**{k: v for k, v in d.items() if k in names})


def plan_to_dict(p: CookPlan) -> dict[str, Any]:
    d = asdict(p)
    d["dinner_time"] = p.dinner_time.isoformat() if p.dinner_time else None
    d["cookers"] = {phase.value: cooker_id for phase, cooker_id in p.cookers}
    if not d["cookers"]:
        del d["cookers"]  # cooks that name no cooker are saved and sent as before
    return d


def plan_from_dict(d: dict[str, Any]) -> CookPlan:
    names = {f.name for f in fields(CookPlan)}
    d = {k: v for k, v in d.items() if k in names}
    # cooks saved before rest_uncovered existed: the rest style followed the oven start
    d.setdefault("rest_uncovered", d.get("cold_start", False))
    d["dinner_time"] = _dt(d.get("dinner_time"))
    d["cookers"] = tuple((Phase(phase), cooker_id) for phase, cooker_id in (d.get("cookers") or {}).items())
    return CookPlan(**d)


def signal_to_dict(s: Signal) -> dict[str, Any]:
    return {k: v for k, v in asdict(s).items() if v is not None}


def signal_from_dict(d: dict[str, Any] | None) -> Signal | None:
    if not isinstance(d, dict) or not isinstance(d.get("scale"), str):
        return None  # missing or hand-edited: the reading is still good without it
    num = {k: float(d[k]) for k in ("rssi_db", "snr_db", "noise_db")
           if isinstance(d.get(k), (int, float)) and not isinstance(d.get(k), bool)}
    return Signal(scale=d["scale"], **num)


def reading_to_dict(r: Reading) -> dict[str, Any]:
    d = {"t": r.t.isoformat(), "probe_id": r.probe_id, "role": r.role.value,
         "temp_f": r.temp_f, "source": r.source}
    if r.signal is not None:  # left out otherwise, so readings without one are saved as before
        d["signal"] = signal_to_dict(r.signal)
    return d


def reading_from_dict(d: dict[str, Any]) -> Reading:
    return Reading(t=datetime.fromisoformat(d["t"]), probe_id=d["probe_id"], role=ProbeRole(d["role"]),
                   temp_f=float(d["temp_f"]), source=d.get("source", "manual"),
                   signal=signal_from_dict(d.get("signal")))


def event_to_dict(e: PhaseEvent) -> dict[str, Any]:
    return {"t": e.t.isoformat(), "phase": e.phase.value, "oven_setpoint_f": e.oven_setpoint_f, "note": e.note}


def event_from_dict(d: dict[str, Any]) -> PhaseEvent:
    return PhaseEvent(t=datetime.fromisoformat(d["t"]), phase=Phase(d["phase"]),
                      oven_setpoint_f=d.get("oven_setpoint_f"), note=d.get("note", ""))


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")[:30]


def _replace(tmp: Path, path: Path, tries: int = 10, wait_s: float = 0.02) -> None:
    """os.replace, trying again for a moment if Windows refuses because a reader (the debrief page, an export, a
    backup or virus scanner) has `path` open. Other errors, and a reader that never lets go, raise as before."""
    for attempt in range(tries):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if attempt == tries - 1:
                raise
            time.sleep(wait_s)


def _write_whole(path: Path, text: str) -> None:
    """Replace `path` with `text` so a crash or power outage leaves the old file or the new one, never half of it.
    plan.json is rewritten as the pull moves, and a cook whose file is cut short cannot be resumed."""
    tmp = path.with_name(path.name + ".tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        _replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


class CookStore:
    def __init__(self, root: str | Path | None = None):
        self.root = Path(root) if root else DEFAULT_ROOT
        self.root.mkdir(parents=True, exist_ok=True)

    def path(self, cook_id: str) -> Path:
        return self.root / cook_id

    def new_cook_id(self, when: datetime, label: str = "") -> str:
        base = when.strftime("%Y%m%d-%H%M") + (f"-{_slug(label)}" if label else "")
        cid, i = base, 2
        while self.path(cid).exists():
            cid, i = f"{base}-{i}", i + 1
        return cid

    def create(self, roast: Roast, plan: CookPlan, when: datetime, label: str = "") -> str:
        cid = self.new_cook_id(when, label)
        d = self.path(cid)
        d.mkdir(parents=True)
        self.save_roast(cid, roast)
        self.save_plan(cid, plan)
        for f in ("readings.jsonl", "events.jsonl", "predictions.jsonl"):
            (d / f).touch()
        return cid

    def save_roast(self, cid: str, roast: Roast) -> None:
        _write_whole(self.path(cid) / "roast.json", json.dumps(roast_to_dict(roast), indent=2))

    def save_plan(self, cid: str, plan: CookPlan) -> None:
        _write_whole(self.path(cid) / "plan.json", json.dumps(plan_to_dict(plan), indent=2))

    def _append(self, cid: str, name: str, obj: dict[str, Any]) -> None:
        with open(self.path(cid) / name, "a", encoding="utf-8") as f:
            f.write(json.dumps(obj) + "\n")
            f.flush()

    def append_reading(self, cid: str, r: Reading) -> None:
        self._append(cid, "readings.jsonl", reading_to_dict(r))

    def append_event(self, cid: str, e: PhaseEvent) -> None:
        self._append(cid, "events.jsonl", event_to_dict(e))

    def append_prediction(self, cid: str, p: Prediction) -> None:
        self._append(cid, "predictions.jsonl", p.to_dict())

    def rewrite_readings(self, cid: str, readings: list[Reading]) -> None:
        with open(self.path(cid) / "readings.jsonl", "w", encoding="utf-8") as f:
            for r in readings:
                f.write(json.dumps(reading_to_dict(r)) + "\n")

    def rewrite_events(self, cid: str, events: list[PhaseEvent]) -> None:
        with open(self.path(cid) / "events.jsonl", "w", encoding="utf-8") as f:
            for e in events:
                f.write(json.dumps(event_to_dict(e)) + "\n")

    @staticmethod
    def _read_jsonl(path: Path) -> list[dict[str, Any]]:
        if not path.exists():
            return []
        out = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue  # tolerate a torn last line after a crash
        return out

    def load(self, cid: str) -> tuple[Roast, CookPlan, list[Reading], list[PhaseEvent]]:
        d = self.path(cid)
        if not d.exists():
            raise FileNotFoundError(f"No cook {cid!r} in {self.root}")
        roast = roast_from_dict(json.loads((d / "roast.json").read_text(encoding="utf-8")))
        plan = plan_from_dict(json.loads((d / "plan.json").read_text(encoding="utf-8")))
        # cooks logged before the live filter existed can hold spikes
        readings = drop_spikes(reading_from_dict(x) for x in self._read_jsonl(d / "readings.jsonl"))
        events = [event_from_dict(x) for x in self._read_jsonl(d / "events.jsonl")]
        return roast, plan, readings, events

    def load_predictions(self, cid: str) -> list[dict[str, Any]]:
        return self._read_jsonl(self.path(cid) / "predictions.jsonl")

    def list_cooks(self) -> list[str]:
        return sorted(p.name for p in self.root.iterdir() if p.is_dir() and (p / "roast.json").exists())

    def load_engine(self, cid: str):
        from .engine import CookEngine
        roast, plan, readings, events = self.load(cid)
        eng = CookEngine(roast, plan)
        for e in events:
            eng.add_event(e)
        for r in readings:
            eng.add_reading(r)
        return eng
