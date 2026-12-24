"""Post-cook debrief: what a saved cook folder says about how the cook went.

    debrief(CookStore(), "20261224-1340-xmas")    # one cook
    list_cooks(CookStore())                       # a line per cook, newest first

Computed each time it is opened and never saved, so a fix here also applies to old cooks. It only
reports what was recorded: the forecasts are the ones in predictions.jsonl, as shown on the day, not
a re-run of today's engine (`roastcmd.backtest --cook` does that). A value that was not recorded is
None, with a short reason in the `why` beside it where that helps.

Signs: `error_min` is forecast minus actual, as in the backtest (+ = the forecast was too late).
`late_min` is actual minus target (+ = it happened late).
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median
from typing import Any

from . import notices, planner, profiles
from .engine import CookEngine, _note_kind
from .models import Phase, PhaseEvent, ProbeRole, Reading
from .session import HISTORY_EVERY, STALE_AFTER
from .spikes import AGREE_F, CHECK_FOR, SAME_SPOT_FOR, safe_peaks
from .store import CookStore, _dt, event_from_dict, plan_from_dict, plan_to_dict, roast_from_dict

CHECKPOINTS = (0.0, 0.25, 0.5, 0.75, 1.0)   # fractions of the time from roast in to pull
OPEN_COOK_TAIL = timedelta(minutes=30)      # a cook without a pull ends this long after its last entry
RECENT = timedelta(minutes=10)              # how old a reading may be and still say "at that moment"
OVEN_SETTLE = timedelta(minutes=15)         # time to ignore after a set point change or loading the oven
COLD_SETTLE = timedelta(minutes=30)         # and after switching on a cold oven (as in oven.ambient_offset)
OVEN_REACHED_F = 10.0                       # this close below the set point counts as at temperature

NOTES_FILE = "notes.txt"
NOTES_MAX = 10_000                          # characters


@dataclass(frozen=True)
class Forecast:
    computed_at: datetime
    pull_time: datetime
    lo: datetime | None
    hi: datetime | None
    peak_temp_f: float | None


def _is_marker(e: PhaseEvent) -> bool:
    """An event that notes something during a phase (a door opening, a set point change) without
    changing the phase. The one place this module decides that; design note #76 replaces it with
    the engine's `is_marker`."""
    return _note_kind(e) in ("door", "setpoint")


def _is_door(e: PhaseEvent) -> bool:
    return _note_kind(e) == "door"


def _minutes(d: timedelta) -> float:
    return round(d.total_seconds() / 60, 1)


def _aware(t: datetime | None) -> datetime | None:
    return t.astimezone() if t is not None and t.tzinfo is None else t


# ------------------------------------------------------------------ forecasts

def _forecasts(records: list[Any], t_in: datetime, end: datetime) -> list[Forecast]:
    """The forecasts shown from roast in up to (not including) `end`, oldest first.

    Only those made in the low roast. A setup estimate assumes the roast goes in at that moment, and
    after the pull `pull_time` is the logged time. Going by the phase as well as the clock also drops
    the ones made while a button pressed by mistake (and then undone) was in effect. Records that
    can't be used are skipped.
    """
    out = []
    for d in records:
        try:
            fp = d.get("fitted_params") or {}
            if fp.get("phase") != Phase.LOW_ROAST.value:
                continue
            f = Forecast(_dt(d["computed_at"]), _dt(d["pull_time"]), _dt(d.get("pull_time_lo")),
                         _dt(d.get("pull_time_hi")), fp.get("peak_temp_f"))
            if None in (f.computed_at, f.pull_time) or any(
                    t is not None and t.tzinfo is None for t in (f.computed_at, f.pull_time, f.lo, f.hi)):
                continue
            if t_in <= f.computed_at < end:
                out.append(f)
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
    return sorted(out, key=lambda f: f.computed_at)


def _forecast_dict(f: Forecast, pull: datetime | None) -> dict[str, Any]:
    return {"computed_at": f.computed_at, "pull_time": f.pull_time, "pull_time_lo": f.lo, "pull_time_hi": f.hi,
            "error_min": None if pull is None else _minutes(f.pull_time - pull)}


def _last_before(fs: list[Forecast], t: datetime) -> Forecast | None:
    return next((f for f in reversed(fs) if f.computed_at <= t), None)


