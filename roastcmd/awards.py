"""Ranks and trophies for finished cooks (#35). Nothing here is stored: it is worked out from the cook folders.

The rules, and why:

* A cook **counts** only if it is finished, real (not simulated, not imported from another kitchen), at least
  30 minutes from roast in to pull, and, for a cut with a safe temperature, the safe check passed on every meat
  probe used. A hand check more than 10 minutes before the pull, not repeated in the rest, is not one of those
  probes; a later one can still count against the cook. A cook whose safe check is in doubt earns nothing, not
  even a count.
* A **full-method** cook is a counted cook that also pulled at the pull temperature (not before it, and not
  more than 15 minutes after it), held the whole rest, and used a pull temperature the profile offers (or one
  worked out from a serving temperature). The rest it must hold is the larger of the cook's own plan and the
  profile's, at least 3 minutes for pork, and at most 2 hours. Accuracy and discipline trophies need one, so
  pulling early, cutting the rest short or lowering the pull temperature can never earn anything.
* Rewards are about accuracy and completion, never speed, a longer or lower-oven cook, or a streak of days.
  The one exception is the hidden Long Weekend Campaign, for three days in a row.
  Early and late count the same for a forecast. A trophy compares you with your own past, never another kitchen.
* Four kinds: **permanent** trophies (levels, kept once earned; a few are hidden until earned), **recurring**
  awards (each calendar month, quarter or year, nothing lost by missing one), **seasonal** editions (a holiday,
  earned once a year) and **limited** editions (open between two dates, then closed for good).

`evaluate` is a pure function of the per-cook facts; `facts_for` is the only place that reads a cook folder.
"""
from __future__ import annotations

import json
import math
import threading
from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from . import archive, debrief, profiles
from .store import CookStore, _write_whole

RULES_VERSION = 6
MIN_PULL_MIN = 30.0        # roast in to pull: shorter is a test click, not a cook
FORECAST_WITHIN_MIN = 10.0
PROMPT_PULL_MIN = 5.0
MAX_WINDOW_MIN = 60.0      # an 80% window wider than this earns nothing: a vague forecast is not an accurate one
REST_SLACK_MIN = 2.0       # button timing
NOTE_MIN_CHARS = 10
HEAVY_LB = 10.0
RETURN_GAP_DAYS = 60
LATE_PULL_MIN = 15.0       # left in longer than this after the pull temperature was reached is not the method
REST_CAP_MIN = 120.0       # the rest asked for is never more than this
PORK_MIN_REST_MIN = 3.0    # the USDA rest for pork
HOLIDAY_DAY_STARTS = 3     # hour: a dinner done before it counts as the day before for a holiday
BEST_AFTER = 5             # a personal best needs this many earlier scored cooks to beat

# Looks the Record unlocks (#258): (theme id as in tokens.json, name, rank that unlocks it). Night, Day and High contrast are
# never here: readability is not a reward. A look changes the palette only. Once earned it is saved by the live server, in UNLOCKS_FILE
# next to the cook folders, so it stays unlocked if a cook is later removed or cannot be read.
UNLOCKS_FILE = "unlocks.json"
_UNLOCKS_LOCK = threading.Lock()   # two first-time requests must not share one temporary file
THEME_UNLOCKS = (("mission", "Mission Ops", "senior-cook"),)

# (id, name, cooks needed, kind of mark, how many marks). Bars for the first four, diamonds for the last three.
RANKS = (
    ("cadet", "Cadet", 0, "bars", 1),
    ("cook", "Cook", 3, "bars", 2),
    ("senior-cook", "Senior Cook", 8, "bars", 3),
    ("roast-officer", "Roast Officer", 15, "bars", 4),
    ("lieutenant", "Lieutenant", 25, "diamonds", 1),
    ("commander", "Commander", 40, "diamonds", 2),
    ("fleet-commander", "Fleet Commander", 60, "diamonds", 3),
)

Facts = dict[str, Any]


@dataclass(frozen=True)
class Trophy:
    id: str
    name: str
    group: str                       # service | accuracy | completion | craft | discipline
    rule: str                        # plain words, shown on the page
    levels: tuple[int, ...]          # units needed for level 1, 2, ...
    # counted cooks, oldest first -> one cook id per unit reached (so level n is dated by the cook that made unit levels[n-1])
    units: Callable[[list[Facts]], list[str]]
    unit: str = "cooks"
    provisional: bool = False        # its cut's profile is still experimental
    hidden: bool = False             # name and rule are held back until earned


@dataclass(frozen=True)
class Recurring:
    id: str
    name: str
    period: str                      # month | quarter | year
    rule: str
    reached: Callable[[list[Facts]], int]   # the period's cooks so far, oldest first -> level reached (0 = not yet)
    top: int = 1
    need_text: Callable[[list[Facts]], str] = field(default=lambda cooks: "")
    group: str = "service"


@dataclass(frozen=True)
class Seasonal:
    """A holiday edition: earned by a counted cook finished inside that year's dates. One per year, kept."""
    id: str
    name: str
    rule: str
    when: str                        # plain words for the date
    window: Callable[[int], tuple[date, date]]


@dataclass(frozen=True)
class Limited:
    """Open between two dates, then closed for good. Missing it is never shown as a loss."""
    id: str
    name: str
    rule: str
    opens: date
    closes: date


def per_cook(test: Callable[[Facts], bool]) -> Callable[[list[Facts]], list[str]]:
    return lambda cooks: [f["id"] for f in cooks if test(f)]


def _full(f: Facts) -> bool:
    return f["full_method"]


def _abs_le(key: str, limit: float) -> Callable[[Facts], bool]:
    return lambda f: _full(f) and f[key] is not None and abs(f[key]) <= limit


def _months(cooks: list[Facts]) -> list[str]:
    seen: set[str] = set()
    out = []
    for f in cooks:
        if f["done_on"][:7] not in seen:
            seen.add(f["done_on"][:7])
            out.append(f["id"])
    return out


def _returns(cooks: list[Facts]) -> list[str]:
    out = []
    for prev, f in zip(cooks, cooks[1:]):
        if (date.fromisoformat(f["done_on"]) - date.fromisoformat(prev["done_on"])).days >= RETURN_GAP_DAYS:
            out.append(f["id"])
    return out


