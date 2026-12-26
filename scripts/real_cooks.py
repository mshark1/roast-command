"""The local list of real cooks, and corrections to their logs. Used by post_roast.py and oven_ingest.py.

The list is DATA_DIR/analysis/real_cooks.json. It is local, like the cooks. A cook not on it is not evidence:
data/cooks also holds demos and tests. One entry per cook or oven test:

    {"path": "cooks/20261225-0923",     folder or calibration log, relative to DATA_DIR
     "name": "prime rib, Dec 25",
     "oven": "bottom",                  "top", "bottom", or null when nobody knows
     "oven_from": "user, issue #287",   who said so. Never "the detector"
     "use": ["heat", "oven"],           heat: compare surface heat. oven: teach the oven profile
     "corrections": {                   all optional; the saved log itself is never changed
        "pull": "2026-12-22T17:04:00-08:00",               when the roast really came out
        "drop_events": ["2026-12-25T14:38:25"],            events pressed by mistake (start of the time)
        "oven_setpoints": [["2026-12-25T14:12:00-08:00", 350]]},   dialed but never logged
     "oven_until": "2026-12-25T14:36:00-08:00",            last useful time for the oven (default: the pull)
     "start_setpoint_f": 350, "case": "top loin",          older oven runs only
     "note": "free text"}
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from roastcmd.cooker_profile import Command, Run, load_run  # noqa: E402
from roastcmd.models import CookPlan, Phase, PhaseEvent, Reading, Roast  # noqa: E402
from roastcmd.store import CookStore  # noqa: E402

LIST = Path("analysis") / "real_cooks.json"
KEYS = {"path", "name", "oven", "oven_from", "use", "corrections", "oven_until", "start_setpoint_f", "case", "note"}
FIXES = {"pull", "drop_events", "oven_setpoints"}


@dataclass
class RealCook:
    path: str
    name: str
    oven: str | None = None
    oven_from: str = ""
    use: list[str] = field(default_factory=list)
    corrections: dict = field(default_factory=dict)
    oven_until: str | None = None
    start_setpoint_f: float | None = None
    case: str | None = None
    note: str = ""

    @property
    def id(self) -> str:
        return Path(self.path).name


def _time(text: str, where: str) -> datetime:
    t = datetime.fromisoformat(text)
    if t.tzinfo is None:
        raise ValueError(f"{where}: {text} needs a time zone, like -08:00")
    return t


def load_list(data: Path) -> list[RealCook]:
    """Every entry, checked, so a typing slip stops here instead of quietly changing a result."""
    out = []
    for d in json.loads((data / LIST).read_text(encoding="utf-8")):
        where = f"real_cooks.json, {d.get('path', 'an entry without a path')}"
        fixes = d.get("corrections", {})
        if bad := (set(d) - KEYS) | (set(fixes) - FIXES):
            raise ValueError(f"{where}: unknown {', '.join(sorted(bad))}")
        if not d.get("path") or not d.get("name") or not (data / d["path"]).exists():
            raise ValueError(f"{where}: needs a name and a path that exists")
        if d.get("oven") not in ("top", "bottom", None) or (d.get("oven") and not d.get("oven_from")):
            raise ValueError(f"{where}: oven is top, bottom or null, and oven_from says who said so")
        if set(d.get("use", [])) - {"heat", "oven"}:
            raise ValueError(f"{where}: use may hold heat and oven")
        for text in [fixes.get("pull"), d.get("oven_until"), *(t for t, _ in fixes.get("oven_setpoints", []))]:
            if text:
                _time(text, where)
        out.append(RealCook(**d))
    if len({c.path for c in out}) != len(out):
        raise ValueError("real_cooks.json lists the same path twice")
    return out


def find(cooks: list[RealCook], cook_id: str) -> RealCook | None:
    return next((c for c in cooks if c.id == cook_id), None)


def load_cook(data: Path, cook: RealCook) -> tuple[Roast, CookPlan, list[Reading], list[PhaseEvent]]:
    """The saved cook with its corrections applied."""
    roast, plan, readings, events = CookStore((data / cook.path).parent).load(cook.id)
    drop = cook.corrections.get("drop_events", [])
    for text in drop:
        if sum(e.t.isoformat().startswith(text) for e in events) != 1:
            raise ValueError(f"{cook.id}: drop_events {text} must match exactly one event")
    events = [e for e in events if not any(e.t.isoformat().startswith(text) for text in drop)]
    if pull := cook.corrections.get("pull"):
        first = next(e for e in events if e.phase in (Phase.REST, Phase.SEAR_PREHEAT))
        events = sorted([replace(e, t=_time(pull, cook.id)) if e is first else e for e in events], key=lambda e: e.t)
    return roast, plan, readings, events


def pull_time(events: list[PhaseEvent]) -> datetime | None:
    return next((e.t for e in events if e.phase in (Phase.REST, Phase.SEAR_PREHEAT)), None)


def load_oven_run(data: Path, cook: RealCook) -> Run:
    """The oven air and what was done to the oven, with the corrections applied."""
    run = load_run(data / cook.path, cook.start_setpoint_f)

    def mins(text: str) -> float:
        return (datetime.fromisoformat(text) - run.t0).total_seconds() / 60

    if drops := cook.corrections.get("drop_events"):
        _, _, _, events = CookStore((data / cook.path).parent).load(cook.id)
        gone = [(e.t - run.t0).total_seconds() / 60 for e in events if any(e.t.isoformat().startswith(d) for d in drops)]
        run.commands = [c for c in run.commands if not (c.logged and any(abs(c.m - g) < 0.01 for g in gone))]
    if pull := cook.corrections.get("pull"):
        for c in run.commands:
            if c.kind == "unload":
                c.m = mins(pull)
                break
    for text, setpoint in cook.corrections.get("oven_setpoints", []):
        run.commands.append(Command(mins(text), "setpoint", float(setpoint)))
    run.commands.sort(key=lambda c: c.m)
    return run