def _accuracy(fs: list[Forecast], t_in: datetime | None, pull: datetime | None) -> dict[str, Any]:
    """The one accuracy number for a cook: the error of the last forecast made at or before the
    halfway point between roast in and pull."""
    out: dict[str, Any] = {"error_min": None, "halfway": None, "forecast": None, "in_window": None, "why": None}
    if t_in is None:
        out["why"] = "The roast was never marked in the oven."
    elif pull is None:
        out["why"] = "No pull was logged, so there is nothing to compare the forecast with."
    elif pull <= t_in:
        out["why"] = "The pull is logged before the roast went in."
    else:
        half = out["halfway"] = t_in + (pull - t_in) / 2
        f = _last_before(fs, half)
        if f is None:
            out["why"] = "No forecast was recorded in the first half of the cook."
        else:
            out["forecast"] = _forecast_dict(f, pull)
            out["error_min"] = out["forecast"]["error_min"]
            if f.lo is not None and f.hi is not None:
                out["in_window"] = f.lo <= pull <= f.hi
    return out


def _chart_points(fs: list[Forecast], keep: list[Forecast]) -> list[Forecast]:
    """At most one forecast per HISTORY_EVERY, like the dashboard's history, plus the ones in `keep`."""
    out: list[Forecast] = []
    last = None
    for f in fs:
        if last is None or f.computed_at - last >= HISTORY_EVERY:
            last = f.computed_at
            out.append(f)
        elif f in keep:
            out.append(f)
    return out


def _forecast_section(fs: list[Forecast], t_in: datetime | None, pull: datetime | None) -> dict[str, Any]:
    marks: list[tuple[float, Forecast]] = []
    if fs and pull is not None:
        for frac in CHECKPOINTS:
            f = fs[0] if frac == 0 else _last_before(fs, t_in + (pull - t_in) * frac)
            if f is not None:
                marks.append((frac, f))
    return {"points": [_forecast_dict(f, pull) for f in _chart_points(fs, [f for _, f in marks] or fs[-1:])],
            "checkpoints": [{"fraction": frac, **_forecast_dict(f, pull)} for frac, f in marks],
            "why": None if fs else "No forecasts were recorded while the roast was in the oven."}


# ------------------------------------------------------------------ phases

def _phases(eng: CookEngine) -> list[dict[str, Any]]:
    """Time in each phase, in order. The last one of an unfinished cook has no end."""
    starts: list[tuple[Phase, datetime]] = []
    for e in eng.events:
        if not _is_marker(e) and (not starts or starts[-1][0] != e.phase):
            starts.append((e.phase, e.t))
    ends = [t for _, t in starts[1:]] + [None]
    return [{"phase": ph.value, "start": t, "end": end, "minutes": None if end is None else _minutes(end - t)}
            for (ph, t), end in zip(starts, ends) if ph != Phase.DONE]


def _pull_section(eng: CookEngine, t_in: datetime | None, pull: datetime | None) -> dict[str, Any]:
    plan = eng.plan
    target = planner.target_pull_time(plan)
    out: dict[str, Any] = {
        "t": pull, "target": target, "late_min": None if pull is None or target is None else _minutes(pull - target),
        "temp_target_f": plan.pull_temp_f, "reached": None, "reached_why": None, "why": None}
    if pull is None:
        out["why"] = "No pull was logged."
    # When every meat probe was at pull temperature: the coolest one decides, as in the engine. A probe
    # with nothing recent is left out, or one reading typed in hours ago would hold this back for good.
    latest: dict[str, Reading] = {}
    for r in eng.readings:
        if r.role != ProbeRole.MEAT or t_in is None or r.t < t_in or (pull is not None and r.t > pull):
            continue
        latest[r.probe_id] = r
        if min(x.temp_f for x in latest.values() if r.t - x.t <= STALE_AFTER) >= plan.pull_temp_f:
            out["reached"] = r.t
            break
    if out["reached"] is None:
        out["reached_why"] = (f"No meat reading had reached {plan.pull_temp_f:.0f} F by the pull." if latest and pull
                              else f"No meat reading reached {plan.pull_temp_f:.0f} F." if latest
                              else "No meat readings in the oven.")
    return out


# ------------------------------------------------------------------ temperatures

