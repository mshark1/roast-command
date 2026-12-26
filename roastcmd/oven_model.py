"""A physical model of one oven, fitted to its own runs (research spike for #135). Nothing in the app imports it.

Four things move: the element, the air, the walls, and the thermostat's sensor, which lags the air. The element
switches on when the sensor is under the set point and off when it is over. Two causes of overshoot can be switched on
separately, so that real runs can decide between them: the lagging sensor, and a preheat boost that holds the element
on past the set point after a new command.

Temperatures are deg F, times are minutes.
"""
from __future__ import annotations

from dataclasses import astuple, dataclass

import numpy as np

from .cooker_profile import Command
from .oven import ROOM_F

DT = 0.1


@dataclass(frozen=True)
class Oven:
    power: float = 45.0          # F/min the element gives the air at 300 F set
    power_slope: float = 0.0     # share more power per 100 F of set point above 300
    element_lag: float = 0.5     # the element keeps heating this long after it switches off
    air_wall: float = 6.0        # air relaxes to the walls
    wall_air: float = 25.0       # walls relax to the air
    loss: float = 60.0           # walls lose heat to the room
    wall_power: float = 0.1      # share of the element's heat that lands on the walls
    sensor_lag: float = 3.0
    sensor_wall: float = 0.0     # share of the walls in what the sensor sees
    offset: float = 0.0          # where the thermostat centres, minus the set point
    band: float = 1.0            # half the switching band, at the sensor
    boost: float = 0.0           # preheat: F over the set point the sensor must reach after any command, up to 220 F set
    boost_hot: float = 0.0       # the same from 335 F set up; a straight line between


NAMES = tuple(Oven.__dataclass_fields__)


def _columns(ovens: list[Oven] | np.ndarray) -> dict[str, np.ndarray]:
    """One array per parameter, so many candidate ovens can be simulated at once."""
    table = np.array([astuple(o) for o in ovens], float) if isinstance(ovens, list) else np.asarray(ovens, float)
    return dict(zip(NAMES, table.T))


def settled(o: dict[str, np.ndarray], sp: float) -> tuple[np.ndarray, ...]:
    """(element, air, wall, sensor) once each oven has held ``sp`` for a long time."""
    goal = sp + o["offset"]
    drive = o["power"] * _power_at(o, sp)
    # At element duty e:  air - wall = drive e air_wall,  and the walls pass on to the room what they receive.
    gap = drive * o["air_wall"]
    rise = o["loss"] * (gap / o["wall_air"] + o["wall_power"] * drive)
    e = np.clip((goal - ROOM_F) / (rise + (1 - o["sensor_wall"]) * gap), 0, 1)
    return e, ROOM_F + e * (rise + gap), ROOM_F + e * rise, goal


def _power_at(o: dict[str, np.ndarray], sp: float) -> np.ndarray:
    return np.clip(1 + o["power_slope"] * (sp - 300) / 100, 0.1, None)


def simulate(ovens: list[Oven] | np.ndarray, commands: list[Command], start: float, minutes: float, *,
             start_air: float, cold: bool, dips: list[tuple[float, float]] = (),
             dt: float = DT, seen: tuple[np.ndarray, np.ndarray] | None = None,
             seen_until: float = -np.inf) -> tuple[np.ndarray, np.ndarray]:
    """(times, air), air having one column per oven.

    ``cold`` starts everything at ``start_air``; otherwise the oven had settled at its first set point and a door
    let the air fall to ``start_air``. ``dips`` are (time, air at the bottom) for later doors whose depth is known.
    With ``seen`` (times, air), the air follows those readings up to ``seen_until``, which leaves the walls and the
    sensor as a real cook would by then, and the model runs free after that.
    """
    o = _columns(ovens)
    n, k = int(round(minutes / dt)), len(o["power"])
    todo = sorted((c.m, c.kind, c.setpoint_f) for c in commands if start - 0.01 <= c.m < start + minutes)
    drops = sorted(d for d in dips if start < d[0] < start + minutes)
    if cold:
        e, w, s = np.zeros(k), np.full(k, start_air), np.full(k, start_air)
    else:
        e, _, w, s = settled(o, todo[0][2])
    a = np.full(k, float(start_air))
    ke, ka, kw, kl, ks = (dt / np.maximum(o[x], dt) for x in ("element_lag", "air_wall", "wall_air", "loss", "sensor_lag"))
    mix, band = o["sensor_wall"], o["band"]
    out = np.empty((n, k))
    real = None if seen is None else np.interp(start + (np.arange(n) + 1) * dt, *seen)
    on, boosting = np.zeros(k, bool), np.zeros(k, bool)
    controlled, goal, power, boost = False, None, None, 0.0
    for i in range(n):
        t = start + i * dt
        while todo and todo[0][0] <= t:
            _, kind, sp = todo.pop(0)
            controlled = sp is not None
            if controlled:
                goal, power = sp + o["offset"], o["power"] * _power_at(o, sp) * dt
                if kind in ("setpoint", "load"):
                    boost = o["boost"] + (o["boost_hot"] - o["boost"]) * np.clip((sp - 220) / 115, 0, 1)
                    boosting = boost > 0       # even when the air is already over the new set point
        while drops and drops[0][0] <= t:
            a = np.full(k, float(drops.pop(0)[1]))
        if controlled:
            boosting = boosting & (s < goal + boost)
            on = boosting | (s < goal - band) | (on & (s <= goal + band))
            heat = power * e
        else:
            on = np.zeros(k, bool)
            heat = 0.0 if power is None else power * e
        e = e + (on - e) * ke
        flow = a - w
        a, w = a + heat - flow * ka, w + flow * kw + o["wall_power"] * heat - (w - ROOM_F) * kl
        s = s + ((1 - mix) * a + mix * w - s) * ks
        if real is not None and t < seen_until:
            a = np.full(k, real[i])
        out[i] = a
    return start + (np.arange(n) + 1) * dt, out