def _personal_bests(cooks: list[Facts]) -> list[str]:
    """A full-method cook whose forecast error beat every earlier one, once there are enough earlier ones to beat."""
    out, errs = [], []
    for f in cooks:
        if not _full(f) or f["error_min"] is None:
            continue
        e = abs(f["error_min"])
        if len(errs) >= BEST_AFTER and e < min(errs):
            out.append(f["id"])
        errs.append(e)
    return out


def _best_run(cooks: list[Facts]) -> list[str]:
    """The longest run of full-method cooks in a row, each forecast within 10 minutes. A full-method cook outside
    10 minutes ends a run; a cook that was not full method does not count either way. The best run is kept."""
    best: list[str] = []
    run: list[str] = []
    for f in cooks:
        if not _full(f) or f["error_min"] is None:
            continue
        if abs(f["error_min"]) <= FORECAST_WITHIN_MIN:
            run.append(f["id"])
            if len(run) > len(best):
                best = list(run)
        else:
            run = []
    return best


def _week(day: date) -> date:
    return day - timedelta(days=day.weekday())          # the Monday of the week the dinner was finished


def _quarter(week: date) -> tuple[int, int]:
    return week.year, (week.month - 1) // 3


def _weekly_runs(cooks: list[Facts]) -> tuple[list[list[str]], dict[tuple[int, int], int]]:
    """Runs of weeks, Monday to Sunday, with at least one counted cook each, as the id of the first cook in each week.
    A dinner finished before 3 am belongs to the evening before, as it does for a holiday. One missing week in a calendar
    quarter is forgiven by itself: it does not break the run and does not count as a week. A missed week belongs to the
    quarter its Monday is in. Two missing weeks in a row end the run. A second missing week in the same quarter also ends
    it, and the next run restarts just after the first one, so an extra earlier cook can never shorten what came after.
    Nothing is bought or asked for. Also returns the quarters used in the last run, each with where its skip falls."""
    first: dict[date, str] = {}
    for f in cooks:
        first.setdefault(_week(_holiday_day(f)), f["id"])
    runs: list[list[str]] = []
    run: list[str] = []
    skipped: dict[tuple[int, int], int] = {}       # quarter -> how many weeks of the run came before its forgiven skip
    prev: date | None = None
    for w in sorted(first):
        if prev is not None:
            gap = (w - prev).days // 7 - 1
            q = _quarter(prev + timedelta(days=7))
            if gap == 1:
                if q in skipped:
                    runs.append(run)
                    run = run[skipped[q]:]
                    skipped = {}
                skipped[q] = len(run)
            elif gap > 0:
                runs.append(run)
                run, skipped = [], {}
        run.append(first[w])
        prev = w
    if run:
        runs.append(run)
    return runs, skipped


def _weekly_streak(cooks: list[Facts]) -> list[str]:
    """The longest run of weeks (the earliest when two tie). The best run is kept, like Steady Hand."""
    best: list[str] = []
    for r in _weekly_runs(cooks)[0]:
        if len(r) > len(best):
            best = r
    return best


def streak_now(cooks: list[Facts], today: date) -> int:
    """Weeks in the run that is still going. The run shows while its last week is this week or the one before, and also
    while the only full week missed since can still be forgiven (this week is the second one after the last cook). When that
    missed week's quarter already used its skip, the count starts just after that skip, as the next cook will. 0 when there is none; the page then shows only the best, with no warning
    that anything ended."""
    runs, skipped = _weekly_runs(cooks)
    if not runs or not runs[-1]:
        return 0
    last = max(_week(_holiday_day(f)) for f in cooks)
    away = (_week(today) - last).days // 7
    if away <= 1:
        return len(runs[-1])
    if away == 2:
        q = _quarter(last + timedelta(days=7))
        # that quarter's skip is already used: this week's cook would restart the run just after it, so count from there
        return len(runs[-1]) - skipped.get(q, 0)
    return 0


WHOLE_HOG_LB = 50.0
HEAVY_ORDNANCE_LB = 20.0
LIGHT_DUTY_LB = 2.0
BULLSEYE_MIN = 2.0


def _on(f: Facts, test: Callable[[date], bool]) -> bool:
    return test(date.fromisoformat(f["done_on"]))


def _long_weekend(cooks: list[Facts]) -> list[str]:
    """Counted cooks on three days in a row: one unit for each run, the first cook of its third day."""
    first: dict[date, str] = {}
    for f in cooks:
        first.setdefault(date.fromisoformat(f["done_on"]), f["id"])
    out, run, prev = [], 0, None
    for d in sorted(first):
        run = run + 1 if prev is not None and (d - prev).days == 1 else 1
        if run == 3:
            out.append(first[d])
        prev = d
    return out


def _second_helping(cooks: list[Facts]) -> list[str]:
    """The same cut cooked on two different days of one week (Monday to Sunday): one unit for each cut and week, at the cook
    that adds the second day. Two roasts of one cut in the oven on the same day do not count; Dual Operations covers that."""
    days: dict[tuple[date, str], set[date]] = {}
    out = []
    for f in cooks:
        day = _holiday_day(f)
        seen = days.setdefault((_week(day), f["cut"] or ""), set())
        if day not in seen and len(seen) == 1:
            out.append(f["id"])
        seen.add(day)
    return out


def _out_of_oven(f: Facts):
    """When the roast came out: the pull, else the end of the cook."""
    return f.get("pull") or f["done"]


def _overlaps(cooks: list[Facts]) -> list[str]:
    """A cook whose roast went in while an earlier counted cook's was still in the oven (before its pull)."""
    out, latest_out = [], None
    for f in cooks:
        if latest_out is not None and f["start"] is not None and f["start"] < latest_out:
            out.append(f["id"])
        t = _out_of_oven(f)
        if t is not None and (latest_out is None or t > latest_out):
            latest_out = t
    return out


CUTS = (("prime_rib", "Prime Rib", False), ("chicken", "Whole Chicken", True), ("top_loin", "Top Loin", True),
        ("pork_rib_roast", "Pork Rib Roast", True), ("pork_loin", "Pork Loin", True), ("tri_tip", "Tri-Tip", True))