def _temps(eng: CookEngine, fs: list[Forecast], pull: datetime | None) -> dict[str, Any]:
    """What each meat probe read at the pull and at its highest in the rest.

    The rest ends at the sear, or at done without one, as in CookEngine._predict_post: what a probe
    reads in a sear, or on the counter afterwards, is not carryover.
    """
    safe_f = profiles.safe_temp_f(eng.roast.cut)
    out: dict[str, Any] = {"probes": [], "forecast_peak_f": fs[-1].peak_temp_f if fs and pull else None,
                           "safe_temp_f": safe_f, "reached_safe": None,
                           "safe_why": None, "safe_skipped_f": [], "why": None}
    if pull is None:
        out["why"] = "No pull was logged."
        return out
    end = eng.phase_start(Phase.SEAR) or eng.phase_start(Phase.DONE)
    trusted, moves = eng.probe_moves(end)   # without the readings of a probe that may have moved (#194)
    counted: set[int] = set()   # ids of the readings at the pull and in the rest
    in_rest: set[int] = set()
    early: list[list[Reading]] = []   # per line of hand checks not repeated in the rest: those shortly before the pull
    for pid in eng.meat_probe_ids():
        rs = [r for r in eng.readings if r.probe_id == pid]
        before = [r for r in rs if r.t <= pull]
        rest = [r for r in rs if r.t > pull and (end is None or r.t < end)]
        at_pull = before[-1] if before and pull - before[-1].t <= RECENT else None
        peak = max(rest, key=lambda r: r.temp_f) if rest else None
        why = None
        if peak is None:
            why = "No readings in the rest."
        elif at_pull is None:
            why = f"No reading in the {RECENT.seconds // 60} min before the pull."
        out["probes"].append({
            "probe_id": pid, "manual": all(r.source == "manual" for r in rs),
            "at_pull_f": at_pull and at_pull.temp_f, "peak_f": peak and peak.temp_f, "peak_t": peak and peak.t,
            "carryover_f": round(peak.temp_f - at_pull.temp_f, 1) if peak and at_pull else None,
            # the rest was cut short: the real peak may have been higher
            "still_rising": bool(peak and at_pull and end and peak.temp_f > at_pull.temp_f
                                 and end - peak.t <= STALE_AFTER),
            "why": why})
        counted |= {id(r) for r in (at_pull, *rest)}
        in_rest |= {id(r) for r in rest}
        # one at the pull itself counts, as it does on the live page
        if at_pull and at_pull.t < pull and not rest and out["probes"][-1]["manual"]:
            early.append([r for r in before if pull - r.t <= RECENT])
    if not out["probes"]:
        out["why"] = "No meat readings."
    if safe_f is not None:
        # A hand check need not be repeated in the rest if it was in line with a probe that did reach the safe
        # temperature there (#224). One that read lower may have found a colder spot, and a later check that was
        # in line does not undo that, so then the last one counts. A probe that jumped before it got there may be
        # in another spot than it was at the check, even if a hand check agreed with it since.
        # safe_peaks still counts one that disagreed with a probe that may have moved.
        jumps = eng.first_jumps(end)
        confirmed = {r.probe_id for r in trusted if id(r) in in_rest and r.temp_f >= safe_f
                     and not (r.probe_id in jumps and jumps[r.probe_id] <= r.t)}
        sure = [r for r in trusted if r.probe_id in confirmed]
        skipped = [cs[-1] for cs in early if cs[-1].temp_f < safe_f and all(_in_line(c, sure) for c in cs)]
        counted -= {id(c) for c in skipped}
        highest, doubt = safe_peaks([r for r in trusted if id(r) in counted], moves, safe_f)
        if doubt is not None:
            out["safe_why"] = (f"{doubt.probe_id} jumped {doubt.to_f - doubt.from_f:.0f} F at {doubt.t:%H:%M} and may have "
                               "moved. No other thermometer reading was entered to check it.")
        elif highest:
            out["reached_safe"] = min(highest.values()) >= safe_f
            if out["reached_safe"]:
                out["safe_skipped_f"] = [c.temp_f for c in skipped]
    return out


def _in_line(check: Reading, readings: list[Reading]) -> bool:
    """Did a hand check read no lower than one of these probes at that time?

    The probe's readings on both sides of the check are compared: one that was silent around it may have risen
    since its last reading. So is its warmest reading in the half hour before: one that slipped partly out for a
    few minutes reads low. No reading near then: not known, so no.
    """
    for pid in {r.probe_id for r in readings}:
        rs = [r for r in readings if r.probe_id == pid]
        sides = [*[r for r in rs if r.t <= check.t][-1:], *[r for r in rs if r.t >= check.t][:1]]
        same_spot = [r for r in rs if r.t <= check.t and check.t - r.t <= SAME_SPOT_FOR]
        if (min(abs(r.t - check.t) for r in sides) <= CHECK_FOR
                and check.temp_f >= max(r.temp_f for r in (*sides, *same_spot)) - AGREE_F):
            return True
    return False


