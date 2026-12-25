"""Has the meat reached the safe temperature? One rule for the live page and the debrief (#224, #235).

A hand check shortly before the pull that was not repeated in the rest still counts, unless it was in line with a
probe that reached the safe temperature in the rest. One that read lower may have found a colder spot, and a later
check that was in line does not undo that, so then the last one counts. A probe that jumped before it got there
may be in another spot than it was at the check, even if a hand check agreed with it since. Once a typed-in line has
a reading in the rest, only the rest counts for it: the spot was checked again.
"""
from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta

from .models import Reading
from .spikes import AGREE_F, CHECK_FOR, SAME_SPOT_FOR, ProbeMove, safe_peaks

RECENT = timedelta(minutes=10)   # how old a reading may be and still say "at that moment"


def around_pull(rs: list[Reading], pull: datetime, end: datetime | None) -> tuple[list[Reading], list[Reading], Reading | None]:
    """One probe's readings: (up to the pull, in the rest, the one that says what it read at the pull).

    The rest ends at `end` (the sear, or done): what a probe reads after it is not carryover."""
    before = [r for r in rs if r.t <= pull]
    rest = [r for r in rs if r.t > pull and (end is None or r.t < end)]
    return before, rest, (before[-1] if before and pull - before[-1].t <= RECENT else None)


def safe_result(readings: Iterable[Reading], meat_ids: Iterable[str], trusted: list[Reading], moves: dict[str, ProbeMove],
                jumps: dict[str, datetime], pull: datetime, end: datetime | None, safe_f: float,
                ) -> tuple[dict[str, float], ProbeMove | None, list[Reading]]:
    """(highest temperature per probe that counts, the move that still needs a hand check, the hand checks left out).

    `readings`: all the meat readings logged so far; `trusted`, `moves`, `jumps`: from `spikes.moved_probes` and
    `CookEngine.first_jumps` for the same time."""
    readings = list(readings)
    counted: set[int] = set()   # ids of the readings at the pull and in the rest
    in_rest: set[int] = set()
    early: list[list[Reading]] = []   # per line of hand checks not repeated in the rest: those shortly before the pull
    for pid in meat_ids:
        rs = [r for r in readings if r.probe_id == pid]
        before, rest, at_pull = around_pull(rs, pull, end)
        by_hand = all(r.source == "manual" for r in rs)
        # a typed-in line that was checked again in the rest: only the rest counts, so an early safe check cannot hide
        # a later low one (it is the same spot, read again)
        counted |= {id(r) for r in ((*rest,) if by_hand and rest else (at_pull, *rest))}
        in_rest |= {id(r) for r in rest}
        # one at the pull itself counts, as it does on the live page
        if at_pull and at_pull.t < pull and not rest and by_hand:
            early.append([r for r in before if pull - r.t <= RECENT])
    confirmed = {r.probe_id for r in trusted if id(r) in in_rest and r.temp_f >= safe_f
                 and not (r.probe_id in jumps and jumps[r.probe_id] <= r.t)}
    sure = [r for r in trusted if r.probe_id in confirmed]
    skipped = [cs[-1] for cs in early if cs[-1].temp_f < safe_f and all(in_line(c, sure) for c in cs)]
    counted -= {id(c) for c in skipped}
    # safe_peaks still counts one that disagreed with a probe that may have moved
    highest, doubt = safe_peaks([r for r in trusted if id(r) in counted], moves, safe_f)
    return highest, doubt, skipped


def in_line(check: Reading, readings: list[Reading]) -> bool:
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