def _full_muster(cooks: list[Facts]) -> list[str]:
    first: dict[str, int] = {}
    for i, f in enumerate(cooks):
        if _full(f) and f["cut"] in {c for c, _, _ in CUTS}:
            first.setdefault(f["cut"], i)
    return [cooks[max(first.values())]["id"]] if len(first) == len(CUTS) else []


def _campaign(cut: str, name: str, provisional: bool) -> Trophy:
    return Trophy(f"campaign-{cut.replace('_', '-')}", f"{name} Campaign Medal", "craft", f"Full-method {name.lower()} cooks.",
                  (1, 3, 6), per_cook(lambda f: _full(f) and f["cut"] == cut), provisional=provisional)


TROPHIES: tuple[Trophy, ...] = (
    # service: showing up (counts only; nothing about how the cook went)
    Trophy("first-service", "First Service", "service", "Finish your first counted cook.", (1,), per_cook(lambda f: True)),
    Trophy("service-medal", "Service Medal", "service", "Counted cooks: 5, 10, 25, 50.", (5, 10, 25, 50), per_cook(lambda f: True)),
    Trophy("months-aboard", "Months Aboard", "service", "Counted cooks in 3, 6 and 12 different calendar months. They need not be in a row.",
           (3, 6, 12), _months, unit="months"),
    Trophy("weekly-streak", "Weekly Streak", "service",
           "Counted cooks in weeks in a row (Monday to Sunday): 2, 4, 8, 12, 26 and 52. One skipped week in each quarter is "
           "forgiven by itself, and your best run is kept.", (2, 4, 8, 12, 26, 52), _weekly_streak, unit="weeks"),
    Trophy("back-at-the-grill", "Back at the Grill", "service",
           "A counted cook after 60 days or more away. Welcome back; nothing is lost by a break.", (1, 3), _returns, unit="returns"),
    # accuracy: the forecast and the pull agree (full method)
    Trophy("forecast-commendation", "Forecast Accuracy Commendation", "accuracy",
           "The forecast at the halfway point was within 10 minutes of the real pull.", (1, 5, 15),
           per_cook(_abs_le("error_min", FORECAST_WITHIN_MIN))),
    Trophy("inside-the-window", "Inside the Window", "accuracy",
           "The real pull fell inside the forecast's 80% window, and that window was 60 minutes or narrower.", (1, 5, 15),
           per_cook(lambda f: _full(f) and f["in_window"] is True and f["window_min"] is not None and f["window_min"] <= MAX_WINDOW_MIN)),
    Trophy("prompt-pull", "Prompt Pull", "accuracy",
           "Pulled within 5 minutes after the coolest probe reached the pull temperature, never before it.", (1, 5, 15),
           per_cook(lambda f: _full(f) and f["pull_after_reached_min"] is not None and 0 <= f["pull_after_reached_min"] <= PROMPT_PULL_MIN)),
    Trophy("early-call", "Early Call", "accuracy", "The forecast a quarter of the way through was within 15 minutes of the real pull.",
           (1, 5), per_cook(_abs_le("cp25_err", 15.0))),
    Trophy("final-call", "Final Call", "accuracy", "The forecast three quarters of the way through was within 5 minutes of the real pull.",
           (1, 5), per_cook(_abs_le("cp75_err", 5.0))),
    Trophy("clean-sweep", "Clean Sweep", "accuracy",
           "The forecast was within 10 minutes at the quarter, halfway and three-quarter marks of one cook.", (1, 5),
           per_cook(lambda f: all(_abs_le(k, 10.0)(f) for k in ("cp25_err", "error_min", "cp75_err")))),
    Trophy("punctuality", "Punctuality Commendation", "accuracy", "Dinner was done within 10 minutes either side of the time you set.",
           (1, 5, 15), per_cook(_abs_le("dinner_late_min", 10.0))),
    Trophy("personal-best", "Personal Best", "accuracy",
           "A forecast closer to the pull than any of your earlier cooks (after your first five scored cooks).", (1, 3, 5),
           _personal_bests, unit="personal bests"),
    Trophy("steady-hand", "Steady Hand", "accuracy", "Cooks in a row with the forecast within 10 minutes. Your best run is kept.",
           (3, 5, 10), _best_run, unit="in a row"),
    Trophy("on-the-minute", "On the Minute", "accuracy", "The forecast at halfway was within 2 minutes of the real pull.", (1, 3),
           per_cook(_abs_le("error_min", 2.0)), hidden=True),
    # completion: keeping the record
    Trophy("full-record", "Complete Record", "completion",
           "A counted cook with a forecast score, every probe's pull and rest temperature, and an oven section.", (1, 10),
           per_cook(lambda f: f["complete_record"])),
    Trophy("field-notes", "Field Notes", "completion", "Wrote a note of at least 10 characters on a counted cook.", (1, 5, 15),
           per_cook(lambda f: f["notes_len"] >= NOTE_MIN_CHARS)),
    Trophy("second-opinion", "Second Opinion", "completion", "A complete record with two or more meat probes.", (1, 10),
           per_cook(lambda f: f["complete_record"] and f["n_probes"] >= 2)),
    # craft: cuts and methods
    *(_campaign(c, n, p) for c, n, p in CUTS),
    Trophy("cold-start", "Cold Start Method", "craft", "A full-method cook with the oven started with the roast in.", (1, 5),
           per_cook(lambda f: _full(f) and f["cold_start"])),
    Trophy("preheated", "Preheated Oven Method", "craft", "A full-method cook into a preheated oven.", (1, 5),
           per_cook(lambda f: _full(f) and not f["cold_start"])),
    Trophy("heavy-lift", "Heavy Lift", "craft", "A full-method roast of 10 lb or more.", (1, 5),
           per_cook(lambda f: _full(f) and (f["weight_lb"] or 0) >= HEAVY_LB)),
    Trophy("dual-operations", "Dual Operations", "craft", "A counted cook that overlapped another counted cook in the oven.",
           (1, 5), _overlaps, unit="overlaps"),
    # hidden: the name and rule stay blank until earned. None needs new data, and none rewards speed or a lower pull.
    Trophy("operation-whole-hog", "Operation Whole Hog", "craft", "A counted cook of 50 lb or more.", (1,),
           per_cook(lambda f: (f["weight_lb"] or 0) >= WHOLE_HOG_LB), hidden=True),
    Trophy("heavy-ordnance", "Heavy Ordnance", "craft", "A full-method cook of 20 lb or more.", (1,),
           per_cook(lambda f: _full(f) and (f["weight_lb"] or 0) >= HEAVY_ORDNANCE_LB), hidden=True),
    Trophy("light-duty", "Light Duty", "craft", "A full-method cook under 2 lb.", (1,),
           per_cook(lambda f: _full(f) and 0 < (f["weight_lb"] or 0) < LIGHT_DUTY_LB), hidden=True),
    Trophy("second-helping", "Second Helping", "craft", "The same cut on two different days of one week.", (1, 3), _second_helping, unit="weeks", hidden=True),
    Trophy("bullseye", "Bullseye", "accuracy", "The forecast within 2 minutes at the quarter, halfway and three-quarter marks of one cook.",
           (1,), per_cook(lambda f: all(_abs_le(k, BULLSEYE_MIN)(f) for k in ("cp25_err", "error_min", "cp75_err"))), hidden=True),
    Trophy("intercalary-service", "Intercalary Service", "service", "A counted cook finished on February 29.", (1,),
           per_cook(lambda f: _on(f, lambda d: d.month == 2 and d.day == 29)), hidden=True),
    Trophy("ill-omened-service", "Ill-Omened Service", "service", "A counted cook finished on Friday the 13th.", (1,),
           per_cook(lambda f: _on(f, lambda d: d.weekday() == 4 and d.day == 13)), hidden=True),
    Trophy("long-weekend-campaign", "Long Weekend Campaign", "service", "Counted cooks on three days in a row.", (1, 3),
           _long_weekend, unit="runs", hidden=True),
    Trophy("full-muster", "Full Muster", "craft", "A full-method cook of every cut the app plans.", (1,), _full_muster, unit="sets", hidden=True),
    # discipline: the safe way
    Trophy("safe-confirmed", "Safe Temperature Confirmed", "discipline",
           "A chicken or pork cook where every meat probe read the safe temperature or more during the rest.", (1, 5, 15),
           per_cook(lambda f: _full(f) and f["safe_cut"] and f["reached_safe"] is True and f["rest_safe_all"] is True)),
    Trophy("every-probe-confirmed", "Every Probe Confirmed", "discipline",
           "A chicken or pork cook with two or more probes, every one at or above the safe temperature.", (1, 5),
           per_cook(lambda f: _full(f) and f["n_probes"] >= 2 and f["all_probes_safe"])),
    Trophy("full-rest", "Full Rest", "discipline",
           "Held the whole rest the cut calls for: your plan or the profile's, whichever is longer, up to 2 hours.", (1, 5, 15), per_cook(_full)),
)

