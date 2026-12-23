"""Cook alerts: which moments in a cook deserve a sound on every screen (#51).

Pure functions, so they are easy to test. The session raises a notice for each alert they
return; the pages play a sound for notices of level "warn" (once) and "alarm" (until silenced).

* `pull_alerts`: the low roast, after each prediction.
* `step_alerts`: the rest, the sear preheat and the sear. They go by the clock, the marked phases and
  the oven probe, not by a forecast, so they can be checked every moment: a sear is only a few minutes.

Probe and radio problems are already raised as notices by the session's radio watchdog.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from .models import Phase, Prediction, ProbeRole
from .oven import CHECK_STALE_DEFAULT_MIN, CHECK_STALE_MIN
from .planner import has_sear
from .profiles import safe_spot, safe_temp_f
from .spikes import ProbeMove

if TYPE_CHECKING:
    from .engine import CookEngine

PULL_WARN_MIN = (15, 5)  # minutes before the forecast pull
REARM_MIN = 10           # a warning fires again if the forecast moves this far past its threshold
PREHEAT_GRACE_MIN = 2    # after the pull, before saying the preheat is not marked: time to put the roast down
SEAR_OVEN_BAND_F = 15    # as the engine: this close below the sear temperature counts as there
OVEN_SEEN_MIN = 10       # reached within this long still counts: the thermostat cycles, and doors get opened
OVEN_LATE_MIN = 5        # rest and planned preheat both over for this long, and the oven probe still reads low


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


@dataclass(frozen=True)
class Kitchen:
    """What a cook's step alerts need to know about the other active cooks. The server fills it in."""
    roast: str = ""                  # which roast this is ("2.4 lb roast"), when another cook has the same name
    roasting: tuple[str, ...] = ()   # other cooks still in the low roast, maybe in this oven


def _oven(eng: CookEngine, since: datetime, target_f: float, now: datetime) -> tuple[str, float | None]:
    """("hot" | "low" | "unknown", last reading) of the oven probe against the sear temperature, from readings
    since `since`. "unknown" is no reading, or none lately."""
    last, reached = None, False
    since = max(since, now - timedelta(minutes=OVEN_SEEN_MIN))
    for r in reversed(eng.readings):   # sorted by time
        if r.t < since:
            break
        if r.role != ProbeRole.AMBIENT or r.t > now:
            continue
        if last is None:
            last = r
        reached = reached or r.temp_f >= target_f - SEAR_OVEN_BAND_F
    if last is None or now - last.t > timedelta(minutes=CHECK_STALE_MIN.get(last.source, CHECK_STALE_DEFAULT_MIN)):
        return "unknown", None
    return ("hot" if reached else "low"), last.temp_f


def step_alerts(eng: CookEngine, now: datetime, fired: dict[str, datetime],
                kitchen: Kitchen = Kitchen()) -> list[tuple[str, str]]:
    """(level, text) for each alert due now after the pull. ``fired`` (alert -> when it was raised) is updated in place.

    Each alert has a due time worked out from the marked phases and the plan. It is raised once for that due
    time, and again only if a change (an undo and a new mark, a corrected time, a longer rest) moves the due
    time to after it was last raised. So a correction into the past does not repeat it.
    """
    plan, phase = eng.plan, eng.phase_at(now)
    if phase not in (Phase.REST, Phase.SEAR_PREHEAT, Phase.SEAR):
        return []

    def raise_(key: str, level: str, due: datetime, text: str, again_after: datetime | None = None) -> list[tuple[str, str]]:
        last = fired.get(key)
        if now < due or (last is not None and last >= (again_after or due)):
            return []
        fired[key] = now
        return [(level, f"{kitchen.roast}: {text}" if kitchen.roast else text)]

    safe = safe_temp_f(eng.roast.cut)
    check = "" if safe is None else f" Before carving, check that {safe_spot(eng.roast.cut)} reads {safe:.0f} F."

    if phase == Phase.SEAR:
        out_at = eng.phase_start(Phase.SEAR) + timedelta(minutes=plan.sear_min)
        return raise_("sear-out", "alarm", out_at, f"Sear time is up: take the roast out now. The planned {plan.sear_min:g} min "
                                                   f"ended at {_hm(out_at)}.{check}")

    pre = eng.phase_start(Phase.SEAR_PREHEAT)
    pull = eng.phase_start(Phase.REST) or pre
    rest_end = pull + timedelta(minutes=plan.rest_min)
    if not has_sear(plan):
        return raise_("rest-over", "warn", rest_end, f"The rest is over: the planned {plan.rest_min:g} min ended at "
                                                     f"{_hm(rest_end)}.{check or ' Carve when you are ready.'}")

    target = next((e.oven_setpoint_f for e in reversed(eng.events) if e.phase == Phase.SEAR_PREHEAT and e.t <= now
                   and e.oven_setpoint_f is not None), plan.sear_oven_f)
    oven, oven_f = _oven(eng, pre or pull, target, now)
    sear_now = f"Roast in for the sear now, for about {plan.sear_min:g} min."
    then = "Take the meat probe out first, then mark the sear."
    if oven == "hot":
        return raise_("sear-in", "alarm", rest_end, f"{sear_now} The rest is over and the oven is hot. {then}")
    if pre is None:
        reads = "" if oven_f is None else f" The oven probe reads {oven_f:.0f} F."
        others = "" if not kitchen.roasting else (f" {' and '.join(kitchen.roasting)} may still be in the low roast: "
                                                  "don't turn up an oven that has another roast in it.")
        first = pull + timedelta(minutes=PREHEAT_GRACE_MIN)
        if now >= max(rest_end, first):
            return raise_("preheat-missed", "alarm", max(rest_end, first),
                          f"The rest is over, but the sear preheat was never marked.{reads} If the oven is at {target:.0f} F, "
                          f"the roast can go in for the sear now. If not, heat it now and mark the preheat.{others}")
        return raise_("preheat", "warn", max(rest_end - timedelta(minutes=plan.sear_preheat_min), first),
                      f"Start the sear preheat: heat the oven to {target:.0f} F and mark the preheat. It takes about "
                      f"{plan.sear_preheat_min:g} min, and the rest ends at {_hm(rest_end)}.{others}")
    heated = max(rest_end, pre + timedelta(minutes=plan.sear_preheat_min))
    if oven == "unknown":
        return raise_("sear-in", "alarm", heated, f"{sear_now} The rest and the planned preheat are over. There is no recent "
                                                  f"oven probe reading, so first check that the oven is at {target:.0f} F. {then}",
                      again_after=max(rest_end, pre))
    if "sear-in" in fired and fired["sear-in"] >= rest_end:
        return []   # already told to sear; the probe came back, or the oven has cooled since
    return raise_("oven-late", "alarm", heated + timedelta(minutes=OVEN_LATE_MIN),
                  f"The rest and the planned preheat are over, but the oven probe reads only {oven_f:.0f} F of {target:.0f} F. "
                  "Check the oven. Sear now if it is as hot as it gets, or wait for the alarm at sear temperature.")