# ------------------------------------------------------------------ oven

def _oven(eng: CookEngine, t_in: datetime | None, end: datetime | None, done: datetime | None) -> dict[str, Any]:
    plan = eng.plan
    out: dict[str, Any] = {"periods": [], "offset_f": None, "why": None,
                           "cold_start": plan.cold_start, "heatup_min": None, "heatup_setpoint_f": None,
                           "heatup_why": None, "sear_setpoint_f": None, "sear_highest_f": None}
    amb = [r for r in eng.readings if r.role == ProbeRole.AMBIENT]
    if t_in is None or end is None or end <= t_in:
        out["why"] = ("The roast was never marked in the oven." if t_in is None
                      else "Nothing was recorded after the roast went in." if done is None and _logged_pull(eng) is None
                      else "No time in the oven was recorded.")
        return out
    sched = eng.schedule(t_in)
    sps: list[tuple[datetime, float]] = []
    for t, sp in sched.setpoints:
        if t < end and (not sps or sps[-1][1] != sp):
            sps.append((t, sp))
    diffs: list[float] = []
    for i, (t, sp) in enumerate(sps):
        t_end = sps[i + 1][0] if i + 1 < len(sps) else end
        settled = t + (COLD_SETTLE if i == 0 and plan.cold_start else OVEN_SETTLE)
        vals = [r.temp_f for r in amb if settled <= r.t < t_end]
        diffs += [v - sp for v in vals]
        out["periods"].append({"start": t, "end": t_end, "setpoint_f": sp,
                               "read_f": round(median(vals), 1) if vals else None,
                               "why": None if vals else "No oven readings." if not amb
                               else "Changed before the oven settled." if t_end < settled
                               else "No oven readings once it settled."})
    if diffs:
        out["offset_f"] = round(median(diffs), 1)
    elif not amb:
        out["why"] = "No oven probe readings."

    if plan.cold_start:
        prev = None
        for r in amb:
            if r.t > end:
                break
            if r.t >= t_in and r.temp_f >= sched.setpoint_at(r.t) - OVEN_REACHED_F:
                # without a cooler reading just before, the oven got there at some earlier, unknown time
                if prev is None or r.t - prev.t > RECENT:
                    out["heatup_why"] = "No oven readings while it heated up."
                elif prev.t < t_in and prev.temp_f >= sched.setpoint_at(t_in) - OVEN_REACHED_F:
                    out["heatup_why"] = "The oven was already hot when the roast went in."
                else:
                    out["heatup_min"] = _minutes(r.t - t_in)
                    out["heatup_setpoint_f"] = sched.setpoint_at(r.t)
                break
            prev = r
        else:
            out["heatup_why"] = "The oven probe never read the set point." if amb else "No oven probe readings."

    hot = [e for e in eng.events if e.phase in (Phase.SEAR_PREHEAT, Phase.SEAR)]
    if hot:
        out["sear_setpoint_f"] = next((e.oven_setpoint_f for e in reversed(hot) if e.oven_setpoint_f is not None),
                                      plan.sear_oven_f)
        vals = [r.temp_f for r in amb if r.t >= hot[0].t and (done is None or r.t <= done)]
        out["sear_highest_f"] = max(vals) if vals else None
    return out


# ------------------------------------------------------------------ probes