_TROPHY_IDS = {t.id: t for t in TROPHIES}


def _within(f: Facts) -> bool:
    return f["error_min"] is not None and abs(f["error_min"]) <= FORECAST_WITHIN_MIN


def _steady(cooks: list[Facts]) -> int:
    full = [c for c in cooks if _full(c)]
    return int(len(full) >= 3 and sum(_within(c) for c in full) * 2 > len(full))


def _quarters(cooks: list[Facts]) -> int:
    return len({_period_key("quarter", c["done_on"]) for c in cooks})


RECURRING: tuple[Recurring, ...] = (
    Recurring("steady-month", "Steady Month", "month",
              "In one calendar month: at least 3 full-method cooks, and more than half of them forecast within 10 minutes. Kept once earned, even if a later cook that month misses.",
              _steady, need_text=lambda cooks: f"{sum(_full(c) for c in cooks)} of 3 full-method cooks so far this month", group="accuracy"),
    Recurring("record-keepers-month", "Record Keeper's Month", "month",
              "In one calendar month: at least 2 counted cooks, each with a note of 10 or more characters. Kept once earned.",
              lambda cooks: int(len(cooks) >= 2 and all(c["notes_len"] >= NOTE_MIN_CHARS for c in cooks)),
              need_text=lambda cooks: f"{sum(c['notes_len'] >= NOTE_MIN_CHARS for c in cooks)} of {max(2, len(cooks))} cooks with a note",
              group="completion"),
    Recurring("quarterly-muster", "Quarterly Muster", "quarter", "At least one counted cook in the calendar quarter.",
              lambda cooks: int(bool(cooks)), need_text=lambda cooks: "no counted cook yet this quarter"),
    Recurring("annual-service", "Annual Service Ribbon", "year", "Counted cooks in the calendar year: 6, then 12.",
              lambda cooks: (len(cooks) >= 6) + (len(cooks) >= 12), top=2,
              need_text=lambda cooks: f"{len(cooks)} counted cooks so far this year"),
    Recurring("four-quarters", "Four Quarters", "year", "At least one counted cook in each of the year's four quarters.",
              lambda cooks: int(_quarters(cooks) == 4), need_text=lambda cooks: f"{_quarters(cooks)} of 4 quarters covered so far"),
)


# ---- holidays (the cook's own calendar date; nothing is asked of anyone on the day)

def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    d = date(year, month, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7 + 7 * (n - 1))
    return d


