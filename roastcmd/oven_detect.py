"""Which of the known ovens is this? (Research spike for #135; nothing in the app imports it.)

Two clues, each compared with what an oven did near the same set point in its earlier runs:

* how far the air went past the set point after a command,
* the thermostat's cycle time while holding.

The answer is an oven's name, or None when no known oven fits or two fit about equally well.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .cooker_profile import Measures

NEAR_F = 60.0            # how far away a set point may be and still count
OVERSHOOT_SD_F = 20.0    # one oven's spread between runs, on top of the spread in its own data
CYCLE_SD = 0.15           # share of the cycle time: it also moves with the load and the temperature
MAX_MISS = 2.5           # typical miss, in spreads, beyond which an oven does not fit
MIN_LEAD = 1.0           # how much better the best oven must fit than the next


@dataclass
class Match:
    oven: str | None
    misses: dict[str, float]      # typical miss per oven, in spreads; ovens with nothing to compare are left out


def _miss(value: float, sp: float, seen: list[tuple[float, float]], sd: float, at_least: bool) -> float | None:
    near = [(abs(x - sp), v) for x, v in seen if abs(x - sp) <= NEAR_F]
    if not near:
        return None
    w = np.array([1 / (10 + d) for d, _ in near])
    v = np.array([v for _, v in near])
    mean = float(np.average(v, weights=w))
    spread = float(np.hypot(sd, np.sqrt(np.average((v - mean) ** 2, weights=w))))
    if at_least and value <= mean:
        return 0.0                   # a door cut the climb short of what this oven does: it fits
    return abs(value - mean) / spread


def misses(run: Measures, known: list[Measures]) -> list[float]:
    over = [(c.setpoint_f, c.overshoot_f) for k in known for c in k.climbs if not c.cut_short]
    cycle = [(h.setpoint_f, h.period_min) for k in known for h in k.holds]
    out = [_miss(c.overshoot_f, c.setpoint_f, over, OVERSHOOT_SD_F, c.cut_short) for c in run.climbs]
    out += [_miss(h.period_min, h.setpoint_f, cycle, CYCLE_SD * h.period_min, False) for h in run.holds]
    return [m for m in out if m is not None]


def detect(run: Measures, ovens: dict[str, list[Measures]]) -> Match:
    got = {name: misses(run, known) for name, known in ovens.items()}
    score = {name: float(np.sqrt(np.mean(np.square(m)))) for name, m in got.items() if m}
    if not score:
        return Match(None, score)
    best, *rest = sorted(score, key=score.get)
    clear = not rest or score[rest[0]] - score[best] >= MIN_LEAD
    # An oven we could not compare might fit too, so a lone match has to be a good one.
    if len(score) < len(ovens):
        clear = clear and score[best] <= 1.0
    return Match(best if clear and score[best] <= MAX_MISS else None, score)
