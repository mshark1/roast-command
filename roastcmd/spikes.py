"""Drop one-off bad radio readings before anything acts on them.

A decoded packet can pass its CRC and still not carry the meat's temperature: the first real cook
(2026-12-19) got a single 608.0 F between 117.7 and 117.9 F, which raised "PULL NOW" and
stretched the chart. That one was the "no probe" code, which the radio reader now knows
(ingest/rtl433.py), but a loose plug can give other values too. One reading can't show whether a jump is real, so a jump is held until the
same probe's next reading (about 12 s later on a ThermoPro):

* it carries on from the jump (probe moved, oven door, sear): both are kept;
* it goes back, or lands somewhere unrelated: the held reading is dropped.

Radio readings only. Typed-in ones are minutes apart, so holding one would hide it for too long;
they have their own jump warning and undo. The untouched packets stay in ``rtl433_raw.jsonl``.

A jump that is kept can still be wrong about the middle of the meat: a probe that slips outward reads
a real, much higher temperature (#194). `moved_probes` finds those, for any source.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta

from .models import ProbeRole, Reading

RADIO_SOURCE = "rtl_433"
UNPLUGGED_F = 608.0   # "no probe" code (320.0 C); older logs hold it as a temperature
# Largest change taken at face value: a fixed part plus so much per minute since the last reading.
# Generous, and a real jump past it only waits for one more packet.
JUMP_F = {ProbeRole.MEAT: 10.0, ProbeRole.AMBIENT: 40.0}
JUMP_F_PER_MIN = {ProbeRole.MEAT: 5.0, ProbeRole.AMBIENT: 40.0}
MAX_GAP_MIN = 2.0   # a long silence must not make any jump acceptable

# A rise faster than meat heats: the probe may have moved (`moved_probes`). Tighter than the spike limit above:
# near the end a slip of 10 F is enough to pass a safe temperature. In a hot oven meat rises under 2.5 F a minute.
MOVED_WINDOW = timedelta(minutes=2.5)  # a slip can take a few packets to show, so look back this far
MOVED_F = {False: 5.0, True: 25.0}    # by "typed in": those are taken by hand, each in a slightly different spot
MEAT_F_PER_MIN = 2.5
SAME_SPOT_F = 5.0         # a probe taken out and put back may read this much more than before
SAME_SPOT_FOR = timedelta(minutes=30)   # how long the earlier level stays a fair comparison
AGREE_F = 2.0             # a hand check this close to the probe agrees with it (about a thermometer's accuracy)
CHECK_FOR = timedelta(minutes=10)       # and the two readings must be this close in time


def _limit(a: Reading, b: Reading) -> float:
    gap = min(max((b.t - a.t).total_seconds() / 60.0, 0.0), MAX_GAP_MIN)
    return JUMP_F[b.role] + JUMP_F_PER_MIN[b.role] * gap


class SpikeFilter:
    def __init__(self, seen: Iterable[Reading] = ()):
        """`seen`: readings already accepted, oldest first (a resumed cook)."""
        self._last: dict[str, Reading] = {r.probe_id: r for r in seen if r.source == RADIO_SOURCE}
        self._held: dict[str, Reading] = {}

    def push(self, r: Reading) -> tuple[list[Reading], Reading | None]:
        """(readings to use now, oldest first; the reading dropped as a spike, if any)."""
        if r.source != RADIO_SOURCE:
            return [r], None
        pid = r.probe_id
        last, held = self._last.get(pid), self._held.pop(pid, None)
        if last is None or abs(r.temp_f - last.temp_f) <= _limit(last, r):
            self._last[pid] = r
            return [r], held
        if held is not None:
            up = 1 if held.temp_f > last.temp_f else -1
            # still on the way there, or staying there: the jump was real
            if (r.temp_f - held.temp_f) * up >= -_limit(held, r):
                self._last[pid] = r
                return [held, r], None
        self._held[pid] = r
        return [], held


def drop_spikes(readings: Iterable[Reading]) -> list[Reading]:
    """The same filter over a recorded cook, also dropping logged "no probe" codes. A jump in the very last reading stays out: nothing
    confirms it."""
    f, out = SpikeFilter(), []
    for r in readings:
        if r.source == RADIO_SOURCE and r.temp_f == UNPLUGGED_F:
            continue
        out += f.push(r)[0]
    return out


@dataclass(frozen=True)
class ProbeMove:
    """A meat probe that rose faster than meat can heat, and that no hand check has cleared."""
    probe_id: str
    t: datetime             # the first reading after the jump
    from_f: float
    to_f: float
    minutes: float          # how long the rise took
    began: datetime | None = None   # the last reading before the rise began; ones after it may be partway through the slip
    check: Reading | None = None   # the latest hand check since then, which disagreed with it: go by the check


def moved_probes(readings: Iterable[Reading]) -> tuple[list[Reading], dict[str, ProbeMove]]:
    """(meat readings that can be trusted, probe_id -> its move while it is in doubt).

    `readings`: a cook's readings since the roast went in, oldest first. Only rises count: a reading that
    is too low can delay a pull but never makes meat look safe. Only a hand check with another thermometer
    that agrees clears a probe. Reading lower again does not: a probe that slipped or fell out also cools.
    Another probe left in the meat is no check either: it is in a different spot.
    """
    trusted: list[Reading] = []
    recent: dict[str, list[Reading]] = {}   # trusted readings per probe within SAME_SPOT_FOR, and the last one
    last: dict[str, Reading] = {}
    moves: dict[str, ProbeMove] = {}
    for r in readings:
        if r.role != ProbeRole.MEAT:
            continue
        pid = r.probe_id
        seen = recent.setdefault(pid, [])
        if pid not in moves and seen:
            move = _move(seen, r)
            if move is not None:
                moves[pid] = move
                # the readings partway through the slip were taken as good while it was still small
                trusted[:] = [x for x in trusted if not (x.probe_id == pid and x.t > move.began)]
        last[pid] = r
        if r.source == "manual":
            for other, m in list(moves.items()):
                o = last[other]
                if other == pid:
                    continue
                if abs(o.temp_f - r.temp_f) <= AGREE_F and r.t - o.t <= CHECK_FOR:
                    # two thermometers agree, so this also settles a typed-in line that is itself in doubt
                    for x in (o, r):
                        if moves.pop(x.probe_id, None):
                            recent[x.probe_id] = [x]   # carry on from here, not from before the jump
                elif pid not in moves:
                    moves[other] = replace(m, check=r)
        if pid not in moves:
            trusted.append(r)
            recent[pid] = [x for x in recent[pid] if r.t - x.t <= SAME_SPOT_FOR and x is not r] + [r]
    return trusted, moves


def _move(seen: list[Reading], r: Reading) -> ProbeMove | None:
    old = [x for x in seen if r.t - x.t <= SAME_SPOT_FOR] or seen[-1:]
    for x in reversed([x for x in old if r.t - x.t <= MOVED_WINDOW] or old[-1:]):
        # a probe taken out and put back jumps too, but only up to where it was. That is the warmest reading up to
        # where the rise began, not up to now: the readings partway through a slip must not count as "where it was".
        if r.temp_f <= max(y.temp_f for y in old if y.t <= x.t) + SAME_SPOT_F:
            continue
        gap = max((r.t - x.t).total_seconds() / 60.0, 0.0)
        by_hand = r.source == "manual"
        limit = max(MOVED_F[True], MEAT_F_PER_MIN * gap) if by_hand else MOVED_F[False] + MEAT_F_PER_MIN * gap
        if r.temp_f - x.temp_f > limit:
            return ProbeMove(r.probe_id, r.t, x.temp_f, r.temp_f, gap, _began(old, x))
    return None


def _began(old: list[Reading], x: Reading) -> datetime:
    """When the rise really began: x is only the newest reading it was too fast from. Go back while each step
    into the next reading was as fast as meat heats, so a slip in small steps is not taken as good readings."""
    i = old.index(x)
    while i > 0:
        step, gap = x.temp_f - old[i - 1].temp_f, (x.t - old[i - 1].t).total_seconds() / 60.0
        if step <= 0 or step < MEAT_F_PER_MIN * gap:
            break
        x, i = old[i - 1], i - 1
    return x.t


def safe_peaks(trusted: Iterable[Reading], moves: dict[str, ProbeMove], safe_f: float) -> tuple[dict[str, float], ProbeMove | None]:
    """(highest temperature per probe that counts, the move that still needs a hand check, if any).

    `trusted`: the trusted readings since the pull. A probe that had already reached `safe_f` before it moved
    keeps that. One that had not is left out, and a hand check that disagreed with it counts instead, even
    one from before the pull.
    """
    peaks: dict[str, float] = {}
    for r in trusted:
        m = moves.get(r.probe_id)
        if m is not None and m.began is not None and r.t > m.began:
            continue   # partway through the slip: the probe was already on its way out
        peaks[r.probe_id] = max(r.temp_f, peaks.get(r.probe_id, r.temp_f))
    doubt = None
    for m in moves.values():
        if peaks.get(m.probe_id, safe_f - 1) >= safe_f:
            continue
        peaks.pop(m.probe_id, None)
        if m.check is None:
            doubt = doubt or m
        else:
            peaks.setdefault(m.check.probe_id, m.check.temp_f)
    return peaks, doubt
