"""A stand-in for rtl_433 that prints made-up packets, so the app can run a whole radio with no dongle (#114).

    python -m roastcmd.server.sim_rtl433 --scenario neighbors [--speed 10] [--seed 7]
    python -m roastcmd.server --radio-sim neighbors            # the server starts it for you

It prints the same JSON lines `rtl_433 -F json -M time:iso:usec -M level` does for the ThermoPro probes in
`tests/fixtures/probes.json` (a TP-08S, id 56, and a TP-07S, id 3508), at their real intervals, with signal
strength. Temperatures rise slowly and mean nothing. Scenarios:

  basic           our two transmitters only
  neighbors       also a neighbor's TP-08S and TP-07S, weaker and less often
  fading          our TP-08S gets weaker, loses packets, then comes back (a failing battery looks like this)
  dropout         our TP-07S is silent for 5 minutes (long enough for the app to call it stale at speed 1)
  battery-change  our TP-08S stops and a new id appears (a battery change gives a new id)

`--speed N` shortens the waits N times, so packets come N times as often. The app's own time limits (when a probe
goes stale, the 10 minutes before a new id is asked about) stay in real time, so use speed 1 to see those. Nothing here is a model of a real
transmitter's timing or signal; it is for trying the screens and the radio code.
"""
from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime

TP12, TP11 = "Thermopro-TP12", "Thermopro-TP11"
OURS = {"version": 1, "probes": [
    {"model": TP12, "id": 56, "channel": None, "probe": 1, "probe_id": "tp08s-1", "role": "meat", "label": "center"},
    {"model": TP12, "id": 56, "channel": None, "probe": 2, "probe_id": "tp08s-2", "role": "meat", "label": "off-center"},
    {"model": TP11, "id": 3508, "channel": None, "probe": 1, "probe_id": "tp07s-1", "role": "ambient", "label": "oven air"}]}
NOISE_DB = -35.0


@dataclass
class Dev:
    model: str
    id: int
    every: float                                       # seconds between packets
    rssi: Callable[[float], float]                     # dB, by seconds since the start
    heard: Callable[[float], bool] = lambda t: True    # False: nothing reaches the receiver
    start: float = 0.0                                 # when it first transmits


def _meat(t: float, rate: float) -> float:
    return round(4.0 + rate * t, 3)


def _oven(t: float) -> float:
    return round(121.0 + 6.0 * math.sin(t / 180.0), 3)


def _flat(db: float) -> Callable[[float], float]:
    return lambda t: db


def _fade(t: float) -> float:
    """-12 dB, down to -34 dB over 12 minutes and back up over 6 more."""
    m = t / 60.0
    return -12.0 - (22.0 * m / 12.0 if m < 12 else max(0.0, 22.0 * (1 - (m - 12) / 6.0)))


def scenario(name: str) -> list[Dev]:
    ours = [Dev(TP12, 56, 12.0, _flat(-12.0)), Dev(TP11, 3508, 13.0, _flat(-9.5), start=3.0)]
    if name == "basic":
        return ours
    if name == "neighbors":
        return [*ours, Dev(TP12, 201, 17.0, _flat(-24.0), start=5.0), Dev(TP11, 777, 31.0, _flat(-28.0), start=8.0)]
    if name == "fading":
        return [Dev(TP12, 56, 12.0, _fade), ours[1]]
    if name == "dropout":
        return [ours[0], Dev(TP11, 3508, 13.0, _flat(-9.5), heard=lambda t: not 120.0 <= t < 420.0, start=3.0)]
    if name == "battery-change":
        return [Dev(TP12, 56, 12.0, _flat(-12.0), heard=lambda t: t < 180.0), ours[1],
                Dev(TP12, 142, 12.0, _flat(-12.0), start=200.0)]
    raise ValueError(f"unknown scenario {name!r} (have: {', '.join(SCENARIOS)})")


SCENARIOS = ("basic", "neighbors", "fading", "dropout", "battery-change")


def packets(name: str, seed: int = 7, until: float = 600.0) -> Iterator[tuple[float, dict]]:
    """(seconds since the start, the packet) for a scenario, in time order, as rtl_433 would decode them. Not
    random in the interval, only in signal, and a weak signal loses packets."""
    rng = random.Random(seed)
    devs = scenario(name)
    nxt = [d.start for d in devs]
    while True:
        i = min(range(len(devs)), key=lambda k: nxt[k])
        t, d = nxt[i], devs[i]
        if t > until:
            return
        nxt[i] += d.every + rng.uniform(-0.5, 0.5)
        if not d.heard(t):
            continue
        rssi = d.rssi(t) + rng.uniform(-1.5, 1.5)
        if rng.random() < max(0.0, min(0.9, (-rssi - 26.0) / 12.0)):
            continue      # too weak to decode
        rate = 0.004 if d.id in (56, 142) else 0.0
        body = ({"temperature_1_C": _meat(t, rate), "temperature_2_C": _meat(t, rate * 0.85)} if d.model == TP12
                else {"temperature_C": _oven(t) if d.id == 3508 else round(21.0 + rng.uniform(-0.3, 0.3), 3)})
        yield t, {"model": d.model, "id": d.id, **body, "mic": "CRC", "rssi": round(rssi, 3),
                  "snr": round(rssi - NOISE_DB, 3), "noise": NOISE_DB}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m roastcmd.server.sim_rtl433", description=__doc__.split("\n\n")[0])
    ap.add_argument("--scenario", choices=SCENARIOS, default="basic")
    ap.add_argument("--speed", type=float, default=1.0, help="wait this many times shorter between packets")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--hours", type=float, default=12.0, help="stop after this long (simulated)")
    ap.add_argument("--write-probes", metavar="PATH", help="write the probe map that matches, and exit")
    a, _ = ap.parse_known_args(argv)     # the server may hand over rtl_433's own flags too; they mean nothing here
    if a.write_probes:
        with open(a.write_probes, "w", encoding="utf-8") as f:
            json.dump(OURS, f, indent=2)
        return 0
    print(f"rtl_433 version simulated, scenario {a.scenario}", file=sys.stderr, flush=True)
    start = time.monotonic()
    for t, pkt in packets(a.scenario, a.seed, a.hours * 3600.0):
        wait = start + t / max(a.speed, 0.01) - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        line = {"time": datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f"), **pkt}
        sys.stdout.write(json.dumps(line) + "\n")
        sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