def _gaps(eng: CookEngine, t_in: datetime | None, last_entry: datetime | None) -> list[dict[str, Any]]:
    """Silences longer than the dashboard's stale limit, from roast in until the probe was no longer
    needed: the sear for a meat probe, done for the oven probe. A cook never marked done ends at its
    last entry of any kind, typed-in readings and button presses included. Typed-in readings are not
    expected to be regular, so they get no gaps of their own."""
    if t_in is None:
        return []
    done = eng.phase_start(Phase.DONE)
    by: dict[str, list[Reading]] = {}
    for r in eng.readings:
        if r.source != "manual":
            by.setdefault(r.probe_id, []).append(r)
    out = []
    for pid, rs in by.items():
        end = done or last_entry or t_in
        if rs[0].role == ProbeRole.MEAT:
            end = eng.phase_start(Phase.SEAR) or end
        ts = [t_in] + [r.t for r in rs if t_in < r.t < end] + [end]
        # a reading from just before roast in means the probe was there when it went in
        ts[0] = max([r.t for r in rs if r.t <= t_in], default=t_in)
        out += [{"probe_id": pid, "start": max(a, t_in), "end": b, "minutes": _minutes(b - max(a, t_in))}
                for a, b in zip(ts, ts[1:]) if b - max(a, t_in) > STALE_AFTER]
    return sorted(out, key=lambda g: g["start"])


# ------------------------------------------------------------------ whole cook

def cook_label(cook_id: str) -> str | None:
    """The label typed at setup. Only its slug is saved, as part of the cook id."""
    m = re.fullmatch(r"\d{8}-\d{4}-(.+)", cook_id)
    return None if not m or re.fullmatch(r"\d+", m[1]) else m[1].replace("-", " ")


def _created(cook_id: str) -> datetime | None:
    """When the cook was set up, from its id. The id holds the wall clock time of the machine that set
    it up but not its time zone, so it is returned as that clock time in UTC, the same on any server;
    the page shows it in UTC, which gives back the clock time in the id."""
    try:
        return datetime.strptime(cook_id[:13], "%Y%m%d-%H%M").replace(tzinfo=UTC)
    except (ValueError, OSError, OverflowError):
        return None


def _predictions(store: CookStore, cid: str) -> tuple[list[Any], list[str]]:
    """(records, problems). A log that can't be read costs the forecasts, not the whole debrief."""
    try:
        return store.load_predictions(cid), []
    except (OSError, ValueError):
        return [], ["The forecast log (predictions.jsonl) could not be read."]


def _logged_pull(eng: CookEngine) -> datetime | None:
    """As in the engine: a cook that went straight to the sear preheat was pulled then."""
    return eng.phase_start(Phase.REST) or eng.phase_start(Phase.SEAR_PREHEAT)


def _cook_forecasts(eng: CookEngine, records: list[Any], last_entry: datetime | None) -> list[Forecast]:
    if eng.t_in is None:
        return []
    # Opening an abandoned cook again, even days later, logs more low-roast forecasts. Stop at its data.
    end = _logged_pull(eng) or eng.phase_start(Phase.DONE) or max(last_entry or eng.t_in, eng.t_in) + OPEN_COOK_TAIL
    return _forecasts(records, eng.t_in, end)


def _summary(cid: str, eng: CookEngine) -> dict[str, Any]:
    return {"id": cid, "label": cook_label(cid), "created": _created(cid), "start": eng.t_in,
            "cut_name": profiles.cut_name(eng.roast.cut), "weight_lb": eng.roast.weight_lb,
            "finished": eng.phase_start(Phase.DONE) is not None,
            "phase": (eng.phase_at(eng.events[-1].t) if eng.events else Phase.SETUP).value}


def debrief(store: CookStore, cid: str) -> dict[str, Any]:
    eng = store.load_engine(cid)
    eng.plan.dinner_time = _aware(eng.plan.dinner_time)
    records, problems = _predictions(store, cid)
    t_in, pull, done = eng.t_in, _logged_pull(eng), eng.phase_start(Phase.DONE)
    last_entry = max([r.t for r in eng.readings[-1:]] + [e.t for e in eng.events[-1:]], default=None)
    fs = _cook_forecasts(eng, records, last_entry)
    if pull is not None and t_in is not None and pull <= t_in:
        fs = []
    sear, dinner = eng.phase_start(Phase.SEAR), eng.plan.dinner_time
    rest_end = sear or done
    return {
        **_summary(cid, eng),
        "profile": profiles.display_info(eng.roast, eng.plan), "roast": asdict(eng.roast), "plan": plan_to_dict(eng.plan),
        "accuracy": _accuracy(fs, t_in, pull),
        "forecast": _forecast_section(fs, t_in, pull),
        "pull": _pull_section(eng, t_in, pull),
        "dinner": {"t": done, "target": dinner,
                   "late_min": None if done is None or dinner is None else _minutes(done - dinner),
                   "why": "The cook was never marked done." if done is None else
                   "No dinner time was set." if dinner is None else None},
        "phases": _phases(eng),
        "rest": {"minutes": None if pull is None or rest_end is None or rest_end < pull else _minutes(rest_end - pull),
                 "planned_min": eng.plan.rest_min},
        "temps": _temps(eng, fs, pull),
        "oven": _oven(eng, t_in, pull or done or last_entry, done),
        "gaps": _gaps(eng, t_in, last_entry),
        "stale_after_min": _minutes(STALE_AFTER),
        "radio_probes": len({r.probe_id for r in eng.readings if r.source != "manual"}),
        "manual_readings": sum(r.source == "manual" for r in eng.readings),
        "door_openings": sum(_is_door(e) for e in eng.events),
        "notes": read_notes(store.path(cid)),
        "alerts": notices.read_cook(store.path(cid)),
        "problems": problems,
    }


