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

# A rise faster than meat heats: the probe may have moved (`moved_probes`).
MOVED_WINDOW = timedelta(minutes=2)   # a slip can take a few packets to show, so look back this far
MEAT_F_PER_MIN = 2.5      # after a longer gap, meat in a hot oven may really have risen this fast
MANUAL_JUMP_F = 25.0      # typed-in readings are taken by hand, each in a slightly different spot
SAME_SPOT_F = 5.0         # this close to the earlier level, or to a check, counts as the same temperature
PUT_BACK_F = 10.0         # a drop this big, and faster than this, is the probe being put back, not meat cooling
PUT_BACK_F_PER_MIN = 1.0
SAME_SPOT_FOR = timedelta(minutes=30)   # how long that earlier level stays a fair comparison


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
    """A meat probe that rose faster than meat can heat, and that no check has cleared."""
    probe_id: str
    t: datetime             # the first reading after the jump
    from_f: float
    to_f: float
    minutes: float          # how long the rise took
    checked: bool = False   # a hand check since then disagreed with it: go by the check


def moved_probes(readings: Iterable[Reading]) -> tuple[list[Reading], dict[str, ProbeMove]]:
    """(meat readings that can be trusted, probe_id -> its move while it is in doubt).

    `readings`: a cook's readings since the roast went in, oldest first. Only rises count: a reading that
    is too low can delay a pull but never makes meat look safe. A probe is trusted again once it reads
    about what it did before the jump, or drops sharply to what the meat can have reached since (it was put
    back), or once a hand check with another thermometer agrees with it. Another probe left in the meat is no check: it is in a different spot.
    """
    trusted: list[Reading] = []
    recent: dict[str, list[Reading]] = {}   # trusted readings per probe within SAME_SPOT_FOR, and the last one
    last: dict[str, Reading] = {}
    doubted: dict[str, list[Reading]] = {}  # what a probe in doubt read within MOVED_WINDOW, and the last one
    moves: dict[str, ProbeMove] = {}
    before: dict[str, tuple[datetime, float]] = {}   # when a probe in doubt was last trusted, and its level then
    for r in readings:
        if r.role != ProbeRole.MEAT:
            continue
        pid = r.probe_id
        seen = recent.setdefault(pid, [])
        if pid in moves:
            if _put_back(r, doubted[pid], *before[pid]):
                del moves[pid]
        elif seen:
            old = [x for x in seen if r.t - x.t <= SAME_SPOT_FOR] or seen[-1:]
            level = max(x.temp_f for x in old)
            # a probe taken out and put back jumps too, but only up to where it was
            if r.temp_f > level + SAME_SPOT_F:
                near = [x for x in old if r.t - x.t <= MOVED_WINDOW] or old[-1:]
                base = next((x for x in reversed(near) if r.temp_f - x.temp_f > _heating_limit(x, r)), None)
                if base is not None:
                    moves[pid] = ProbeMove(pid, r.t, base.temp_f, r.temp_f, (r.t - base.t).total_seconds() / 60)
                    before[pid] = seen[-1].t, level
                    doubted[pid] = []
        last[pid] = r
        if pid in moves:
            doubted[pid] = [x for x in doubted[pid] if r.t - x.t <= MOVED_WINDOW] + [r]
            continue
        trusted.append(r)
        recent[pid] = [x for x in seen if r.t - x.t <= SAME_SPOT_FOR] + [r]
        if r.source == "manual":
            for other, m in list(moves.items()):
                if abs(last[other].temp_f - r.temp_f) <= SAME_SPOT_F:
                    del moves[other]
                    recent[other] = [last[other]]   # carry on from here, not from before the jump
                else:
                    moves[other] = replace(m, checked=True)
    return trusted, moves


def _put_back(r: Reading, doubted: list[Reading], t: datetime, level: float) -> bool:
    if r.temp_f <= level + SAME_SPOT_F:
        return True
    fell = any(x.temp_f - r.temp_f > max(PUT_BACK_F, PUT_BACK_F_PER_MIN * (r.t - x.t).total_seconds() / 60)
               for x in doubted)
    return fell and r.temp_f <= level + MEAT_F_PER_MIN * (r.t - t).total_seconds() / 60


def _heating_limit(a: Reading, b: Reading) -> float:
    gap = max((b.t - a.t).total_seconds() / 60.0, 0.0)
    return max(MANUAL_JUMP_F if b.source == "manual" else _limit(a, b), MEAT_F_PER_MIN * gap)
