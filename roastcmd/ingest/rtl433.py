"""rtl_433 ingest: ThermoPro TP-08S / TP-07S radio packets -> `Reading`s.

How the radio side works (see docs/RADIO_SETUP.md for details and sources):

* rtl_433 decoder 97, "ThermoPro TP08/TP12/TP20 thermometer" (src/devices/thermopro_tp12.c)
  emits ``{"model": "Thermopro-TP12", "id": <0-255>, "temperature_1_C": .., "temperature_2_C": .., "mic": "CRC"}``.
  This is the decoder for the 2-probe TP-08(S). Probe 1 is labeled "Food", probe 2 "Barbecue".
* rtl_433 decoder 84, "Thermopro TP11 Thermometer" (src/devices/thermopro_tp11.c)
  emits ``{"model": "Thermopro-TP11", "id": <0-4095>, "temperature_C": .., "mic": "CRC"}``.
  Users report the 1-probe TP-07 decodes with it; TP-07S is not confirmed.
* Both encode temperature as ``(raw - 200) / 10`` degC with a 12-bit raw value, so the
  representable range is -20.0 .. 389.5 degC. An unplugged probe reads exactly 320.0 degC
  (seen on a TP-08S and a TP-07S); that and values outside a plausible window are dropped.
* The id is random and changes whenever the transmitter batteries are replaced.
  ``AutoRelinker`` spots a likely new id and asks the person before following it;
  otherwise re-run ``discover``.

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
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, TextIO

from roastcmd.models import ProbeRole, Reading, Signal
from roastcmd import device_models as _device_models

log = logging.getLogger(__name__)

LOG_FORMAT = "%(asctime)s %(levelname)s %(message)s"


class TimestampFormatter(logging.Formatter):
    """Log lines that start with a timezone-aware local ISO time, like the readings (#143)."""

    def formatTime(self, record: logging.LogRecord, datefmt: str | None = None) -> str:
        return datetime.fromtimestamp(record.created).astimezone().isoformat(timespec="milliseconds")


class _StderrHandler(logging.StreamHandler):
    """Writes to whatever sys.stderr is at the time, as logging's own last-resort handler does, so a
    handler added under a test's captured stderr does not write to that stream after it is closed."""

    def __init__(self, level: int = logging.NOTSET) -> None:
        logging.Handler.__init__(self, level)

    @property
    def stream(self) -> TextIO:  # type: ignore[override]
        return sys.stderr


def setup_logging(level: int = logging.INFO, logger: str = "", stream: TextIO | None = None) -> logging.Handler:
    """Send `logger` (default: root) to stderr, or `stream`, with a timestamp on every line.

    Calling it again for the same logger replaces the handler it added before, so a command run twice
    in one process (tests) does not print each line twice.
    """
    lg = logging.getLogger(logger)
    for h in [h for h in lg.handlers if getattr(h, "_roastcmd_timestamped", False)]:
        lg.removeHandler(h)
    handler = logging.StreamHandler(stream) if stream is not None else _StderrHandler()
    handler.setFormatter(TimestampFormatter(LOG_FORMAT))
    handler._roastcmd_timestamped = True  # type: ignore[attr-defined]
    lg.addHandler(handler)
    lg.setLevel(level)
    return handler

SOURCE_NAME = "rtl_433"

# rtl_433 "model" strings for the decoders that handle the user's hardware.
MODEL_TP12 = "Thermopro-TP12"  # TP-08 / TP-08S, TP-12, TP-20 (2 probes)
MODEL_TP11 = "Thermopro-TP11"  # TP-11, reportedly TP-07 (1 probe); TP-07S unconfirmed

# Models treated as "ThermoPro meat thermometers" by discover. Anything else is a neighbor.
# The count comes from the supported-models table (`device_models.py`), so the two cannot differ.
THERMOPRO_MODELS: dict[str, int] = {m.model: m.probes for m in _device_models.MODELS
                                    if m.transport == "rtl_433" and m.model in (MODEL_TP12, MODEL_TP11)}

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

# Plausibility window. The raw encoding spans -20.0..389.5 C; raw 0 (-20.0 C) and raw 0xFFF
# (389.5 C) are the likely "probe unplugged" / open-thermistor values. ThermoPro rates its
# probes 0..300 C (32..572 F). Anything outside this window is treated as "no probe".
DEFAULT_MIN_VALID_C = -19.5
DEFAULT_MAX_VALID_C = 330.0
# Seen on real hardware: the TP-08S and TP-07S send exactly 320.0 C (608 F) for a jack with no
# probe in it, also for a single packet when a plug loses contact (2026-12-19).
UNPLUGGED_C = 320.0
KNOWN_SENTINELS_C: frozenset[float] = frozenset({-20.0, UNPLUGGED_C, 389.5})

DEFAULT_DEDUPE_WINDOW_S = 4.0
# No line at all from rtl_433 for this long means it is hung (#142): 10 TP-series intervals, well past the
# 24 to 108 s drops seen on a healthy setup.
DEFAULT_SILENCE_TIMEOUT_S = 120.0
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
    """Drops repeats of the same device payload seen within ``window_s`` seconds.

    ThermoPro transmitters send each measurement as a burst of repeated rows; rtl_433 usually
    reports one event per burst but can report several (split bursts, multipath, a second
    receiver). A changed temperature is never treated as a duplicate.

    The window is measured from the copy that was let through, not from the latest repeat, so a
    transmitter that sends a steady value more often than every ``window_s`` still gets a
    reading through at least once per window.
    """

    def __init__(self, window_s: float = DEFAULT_DEDUPE_WINDOW_S):
        self.window_s = window_s
        # device -> (payload, time of the last copy let through)
        self._kept: dict[tuple[Any, ...], tuple[tuple[Any, ...], float]] = {}

    def is_duplicate(self, msg: DeviceMessage, t: datetime) -> bool:
        payload = tuple(sorted(msg.temps_c.items()))
        ts = t.timestamp()
        prev = self._kept.get(msg.device_key)
        if prev is not None:
            prev_payload, prev_ts = prev
            if prev_payload == payload and 0 <= ts - prev_ts <= self.window_s:
                return True
        self._kept[msg.device_key] = (payload, ts)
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
# Battery-change auto-detection
# --------------------------------------------------------------------------------------

@dataclass
class RelinkProposal:
    """A newcomer that looks like ``old_id`` after a battery change, waiting for the user."""

    model: str
    old_id: str
    new_id: str
    detail: dict[str, Any]
    held: deque[Reading]
    last_held: tuple[datetime, dict[int, float | None]] | None = None
    asked: datetime | None = None  # when the question was (last) raised
    last_seen: datetime | None = None  # the newcomer's last packet


class AutoRelinker:
    """Asks before following a transmitter to its new random id after a battery change.

    ThermoPro transmitters pick a new random id whenever their batteries are replaced. A wrong
    guess would show another roast's (or a neighbor's) temperature as this probe's, so the map is
    never changed on its own: the person is asked (decided by mshark1 on #102). A ThermoPro of a
    model we have mapped that shows up under an unknown id (the newcomer) is proposed as the
    replacement only if all of these hold:

    * it has sent at least ``confirm_packets`` separate transmissions within
      ``confirm_window_s`` (a single burst can produce several rtl_433 events), and it is the
      only unknown transmitter of that model on the air (otherwise it might be a neighbor's);
    * the candidates for the transmitter it replaced are our transmitters of that model that
      have not been heard since the newcomer's first packet (one heard since then was on the
      air alongside it, so it can't be the one it replaced). There must be at least one, and
      every candidate must have been silent for ``silence_s``: well past normal dropouts;
    * every candidate was heard since startup and has readings from the ``recent_s`` before the
      newcomer appeared, so the newcomer's temperatures can be checked against them;
    * with one candidate, the newcomer's first readings carry on from its last ones
      (``continuity_f``): swapping batteries mid-cook doesn't change the roast's temperature;
    * with several candidates (see ``_pick``), each went quiet at most ``swap_gap_s`` before the
      newcomer appeared, and the newcomer's first readings fit exactly one of them and clearly
      not the others.

    A refusal warns once and holds while the same candidates stay silent (for at most
    ``recent_s``): decided once, on the newcomer's first readings.

    A newcomer that passes is a ``RelinkProposal``: ``on_propose(model, old_id, new_id, detail)``
    is called (without ``on_propose``, ``on_warning`` gets the question, and nothing is adopted
    unless ``accept`` is called). Its readings are held, at most ``hold_max``, under the old
    id's probe ids and not emitted. The proposal is withdrawn, and its readings dropped, if the
    old id is heard again.

    An unanswered question is looked at again ``ask_s`` after it was raised (20 min by
    default): if the newcomer is still on the air (heard in the last ``confirm_window_s``) it is
    raised again, through ``on_propose``, with its held readings kept; if it has gone quiet the
    question is withdrawn (``on_warning`` says so) and its readings dropped, so another
    newcomer can be asked about for that old id. A missed question about a neighbor's
    transmitter can't block the real one for good.

    ``accept(model, old_id, new_id)`` rewrites every assignment for the old id to the new id,
    saves the probe map (when ``save_path`` is set), calls ``on_relink(model, old_id, new_id)``
    and releases the held readings: the source yields them before its next message. The old id
    is kept as an alias for this run: if it is heard again, its probes link back to it, the map
    is saved again and ``on_warning`` says so. ``reject(model, old_id, new_id)`` drops the held
    readings and ignores the new id for this run.

    Thread-safe: the radio thread calls ``consider`` and ``heard_mapped``, and a UI thread
    ``accept``, ``reject`` and ``pending``.
    """

    def __init__(
        self,
        probe_map: ProbeMap,
        *,
        silence_s: float = 600.0,
        confirm_packets: int = 6,
        confirm_window_s: float = 300.0,
        min_packet_gap_s: float = 5.0,
        recent_s: float = 1800.0,
        continuity_f: dict[ProbeRole, float] | None = None,
        match_margin: float = 0.25,
        swap_gap_s: float = 300.0,
        save_path: str | Path | None = None,
        on_relink: Callable[[str, str, str], None] | None = None,
        on_warning: Callable[[str], None] | None = None,
        on_propose: Callable[[str, str, str, dict[str, Any]], None] | None = None,
        hold_max: int = 2000,
        ask_s: float = 1200.0,
    ):
        self.probe_map = probe_map
        self.silence_s = silence_s
        self.confirm_packets = confirm_packets
        self.confirm_window_s = confirm_window_s
        self.min_packet_gap_s = min_packet_gap_s
        self.recent_s = recent_s
        self.continuity_f = continuity_f or {ProbeRole.MEAT: 20.0, ProbeRole.AMBIENT: 80.0}
        # With several candidates, the runner-up must miss by at least this many continuity
        # tolerances more than the best fit (0.25: 5 F meat, 20 F air by default).
        self.match_margin = match_margin
        # With several candidates, each must have gone quiet at most this long before the
        # newcomer appeared: a roast keeps rising while its transmitter is silent, so older
        # readings would favor whichever roast was hotter.
        self.swap_gap_s = swap_gap_s
        self.save_path = None if save_path is None else Path(save_path)
        self.on_relink = on_relink
        self.on_warning = on_warning
        self.on_propose = on_propose
        self.hold_max = hold_max  # held readings per proposal: about 3 h of a TP-08S's two probes
        self.ask_s = ask_s
        self.lock = threading.RLock()
        self.proposals: dict[tuple[str, str], RelinkProposal] = {}  # (model, new id) -> proposal
        self.ignored: set[tuple[str, str]] = set()  # (model, new id) the person said isn't theirs
        self._released: list[Reading] = []
        self.started: datetime | None = None
        self.last_heard: dict[tuple[str, str], datetime] = {}
        self.candidates: dict[tuple[str, str], list[datetime]] = {}
        self.first_seen: dict[tuple[str, str], tuple[datetime, dict[int, float | None]]] = {}
        self.last_temp: dict[str, tuple[datetime, float]] = {}
        # (model, old id) -> probe ids moved off it by a relink, so a returning old id links back.
        self.aliases: dict[tuple[str, str], frozenset[str]] = {}
        self._warned: set[tuple[Any, ...]] = set()
        # (model, new id, candidate ids) -> when we declined to guess.
        self._undecided: dict[tuple[str, str, tuple[str, ...]], datetime] = {}

    def _warn_once(self, key: tuple[Any, ...], text: str) -> None:
        if key in self._warned:
            return
        self._warned.add(key)
        self._warn(text)

    def _warn(self, text: str) -> None:
        log.warning(text)
        if self.on_warning is not None:
            self.on_warning(text)

    def heard_mapped(self, msg: DeviceMessage, t: datetime, readings: Iterable[Reading]) -> None:
        with self.lock:
            if self.started is None:
                self.started = t
            self.last_heard[(msg.model, msg.id)] = t
            self._expire(t)
            for r in readings:
                self.last_temp[r.probe_id] = (t, r.temp_f)
            for k, pr in list(self.proposals.items()):
                if pr.model == msg.model and pr.old_id == msg.id:
                    del self.proposals[k]
                    self._warn(f"{pr.model} id={pr.old_id} is back on the air, so id {pr.new_id} is not "
                               f"its replacement: the question about id {pr.new_id} is withdrawn and "
                               f"its {len(pr.held)} held readings dropped.")

    # -- proposals: the person decides --------------------------------------------------

    def pending(self) -> list[dict[str, Any]]:
        """Open proposals: [{model, old_id, new_id, detail}], oldest first."""
        with self.lock:
            return [{"model": p.model, "old_id": p.old_id, "new_id": p.new_id, "detail": dict(p.detail)}
                    for p in self.proposals.values()]

    def _proposal(self, model: str, old_id: str, new_id: str) -> RelinkProposal:
        pr = self.proposals.get((model, str(new_id)))
        if pr is None or pr.old_id != str(old_id):
            raise KeyError(f"no open question about {model} id {new_id} replacing id {old_id} "
                           "(answered already, or the old id came back)")
        return pr

    def accept(self, model: str, old_id: str, new_id: str) -> int:
        """The person confirmed the newcomer is theirs. Returns how many held readings are
        released (the source yields them before its next message). KeyError if not open."""
        with self.lock:
            pr = self._proposal(model, old_id, new_id)
            del self.proposals[(pr.model, pr.new_id)]
            moved = frozenset(x.probe_id for x in self.probe_map.assignments
                              if x.model == pr.model and x.id == pr.old_id)
            self.probe_map.assignments = [
                replace(x, id=pr.new_id) if (x.model == pr.model and x.id == pr.old_id) else x
                for x in self.probe_map.assignments
            ]
            self.aliases[(pr.model, pr.old_id)] = moved
            if pr.held:
                self.last_heard[(pr.model, pr.new_id)] = pr.held[-1].t
            for k in [k for k in self.candidates if k[0] == pr.model]:
                del self.candidates[k]
            self._released.extend(pr.held)
            self._save()
            log.warning("%s: new id %s replaces %s for %s (confirmed); probe map updated. If id %s "
                        "comes back, its probes link back to it.", pr.model, pr.new_id, pr.old_id,
                        ", ".join(sorted(moved)), pr.old_id)
            n = len(pr.held)
        if self.on_relink is not None:
            self.on_relink(pr.model, pr.old_id, pr.new_id)
        return n

    def reject(self, model: str, old_id: str, new_id: str) -> int:
        """The person said the newcomer isn't theirs: drop its held readings and ignore it for
        this run. Returns how many readings were dropped. KeyError if not open."""
        with self.lock:
            pr = self._proposal(model, old_id, new_id)
            del self.proposals[(pr.model, pr.new_id)]
            self.ignored.add((pr.model, pr.new_id))
            self.candidates.pop((pr.model, pr.new_id), None)
            log.warning("%s id=%s is not ours (per the user); ignoring it", pr.model, pr.new_id)
            return len(pr.held)

    def take_released(self) -> list[Reading]:
        """Readings released by ``accept``, oldest first, once."""
        with self.lock:
            out, self._released = self._released, []
            return out

    def _hold(self, pr: RelinkProposal, msg: DeviceMessage, t: datetime) -> None:
        if pr.last_held is not None and pr.last_held[1] == msg.temps_c \
                and 0 <= (t - pr.last_held[0]).total_seconds() < self.min_packet_gap_s:
            return  # the same burst again
        pr.last_held = (t, dict(msg.temps_c))
        for probe, temp_c in msg.temps_c.items():
            if temp_c is None:
                continue
            a = next((x for x in self.probe_map.assignments
                      if x.model == pr.model and x.id == pr.old_id and x.probe == probe), None)
            if a is not None:
                pr.held.append(Reading(t=t, probe_id=a.probe_id, role=a.role, temp_f=c_to_f(temp_c),
                                       source=SOURCE_NAME, signal=msg.signal))

    def _mapped_ids(self, model: str) -> set[str]:
        return {a.id for a in self.probe_map.assignments if a.model == model and a.id is not None}

    def _save(self) -> None:
        if self.save_path is not None:
            try:
                self.probe_map.save(self.save_path)
            except OSError as e:
                log.warning("couldn't save probe map %s: %s", self.save_path, e)

    def _misfits(self, model: str, old: str, temps_c: dict[int, float | None],
                 at: datetime) -> list[tuple[ProbeAssignment, float, float, float]]:
        """For each probe of ``old`` with a reading from the ``recent_s`` before ``at`` that
        ``temps_c`` also has: (assignment, last F, new F, miss in continuity tolerances:
        <= 1 means it fits)."""
        out = []
        for probe, temp_c in temps_c.items():
            if temp_c is None:
                continue
            a = next((x for x in self.probe_map.assignments
                      if x.model == model and x.id == old and x.probe == probe), None)
            if a is None or a.probe_id not in self.last_temp:
                continue
            lt, lf = self.last_temp[a.probe_id]
            if not 0 <= (at - lt).total_seconds() <= self.recent_s:
                continue
            new_f = c_to_f(temp_c)
            out.append((a, lf, new_f, abs(new_f - lf) / self.continuity_f[a.role]))
        return out

    def _pick(self, msg: DeviceMessage, cands: list[str]) -> str | None:
        """Which candidate did the newcomer replace? None (after one warning) if unsure.

        Each candidate is scored by its worst probe's miss between its last reading and the
        newcomer's first, in continuity tolerances. One candidate: adopted if it fits
        (score <= 1). Several: adopted onto the best only if it fits and every other candidate
        clearly doesn't: it misses (score > 1) by at least ``match_margin`` more than the best.
        """
        first_t, first_temps = self.first_seen[(msg.model, msg.id)]

        def refuse(kind: str, why: str) -> None:
            self._warn_once((kind, msg.model, msg.id, tuple(cands)),
                            f"{msg.model} id={msg.id} could be yours after a battery change, but "
                            f"{why}; not adopting it. Re-run discover (hot-water test) if it is yours.")

        several = len(cands) > 1
        which = f"ids {', '.join(cands)} are all silent and " if several else ""
        scores: dict[str, float] = {}
        jumps: dict[str, tuple[ProbeAssignment, float, float]] = {}
        for old in cands:
            last = self.last_heard.get((msg.model, old))
            if last is None:
                refuse("never", f"{which}id {old} hasn't been heard since startup, so there is "
                       "nothing to check its temperatures against")
                return None
            gap = (first_t - last).total_seconds()
            if several and gap > self.swap_gap_s:
                refuse("gap", f"{which}id {old} went quiet {gap / 60:.0f} min before it appeared, "
                       "too long ago to compare temperatures")
                return None
            misfits = self._misfits(msg.model, old, first_temps, first_t)
            if not misfits:
                refuse("no-recent", f"{which}id {old} has no recent readings to compare with")
                return None
            worst = max(misfits, key=lambda m: m[3])
            scores[old] = worst[3]
            jumps[old] = (worst[0], worst[1], worst[2])
        best = min(cands, key=lambda o: scores[o])
        if not several:
            if scores[best] <= 1.0:
                return best
            a, lf, nf = jumps[best]
            refuse("jump", f"{a.probe_id} would jump {lf:.0f} -> {nf:.0f} F")
            return None
        others = [scores[o] for o in cands if o != best]
        if scores[best] <= 1.0 and all(s > 1.0 and s - scores[best] >= self.match_margin for s in others):
            return best
        fits = [o for o in cands if scores[o] <= 1.0]
        refuse("unsure", which + (
            "its temperatures don't carry on from any of them" if not fits else
            f"its temperatures could carry on from ids {', '.join(fits)}" if len(fits) > 1 else
            f"its temperatures are too close to call between ids {', '.join(cands)}"))
        return None

    def _link_back(self, msg: DeviceMessage, t: datetime) -> bool:
        """An id we relinked away from is on the air again: the guess was wrong."""
        probe_ids = self.aliases.pop((msg.model, msg.id))
        moved = [a for a in self.probe_map.assignments if a.model == msg.model and a.probe_id in probe_ids]
        if not moved:
            return False  # those probes were taken out of the map since
        wrong = sorted({a.id for a in moved if a.id is not None})
        self.probe_map.assignments = [
            replace(x, id=msg.id) if (x.model == msg.model and x.probe_id in probe_ids) else x
            for x in self.probe_map.assignments
        ]
        for k in [k for k, v in self.aliases.items() if k[0] == msg.model and v & probe_ids]:
            del self.aliases[k]
        self.last_heard[(msg.model, msg.id)] = t
        self._save()
        self._warn(f"{msg.model} id={msg.id} is back on the air, so id {', '.join(wrong)} was not its "
                   f"replacement: {', '.join(sorted(probe_ids))} follow id {msg.id} again and id "
                   f"{', '.join(wrong)} is ignored. Probe map updated; check those probes' readings.")
        return True

    def consider(self, msg: DeviceMessage, t: datetime) -> bool:
        """Called for an unmapped message. Returns True if the map now covers it (an old id
        linking back); a newcomer is never adopted here, only proposed (see ``accept``)."""
        with self.lock:
            return self._consider(msg, t)

    def _expire(self, t: datetime) -> None:
        """Questions left unanswered for ``ask_s``: raised again while the newcomer is on the
        air, else withdrawn."""
        for k, pr in list(self.proposals.items()):
            if pr.asked is None or (t - pr.asked).total_seconds() < self.ask_s:
                continue
            seen = pr.last_seen or pr.asked
            if (t - seen).total_seconds() <= self.confirm_window_s:
                pr.asked = t
                last = self.last_heard.get((pr.model, pr.old_id))
                pr.detail["silent_s"] = round((t - last).total_seconds()) if last else None
                for r in pr.held:  # the newcomer's latest readings
                    pr.detail["new_f"][r.probe_id] = r.temp_f
                log.warning("%s id=%s: no answer yet about replacing id %s; asking again",
                            pr.model, pr.new_id, pr.old_id)
                if self.on_propose is not None:
                    self.on_propose(pr.model, pr.old_id, pr.new_id, dict(pr.detail))
                continue
            del self.proposals[k]
            self._warn(f"No answer about {pr.model} id {pr.new_id} replacing id {pr.old_id}, and id "
                       f"{pr.new_id} has gone quiet: the question is withdrawn and its {len(pr.held)} "
                       "held readings dropped. Another new id can now be asked about.")

    def _consider(self, msg: DeviceMessage, t: datetime) -> bool:
        if (msg.model, msg.id) in self.ignored:
            return False
        self._expire(t)
        pr = self.proposals.get((msg.model, msg.id))
        if pr is not None:
            pr.last_seen = t
            self._hold(pr, msg, t)
            return False
        if self.started is None:
            self.started = t
        if not msg.is_thermopro:
            return False
        key = (msg.model, msg.id)
        if key in self.aliases:
            return self._link_back(msg, t)
        ids = self._mapped_ids(msg.model)
        if not ids:
            return False  # model not ours
        self.first_seen.setdefault(key, (t, dict(msg.temps_c)))
        first_t = self.first_seen[key][0]
        # Count separate transmissions from the newcomer.
        times = [x for x in self.candidates.get(key, []) if (t - x).total_seconds() <= self.confirm_window_s]
        if not times or (t - times[-1]).total_seconds() >= self.min_packet_gap_s:
            times.append(t)
        self.candidates[key] = times
        # Ours that haven't been heard since the newcomer's first packet (or ever).
        cands = sorted(i for i in ids if (msg.model, i) not in self.last_heard
                       or self.last_heard[(msg.model, i)] < first_t)
        if not cands:
            return False  # ours are all on the air alongside it: a neighbor's
        if any((t - self.last_heard.get((msg.model, i), self.started)).total_seconds() < self.silence_s
               for i in cands):
            return False  # could still be a dropout: wait
        if len(times) < self.confirm_packets:
            return False
        active = [k for k, v in self.candidates.items()
                  if k[0] == msg.model and k[1] not in ids and v
                  and (t - v[-1]).total_seconds() <= self.confirm_window_s]
        if len(active) != 1:
            self._warn_once(("ambiguous", msg.model, tuple(sorted(a[1] for a in active))),
                            f"{msg.model}: several unknown transmitters on the air "
                            f"(ids {', '.join(sorted(a[1] for a in active))}); not guessing which is "
                            "yours. Re-run discover (hot-water test).")
            return False
        # A refusal holds while the same candidates stay silent, for at most recent_s.
        undecided = (msg.model, msg.id, tuple(cands))
        self._undecided = {k: v for k, v in self._undecided.items()
                           if k[0] != msg.model
                           or (k[2] == undecided[2] and (t - v).total_seconds() <= self.recent_s)}
        if undecided in self._undecided:
            return False
        old = self._pick(msg, cands)
        if old is None:
            self._undecided[undecided] = t
            return False
        if any(p.model == msg.model and p.old_id == old for p in self.proposals.values()):
            return False  # already asking about another newcomer for it
        probes = [x for x in self.probe_map.assignments if x.model == msg.model and x.id == old]
        last = self.last_heard.get((msg.model, old))
        detail = {
            "probe_ids": [x.probe_id for x in probes],
            "silent_s": round((t - last).total_seconds()) if last else None,
            "new_f": {x.probe_id: c_to_f(c) for x in probes
                      if (c := msg.temps_c.get(x.probe)) is not None},
            "last_f": {x.probe_id: self.last_temp[x.probe_id][1] for x in probes if x.probe_id in self.last_temp},
        }
        pr = RelinkProposal(msg.model, old, msg.id, detail, deque(maxlen=self.hold_max), asked=t, last_seen=t)
        self.proposals[(msg.model, msg.id)] = pr
        self._hold(pr, msg, t)
        temps = ", ".join(f"{k} {v:.0f} F" for k, v in detail["new_f"].items()) or "no temperature"
        mins = f"{detail['silent_s'] // 60} min" if detail["silent_s"] is not None else "since startup"
        log.warning("%s id=%s looks like id %s after a battery change (silent %s, now %s); asking",
                    msg.model, msg.id, old, mins, temps)
        if self.on_propose is not None:
            self.on_propose(msg.model, old, msg.id, detail)
        else:
            self._warn(f"{msg.model} id={msg.id} looks like id {old} ({', '.join(detail['probe_ids'])}) "
                       f"after a battery change: silent {mins}, a new transmitter reads {temps}. "
                       "Not switching on its own: re-run discover (hot-water test) if it is yours.")
        return False


# --------------------------------------------------------------------------------------
# Source
# --------------------------------------------------------------------------------------

FAILED_START_S = 30.0   # an rtl_433 that ends sooner than this with no output did not get the receiver


_USB_BUSY = re.compile(r"usb_(open|claim_interface)\b", re.I)
_USB_MISSING = re.compile(r"no supported devices found|no matching devices found", re.I)


def receiver_error_of(tail: list[str], returncode: int | None) -> tuple[str, str]:
    """(kind, text) for a run of rtl_433 that ended at once without a line (#274). rtl_433 and librtlsdr say it in
    different lines, and the last one is rarely it (after `usb_open error -3` comes "Please fix the device permissions"),
    so look for the USB error line; without one, give the exit code."""
    for line in reversed(tail):
        if _USB_BUSY.search(line):
            return "busy", line
    for line in reversed(tail):
        if _USB_MISSING.search(line):
            return "missing", line
    return "other", f"rtl_433 exited with code {returncode}"


class Rtl433NotFound(RuntimeError):
    pass


class _SilenceWatch:
    """Kills an rtl_433 process that has gone silent: it printed at least one line, then none for `timeout_s`.

    A dongle that fails on USB can leave rtl_433 running and silent (#142). The watch starts at the first line
    of a run, not at launch: rtl_433 runs with only the ThermoPro decoders (`-R`), so before a probe is switched
    on it prints nothing at all and that is not a hang. (After the last probe goes off it does look like one,
    and costs one restart; the new run is idle again and is left alone.) The time is since the last line was
    read, so a consumer that is slow to ask for the next one counts as silence too. Killing the process ends
    the read loop in `Rtl433Source._iter_subprocess`, which restarts it through the usual path.
    """

    def __init__(self, proc: subprocess.Popen[str], timeout_s: float | None,
                 kill: Callable[[subprocess.Popen[str]], None]):
        self.fired = False
        self._last: float | None = None
        self._done = threading.Event()
        self._thread: threading.Thread | None = None
        if timeout_s is not None and timeout_s > 0:
            self._thread = threading.Thread(target=self._watch, args=(proc, timeout_s, kill),
                                            daemon=True)
            self._thread.start()

    def heard(self) -> None:
        self._last = time.monotonic()

    def close(self) -> None:
        self._done.set()
        if self._thread is not None:
            self._thread.join(timeout=10)

    def _watch(self, proc: subprocess.Popen[str], timeout_s: float,
               kill: Callable[[subprocess.Popen[str]], None]) -> None:
        tick = min(1.0, timeout_s / 4)
        while not self._done.wait(tick):
            last = self._last
            if last is not None and time.monotonic() - last > timeout_s:
                self.fired = True
                kill(proc)
                return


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
        silence_timeout_s: float | None = DEFAULT_SILENCE_TIMEOUT_S,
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
        self.silence_timeout_s = silence_timeout_s
        self.raw_log_path = None if raw_log_path is None else Path(raw_log_path)
        self.on_unmapped = on_unmapped
        self.min_valid_c = min_valid_c
        self.max_valid_c = max_valid_c
        self.restarts = 0
        self.watchdog_restarts = 0   # restarts because rtl_433 hung without printing (the radio reads it)
        self.failed_starts = 0       # runs in a row that ended without printing one line (#274); any line resets it
        self.last_error = ""         # what went wrong in the latest failed run, for the cook: the USB error line, else the exit code
        self.error_kind = ""         # "busy" (usb_open / usb_claim_interface), "missing" (no supported device) or "other"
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
            watch = _SilenceWatch(proc, self.silence_timeout_s, self._terminate)
            printed, began = False, time.monotonic()
            # a run still alive after FAILED_START_S has the receiver: earlier failures no longer count in a row
            alive = threading.Timer(FAILED_START_S, self._opened, args=(proc,))
            alive.daemon = True
            alive.start()
            try:
                for line in proc.stdout:
                    watch.heard()
                    printed, self.failed_starts = True, 0
                    yield line, datetime.now().astimezone()
                    if self._stop.is_set():
                        break
            finally:
                alive.cancel()
                watch.close()
                self._terminate(proc)
                t_err.join(timeout=2)
                self._proc = None
            if self._stop.is_set():
                return
            # it ended by itself, soon, without a word: it could not use the receiver (a quiet run that ran for a while is not)
            if not printed and not watch.fired and time.monotonic() - began < FAILED_START_S:
                # the error first, then the count: the radio's watch thread reads the count and then the error
                self.error_kind, self.last_error = receiver_error_of(stderr_tail, proc.returncode)
                self.failed_starts += 1
            if watch.fired:
                self.watchdog_restarts += 1
                log.warning("rtl_433 printed nothing for %.0f s after its last line; killed it to restart; last stderr: %s",
                            self.silence_timeout_s, " | ".join(stderr_tail[-5:]) or "(none)")
            else:
                log.warning("rtl_433 exited with code %s; last stderr: %s", proc.returncode,
                            " | ".join(stderr_tail[-5:]) or "(none)")
            if self.max_restarts is not None and self.restarts >= self.max_restarts:
                log.error("rtl_433 restart limit (%d) reached; giving up", self.max_restarts)
                return
            self.restarts += 1
            # Dongle unplugged / USB hiccup: wait, then try again.
            if self._stop.wait(self.restart_delay_s):
                return

    def _opened(self, proc: subprocess.Popen[str]) -> None:
        if proc.poll() is None:
            self.failed_starts = 0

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
            if self.relinker is not None:
                yield from self.relinker.take_released()  # accepted: older than this message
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
    """Default naming for the intended setup: TP-08S = 2 meat probes, TP-07S = ambient."""
    if model == MODEL_TP12:
        base, role = "tp08s", ProbeRole.MEAT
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


def _make_source(ns: argparse.Namespace, pm: ProbeMap) -> Rtl433Source:
    args = tuple(ns.rtl_args) if ns.rtl_args else DEFAULT_ARGS
    relinker = None
    if not getattr(ns, "no_relink", False):
        relinker = AutoRelinker(pm, save_path=None if ns.input else getattr(ns, "map", None))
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
                                description="ThermoPro TP-08S/TP-07S via rtl_433")
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--exe", default=DEFAULT_EXE, help="path to rtl_433(.exe)")
        sp.add_argument("--input", help="replay rtl_433 JSON lines from a file ('-' = stdin) "
                                        "instead of running rtl_433")
        sp.add_argument("--rtl-args", nargs=argparse.REMAINDER,
                        help="replace the default rtl_433 arguments (must include -F json); "
                             f"default: {' '.join(DEFAULT_ARGS)}")
        sp.add_argument("-v", "--verbose", action="store_true")

    d = sub.add_parser("discover", help="list ThermoPro transmitters heard and write a probe map")
    d.add_argument("--seconds", type=float, default=90.0, help="how long to listen")
    d.add_argument("--print-every", type=float, default=10.0)
    d.add_argument("--out", default=str(DEFAULT_PROBE_MAP_PATH))
    d.add_argument("--auto", action="store_true",
                   help="no prompts: TP12 probes -> tp08s-N meat, TP11 -> tp07s-N ambient")
    d.add_argument("--merge", action="store_true", help="keep unrelated entries already in --out")
    d.add_argument("--all", action="store_true", help="also show non-ThermoPro devices")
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
    setup_logging(logging.DEBUG if ns.verbose else logging.INFO)
    if getattr(ns, "_need_input", False) and not ns.input:
        p.error("replay needs --input FILE (or '-' for stdin)")
    if ns.cmd == "discover":
        return _discover(ns)
    return _listen(ns)


if __name__ == "__main__":
    sys.exit(main())