def _list_entry(store: CookStore, cid: str) -> dict[str, Any]:
    # no readings: they are by far the longest file and nothing in the list needs them
    d = store.path(cid)
    eng = CookEngine(roast_from_dict(json.loads((d / "roast.json").read_text(encoding="utf-8"))),
                     plan_from_dict(json.loads((d / "plan.json").read_text(encoding="utf-8"))))
    for x in store._read_jsonl(d / "events.jsonl"):
        eng.add_event(event_from_dict(x))
    pull = _logged_pull(eng)
    fs = _cook_forecasts(eng, _predictions(store, cid)[0], None) if eng.t_in and pull else []
    return {**_summary(cid, eng), "error_min": _accuracy(fs, eng.t_in, pull)["error_min"], "problem": None}


# The list reads every cook's forecasts, which takes time that grows with the number and length of cooks (#138).
# An entry is rebuilt only when one of the files it is built from has changed (modification time or size).
_LIST_FILES = ("roast.json", "plan.json", "events.jsonl", "predictions.jsonl")
_list_cache: dict[tuple[str, str], tuple[tuple[Any, ...], dict[str, Any]]] = {}
_list_lock = threading.Lock()


def _list_key(folder: Path) -> tuple[Any, ...]:
    key: list[Any] = []
    for name in _LIST_FILES:
        try:
            st = (folder / name).stat()
            key.append((st.st_mtime_ns, st.st_size))
        except OSError:
            key.append(None)
    return tuple(key)


def list_cooks(store: CookStore) -> list[dict[str, Any]]:
    """One entry per cook, newest first. A cook that can't be read is listed with a `problem`."""
    out = []
    root = str(store.root.resolve())
    ids = store.list_cooks()
    with _list_lock:
        for gone in [k for k in _list_cache if k[0] == root and k[1] not in ids]:
            del _list_cache[gone]
    for cid in ids:
        try:
            key = _list_key(store.path(cid))
            with _list_lock:
                hit = _list_cache.get((root, cid))
            if hit is not None and hit[0] == key:
                out.append(dict(hit[1]))
                continue
            entry = _list_entry(store, cid)
            with _list_lock:
                _list_cache[(root, cid)] = (key, entry)
            out.append(dict(entry))
        except Exception as e:  # whatever is wrong with one folder, the others must still show
            out.append({"id": cid, "label": cook_label(cid), "created": _created(cid), "start": None, "cut_name": None,
                        "weight_lb": None, "finished": False, "phase": None, "error_min": None,
                        "problem": f"This cook's files could not be read ({type(e).__name__})."})

    def when(c: dict[str, Any]) -> tuple[float, str]:
        t = c["start"] or c["created"]
        return (t.timestamp() if t else 0.0, c["id"])
    return sorted(out, key=when, reverse=True)


# ------------------------------------------------------------------ notes

def read_notes(folder: Path) -> str:
    try:
        return (folder / NOTES_FILE).read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return ""


def write_notes(folder: Path, text: Any) -> str:
    """Save the cook's notes and return them as saved. Written to a temporary file that then takes the
    old one's place, so a crash never leaves half a note. ValueError if the text can't be saved."""
    if not isinstance(text, str):
        raise ValueError("notes must be text")
    text = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if len(text) > NOTES_MAX:
        raise ValueError(f"notes can be at most {NOTES_MAX:,} characters (this is {len(text):,})")
    try:
        raw = text.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("notes contain characters that can't be saved") from None
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".notes-", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, folder / NOTES_FILE)
    except OSError:
        Path(tmp).unlink(missing_ok=True)
        raise
    return text
