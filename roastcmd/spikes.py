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
"""
from __future__ import annotations

from collections.abc import Iterable

from .models import ProbeRole, Reading

RADIO_SOURCE = "rtl_433"
UNPLUGGED_F = 608.0   # "no probe" code (320.0 C); older logs hold it as a temperature
# Largest change taken at face value: a fixed part plus so much per minute since the last reading.
# Generous, and a real jump past it only waits for one more packet.
JUMP_F = {ProbeRole.MEAT: 10.0, ProbeRole.AMBIENT: 40.0}
JUMP_F_PER_MIN = {ProbeRole.MEAT: 5.0, ProbeRole.AMBIENT: 40.0}
MAX_GAP_MIN = 2.0   # a long silence must not make any jump acceptable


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
