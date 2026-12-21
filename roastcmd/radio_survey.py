"""Survey of a radio capture: signal, gaps and overlaps per transmitter, and a before/after comparison.

For trying out a new probe set (or a new place for the receiver) before a cook. It reads the
JSON lines that ``rtl_433`` writes and knows nothing about ThermoPro, so it also works for a model
Roast Command has no decoder for yet, as long as ``rtl_433`` decodes it.

Record with signal levels and full-precision times (see docs/RADIO_SURVEY.md)::

    rtl_433 -M level -M time:iso:usec -F json:survey.jsonl

Then::

    python -m roastcmd.radio_survey survey.jsonl                       # one capture
    python -m roastcmd.radio_survey baseline.jsonl trial.jsonl         # does the trial disturb the baseline?

The limits behind the verdict words (``RATE_DROP``, ``SNR_DROP_DB``, ``OVERLAP_S``) are
provisional: they come from reasoning, not from measured captures. The numbers are what matter.
Nothing here is a food-safety check.
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterable

from .ingest.rtl433 import parse_message, parse_signal, parse_time

# A burst is repeated rows of one transmission; rtl_433 can report it more than once.
BURST_S = 1.0
# A gap longer than this many typical intervals counts as lost packets.
GAP_FACTOR = 1.5
# Two transmissions starting this close may have overlapped on the air. A TP12 burst is 16-17 rows
# long, so this is generous on purpose.
OVERLAP_S = 0.5
# Verdict limits for a comparison (provisional).
RATE_DROP = 0.10      # fewer than 90% of the baseline's packets per minute
SNR_DROP_DB = 3.0     # median signal over noise down by this much
MIN_PACKETS = 20      # fewer than this and a rate or median means little


@dataclass
class Packet:
    key: tuple[str, str, str | None]   # model, id, channel
    t: float                           # seconds since the first packet of the capture
    rssi: float | None
    snr: float | None
    noise: float | None
    temps_c: dict[int, float | None]   # None: a reading rtl433.py rejects (no probe, -20 C, 389.5 C, 320 C)


@dataclass
class DeviceStats:
    key: tuple[str, str, str | None]
    packets: int
    span_s: float
    per_min: float
    median_gap_s: float | None
    p95_gap_s: float | None
    longest_gap_s: float | None
    missed: int                 # estimated lost packets, from gaps longer than GAP_FACTOR x median
    rssi_med: float | None
    snr_med: float | None
    snr_p10: float | None
    noise_med: float | None
    probes: dict[int, tuple[float, float]] = field(default_factory=dict)   # index -> (min C, max C)
    unplugged: dict[int, int] = field(default_factory=dict)                # index -> packets with no usable reading

    @property
    def name(self) -> str:
        return _name(self.key)


def _name(key: tuple[str, str, str | None]) -> str:
    model, dev_id, channel = key
    return f"{model} #{dev_id}" + (f" ch{channel}" if channel is not None else "")


def read_packets(lines: Iterable[str]) -> tuple[list[Packet], int]:
    """Parse ``rtl_433`` JSON lines into packets, repeats of one burst collapsed.

    Returns (packets, lines_skipped). Lines without a model, an id or a usable time are skipped
    and counted, so a capture made without ``-M time:iso:usec`` says so instead of giving nonsense.
    """
    raw: list[tuple[datetime, dict]] = []
    skipped = 0
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            skipped += 1
            continue
        if not isinstance(obj, dict) or not isinstance(obj.get("model"), str) or obj.get("id") is None:
            skipped += 1   # stats and noise reports have no model and id
            continue
        when = parse_time(obj.get("time"))
        if when is None:
            skipped += 1
            continue
        raw.append((when, obj))
    raw.sort(key=lambda x: x[0])
    if not raw:
        return [], skipped
    t0 = raw[0][0]
    out: list[Packet] = []
    last: dict[tuple, float] = {}
    for when, obj in raw:
        ch = obj.get("channel")
        key = (obj["model"], str(obj["id"]), None if ch is None else str(ch))
        t = (when - t0).total_seconds()
        if key in last and t - last[key] < BURST_S:
            continue   # a repeat of the same burst
        last[key] = t
        # parse_message knows the temperature keys and which readings are not real probe values
        # (it returns None for a model with no temperature at all, which is still a transmitter).
        msg = parse_message(obj)
        sig = parse_signal(obj)
        out.append(Packet(key, t, sig.rssi_db if sig else None, sig.snr_db if sig else None,
                          sig.noise_db if sig else None, dict(msg.temps_c) if msg else {}))
    return out, skipped


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, max(0, round(q * (len(s) - 1))))]


def _med(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def device_stats(packets: list[Packet]) -> dict[tuple, DeviceStats]:
    by: dict[tuple, list[Packet]] = defaultdict(list)
    for p in packets:
        by[p.key].append(p)
    out = {}
    for key, ps in by.items():
        ts = [p.t for p in ps]
        gaps = [b - a for a, b in zip(ts, ts[1:])]
        med = _med(gaps)
        missed = sum(max(0, round(g / med) - 1) for g in gaps if med and g > GAP_FACTOR * med)
        span = ts[-1] - ts[0]
        probes: dict[int, tuple[float, float]] = {}
        unplugged: dict[int, int] = defaultdict(int)
        for p in ps:
            for i, c in p.temps_c.items():
                if c is None:
                    unplugged[i] += 1
                    continue
                lo, hi = probes.get(i, (c, c))
                probes[i] = (min(lo, c), max(hi, c))
        out[key] = DeviceStats(
            key=key, packets=len(ps), span_s=span, per_min=(len(ps) - 1) / span * 60 if span > 0 else 0.0,
            median_gap_s=med, p95_gap_s=_pct(gaps, 0.95), longest_gap_s=max(gaps) if gaps else None, missed=missed,
            rssi_med=_med([p.rssi for p in ps if p.rssi is not None]),
            snr_med=_med([p.snr for p in ps if p.snr is not None]),
            snr_p10=_pct([p.snr for p in ps if p.snr is not None], 0.10),
            noise_med=_med([p.noise for p in ps if p.noise is not None]),
            probes=probes, unplugged=dict(unplugged))
    return out


def overlaps(packets: list[Packet]) -> dict[tuple[tuple, tuple], int]:
    """How often two different transmitters sent within OVERLAP_S of each other, per pair."""
    counts: dict[tuple[tuple, tuple], int] = defaultdict(int)
    ps = sorted(packets, key=lambda p: p.t)
    for i, a in enumerate(ps):
        for b in ps[i + 1:]:
            if b.t - a.t > OVERLAP_S:
                break
            if a.key != b.key:
                counts[tuple(sorted((a.key, b.key)))] += 1
    return dict(counts)


def _f(v: float | None, spec: str = ".1f", unit: str = "") -> str:
    return "-" if v is None else format(v, spec) + unit


def format_survey(stats: dict[tuple, DeviceStats], pairs: dict, skipped: int = 0) -> str:
    lines = []
    if not stats:
        return "No packets found. Was the capture made with -M time:iso:usec? (%d lines skipped)" % skipped
    span = max(s.span_s for s in stats.values())
    lines.append(f"{sum(s.packets for s in stats.values())} packets from {len(stats)} transmitters over {span / 60:.1f} min"
                 + (f" ({skipped} lines skipped: no model, id or usable time)" if skipped else ""))
    lines.append("")
    for s in sorted(stats.values(), key=lambda s: s.name):
        lines.append(s.name)
        lines.append(f"  packets {s.packets}, {s.per_min:.1f}/min, gap median {_f(s.median_gap_s)} s, "
                     f"p95 {_f(s.p95_gap_s)} s, longest {_f(s.longest_gap_s)} s, about {s.missed} lost")
        if s.rssi_med is not None or s.snr_med is not None:
            lines.append(f"  signal: rssi {_f(s.rssi_med)} dB, snr median {_f(s.snr_med)} dB "
                         f"(weakest tenth {_f(s.snr_p10)} dB), noise {_f(s.noise_med)} dB")
        else:
            lines.append("  signal: none in this capture (record with -M level)")
        for i in sorted(set(s.probes) | set(s.unplugged)):
            rng = s.probes.get(i)
            lines.append(f"  probe {i}: " + (f"{rng[0] * 9 / 5 + 32:.0f} to {rng[1] * 9 / 5 + 32:.0f} F" if rng else "no reading")
                         + (f", {s.unplugged[i]} packets with no probe or a bad reading" if s.unplugged.get(i) else ""))
        if s.packets < MIN_PACKETS:
            lines.append(f"  only {s.packets} packets: too few to say much (want {MIN_PACKETS} or more)")
    if pairs:
        lines.append("")
        lines.append(f"Sent within {OVERLAP_S} s of each other (may have collided):")
        for (a, b), n in sorted(pairs.items(), key=lambda kv: -kv[1]):
            lines.append(f"  {_name(a)} and {_name(b)}: {n} times")
    return "\n".join(lines)


def compare(base: dict[tuple, DeviceStats], trial: dict[tuple, DeviceStats]) -> tuple[list[str], bool]:
    """Compare transmitters present in both captures. Returns (lines, anything_to_check)."""
    lines, flagged = [], False
    both = sorted(set(base) & set(trial), key=lambda k: base[k].name)
    if not both:
        return ["No transmitter appears in both captures, so there is nothing to compare."], True
    for k in both:
        a, b = base[k], trial[k]
        notes = []
        too_few = a.packets < MIN_PACKETS or b.packets < MIN_PACKETS
        if too_few:   # said, not judged: not a reason to flag
            notes.append(f"too few packets to judge ({a.packets} and {b.packets})")
        else:
            if a.per_min > 0 and b.per_min < a.per_min * (1 - RATE_DROP):
                notes.append(f"packets per minute fell {a.per_min:.1f} -> {b.per_min:.1f}")
            if a.snr_med is not None and b.snr_med is not None and b.snr_med < a.snr_med - SNR_DROP_DB:
                notes.append(f"median snr fell {a.snr_med:.1f} -> {b.snr_med:.1f} dB")
            if b.missed > a.missed and a.span_s > 0 and b.span_s > 0 and b.missed / b.span_s > 2 * a.missed / a.span_s + 1 / 600:
                notes.append(f"estimated lost packets rose {a.missed} -> {b.missed}")
        if not too_few:
            flagged |= bool(notes)
        lines.append(f"{a.name}: " + ("CHECK: " + "; ".join(notes) if notes else "no change beyond the limits")
                     + f"  [rate {a.per_min:.1f} -> {b.per_min:.1f}/min, snr {_f(a.snr_med)} -> {_f(b.snr_med)} dB, "
                       f"longest gap {_f(a.longest_gap_s)} -> {_f(b.longest_gap_s)} s]")
    new = sorted(set(trial) - set(base), key=lambda k: trial[k].name)
    if new:
        lines.append("")
        lines.append("Only in the trial: " + ", ".join(trial[k].name for k in new))
    gone = sorted(set(base) - set(trial), key=lambda k: base[k].name)
    if gone:
        lines.append("Only in the baseline (not heard in the trial): " + ", ".join(base[k].name for k in gone))
        # Only a transmitter the baseline heard often enough is missed; a neighbour's is not.
        missing = [base[k].name for k in gone if base[k].packets >= MIN_PACKETS]
        if missing:
            lines.append("Missing from the trial, heard %d or more times in the baseline: " % MIN_PACKETS + ", ".join(missing))
            flagged = True
    return lines, flagged


def _read(path: str) -> tuple[list[Packet], int]:
    if path == "-":
        return read_packets(sys.stdin)
    with open(path, "rb") as fh:
        if fh.read(2) in (b"\xff\xfe", b"\xfe\xff"):
            raise ValueError(f"{path}: the file looks like UTF-16 (PowerShell > writes that). "
                             "Record with -F json:file.jsonl instead of redirecting with >")
    with open(path, encoding="utf-8-sig", errors="replace") as fh:   # utf-8-sig: a BOM must not hide line 1
        return read_packets(fh)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="Survey a capture from rtl_433: signal, gaps, overlaps; compare two captures",
        epilog="Exit code: 0 fine, 1 something to check or no packets found, 2 usage error, missing or unreadable file.")
    ap.add_argument("capture", help="rtl_433 JSON lines file ('-' for stdin); with a second file, the baseline")
    ap.add_argument("trial", nargs="?", help="the capture to compare against the baseline")
    ns = ap.parse_args(argv)
    for p in (ns.capture, ns.trial):
        if p and p != "-" and not Path(p).is_file():
            print(f"No such file: {p}", file=sys.stderr)
            return 2
    try:
        packets, skipped = _read(ns.capture)
        tread = _read(ns.trial) if ns.trial else None
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    stats = device_stats(packets)
    print(("BASELINE\n" if ns.trial else "") + format_survey(stats, overlaps(packets), skipped))
    if ns.trial:
        tpackets, tskipped = tread
        tstats = device_stats(tpackets)
        print("\nTRIAL\n" + format_survey(tstats, overlaps(tpackets), tskipped))
        lines, flagged = compare(stats, tstats)
        print("\nCOMPARISON (limits are provisional: rate -%d%%, snr -%.0f dB)" % (RATE_DROP * 100, SNR_DROP_DB))
        print("\n".join(lines))
        print("\n" + ("Something to check above." if flagged else "Nothing beyond the limits."))
        return 1 if flagged or not stats or not tstats else 0
    return 0 if stats else 1


if __name__ == "__main__":
    raise SystemExit(main())
