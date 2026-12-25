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


class _Device:
    def __init__(self, s: Sighting):
        self.transport, self.model, self.device_id = s.transport, s.model, s.device_id
        self.first = self.last = s.t
        self.total = 0
        self.recent: deque[tuple[datetime, float | None]] = deque()
        self.rssi = self.snr = self.scale = self.band = self.battery = None

    def add(self, s: Sighting) -> None:
        self.total += 1
        self.last = max(self.last, s.t)
        self.recent.append((s.t, s.rssi_db))
        while self.recent and s.t - self.recent[0][0] > KEEP:
            self.recent.popleft()
        if s.rssi_db is not None:
            self.rssi = s.rssi_db
        if s.snr_db is not None:
            self.snr = s.snr_db
        self.scale = s.scale or self.scale
        self.band = s.band or self.band
        if s.battery_pct is not None:
            self.battery = s.battery_pct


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
                rows.append({
                    "transport": d.transport, "model": d.model, "device_id": d.device_id, "band": d.band,
                    "ours": bool(ours(d.transport, d.model, d.device_id)),
                    "first_heard": d.first.isoformat(), "last_heard": d.last.isoformat(),
                    "seconds_since": max(0.0, round((now - d.last).total_seconds(), 1)),
                    "packets": d.total, "packets_per_min": round(in_window / span, 1),
                    "rssi_db": d.rssi, "rssi_weakest_db": min(weakest, default=None), "snr_db": d.snr,
                    "signal_scale": d.scale, "battery_pct": d.battery})
        rows.sort(key=lambda r: (not r["ours"], r["seconds_since"]))
        return rows
