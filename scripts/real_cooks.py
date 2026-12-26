"""The local list of real cooks, and corrections to their logs. Used by post_roast.py.

The list is data/analysis/real_cooks.json: local, like the cooks, and optional. data/cooks also holds demos and tests,
so only a cook on this list is compared with others. A JSON array with one entry per cook:

    {"path": "cooks/20261225-0923",     the cook's folder, relative to the data folder
     "name": "prime rib, Dec 25",
     "oven": "bottom",                  which oven, in your own words, or "unknown". Left out: the report asks
     "oven_from": "the cook, Dec 25",   who said so; required with "oven"
     "use": ["heat"],                   heat: compare its surface heat with other cooks
     "corrections": {                   all optional; the saved log itself is never changed
        "pull": "2026-12-22T17:04:00-08:00",               when the roast really came out
        "drop_events": ["2026-12-25T14:38:25"],            buttons pressed by mistake (start of the time)
        "oven_setpoints": [["2026-12-25T14:12:00-08:00", 350]]},   dialed but never logged
     "note": "free text"}

"oven" in "use", oven_until, start_setpoint_f and case are for the oven profile research (#135). They are accepted here
so that both can share one list, and otherwise ignored.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from roastcmd.engine import _note_kind  # noqa: E402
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
    """Every entry, checked, so a typing slip stops here instead of quietly changing a result. No list: no entries."""
    if not (data / LIST).exists():
        return []
    out = []
    for d in json.loads((data / LIST).read_text(encoding="utf-8")):
        where = f"real_cooks.json, {d.get('path', 'an entry without a path')}"
        fixes = d.get("corrections", {})
        if bad := (set(d) - KEYS) | (set(fixes) - FIXES):
            raise ValueError(f"{where}: unknown {', '.join(sorted(bad))}")
        if not d.get("path") or not d.get("name") or not (data / d["path"]).exists():
            raise ValueError(f"{where}: needs a name and a path that exists")
        if d.get("oven") not in (None, "unknown") and not d.get("oven_from"):
            raise ValueError(f"{where}: oven needs oven_from, which says who said so")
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
        t = _time(pull, cook.id)
        rest = next((e for e in events if e.phase == Phase.REST and not is_marker(e)), None)
        events = [e for e in events if e is not rest] + [replace(rest, t=t) if rest else PhaseEvent(t, Phase.REST)]
        events.sort(key=lambda e: e.t)
    return roast, plan, readings, events


def is_marker(e: PhaseEvent) -> bool:
    """A door opening or set point change: logged under the phase it happened in, but not the start of one."""
    return _note_kind(e) in ("door", "setpoint")


def pull_time(events: list[PhaseEvent]) -> datetime | None:
    """As in the engine: the rest, or the sear preheat when no rest was marked."""
    return next((e.t for phase in (Phase.REST, Phase.SEAR_PREHEAT) for e in events
                 if e.phase == phase and not is_marker(e)), None)