def _last_weekday(year: int, month: int, weekday: int) -> date:
    d = date(year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def _easter(year: int) -> date:
    """Western Easter Sunday (anonymous Gregorian algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    g = (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    el = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * el) // 451
    month, day = divmod(h + el - 7 * m + 114, 31)
    return date(year, month, day + 1)


SEASONAL: tuple[Seasonal, ...] = (
    Seasonal("new-years-table", "New Year's Table", "A counted cook finished on New Year's Eve or New Year's Day.",
             "December 31 and January 1", lambda y: (date(y - 1, 12, 31), date(y, 1, 1))),
    Seasonal("valentines-table", "Valentine's Table", "A counted cook finished on February 14.", "February 14",
             lambda y: (date(y, 2, 14), date(y, 2, 14))),
    Seasonal("easter-table", "Easter Table", "A counted cook finished on Easter Saturday or Easter Sunday.",
             "Easter weekend", lambda y: (_easter(y) - timedelta(days=1), _easter(y))),
    Seasonal("mothers-day-table", "Mother's Day Table", "A counted cook finished on Mother's Day.", "second Sunday of May",
             lambda y: (_nth_weekday(y, 5, 6, 2),) * 2),
    Seasonal("memorial-day-table", "Memorial Day Table", "A counted cook finished on the Memorial Day weekend, Saturday to Monday.",
             "last weekend of May", lambda y: (_last_weekday(y, 5, 0) - timedelta(days=2), _last_weekday(y, 5, 0))),
    Seasonal("fathers-day-table", "Father's Day Table", "A counted cook finished on Father's Day.", "third Sunday of June",
             lambda y: (_nth_weekday(y, 6, 6, 3),) * 2),
    Seasonal("independence-day-table", "Fourth of July Table", "A counted cook finished from July 3 to July 5.", "July 3 to 5",
             lambda y: (date(y, 7, 3), date(y, 7, 5))),
    Seasonal("labor-day-table", "Labor Day Table", "A counted cook finished on the Labor Day weekend, Saturday to Monday.",
             "first weekend of September", lambda y: (_nth_weekday(y, 9, 0, 1) - timedelta(days=2), _nth_weekday(y, 9, 0, 1))),
    Seasonal("thanksgiving-table", "Thanksgiving Table", "A counted cook finished on Thanksgiving Day.", "fourth Thursday of November",
             lambda y: (_nth_weekday(y, 11, 3, 4),) * 2),
    Seasonal("christmas-table", "Christmas Table", "A counted cook finished on Christmas Eve or Christmas Day.",
             "December 24 and 25", lambda y: (date(y, 12, 24), date(y, 12, 25))),
)

LIMITED: tuple[Limited, ...] = (
    Limited("founding-table", "Founding Table", "A counted cook finished while the app was new: from January 1, 2026 to June 30, 2027. "
            "This edition closes for good after that.", date(2026, 1, 1), date(2027, 6, 30)),
)


# ------------------------------------------------------------------ stats and personal records (#268)

MONTHS_SHOWN = 12          # the by-month list shows this many months, the latest ones


def _cut_name(cut: str | None) -> str:
    c = profiles.CUTS.get(cut or "")
    return (c.name if c else str(cut or "other")).capitalize()


def _month_label(key: str) -> str:
    return date(int(key[:4]), int(key[5:7]), 1).strftime("%B %Y")


def _record(rid: str, name: str, pick: Facts, value: float, unit: str, text: str) -> dict:
    return {"id": rid, "name": name, "value": value, "unit": unit, "text": text, "earned_on": pick["done_on"],
            "cook_id": pick["id"], "label": pick.get("label")}


def _best(cooks: list[Facts], key: Callable[[Facts], float | None], high: bool = True) -> tuple[Facts, float] | None:
    """The cook with the highest (or lowest) value; the earliest one when several tie."""
    best: tuple[Facts, float] | None = None
    for f in cooks:
        v = key(f)
        if v is None:
            continue
        if best is None or (v > best[1] if high else v < best[1]):
            best = (f, v)
    return best


MAX_REST_RECORD_MIN = 120.0     # a rest longer than this is a forgotten Done button, not a rest held

BUSIEST_MONTH_MIN = 2           # one cook in a month is not a busy month


def _whole(x: float) -> int:
    return int(math.floor(x + 0.5))       # halves round up, so 0.5 and 1.5 read as 1 and 2


def _lb_text(lb: float) -> str:
    lbs, oz = divmod(_whole(lb * 16), 16)
    return f"{lbs} lb {oz} oz" if lbs and oz else f"{lbs} lb" if lbs else f"{oz} oz"


def _hm(minutes: float) -> str:
    h, m = divmod(int(round(minutes)), 60)
    return f"{h} h {m} min" if h else f"{m} min"


def stats(counted: list[Facts], today: date) -> dict:
    """Numbers behind the Record page, from counted cooks only, and personal records. A record is only ever a best:
    nothing here is a miss, a low or a streak that ended. The forecast record needs a full-method cook, like the
    accuracy trophies, so a cook pulled early or with the rest cut short can never hold it."""
    by_month: dict[str, int] = {}
    by_cut: dict[str, dict] = {}
    for f in counted:
        by_month[f["done_on"][:7]] = by_month.get(f["done_on"][:7], 0) + 1
        c = by_cut.setdefault(f["cut"] or "other", {"cut": f["cut"] or "other", "name": _cut_name(f["cut"]), "cooks": 0, "pounds": 0.0,
                                                    "errs": []})
        c["cooks"] += 1
        c["pounds"] += f.get("weight_lb") or 0.0
        if _full(f) and f["error_min"] is not None:
            c["errs"].append(abs(f["error_min"]))
    months = sorted(by_month)
    out: dict[str, Any] = {
        "totals": {"cooks": len(counted), "hours": round(sum(f.get("roast_min") or 0.0 for f in counted) / 60.0, 1),
                   "pounds": round(sum(f.get("weight_lb") or 0.0 for f in counted), 1)},
        "by_cut": sorted(({"cut": c["cut"], "name": c["name"], "cooks": c["cooks"], "pounds": round(c["pounds"], 1),
                          # how far the forecast was from the real pull on average, full-method cooks only (#66); None with no such cook
                          "avg_error_min": round(sum(c["errs"]) / len(c["errs"]), 1) if c["errs"] else None,
                          "forecast_cooks": len(c["errs"])} for c in by_cut.values()), key=lambda c: (-c["cooks"], c["name"])),
        "by_month": [{"key": k, "label": _month_label(k), "cooks": by_month[k]} for k in months[-MONTHS_SHOWN:]],
        "records": [],
        "streak": {"best": len(_weekly_streak(counted)), "current": streak_now(counted, today) if counted else 0},
    }
    recs = out["records"]
    if (b := _best(counted, lambda f: f.get("weight_lb"))) and b[1] > 0:
        recs.append(_record("heaviest-roast", "Heaviest roast", b[0], b[1], "lb", _lb_text(b[1])))
    if b := _best([f for f in counted if _full(f)], lambda f: None if f["error_min"] is None else abs(f["error_min"]), high=False):
        recs.append(_record("closest-forecast", "Closest forecast", b[0], round(b[1], 1), "min",
                            "Spot on" if _whole(b[1]) == 0 else f"{_whole(b[1])} min off the forecast"))
    if b := _best([f for f in counted if _full(f)],
                  lambda f: f.get("rest_min") if (f.get("rest_min") or 0.0) <= MAX_REST_RECORD_MIN else None):
        recs.append(_record("longest-rest", "Longest rest held", b[0], round(b[1], 1), "min", _hm(b[1])))
    top = max(months, key=lambda k: (by_month[k], k), default=None)      # the later month wins a tie
    if top and by_month[top] >= BUSIEST_MONTH_MIN:
        first = next(f for f in counted if f["done_on"][:7] == top)
        recs.append({"id": "busiest-month", "name": "Busiest month", "value": by_month[top], "unit": "cooks",
                     "text": f"{by_month[top]} cook{'s' if by_month[top] != 1 else ''} in {_month_label(top)}", "earned_on": top + "-01",
                     "cook_id": first["id"], "label": first.get("label")})
    return out


# ------------------------------------------------------------------ facts (reads a cook folder)

_cache: dict[tuple[str, str, bool], tuple[Any, dict]] = {}
_lock = threading.Lock()


def _only_sim(folder) -> bool:
    """True when the cook's readings are the simulator's. A torn line is ignored, and a number typed by hand into a
    simulated cook does not make it real; a cook with nothing but typed readings is a real one."""
    sim = real = manual = False
    try:
        with open(folder / "readings.jsonl", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    src = json.loads(line).get("source")
                except (ValueError, AttributeError):
                    continue
                if src == "sim":
                    sim = True
                elif src == "manual":
                    manual = True
                else:
                    real = True
    except OSError:
        return True
    if real:
        return False
    return sim or not manual      # nothing readable at all counts as simulated: there is nothing to count


def _mins(a: datetime | None, b: datetime | None) -> float | None:
    return None if a is None or b is None else (b - a).total_seconds() / 60.0


def _facts(store: CookStore, cid: str, allow_sim: bool) -> dict:
    d = debrief.debrief(store, cid)
    folder = store.path(cid)
    start, pull, done = d.get("start"), d["pull"].get("t"), d["dinner"].get("t")
    f: dict[str, Any] = {"id": cid, "label": d.get("label"), "cut": d["roast"].get("cut"), "start": start, "done": done, "pull": pull,
                         "done_on": done.date().isoformat() if done else None,
                         "counted": False, "full_method": False, "why_not": None}
    temps, safe_f = d["temps"], d["temps"].get("safe_temp_f")
    f["safe_cut"], f["reached_safe"] = safe_f is not None, temps.get("reached_safe")
    f["error_min"] = d["accuracy"].get("error_min")
    f["in_window"] = d["accuracy"].get("in_window")
    fc = d["accuracy"].get("forecast") or {}
    f["window_min"] = _mins(fc.get("pull_time_lo"), fc.get("pull_time_hi"))
    f["pull_after_reached_min"] = _mins(d["pull"].get("reached"), pull)
    cps = {round(c["fraction"], 2): c.get("error_min") for c in (d.get("forecast") or {}).get("checkpoints") or []}
    f["cp25_err"], f["cp75_err"] = cps.get(0.25), cps.get(0.75)
    f["dinner_late_min"] = d["dinner"].get("late_min")
    f["cold_start"] = bool(d["plan"].get("cold_start"))
    f["start_hour"] = start.hour if start else None
    f["start_on"] = start.date().isoformat() if start else None
    f["weight_lb"] = d["roast"].get("weight_lb")
    f["roast_min"] = _mins(start, pull)
    f["rest_min"] = d["rest"].get("minutes")
    notes = d.get("notes") or ""
    f["notes_len"] = len(notes.strip())
    probes = temps.get("probes") or []
    f["n_probes"] = len(probes)
    f["all_probes_safe"] = bool(safe_f is not None and probes and all(
        p.get("at_pull_f") is not None and p.get("peak_f") is not None and p["peak_f"] >= safe_f for p in probes))
    # every meat probe that was used must have read the safe temperature in the rest: one that dropped out colder does not
    # get to be ignored because the other one was fine
    # A hand check typed in before the pull is its own probe with nothing in the rest: it has nothing to confirm, so it is
    # left out here; reached_safe above decides whether it counts against the cook. A radio probe with no rest
    # reading (it dropped out) still counts against the cook.
    judged = [p for p in probes if not (p.get("manual") and p.get("peak_f") is None)]
    f["rest_safe_all"] = bool(safe_f is not None and judged and all(p.get("peak_f") is not None and p["peak_f"] >= safe_f for p in judged))
    f["complete_record"] = bool(f["error_min"] is not None and probes and all(
        p.get("at_pull_f") is not None and p.get("peak_f") is not None for p in probes) and (d["oven"].get("periods") or []))
    why = None
    if not d.get("finished") or not (start and pull and done):
        why = "The cook was not finished."
    elif archive.is_imported(store, cid):
        why = "Imported from another kitchen."
    elif not allow_sim and _only_sim(folder):
        why = "Simulated readings only."
    elif (_mins(start, pull) or 0) < MIN_PULL_MIN:
        why = "Under 30 minutes from roast in to pull."
    elif safe_f is not None and (temps.get("reached_safe") is not True or not f["rest_safe_all"]):
        why = "The safe temperature was not confirmed on every probe. This cook earns nothing."
    f["why_not"] = why
    f["counted"] = why is None
    if f["counted"]:
        reached, rest = d["pull"].get("reached"), d["rest"].get("minutes")
        prof = next((p for p in profiles.PROFILES if p.id == d["plan"].get("profile")), None)
        f["full_method"] = bool(
            reached is not None and pull is not None and reached <= pull
            and (pull - reached).total_seconds() / 60.0 <= LATE_PULL_MIN
            and rest is not None and rest >= _rest_needed(d, prof) - REST_SLACK_MIN
            and _pull_temp_allowed(d["plan"], prof))
    return f


def _rest_needed(d: dict, prof) -> float:
    """The rest a cook must hold: the longer of its own plan and its profile's (so planning no rest earns nothing),
    at least 3 minutes for pork, and never more than 2 hours."""
    asked = [x for x in (d["rest"].get("planned_min"), prof.rest_min if prof else None) if x is not None]
    need = max(asked, default=REST_CAP_MIN)           # no plan and no profile: nothing to compare with, so nothing is enough
    if str(d["roast"].get("cut") or "").startswith("pork"):
        need = max(need, PORK_MIN_REST_MIN)
    return min(need, REST_CAP_MIN)


def _pull_temp_allowed(plan: dict, prof) -> bool:
    """A pull temperature the profile offers. With a serving temperature the engine works the pull out, and it can be
    lower than any listed option, so that is accepted (the safe check still has to pass)."""
    if prof is None:
        return False
    if plan.get("serve_temp_f") is not None:
        return True
    t = plan.get("pull_temp_f")
    return t is not None and any(abs(t - o) < 0.5 for o, _ in prof.pull_options)


def _stamp(folder) -> tuple[Any, ...]:
    """What the facts are built from: every file that can change them, by modification time and size."""
    key: list[Any] = []
    for name in ("roast.json", "plan.json", "events.jsonl", "predictions.jsonl", "readings.jsonl", "notes.txt", archive.IMPORTED):
        try:
            st = (folder / name).stat()
            key.append((st.st_mtime_ns, st.st_size))
        except OSError:
            key.append(None)
    return tuple(key)


def facts_for(store: CookStore, cid: str, allow_sim: bool = False) -> dict:
    """One small dict per cook, cached until its files change."""
    key = (str(store.root.resolve()), cid, allow_sim)
    stamp = _stamp(store.path(cid))
    with _lock:
        hit = _cache.get(key)
    if hit is not None and hit[0] == stamp:
        return hit[1]
    f = _facts(store, cid, allow_sim)
    with _lock:
        _cache[key] = (stamp, f)
    return f


def all_facts(store: CookStore, allow_sim: bool = False) -> list[dict]:
    out = []
    for cid in store.list_cooks():
        try:
            out.append(facts_for(store, cid, allow_sim))
        except Exception as e:   # one unreadable folder must not hide the others
            out.append({"id": cid, "label": None, "counted": False, "full_method": False, "done": None, "done_on": None,
                        "why_not": f"Its files could not be read ({type(e).__name__})."})
    return out


# ------------------------------------------------------------------ evaluation (pure)

def _holiday_day(f: Facts) -> date:
    """The day a dinner belongs to for a holiday: one finished before 3 am belongs to the evening before."""
    d = date.fromisoformat(f["done_on"])
    done = f.get("done")
    return d - timedelta(days=1) if done is not None and done.hour < HOLIDAY_DAY_STARTS else d


def _long_date(d: date) -> str:
    """"June 30, 2027". Built by hand: strftime's "%-d" is not available on Windows."""
    return f"{d.strftime('%B')} {d.day}, {d.year}"


def _rank(n: int) -> dict:
    idx = max(i for i, r in enumerate(RANKS) if n >= r[2])
    rid, name, need, kind, count = RANKS[idx]
    nxt = RANKS[idx + 1] if idx + 1 < len(RANKS) else None
    return {"id": rid, "name": name, "insignia": {"kind": kind, "count": count},
            "next": None if nxt is None else {"id": nxt[0], "name": nxt[1], "need": nxt[2], "have": n, "left": nxt[2] - n}}


def _period_key(period: str, day: str) -> str:
    y, m = day[:4], int(day[5:7])
    return {"month": day[:7], "quarter": f"{y}-Q{(m - 1) // 3 + 1}", "year": y}[period]


def _period_label(period: str, key: str) -> str:
    if period == "month":
        return datetime.strptime(key, "%Y-%m").strftime("%B %Y")
    return key.replace("-Q", " quarter ") if period == "quarter" else key


def _themes(n: int, kept: Collection[str] = ()) -> list[dict]:
    need = {r[0]: (r[1], r[2]) for r in RANKS}
    out = []
    for tid, name, rank_id in THEME_UNLOCKS:
        rank_name, cooks = need[rank_id]
        open_ = n >= cooks or tid in kept
        out.append({"id": tid, "name": name, "unlocked": open_, "rank_id": rank_id, "rank_name": rank_name, "need": cooks,
                    "left": 0 if open_ else cooks - n,
                    "how": f"Reach the rank of {rank_name}: {cooks} counted cooks."})
    return out


def _read_unlocks(path: Path) -> tuple[set[str], list[str], bool]:
    """What the saved file says: (known looks, entries this version does not know, whether the file is unusable).
    A missing file is just empty. Anything that is not an object with a list under "themes" counts as no unlocks."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return set(), [], False
    except OSError:
        return set(), [], True
    try:
        data = json.loads(text)
    except ValueError:
        return set(), [], True
    items = data.get("themes") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return set(), [], True
    known = {t[0] for t in THEME_UNLOCKS}
    strs = [x for x in items if isinstance(x, str)]
    return {x for x in strs if x in known}, [x for x in strs if x not in known], False


def _load_unlocks(path: Path) -> set[str]:
    """The looks saved as earned. A missing, unreadable or odd file means none; only known look ids count."""
    return _read_unlocks(path)[0]


def evaluate(facts: list[Facts], today: date, reveal: bool = False, unlocked: Collection[str] = ()) -> dict:
    counted = sorted((f for f in facts if f["counted"]), key=lambda f: (f["done"], f["id"]))
    by_id = {f["id"]: f for f in counted}
    skipped = [{"cook_id": f["id"], "label": f.get("label"), "why": f["why_not"]} for f in facts if not f["counted"]]
    trophies, earned_rows = [], []
    for t in TROPHIES:
        mine = t.units(counted)
        rows = [{"level": lvl, "earned_on": by_id[mine[need - 1]]["done_on"], "cook_id": mine[need - 1]}
                for lvl, need in enumerate(t.levels, 1) if len(mine) >= need]
        nxt = None
        if len(rows) < len(t.levels):
            need = t.levels[len(rows)]
            nxt = {"level": len(rows) + 1, "have": len(mine), "need": need, "unit": t.unit,
                   "detail": f"{len(mine)} of {need} {t.unit}"}
        veiled = t.hidden and not rows and not reveal
        trophies.append({"id": t.id, "name": "Hidden trophy" if veiled else t.name, "group": t.group, "kind": "permanent",
                         "rule_text": "Found by cooking well and never by rushing. It shows here once earned." if veiled else t.rule,
                         "levels": [{"level": i, "need": n} for i, n in enumerate(t.levels, 1)],
                         "earned": rows, "progress": None if veiled else nxt, "provisional": t.provisional, "hidden": t.hidden, "veiled": veiled})
        earned_rows += [{**r, "id": t.id, "name": t.name, "group": t.group, "levels": len(t.levels)} for r in rows]
    recurring = []
    now_key = {p: _period_key(p, today.isoformat()) for p in ("month", "quarter", "year")}
    for r in RECURRING:
        groups: dict[str, list[Facts]] = {}
        for f in counted:
            groups.setdefault(_period_key(r.period, f["done_on"]), []).append(f)
        history = []
        for key in sorted(groups):
            so_far: list[Facts] = []
            got = 0
            for f in groups[key]:
                so_far.append(f)
                lvl = r.reached(so_far)
                while got < lvl:
                    got += 1
                    history.append({"key": key, "label": _period_label(r.period, key), "level": got,
                                    "earned_on": f["done_on"], "cook_id": f["id"]})
        key = now_key[r.period]
        cur = groups.get(key, [])
        have = max((r.reached(cur[:i]) for i in range(1, len(cur) + 1)), default=0)   # once reached, kept
        recurring.append({"id": r.id, "name": r.name, "group": r.group,
                          "period": {"kind": r.period, "key": key, "label": _period_label(r.period, key)},
                          "rule_text": r.rule, "top": r.top,
                          "this_period": {"level": have, "earned": have >= r.top, "detail": "Earned" if have >= r.top else r.need_text(cur)},
                          "history": history, "periods_earned": len({h["key"] for h in history})})
        earned_rows += [{"id": r.id, "name": r.name, "group": r.group, "level": h["level"], "levels": r.top,
                         "earned_on": h["earned_on"], "cook_id": h["cook_id"], "period": h["label"]} for h in history]
    seasonal = []
    for s in SEASONAL:
        won: dict[int, Facts] = {}
        for f in counted:
            d = _holiday_day(f)
            for y in (d.year, d.year + 1):
                lo, hi = s.window(y)
                if lo <= d <= hi:
                    won.setdefault(y, f)
        y = today.year
        if s.window(y)[1] < today:
            y += 1
        lo, hi = s.window(y)
        state = "earned" if y in won else "open" if lo <= today <= hi else "upcoming"
        eds = [{"label": str(yr), "year": yr, "earned_on": f["done_on"], "cook_id": f["id"]} for yr, f in sorted(won.items())]
        seasonal.append({"id": s.id, "name": s.name, "kind": "seasonal", "rule_text": s.rule, "when": s.when,
                         "current": {"label": str(y), "from": lo.isoformat(), "to": hi.isoformat(), "state": state},
                         "editions": eds})
        earned_rows += [{"id": s.id, "name": s.name, "group": "season", "level": 1, "levels": 1, "earned_on": e["earned_on"],
                         "cook_id": e["cook_id"], "period": e["label"]} for e in eds]
    for lim in LIMITED:
        hit = next((f for f in counted if lim.opens <= date.fromisoformat(f["done_on"]) <= lim.closes), None)
        state = ("earned" if hit else "closed" if today > lim.closes else "open" if today >= lim.opens else "upcoming")
        if state == "closed":
            continue          # missed for good: it is not listed, so it is never shown as a loss
        label = f"{lim.opens.year} to {lim.closes.year}" if lim.opens.year != lim.closes.year else str(lim.opens.year)
        eds = [{"label": label, "year": lim.opens.year, "earned_on": hit["done_on"], "cook_id": hit["id"]}] if hit else []
        seasonal.append({"id": lim.id, "name": lim.name, "kind": "limited", "rule_text": lim.rule,
                         "when": f"{_long_date(lim.opens)} to {_long_date(lim.closes)}",
                         "current": {"label": label, "from": lim.opens.isoformat(), "to": lim.closes.isoformat(), "state": state},
                         "editions": eds})
        earned_rows += [{"id": lim.id, "name": lim.name, "group": "season", "level": 1, "levels": 1, "earned_on": e["earned_on"],
                         "cook_id": e["cook_id"], "period": e["label"]} for e in eds]
    earned_rows.sort(key=lambda e: (e["earned_on"], e["id"]), reverse=True)
    near = sorted((t for t in trophies if t["progress"] and t["progress"]["have"] > 0 and not (t["hidden"] and not t["earned"])),
                  key=lambda t: t["progress"]["need"] - t["progress"]["have"])
    return {"rules_version": RULES_VERSION, "counted_cooks": len(counted), "skipped": skipped, "rank": _rank(len(counted)),
            "latest": earned_rows[:5], "trophies": trophies, "recurring": recurring, "seasonal": seasonal,
            "in_progress": near[:3], "stats": stats(counted, today), "themes": _themes(len(counted), unlocked)}


def awards(store: CookStore, allow_sim: bool = False, today: date | None = None, reveal: bool = False) -> dict:
    """The Record. On a live server (not `allow_sim`) a look is saved the first time it is earned and then stays unlocked; a
    demo or replay server neither reads nor writes that file, so its simulated cooks can never unlock anything for real."""
    if allow_sim:
        return evaluate(all_facts(store, allow_sim), today or date.today(), reveal)
    path = store.root / UNLOCKS_FILE
    with _UNLOCKS_LOCK:
        kept, unknown, bad = _read_unlocks(path)
        res = evaluate(all_facts(store, allow_sim), today or date.today(), reveal, kept)
        earned = {t["id"] for t in res["themes"] if t["unlocked"]}
        if earned - kept:
            try:
                if bad:         # keep what was there, so nobody loses a look to a damaged file
                    path.replace(path.with_name(path.name + ".bad"))
                _write_whole(path, json.dumps({"themes": sorted(earned | kept) + sorted(set(unknown))}, indent=1))
            except OSError:
                pass            # not saved this time; it is worked out again from the cooks on the next read
    return res
