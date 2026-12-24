"""Every device that sends a temperature to a receiver, ours or not (#114).

A radio program prints each packet it decodes, but only the packets of mapped probes reach a cook. This keeps the
rest (a packet with no temperature is skipped by `parse_message`, so a device that sends none is not listed): one entry per device with when it was first and last heard, how often, and how strong. It does not know
what kind of receiver heard a device, so a Bluetooth reader can feed it the same way: `transport` says which
(`rtl_433` now), and `device_id` is a radio id or, later, a Bluetooth address.

Only signals and times are kept, never temperatures. Memory is bounded: ten minutes of packets per device, and the
`MAX_DEVICES` most recently heard devices.
"""
from __future__ import annotations

import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from . import device_models

# The same limits as the page's `LINK` (web/js/util.js: weakGapS, lostGapS, weakSnrDb); tests/test_heard.py checks they match.
WEAK_GAP_S = 90.0          # silent this long: weak
LOST_GAP_S = 180.0         # silent this long: lost
WEAK_SNR_DB = 10.0         # a signal-to-noise ratio under this (rtl_433's scale) is weak
# A guess, not yet from data: a signal this much weaker than its own best over five minutes is worth a hint. The best
# is only from this run of the server. Distance, a closed oven door or a tired battery can all cause it. Limits of the
# guess: in 4,795 packets from our logs (Dec 20 to 23) nothing was weaker than -12.1 dB, which looks like rtl_433's
# detection floor, and our best five-minute averages are -2.3 to +1.4 dB, so a 10 dB drop can only show up when a probe
# is almost out of range. The logs hold no battery change, so they cannot say whether signal follows a dying battery.
DROP_HINT_DB = 10.0
BEST_NEEDS = 8             # packets in the window before an average counts

WINDOW = timedelta(minutes=5)      # packets a minute is counted over this long
KEEP = timedelta(minutes=10)       # signal is remembered this long, for the weakest recent value
MAX_DEVICES = 500


@dataclass(frozen=True)
class Sighting:
    """One packet heard."""
    transport: str                    # which kind of receiver: "rtl_433"
    model: str
    device_id: str
    t: datetime
    rssi_db: float | None = None
    snr_db: float | None = None
    scale: str | None = None          # what the signal numbers are measured against ("dbfs": rtl_433's own)
    band: str | None = None           # "433.92M"
    battery_pct: float | None = None  # only for a device that reports one


def _hint(drop: float | None, spec: device_models.DeviceModel | None) -> str | None:
    if drop is None or drop < DROP_HINT_DB:
        return None
    why = "the distance, the oven door or the battery" if spec is None or not spec.battery_reported else "the distance or the oven door"
    return f"Signal is {drop:.0f} dB weaker than its best this run. It may be {why}."


class _Device:
    def __init__(self, s: Sighting):
        self.transport, self.model, self.device_id = s.transport, s.model, s.device_id
        self.first = self.last = s.t
        self.total = 0
        self.recent: deque[tuple[datetime, float | None]] = deque()
        self.rssi = self.snr = self.scale = self.band = self.battery = None
        self.best_avg: float | None = None   # the highest five-minute average signal so far

    def add(self, s: Sighting) -> None:
        self.total += 1
        self.last = max(self.last, s.t)
        self.recent.append((s.t, s.rssi_db))
        while self.recent and s.t - self.recent[0][0] > KEEP:
            self.recent.popleft()
        if s.rssi_db is not None:
            self.rssi = s.rssi_db
            avg = self.avg_rssi(s.t)
            if avg is not None and (self.best_avg is None or avg > self.best_avg):
                self.best_avg = avg
        if s.snr_db is not None:
            self.snr = s.snr_db
        self.scale = s.scale or self.scale
        self.band = s.band or self.band
        if s.battery_pct is not None:
            self.battery = s.battery_pct

    def avg_rssi(self, now: datetime) -> float | None:
        r = [x for t, x in self.recent if x is not None and now - t <= WINDOW]
        return round(sum(r) / len(r), 2) if len(r) >= BEST_NEEDS else None


class HeardRegistry:
    """Thread-safe: receivers add from their own threads, the server reads from another."""

    def __init__(self) -> None:
        self._devices: dict[tuple[str, str, str], _Device] = {}
        self._lock = threading.Lock()

    def observe(self, s: Sighting) -> None:
        key = (s.transport, s.model, s.device_id)
        with self._lock:
            d = self._devices.get(key)
            if d is None:
                if len(self._devices) >= MAX_DEVICES:
                    del self._devices[min(self._devices, key=lambda k: self._devices[k].last)]
                d = self._devices[key] = _Device(s)
            d.add(s)

    def snapshot(self, now: datetime, ours: Callable[[str, str, str], bool] = lambda *_: False) -> list[dict[str, Any]]:
        """The devices heard, ours first, then the most recently heard. `ours(transport, model, device_id)`: is it
        one of our probes? (The others are neighbors' devices, or ours not yet set up.)"""
        with self._lock:
            devices = list(self._devices.values())
            rows = []
            for d in devices:
                since_first = max((now - d.first).total_seconds() / 60.0, 1.0)
                span = min(WINDOW.total_seconds() / 60.0, since_first)
                in_window = sum(1 for t, _ in d.recent if now - t <= WINDOW)
                weakest = [r for t, r in d.recent if r is not None and now - t <= KEEP]
                gap = max(0.0, (now - d.last).total_seconds())
                avg = d.avg_rssi(now)
                drop = round(d.best_avg - avg, 1) if avg is not None and d.best_avg is not None else None
                spec = device_models.lookup(d.transport, d.model)
                status = ("lost" if gap >= LOST_GAP_S else "weak" if gap >= WEAK_GAP_S
                          or (d.scale == "dbfs" and d.snr is not None and d.snr < WEAK_SNR_DB) else "connected")
                ours_here = bool(ours(d.transport, d.model, d.device_id))   # a neighbor's TP12 decode may be another model
                rows.append({
                    "transport": d.transport, "model": d.model, "device_id": d.device_id, "band": d.band,
                    "ours": bool(ours(d.transport, d.model, d.device_id)),
                    "first_heard": d.first.isoformat(), "last_heard": d.last.isoformat(),
                    "seconds_since": max(0.0, round((now - d.last).total_seconds(), 1)),
                    "packets": d.total, "packets_per_min": round(in_window / span, 1),
                    "rssi_db": d.rssi, "rssi_weakest_db": min(weakest, default=None), "snr_db": d.snr,
                    "signal_scale": d.scale, "battery_pct": d.battery, "status": status,
                    "rssi_avg_db": avg, "signal_drop_db": drop, "hint": _hint(drop, spec),
                    "name": (spec.name if ours_here else f"{spec.name} or a similar model") if spec else None, "tested": spec.tested if spec else None,
                    "battery_reported": spec.battery_reported if spec else None})
        rows.sort(key=lambda r: (not r["ours"], r["seconds_since"]))
        return rows
