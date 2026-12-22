"""Cook alerts: which moments in a cook deserve a sound on every screen (#51).

Pure functions, so they are easy to test. The session calls `pull_alerts` after each
prediction and raises a notice for each alert it returns; the pages play a sound for
notices of level "warn" (once) and "alarm" (until silenced).

Probe and radio problems are already raised as notices by the session's radio watchdog;
this module covers the pull.
"""
from __future__ import annotations

from datetime import datetime

from .models import Phase, Prediction
from .spikes import ProbeMove

PULL_WARN_MIN = (15, 5)  # minutes before the forecast pull
REARM_MIN = 10           # a warning fires again if the forecast moves this far past its threshold


def _hm(t: datetime) -> str:
    return t.strftime("%I:%M %p").lstrip("0")


def pull_alerts(p: Prediction, phase: Phase, fired: set[str]) -> list[tuple[str, str]]:
    """(level, text) for each pull alert that is due now. Updates ``fired`` in place.

    Only during the low roast. Each alert fires once; the alarm is re-armed whenever PULL NOW goes
    away, and a warning is re-armed if the forecast later slips well past its threshold, so a stalled
    roast warns again when it gets close.
    """
    if phase != Phase.LOW_ROAST:
        return []
    out: list[tuple[str, str]] = []
    pull_now = next((n for n in p.notes if n.startswith("PULL NOW")), None)
    if pull_now is not None:
        if "pull-now" not in fired:
            fired.add("pull-now")
            fired.update(f"pull-{m}" for m in PULL_WARN_MIN)  # nothing left to warn about
            why = pull_now.removeprefix("PULL NOW: ").rstrip(".")
            # a probe that may have moved: its note already says what to check, and to do it before pulling
            out.append(("alarm", f"Time to pull? The {why}." if "may have moved" in why else
                        f"Pull the roast now. The {why}. Check it with a thermometer you trust."))
        return out
    # PULL NOW went away (a probe that touched the pull temp and fell back, or a cooler probe that
    # was silent and is heard again): the alarm is armed again, so if it returns it sounds again.
    fired.discard("pull-now")
    if p.pull_time is None:
        return out
    left = (p.pull_time - p.computed_at).total_seconds() / 60
    for m in sorted(PULL_WARN_MIN, reverse=True):
        key = f"pull-{m}"
        if left > m + REARM_MIN:
            fired.discard(key)
        elif left <= m and key not in fired:
            fired.update(f"pull-{x}" for x in PULL_WARN_MIN if x >= m)  # don't play the 15 after the 5
            out = [("warn", f"About {max(1, round(left))} min to the pull (forecast {_hm(p.pull_time)}). "
                            "Get ready to take the roast out.")]
    return out


def moved_alerts(moves: dict[str, ProbeMove], fired: set[str]) -> list[tuple[str, str]]:
    """A warning, once per jump, for each meat probe that may have moved. Updates ``fired`` in place."""
    out = []
    for m in moves.values():
        key = f"moved-{m.probe_id}-{m.t.isoformat()}"
        if key not in fired:
            fired.add(key)
            out.append(("warn", f"{m.probe_id} jumped from {m.from_f:.0f} to {m.to_f:.0f} F in {max(1, round(m.minutes))} min, "
                                "faster than meat heats. It may have moved: check that its tip is still in the middle, "
                                "check the middle with another thermometer, and enter that reading."))
    return out
