"""rtl_433 ingest: ThermoPro TP-08S / TP-07S / TP-829B radio packets -> `Reading`s.

How the radio side works (see docs/RADIO_SETUP.md for details and sources):

* rtl_433 decoder 97, "ThermoPro TP08/TP12/TP20 thermometer" (src/devices/thermopro_tp12.c)
  emits ``{"model": "Thermopro-TP12", "id": <0-255>, "temperature_1_C": .., "temperature_2_C": .., "mic": "CRC"}``.
  This is the decoder for the 2-probe TP-08(S). Probe 1 is labelled "Food", probe 2 "Barbecue".
* rtl_433 decoder 84, "Thermopro TP11 Thermometer" (src/devices/thermopro_tp11.c)
  emits ``{"model": "Thermopro-TP11", "id": <0-4095>, "temperature_C": .., "mic": "CRC"}``.
  Users report the 1-probe TP-07 decodes with it; TP-07S is not confirmed.
* Both encode temperature as ``(raw - 200) / 10`` degC with a 12-bit raw value, so the
  representable range is -20.0 .. 389.5 degC. An unplugged probe reads exactly 320.0 degC
  (seen on a TP-08S and a TP-07S); that and values outside a plausible window are dropped.
* rtl_433 decoder 259, "ThermoPro Meat Thermometers, TP829B 4 probes with temp only"
  (src/devices/thermopro_tp82xb.c), on 915 MHz, emits ``{"model": "ThermoPro-TP829b", "id": <0-255>,
  "temperature_1_C" .. "temperature_4_C", "flags": .., "mic": "CHECKSUM"}`` about every 4 s.
  It encodes ``(raw - 500) / 10`` degC and leaves out the key of an unplugged probe (raw 0xedd);
  ``parse_message`` marks the missing probes as unplugged.
* The 433 MHz and 915 MHz transmitters need different tuning. With one dongle, ``radio_args``
  makes rtl_433 hop between the bands when the probe map holds both (see ``HOP_DWELL_S``).
* The id is random and changes whenever the transmitter batteries are replaced.
  ``AutoRelinker`` follows a transmitter to its new id automatically when that is
  unambiguous; otherwise re-run ``discover``.

Layers in this module:

1. ``parse_message`` / ``parse_line``: pure functions, JSON line -> ``DeviceMessage`` /
   list of ``Reading``.
2. ``ProbeMap``: (model, id, channel, probe index) -> (probe_id, ProbeRole), stored as JSON.
3. ``Rtl433Source``: runs rtl_433 as a subprocess (restarting it if it dies), or replays a
   file / stdin, and yields ``Reading``s or calls a callback.
4. CLI: ``python -m roastcmd.ingest.rtl433 discover|listen|replay``.

Standard library only.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import queue
import re
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO

from roastcmd.models import ProbeRole, Reading, Signal

log = logging.getLogger(__name__)

SOURCE_NAME = "rtl_433"

# rtl_433 "model" strings for the decoders that handle the user's hardware.
MODEL_TP12 = "Thermopro-TP12"  # TP-08 / TP-08S, TP-12, TP-20 (2 probes)
MODEL_TP11 = "Thermopro-TP11"  # TP-11, reportedly TP-07 (1 probe); TP-07S unconfirmed
MODEL_TP829B = "ThermoPro-TP829b"  # TP-829B / TP-829 (4 probes, 915 MHz)

# Models treated as "ThermoPro meat thermometers" by discover. Anything else is a neighbor.
THERMOPRO_MODELS: dict[str, int] = {MODEL_TP12: 2, MODEL_TP11: 1, MODEL_TP829B: 4}

# Where each model transmits, and its rtl_433 decoder number (rtl_433 25.12).
BAND_433 = "433.92M"
BAND_915 = "915M"
MODEL_BAND: dict[str, str] = {MODEL_TP12: BAND_433, MODEL_TP11: BAND_433, MODEL_TP829B: BAND_915}
MODEL_DECODER: dict[str, int] = {MODEL_TP11: 84, MODEL_TP12: 97, MODEL_TP829B: 259}

DEFAULT_EXE = "rtl_433"
# -R 84 / -R 97 restrict decoding to the two ThermoPro decoders: fewer false positives from
# neighbors' gear and less CPU. -M time:iso:usec gives local wall-clock ISO timestamps; the
# time:unix variants are broken in the rtl_433 25.12 Windows build (verified 2026-12-13).
DEFAULT_ARGS: tuple[str, ...] = (
    "-f", "433.92M",
    "-R", "84",
    "-R", "97",
    "-F", "json",
    "-M", "time:iso:usec",
    # -M level adds rssi, snr and noise (dB, relative to the receiver's full scale) to each
    # event, for the probe signal display (#48). Decoding is unchanged.
    "-M", "level",
    # Fixed tuner gain: auto gain let only ~1 TP-07S packet/min through vs 4-5/min at gain 30
    # (measured 2026-12-13, NESDR Smart v5 a few feet from the transmitters). Try 49.6 if the
    # closed oven weakens the signal too much.
    "-g", "30",
)

# 915 MHz only (a probe map with just a TP-829B). rtl_433 25.12 switches to a 1 MS/s sample rate
# for any frequency above 800 MHz unless -s is given, and decoded nothing from the TP-829B that way
# (2026-12-20); at 250k it heard every packet. Gain 40 measured the same day.
ARGS_915: tuple[str, ...] = (
    "-f", BAND_915,
    "-s", "250k",  # after -f, see radio_args
    "-R", "259",
    "-F", "json",
    "-M", "time:iso:usec",
    "-M", "level",
    "-g", "40",
)

# Both bands with one dongle: rtl_433 hops between them, staying ``HOP_DWELL_S[band]`` seconds on
# each (repeated -f, with one -H per -f in the same order). 915 MHz gets the longer stay because the
# TP-829B carries the meat probes; the 433 MHz stay must cover at least one TP-08S / TP-07S
# transmission (about every 12 s), so a 433 MHz probe is heard about once a cycle.
HOP_DWELL_S: dict[str, float] = {BAND_915: 45.0, BAND_433: 15.0}
HOP_GAIN = "30"  # 433 MHz SNR 25 dB at 30 vs 18 at 40, 915 MHz the same (2026-12-20)
MIN_433_DWELL_S = 13.0

# Plausibility window. The raw encoding spans -20.0..389.5 C; raw 0 (-20.0 C) and raw 0xFFF
# (389.5 C) are the likely "probe unplugged" / open-thermistor values. ThermoPro rates its
# probes 0..300 C (32..572 F). Anything outside this window is treated as "no probe".
DEFAULT_MIN_VALID_C = -19.5
DEFAULT_MAX_VALID_C = 330.0
# Seen on real hardware: the TP-08S and TP-07S send exactly 320.0 C (608 F) for a jack with no
# probe in it, also for a single packet when a plug loses contact (2026-12-19).
UNPLUGGED_C = 320.0
KNOWN_SENTINELS_C: frozenset[float] = frozenset({-20.0, UNPLUGGED_C, 389.5})

DEFAULT_DEDUPE_WINDOW_S = 4.0  # from the first copy of a payload (#111)
DEFAULT_PROBE_MAP_PATH = Path("data/probes.json")

_TEMP_KEY = re.compile(r"^temperature(?:_(\d+))?_([CF])$")


# --------------------------------------------------------------------------------------
# Parsed packet
# --------------------------------------------------------------------------------------

@dataclass(frozen=True)
class DeviceMessage:
    """One decoded rtl_433 event, normalized.

    ``temps_c`` maps 1-based probe index -> degC, or None when the probe looks unplugged.
    """

    model: str
    id: str
    channel: str | None
    temps_c: dict[int, float | None]
    t: datetime | None  # absolute time from the packet, if it carried one
    raw: dict[str, Any] = field(default_factory=dict, compare=False, repr=False)
    signal: Signal | None = field(default=None, compare=False)  # from -M level, if present

    @property
    def device_key(self) -> tuple[str, str, str | None]:
        return (self.model, self.id, self.channel)

    @property
    def is_thermopro(self) -> bool:
        return self.model in THERMOPRO_MODELS


def c_to_f(temp_c: float) -> float:
    return round(temp_c * 9.0 / 5.0 + 32.0, 2)


def f_to_c(temp_f: float) -> float:
    return (temp_f - 32.0) * 5.0 / 9.0


def is_valid_temp_c(
    temp_c: float,
    min_valid_c: float = DEFAULT_MIN_VALID_C,
    max_valid_c: float = DEFAULT_MAX_VALID_C,
) -> bool:
    if not math.isfinite(temp_c):
        return False
    if any(abs(temp_c - s) < 0.05 for s in KNOWN_SENTINELS_C):
        return False
    return min_valid_c <= temp_c <= max_valid_c


def parse_time(value: Any) -> datetime | None:
    """Parse rtl_433's "time" meta field into an aware datetime, or None.

    Handles ``-M time`` ("2026-12-13 10:00:00", local, naive), ``time:iso``,
    ``time:tz``/``utc`` offsets, ``time:usec``, ``time:unix`` (number or numeric string), and
    returns None for file-relative stamps ("@0.279980s").
    """
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return _sane(datetime.fromtimestamp(float(value), tz=timezone.utc).astimezone())
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s or s.startswith("@"):
        return None
    try:
        return _sane(datetime.fromtimestamp(float(s), tz=timezone.utc).astimezone())
    except ValueError:
        pass
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.astimezone()  # rtl_433's default is local wall-clock time
    return _sane(dt)


# The rtl_433 25.12 Windows build emits broken unix stamps (e.g. ".860014" for time:unix:usec,
# "" for time:unix), which would parse as 1970. Reject implausible times so the caller falls
# back to the receive time.
_MIN_PLAUSIBLE = datetime(2020, 1, 1, tzinfo=timezone.utc)


def _sane(dt: datetime) -> datetime | None:
    return dt if dt >= _MIN_PLAUSIBLE else None


def _norm_id(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return str(value)


def parse_message(
    obj: dict[str, Any] | str,
    *,
    min_valid_c: float = DEFAULT_MIN_VALID_C,
    max_valid_c: float = DEFAULT_MAX_VALID_C,
) -> DeviceMessage | None:
    """Normalize one rtl_433 JSON event. Returns None for non-events / non-temperature data.

    Accepts both native (``temperature_C``) and ``-C customary`` (``temperature_F``) keys.
    """
    if isinstance(obj, str):
        obj = obj.strip()
        if not obj.startswith("{"):
            return None  # rtl_433 banner / log text that leaked into stdout
        try:
            obj = json.loads(obj)
        except json.JSONDecodeError:
            return None
    if not isinstance(obj, dict):
        return None
    model = obj.get("model")
    dev_id = _norm_id(obj.get("id"))
    if not isinstance(model, str) or dev_id is None:
        return None  # stats/noise reports and other meta lines have no model/id

    temps_c: dict[int, float | None] = {}
    seen_c: set[int] = set()
    for key, value in obj.items():
        m = _TEMP_KEY.match(key)
        if not m or isinstance(value, bool) or not isinstance(value, (int, float)):
            continue
        idx = int(m.group(1)) if m.group(1) else 1
        unit = m.group(2)
        if unit == "F":
            if idx in seen_c:
                continue  # prefer Celsius when both are present
            temp_c = f_to_c(float(value))
        else:
            seen_c.add(idx)
            temp_c = float(value)
        temps_c[idx] = temp_c if is_valid_temp_c(temp_c, min_valid_c, max_valid_c) else None
    if model == MODEL_TP829B:
        # rtl_433 leaves out an unplugged probe's key; a packet with all four unplugged still
        # shows the transmitter is on the air.
        for idx in range(1, THERMOPRO_MODELS[model] + 1):
            temps_c.setdefault(idx, None)
    if not temps_c:
        return None

    channel = obj.get("channel")
    return DeviceMessage(
        model=model,
        id=dev_id,
        channel=None if channel is None else str(channel),
        temps_c=dict(sorted(temps_c.items())),
        t=parse_time(obj.get("time")),
        raw=obj,
        signal=parse_signal(obj),
    )


def _db(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def parse_signal(obj: dict[str, Any]) -> Signal | None:
    """The ``-M level`` fields of one event, or None when the line has none of them."""
    rssi, snr, noise = _db(obj.get("rssi")), _db(obj.get("snr")), _db(obj.get("noise"))
    if rssi is None and snr is None and noise is None:
        return None
    return Signal(scale="dbfs", rssi_db=rssi, snr_db=snr, noise_db=noise)


# --------------------------------------------------------------------------------------
# Probe map
# --------------------------------------------------------------------------------------

@dataclass(frozen=True)
class ProbeAssignment:
    model: str
    id: str | None        # None = any id for this model (only safe with no neighbors)
    probe: int            # 1-based probe index within the device
    probe_id: str
    role: ProbeRole
    channel: str | None = None  # None = any / not applicable (ThermoPro has no channel)
    label: str = ""

    def matches(self, msg: DeviceMessage, probe: int) -> bool:
        return (
            self.model == msg.model
            and self.probe == probe
            and (self.id is None or self.id == msg.id)
            and (self.channel is None or self.channel == msg.channel)
        )

    def to_dict(self) -> dict[str, Any]:
        id_out: Any = self.id
        if id_out is not None and id_out.lstrip("-").isdigit():
            id_out = int(id_out)
        return {
            "model": self.model,
            "id": id_out,
            "channel": self.channel,
            "probe": self.probe,
            "probe_id": self.probe_id,
            "role": self.role.value,
            "label": self.label,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> ProbeAssignment:
        return cls(
            model=str(d["model"]),
            id=_norm_id(d.get("id")),
            probe=int(d.get("probe", 1)),
            probe_id=str(d["probe_id"]),
            role=ProbeRole(d["role"]),
            channel=_norm_id(d.get("channel")),
            label=str(d.get("label", "")),
        )


class ProbeMap:
    """Which physical probe is which. Exact-id entries win over wildcard (id=None) entries."""

    def __init__(self, assignments: Iterable[ProbeAssignment] = ()):
        self.assignments: list[ProbeAssignment] = list(assignments)

    def __len__(self) -> int:
        return len(self.assignments)

    def lookup(self, msg: DeviceMessage, probe: int) -> ProbeAssignment | None:
        exact = [a for a in self.assignments if a.id is not None and a.matches(msg, probe)]
        if exact:
            return exact[0]
        wild = [a for a in self.assignments if a.id is None and a.matches(msg, probe)]
        return wild[0] if wild else None

    def knows_device(self, msg: DeviceMessage) -> bool:
        return any(a.matches(msg, p) for a in self.assignments for p in msg.temps_c)

    def to_dict(self) -> dict[str, Any]:
        return {"version": 1, "probes": [a.to_dict() for a in self.assignments]}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> ProbeMap:
        return cls(ProbeAssignment.from_dict(p) for p in d.get("probes", []))

    @classmethod
    def load(cls, path: str | Path) -> ProbeMap:
        """Raises ValueError if two probes share a probe_id: their readings would be mixed up."""
        with open(path, encoding="utf-8") as f:
            pm = cls.from_dict(json.load(f))
        seen: dict[str, ProbeAssignment] = {}
        for a in pm.assignments:
            if a.probe_id in seen:
                b = seen[a.probe_id]
                raise ValueError(f"probe_id {a.probe_id!r} is used twice ({b.model} id={b.id} probe {b.probe} "
                                 f"and {a.model} id={a.id} probe {a.probe}): give each probe its own name")
            seen[a.probe_id] = a
        return pm

    def save(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")
        tmp.replace(path)

    def merged_with(self, newer: ProbeMap) -> ProbeMap:
        """Entries from ``newer`` replace older ones with the same probe_id or same key."""
        def key(a: ProbeAssignment) -> tuple[Any, ...]:
            return (a.model, a.id, a.channel, a.probe)
        new_ids = {a.probe_id for a in newer.assignments}
        new_keys = {key(a) for a in newer.assignments}
        kept = [a for a in self.assignments
                if a.probe_id not in new_ids and key(a) not in new_keys]
        return ProbeMap(kept + newer.assignments)


# --------------------------------------------------------------------------------------
# Dedupe + line -> Readings
# --------------------------------------------------------------------------------------

class Deduper:
    """Drops repeats of the same device payload within ``window_s`` seconds of its first copy.

    ThermoPro transmitters send each measurement as a burst of repeated rows; rtl_433 usually
    reports one event per burst but can report several (split bursts, multipath, a second
    receiver). A changed temperature is never treated as a duplicate. The window runs from the
    copy that was let through, not the latest one, so a steady probe on a transmitter that sends
    more often than ``window_s`` (the TP-829B, about every 4 s) still gets a reading through at
    least every ``window_s`` or so (#111).
    """

    def __init__(self, window_s: float = DEFAULT_DEDUPE_WINDOW_S):
        self.window_s = window_s
        # device -> (payload, time of the copy let through)
        self._last: dict[tuple[Any, ...], tuple[tuple[Any, ...], float]] = {}

    def is_duplicate(self, msg: DeviceMessage, t: datetime) -> bool:
        payload = tuple(sorted(msg.temps_c.items()))
        ts = t.timestamp()
        prev = self._last.get(msg.device_key)
        if prev is not None and prev[0] == payload and 0 <= ts - prev[1] <= self.window_s:
            return True
        self._last[msg.device_key] = (payload, ts)
        return False


def message_to_readings(
    msg: DeviceMessage,
    probe_map: ProbeMap,
    t: datetime,
) -> list[Reading]:
    out: list[Reading] = []
    for probe, temp_c in msg.temps_c.items():
        if temp_c is None:
            continue
        a = probe_map.lookup(msg, probe)
        if a is None:
            continue
        out.append(Reading(t=t, probe_id=a.probe_id, role=a.role,
                           temp_f=c_to_f(temp_c), source=SOURCE_NAME, signal=msg.signal))
    return out


def parse_line(
    line: str | dict[str, Any],
    probe_map: ProbeMap,
    *,
    received_at: datetime | None = None,
    deduper: Deduper | None = None,
    prefer_received_time: bool = False,
    min_valid_c: float = DEFAULT_MIN_VALID_C,
    max_valid_c: float = DEFAULT_MAX_VALID_C,
) -> list[Reading]:
    """One rtl_433 JSON line -> zero or more Readings.

    Returns [] for blank/garbage lines, unknown (neighbor) devices, unmapped probes,
    unplugged probes, and duplicates (when a ``deduper`` is given).

    Timestamp: the packet's own absolute ``time`` if present (so replays keep their original
    timing), else ``received_at``, else now. ``prefer_received_time`` flips that order.
    """
    msg = parse_message(line, min_valid_c=min_valid_c, max_valid_c=max_valid_c)
    if msg is None:
        return []
    if prefer_received_time:
        t = received_at or msg.t
    else:
        t = msg.t or received_at
    if t is None:
        t = datetime.now().astimezone()
    if not probe_map.knows_device(msg):
        return []  # neighbor's weather station, car key fob, etc.
    if deduper is not None and deduper.is_duplicate(msg, t):
        return []
    return message_to_readings(msg, probe_map, t)


# --------------------------------------------------------------------------------------
# Bands: which rtl_433 arguments a probe map needs
# --------------------------------------------------------------------------------------

def bands_of(probe_map: ProbeMap) -> list[str]:
    """The bands the mapped transmitters use, 915 MHz first. Unknown models count as 433 MHz."""
    bands = {MODEL_BAND.get(a.model, BAND_433) for a in probe_map.assignments}
    return [b for b in (BAND_915, BAND_433) if b in bands]


def parse_dwell(text: str) -> dict[str, float]:
    """``"915:45,433:15"`` -> {BAND_915: 45.0, BAND_433: 15.0}. Raises ValueError."""
    names = {"915": BAND_915, "433": BAND_433}
    out: dict[str, float] = {}
    for part in text.split(","):
        band, sep, secs = part.strip().partition(":")
        if not sep or band.strip() not in names:
            raise ValueError(f"hop dwell {part!r}: write it as 915:SECONDS,433:SECONDS")
        value = float(secs)
        if not math.isfinite(value) or value < 1:
            raise ValueError(f"hop dwell {part!r}: seconds must be 1 or more")
        out[names[band.strip()]] = value
    return out


def radio_args(
    probe_map: ProbeMap,
    *,
    dwell_s: dict[str, float] | None = None,
    gain: float | None = None,
) -> list[str]:
    """rtl_433 arguments for the bands the probe map uses.

    433 MHz only: ``DEFAULT_ARGS`` unchanged. 915 MHz only: ``ARGS_915``. Both: hop between them,
    915 MHz first, ``-H`` per band from ``dwell_s`` (default ``HOP_DWELL_S``), every decoder on.
    ``gain`` replaces the -g value.
    """
    bands = bands_of(probe_map)
    if bands == [BAND_915]:
        args = list(ARGS_915)
    elif bands == [BAND_915, BAND_433]:
        dwell = {**HOP_DWELL_S, **(dwell_s or {})}
        if dwell[BAND_433] < MIN_433_DWELL_S:
            log.warning("433 MHz dwell %.0f s is shorter than one TP-08S / TP-07S transmission "
                        "(about 12 s): oven probes may go unheard", dwell[BAND_433])
        args = []
        for band in bands:
            args += ["-f", band]
        for band in bands:
            args += ["-H", f"{dwell[band]:g}"]
        # -s after the -f: rtl_433 25.12 switches to 1 MS/s when it reads a -f above 800 MHz while
        # the rate is still 250k, so "-s 250k -f 915M" ends up at 1 MS/s and hears no TP-829B
        # (measured 2026-12-20). It prints a "New defaults active" note either way.
        args += ["-s", "250k"]
        for decoder in sorted(MODEL_DECODER.values()):
            args += ["-R", str(decoder)]
        args += ["-F", "json", "-M", "time:iso:usec", "-M", "level", "-g", HOP_GAIN]
    else:
        args = list(DEFAULT_ARGS)
    if gain is not None:
        args[args.index("-g") + 1] = f"{gain:g}"
    return args


def hop_cycle_s(args: Iterable[str]) -> float:
    """Seconds for one round of all bands when ``args`` make rtl_433 hop, else 0."""
    args = list(args)
    freqs = sum(1 for a in args if a == "-f")
    if freqs < 2:
        return 0.0
    hops: list[float] = []
    for a, b in zip(args, args[1:]):
        if a == "-H":
            try:
                hops.append(float(b))
            except ValueError:
                return 0.0
    if not hops:
        hops = [600.0]  # rtl_433's default hop interval
    hops += [hops[-1]] * (freqs - len(hops))  # rtl_433 reuses the last -H for the rest
    return sum(hops[:freqs])


def relink_silence_s(args: Iterable[str], base_s: float = 120.0) -> float:
    """How long a mapped transmitter must be silent before a newcomer can replace it.

    While hopping, a 433 MHz transmitter is unheard for most of each cycle (and a whole cycle
    when one packet is lost), which is not a battery change: wait three cycles.
    """
    return max(base_s, 3.0 * hop_cycle_s(args))


# --------------------------------------------------------------------------------------
# Battery-change auto-detection
# --------------------------------------------------------------------------------------

class AutoRelinker:
    """Follows a transmitter to its new random id after a battery change.

    ThermoPro transmitters pick a new random id whenever their batteries are replaced. When a
    ThermoPro of a model we have mapped shows up under an unknown id, it is adopted as ours if:

    * the mapped id for that model has been silent for ``silence_s`` (or never heard since
      we started listening);
    * the newcomer has sent at least ``confirm_packets`` separate transmissions within
      ``confirm_window_s`` (a single burst can produce several rtl_433 events);
    * it is the only unknown transmitter of that model currently on the air (otherwise it
      might be a neighbor's: we warn and wait instead of guessing);
    * if we heard the old id recently (``recent_s``), each probe's temperature is close to
      where that probe left off (``continuity_f``): swapping batteries mid-cook doesn't
      change the roast's temperature.

    On adoption every assignment for the old id is rewritten to the new id, the probe map is
    saved (when ``save_path`` is set), and ``on_relink(model, old_id, new_id)`` is called.
    Only one transmitter per model is supported (true for the TP-08S + TP-07S setup).
    """

    def __init__(
        self,
        probe_map: ProbeMap,
        *,
        silence_s: float = 120.0,
        confirm_packets: int = 2,
        confirm_window_s: float = 180.0,
        min_packet_gap_s: float = 5.0,
        recent_s: float = 1800.0,
        continuity_f: dict[ProbeRole, float] | None = None,
        save_path: str | Path | None = None,
        on_relink: Callable[[str, str, str], None] | None = None,
        on_warning: Callable[[str], None] | None = None,
    ):
        self.probe_map = probe_map
        self.silence_s = silence_s
        self.confirm_packets = confirm_packets
        self.confirm_window_s = confirm_window_s
        self.min_packet_gap_s = min_packet_gap_s
        self.recent_s = recent_s
        self.continuity_f = continuity_f or {ProbeRole.MEAT: 20.0, ProbeRole.AMBIENT: 80.0}
        self.save_path = None if save_path is None else Path(save_path)
        self.on_relink = on_relink
        self.on_warning = on_warning
        self.started: datetime | None = None
        self.last_heard: dict[tuple[str, str], datetime] = {}
        self.candidates: dict[tuple[str, str], list[datetime]] = {}
        self.last_temp: dict[str, tuple[datetime, float]] = {}
        self._warned: set[tuple[Any, ...]] = set()

    def _warn_once(self, key: tuple[Any, ...], text: str) -> None:
        if key in self._warned:
            return
        self._warned.add(key)
        log.warning(text)
        if self.on_warning is not None:
            self.on_warning(text)

    def heard_mapped(self, msg: DeviceMessage, t: datetime, readings: Iterable[Reading]) -> None:
        if self.started is None:
            self.started = t
        self.last_heard[(msg.model, msg.id)] = t
        for r in readings:
            self.last_temp[r.probe_id] = (t, r.temp_f)

    def _mapped_ids(self, model: str) -> set[str]:
        return {a.id for a in self.probe_map.assignments if a.model == model and a.id is not None}

    def consider(self, msg: DeviceMessage, t: datetime) -> bool:
        """Called for an unmapped message. Returns True if it was adopted (map updated)."""
        if self.started is None:
            self.started = t
        if not msg.is_thermopro:
            return False
        ids = self._mapped_ids(msg.model)
        if len(ids) != 1:
            return False  # model not ours, or several transmitters of one model: no guessing
        old = next(iter(ids))
        # Count separate transmissions from the newcomer.
        key = (msg.model, msg.id)
        times = [x for x in self.candidates.get(key, []) if (t - x).total_seconds() <= self.confirm_window_s]
        if not times or (t - times[-1]).total_seconds() >= self.min_packet_gap_s:
            times.append(t)
        self.candidates[key] = times
        last_old = self.last_heard.get((msg.model, old), self.started)
        if (t - last_old).total_seconds() < self.silence_s:
            return False  # ours is still on the air: the newcomer is a neighbor
        if len(times) < self.confirm_packets:
            return False
        active = [k for k, v in self.candidates.items()
                  if k[0] == msg.model and k != (msg.model, old) and v
                  and (t - v[-1]).total_seconds() <= self.confirm_window_s]
        if len(active) != 1:
            self._warn_once(("ambiguous", msg.model, tuple(sorted(a[1] for a in active))),
                            f"{msg.model}: several unknown transmitters on the air "
                            f"(ids {', '.join(sorted(a[1] for a in active))}); not guessing which is "
                            "yours. Re-run discover (hot-water test).")
            return False
        for probe, temp_c in msg.temps_c.items():
            if temp_c is None:
                continue
            a = next((x for x in self.probe_map.assignments
                      if x.model == msg.model and x.id == old and x.probe == probe), None)
            if a is None or a.probe_id not in self.last_temp:
                continue
            lt, lf = self.last_temp[a.probe_id]
            if (t - lt).total_seconds() <= self.recent_s and abs(c_to_f(temp_c) - lf) > self.continuity_f[a.role]:
                self._warn_once(("jump", msg.model, msg.id),
                                f"{msg.model} id={msg.id} could be yours after a battery change, but "
                                f"{a.probe_id} would jump {lf:.0f} -> {c_to_f(temp_c):.0f} F; not adopting it. "
                                "Re-run discover if it is yours.")
                return False
        self.probe_map.assignments = [
            replace(x, id=msg.id) if (x.model == msg.model and x.id == old) else x
            for x in self.probe_map.assignments
        ]
        self.last_heard[key] = t
        for k in [k for k in self.candidates if k[0] == msg.model]:
            del self.candidates[k]
        if self.save_path is not None:
            try:
                self.probe_map.save(self.save_path)
            except OSError as e:
                log.warning("couldn't save probe map %s: %s", self.save_path, e)
        log.warning("%s: new id %s replaces %s (battery change?); probe map updated",
                    msg.model, msg.id, old)
        if self.on_relink is not None:
            self.on_relink(msg.model, old, msg.id)
        return True


# --------------------------------------------------------------------------------------
# Source
# --------------------------------------------------------------------------------------

class Rtl433NotFound(RuntimeError):
    pass


class Rtl433Source:
    """Yields Readings from a live rtl_433 subprocess or from a replay file / stdin.

    Live::

        src = Rtl433Source(ProbeMap.load("data/probes.json"), exe=r"C:\\rtl_433\\rtl_433.exe")
        for reading in src:            # blocks; restarts rtl_433 if it exits
            engine.add_reading(reading)

    or ``src.start(engine.add_reading)`` to run on a background thread; ``src.stop()``.

    Replay: ``Rtl433Source(pm, input_path="cook.jsonl")`` (``"-"`` = stdin). Replay ends at
    EOF; it does not restart.

    ``raw_log_path``: every raw JSON line from rtl_433 is appended there (useful to keep under
    data/cooks/<cook_id>/ for the backtester).
    """

    def __init__(
        self,
        probe_map: ProbeMap,
        *,
        exe: str = DEFAULT_EXE,
        args: Iterable[str] = DEFAULT_ARGS,
        extra_args: Iterable[str] = (),
        input_path: str | Path | None = None,
        input_stream: TextIO | None = None,
        dedupe_window_s: float = DEFAULT_DEDUPE_WINDOW_S,
        restart_delay_s: float = 5.0,
        max_restarts: int | None = None,
        raw_log_path: str | Path | None = None,
        on_unmapped: Callable[[DeviceMessage], None] | None = None,
        min_valid_c: float = DEFAULT_MIN_VALID_C,
        max_valid_c: float = DEFAULT_MAX_VALID_C,
        relinker: AutoRelinker | None = None,
    ):
        self.probe_map = probe_map
        self.relinker = relinker
        if relinker is not None:
            relinker.probe_map = probe_map
        self.exe = exe
        self.args = list(args) + list(extra_args)
        self.input_path = None if input_path is None else str(input_path)
        self.input_stream = input_stream
        self.deduper = Deduper(dedupe_window_s)
        self.restart_delay_s = restart_delay_s
        self.max_restarts = max_restarts
        self.raw_log_path = None if raw_log_path is None else Path(raw_log_path)
        self.on_unmapped = on_unmapped
        self.min_valid_c = min_valid_c
        self.max_valid_c = max_valid_c
        self.restarts = 0
        self._stop = threading.Event()
        self._proc: subprocess.Popen[str] | None = None
        self._thread: threading.Thread | None = None
        self._warned_unmapped: set[tuple[Any, ...]] = set()

    @property
    def is_replay(self) -> bool:
        return self.input_path is not None or self.input_stream is not None

    @property
    def command(self) -> list[str]:
        return [self.exe, *self.args]

    # -- raw lines --------------------------------------------------------------------

    def iter_lines(self) -> Iterator[tuple[str, datetime]]:
        """(raw line, receive time) from the configured input, restarting rtl_433 as needed."""
        if self.input_stream is not None:
            yield from self._iter_stream(self.input_stream)
            return
        if self.input_path is not None:
            if self.input_path == "-":
                yield from self._iter_stream(sys.stdin)
            else:
                with open(self.input_path, encoding="utf-8", errors="replace") as f:
                    yield from self._iter_stream(f)
            return
        yield from self._iter_subprocess()

    def _iter_stream(self, stream: TextIO) -> Iterator[tuple[str, datetime]]:
        for line in stream:
            if self._stop.is_set():
                return
            yield line, datetime.now().astimezone()

    def _iter_subprocess(self) -> Iterator[tuple[str, datetime]]:
        while not self._stop.is_set():
            try:
                proc = subprocess.Popen(
                    self.command,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    bufsize=1,
                )
            except FileNotFoundError as e:
                raise Rtl433NotFound(
                    f"rtl_433 executable not found: {self.exe!r}. Install it (see "
                    "docs/RADIO_SETUP.md) and pass --exe / exe= with its full path."
                ) from e
            self._proc = proc
            log.info("started rtl_433 (pid %s): %s", proc.pid, " ".join(self.command))
            stderr_tail: list[str] = []
            t_err = threading.Thread(target=self._drain_stderr, args=(proc, stderr_tail),
                                     daemon=True)
            t_err.start()
            assert proc.stdout is not None
            try:
                for line in proc.stdout:
                    yield line, datetime.now().astimezone()
                    if self._stop.is_set():
                        break
            finally:
                self._terminate(proc)
                t_err.join(timeout=2)
                self._proc = None
            if self._stop.is_set():
                return
            log.warning("rtl_433 exited with code %s; last stderr: %s", proc.returncode,
                        " | ".join(stderr_tail[-5:]) or "(none)")
            if self.max_restarts is not None and self.restarts >= self.max_restarts:
                log.error("rtl_433 restart limit (%d) reached; giving up", self.max_restarts)
                return
            self.restarts += 1
            # Dongle unplugged / USB hiccup: wait, then try again.
            if self._stop.wait(self.restart_delay_s):
                return

    @staticmethod
    def _drain_stderr(proc: subprocess.Popen[str], tail: list[str]) -> None:
        if proc.stderr is None:
            return
        for line in proc.stderr:
            line = line.rstrip()
            if line:
                log.debug("rtl_433: %s", line)
                tail.append(line)
                del tail[:-20]

    @staticmethod
    def _terminate(proc: subprocess.Popen[str]) -> None:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)

    # -- messages / readings ------------------------------------------------------------

    def iter_messages(self) -> Iterator[tuple[DeviceMessage, datetime]]:
        """All decoded temperature events (mapped or not), with their best timestamp."""
        raw_log = None
        if self.raw_log_path is not None:
            self.raw_log_path.parent.mkdir(parents=True, exist_ok=True)
            raw_log = open(self.raw_log_path, "a", encoding="utf-8")
        try:
            for line, received in self.iter_lines():
                if raw_log is not None and line.lstrip().startswith("{"):
                    raw_log.write(line if line.endswith("\n") else line + "\n")
                    raw_log.flush()
                msg = parse_message(line, min_valid_c=self.min_valid_c,
                                    max_valid_c=self.max_valid_c)
                if msg is None:
                    continue
                # Live: our receive clock (rtl_433's stamp is the same moment anyway).
                # Replay: the packet's own time, so old cooks keep their timing.
                t = (msg.t or received) if self.is_replay else received
                yield msg, t
        finally:
            if raw_log is not None:
                raw_log.close()

    def __iter__(self) -> Iterator[Reading]:
        for msg, t in self.iter_messages():
            if not self.probe_map.knows_device(msg):
                if self.relinker is None or not self.relinker.consider(msg, t):
                    self._note_unmapped(msg)
                    continue
            if self.deduper.is_duplicate(msg, t):
                continue
            readings = message_to_readings(msg, self.probe_map, t)
            if self.relinker is not None:
                self.relinker.heard_mapped(msg, t, readings)
            yield from readings

    def _note_unmapped(self, msg: DeviceMessage) -> None:
        if not msg.is_thermopro:
            return
        if self.on_unmapped is not None:
            self.on_unmapped(msg)
        if msg.device_key not in self._warned_unmapped:
            self._warned_unmapped.add(msg.device_key)
            log.warning("heard unmapped %s id=%s (%s). New batteries change the id: "
                        "re-run `python -m roastcmd.ingest.rtl433 discover` if this is yours.",
                        msg.model, msg.id, _fmt_temps(msg))

    def run(self, callback: Callable[[Reading], None]) -> None:
        """Blocking: deliver each Reading to ``callback`` until stop() or input ends."""
        for reading in self:
            try:
                callback(reading)
            except Exception:  # a bad consumer must not kill the radio loop
                log.exception("reading callback failed for %r", reading)

    def start(self, callback: Callable[[Reading], None]) -> threading.Thread:
        """Run ``run(callback)`` on a daemon thread."""
        self._stop.clear()
        self._thread = threading.Thread(target=self.run, args=(callback,),
                                        name="rtl433-source", daemon=True)
        self._thread.start()
        return self._thread

    def stop(self, timeout: float | None = 5.0) -> None:
        self._stop.set()
        proc = self._proc
        if proc is not None:
            self._terminate(proc)
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout)


# --------------------------------------------------------------------------------------
# Discover / CLI
# --------------------------------------------------------------------------------------

def _id_sort_key(dev_id: str) -> tuple[int, int | str]:
    return (0, int(dev_id)) if dev_id.lstrip("-").isdigit() else (1, dev_id)


def _fmt_temps(msg: DeviceMessage) -> str:
    parts = []
    for p, c in msg.temps_c.items():
        parts.append(f"p{p}=" + ("--" if c is None else f"{c_to_f(c):.1f}F"))
    return " ".join(parts)


@dataclass
class HeardDevice:
    model: str
    id: str
    channel: str | None
    last: DeviceMessage
    first_seen: datetime
    last_seen: datetime
    count: int = 1
    # last plugged-in temperature per probe (a probe may read "unplugged" in the latest packet)
    last_valid_c: dict[int, float] = field(default_factory=dict)


class DiscoveryTable:
    """Accumulates ThermoPro devices heard during discovery."""

    def __init__(self, include_all: bool = False):
        self.include_all = include_all
        self.devices: dict[tuple[str, str, str | None], HeardDevice] = {}

    def add(self, msg: DeviceMessage, t: datetime) -> None:
        if not (msg.is_thermopro or self.include_all):
            return
        d = self.devices.get(msg.device_key)
        if d is None:
            d = self.devices[msg.device_key] = HeardDevice(msg.model, msg.id, msg.channel,
                                                           msg, t, t)
        else:
            d.last, d.last_seen = msg, t
            d.count += 1
        d.last_valid_c.update({p: c for p, c in msg.temps_c.items() if c is not None})

    @property
    def latest(self) -> datetime | None:
        return max((d.last_seen for d in self.devices.values()), default=None)

    def models_with_several_ids(self) -> list[str]:
        counts: dict[str, int] = {}
        for d in self.devices.values():
            counts[d.model] = counts.get(d.model, 0) + 1
        return sorted(m for m, n in counts.items() if n > 1)

    def render(self, now: datetime | None = None) -> str:
        now = now or datetime.now().astimezone()
        if not self.devices:
            return "(no ThermoPro transmitters heard yet: are they switched on?)"
        rows = ["model             id     probe  temp      packets  last heard"]
        for d in sorted(self.devices.values(), key=lambda d: (d.model, _id_sort_key(d.id))):
            age = (now - d.last_seen).total_seconds()
            for p, c in d.last.temps_c.items():
                temp = "unplugged" if c is None else f"{c_to_f(c):6.1f} F"
                rows.append(f"{d.model:<17} {d.id:<6} {p:<6} {temp:<9} "
                            f"{d.count:<8} {age:4.0f}s ago")
        return "\n".join(rows)


def default_assignment_name(model: str, probe: int, used: set[str]) -> tuple[str, ProbeRole]:
    """Default naming for the intended setup: TP-08S = 2 meat probes, TP-07S = ambient,
    TP-829B = 4 meat probes."""
    if model == MODEL_TP12:
        base, role = "tp08s", ProbeRole.MEAT
    elif model == MODEL_TP829B:
        base, role = "tp829b", ProbeRole.MEAT
    elif model == MODEL_TP11:
        base, role = "tp07s", ProbeRole.AMBIENT
    else:
        base, role = re.sub(r"[^a-z0-9]+", "", model.lower()) or "probe", ProbeRole.MEAT
    n = probe
    while f"{base}-{n}" in used:
        n += 1
    return f"{base}-{n}", role


def build_probe_map(
    table: DiscoveryTable,
    *,
    interactive: bool,
    ask: Callable[[str], str] = input,
    say: Callable[[str], None] = print,
) -> ProbeMap:
    """Turn heard devices into a ProbeMap, asking the user per probe when ``interactive``."""
    used: set[str] = set()
    out: list[ProbeAssignment] = []
    for d in sorted(table.devices.values(), key=lambda d: (d.model, _id_sort_key(d.id))):
        n_probes = THERMOPRO_MODELS.get(d.model, len(d.last.temps_c))
        for probe in range(1, n_probes + 1):
            default_id, default_role = default_assignment_name(d.model, probe, used)
            c = d.last.temps_c.get(probe)
            ever_plugged = probe in d.last_valid_c
            now_txt = "unplugged" if c is None else f"{c_to_f(c):.1f} F"
            probe_id, role, label = default_id, default_role, ""
            if interactive:
                say(f"\n{d.model} id={d.id} probe {probe} (now {now_txt})")
                while True:
                    ans = ask(f"  probe_id [{default_id}] (or 'skip'): ").strip()
                    probe_id = ans or default_id
                    if ans.lower() == "skip" or probe_id not in used:
                        break
                    say(f"  {probe_id} is already used for another probe: pick another name.")
                if ans.lower() == "skip":
                    continue
                ans = ask(f"  role meat/ambient [{default_role.value}]: ").strip().lower()
                if ans.startswith("a"):
                    role = ProbeRole.AMBIENT
                elif ans.startswith("m"):
                    role = ProbeRole.MEAT
                label = ask("  label, e.g. 'center of roast' []: ").strip()
            elif not ever_plugged:
                continue  # auto mode: don't map probes that never reported a temperature
            used.add(probe_id)
            out.append(ProbeAssignment(model=d.model, id=d.id, probe=probe, probe_id=probe_id,
                                       role=role, channel=d.channel, label=label))
    return ProbeMap(out)


def _discover(ns: argparse.Namespace) -> int:
    pm_dummy = ProbeMap()
    src = _make_source(ns, pm_dummy)
    table = DiscoveryTable(include_all=ns.all)
    q: queue.Queue[tuple[DeviceMessage, datetime] | None] = queue.Queue()

    def pump() -> None:
        try:
            for item in src.iter_messages():
                q.put(item)
        except Rtl433NotFound as e:
            print(f"ERROR: {e}", file=sys.stderr)
        finally:
            q.put(None)

    threading.Thread(target=pump, daemon=True).start()
    print(f"Listening for {ns.seconds:.0f} s ({'replay' if src.is_replay else ' '.join(src.command)})")
    print("Tip: dip one probe in hot water (or hold it) and watch which row climbs.\n")
    deadline = time.monotonic() + ns.seconds
    next_print = 0.0
    try:
        while time.monotonic() < deadline:
            try:
                item = q.get(timeout=0.5)
            except queue.Empty:
                item = ...
            if item is None:
                break
            if item is not ...:
                table.add(*item)
            if time.monotonic() >= next_print:
                print(table.render(now=table.latest if src.is_replay else None),
                      end="\n\n", flush=True)
                next_print = time.monotonic() + ns.print_every
    except KeyboardInterrupt:
        print("\n(stopped)")
    finally:
        src.stop(timeout=1)
    print(table.render(now=table.latest if src.is_replay else None))
    if not table.devices:
        print("\nNothing heard. See docs/RADIO_SETUP.md -> Troubleshooting.")
        return 1
    interactive = not ns.auto and sys.stdin.isatty()
    several = table.models_with_several_ids()
    if several:
        print(f"\nNOTE: heard more than one {' / '.join(several)} transmitter; some may be a "
              "neighbor's. Use the hot-water test to tell which ids are yours"
              + ("." if interactive else ", then edit the probe map (or re-run without --auto)."))
    pm = build_probe_map(table, interactive=interactive)
    out = Path(ns.out)
    if ns.merge and out.exists():
        pm = ProbeMap.load(out).merged_with(pm)
    pm.save(out)
    print(f"\nWrote {len(pm)} probe assignment(s) to {out}:")
    for a in pm.assignments:
        print(f"  {a.probe_id:<10} {a.role.value:<8} <- {a.model} id={a.id} probe {a.probe}"
              + (f"  ({a.label})" if a.label else ""))
    return 0


# discover --band: which transmitters to listen for before there is a probe map
_DISCOVER_BANDS: dict[str, tuple[str, ...]] = {"433": (MODEL_TP12,), "915": (MODEL_TP829B,),
                                                "both": (MODEL_TP12, MODEL_TP829B)}


def _make_source(ns: argparse.Namespace, pm: ProbeMap) -> Rtl433Source:
    if ns.rtl_args:
        args = list(ns.rtl_args)
    elif getattr(ns, "band", None) is not None:  # discover: no map yet
        models = _DISCOVER_BANDS[ns.band]
        args = radio_args(ProbeMap(ProbeAssignment(m, None, 1, m, ProbeRole.MEAT) for m in models),
                          dwell_s=getattr(ns, "hop", None))
    else:
        args = radio_args(pm, dwell_s=getattr(ns, "hop", None))
    relinker = None
    if not getattr(ns, "no_relink", False):
        relinker = AutoRelinker(pm, save_path=None if ns.input else getattr(ns, "map", None),
                                silence_s=relink_silence_s(args))
    return Rtl433Source(pm, exe=ns.exe, args=args, input_path=ns.input,
                        raw_log_path=getattr(ns, "raw_log", None), relinker=relinker)


def _listen(ns: argparse.Namespace) -> int:
    pm = ProbeMap.load(ns.map)
    if not len(pm):
        print(f"{ns.map} has no probes; run discover first.", file=sys.stderr)
        return 1
    src = _make_source(ns, pm)
    try:
        for r in src:
            print(json.dumps({"t": r.t.isoformat(), "probe_id": r.probe_id, "role": r.role.value,
                              "temp_f": r.temp_f, "source": r.source}), flush=True)
    except KeyboardInterrupt:
        pass
    except Rtl433NotFound as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 2
    finally:
        src.stop(timeout=1)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m roastcmd.ingest.rtl433",
                                description="ThermoPro TP-08S/TP-07S/TP-829B via rtl_433")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--exe", default=DEFAULT_EXE, help="path to rtl_433(.exe)")
        sp.add_argument("--input", help="replay rtl_433 JSON lines from a file ('-' = stdin) "
                                        "instead of running rtl_433")
        sp.add_argument("--hop", type=parse_dwell, metavar="915:S,433:S",
                        help="seconds on each band when hopping between 915 and 433 MHz "
                             "(default 915:45,433:15)")
        sp.add_argument("--rtl-args", nargs=argparse.REMAINDER,
                        help="replace the default rtl_433 arguments (must include -F json); "
                             f"default for 433 MHz probes: {' '.join(DEFAULT_ARGS)}")
        sp.add_argument("-v", "--verbose", action="store_true")

    d = sub.add_parser("discover", help="list ThermoPro transmitters heard and write a probe map")
    d.add_argument("--seconds", type=float, default=90.0, help="how long to listen")
    d.add_argument("--print-every", type=float, default=10.0)
    d.add_argument("--out", default=str(DEFAULT_PROBE_MAP_PATH))
    d.add_argument("--auto", action="store_true",
                   help="no prompts: TP12 probes -> tp08s-N meat, TP11 -> tp07s-N ambient, "
                        "TP829b -> tp829b-N meat")
    d.add_argument("--merge", action="store_true", help="keep unrelated entries already in --out")
    d.add_argument("--all", action="store_true", help="also show non-ThermoPro devices")
    d.add_argument("--band", choices=sorted(_DISCOVER_BANDS), default="433",
                   help="433: TP-08S/TP-07S (default); 915: TP-829B; both: hop between them")
    common(d)

    for name, helptext in (("listen", "print mapped Readings live as JSON lines"),
                           ("replay", "print mapped Readings from a recorded file")):
        sp = sub.add_parser(name, help=helptext)
        sp.add_argument("--map", default=str(DEFAULT_PROBE_MAP_PATH))
        sp.add_argument("--raw-log", help="append raw rtl_433 JSON lines to this file")
        sp.add_argument("--no-relink", action="store_true",
                        help="don't auto-follow a transmitter to its new id after a battery change")
        common(sp)
        if name == "replay":
            sp.set_defaults(_need_input=True)

    ns = p.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if ns.verbose else logging.INFO,
                        format="%(levelname)s %(message)s")
    if getattr(ns, "_need_input", False) and not ns.input:
        p.error("replay needs --input FILE (or '-' for stdin)")
    if ns.cmd == "discover":
        return _discover(ns)
    return _listen(ns)


if __name__ == "__main__":
    sys.exit(main())
