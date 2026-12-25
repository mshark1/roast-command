"""The TP930 (TempPro TempSync PRO, four probes, Bluetooth LE): decode its frames and print them as rtl_433-style lines.

How the unit talks, as seen on a real one (#266): it advertises as ``TP930``. After a connection, subscribing to the
notify characteristic and writing a fixed 12-byte handshake to the write characteristic of the same service, it sends a
20-byte frame about every 1.5 s::

    30 0f | 5d 0f 00 | 0219 0234 0212 ffff ffff ffff | 0a | 01 40
    cmd len  3 bytes     six slots, tenths of C as    sum   two more
                         decimal digits, ffff = none  of the first 17 bytes (mod 256)

Slots 1 to 4 are sockets 1 to 4; slots 5 and 6 were always ``ffff``. The first byte of the payload (93 on a charged unit)
may be the battery percent: not confirmed, so it is not used. The format comes from one unit and one open-source
decoder (MIT, tylerstraub/thermopro-tp930-cook-monitor, whose handshake comes from daniel-corbett/thermopro-cli).

``to_line`` writes a frame as the JSON line rtl_433 prints for a ThermoPro (``model``, ``id``, ``temperature_N_C``), so the
rest of Roast Command (probe map, roles, spike filter, dropout checks, heard devices) needs no change to read it.
A probe that is not plugged in is written as 320 C, which is what the RF probes send, so both are handled alike.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime

MODEL = "TP930"
SERVICE = "1086fff0-3343-4817-8bb2-b32206336ce8"
WRITE = "1086fff1-3343-4817-8bb2-b32206336ce8"     # the handshake goes here, and nowhere else
NOTIFY = "1086fff2-3343-4817-8bb2-b32206336ce8"
HANDSHAKE = bytes.fromhex("01098a7a13b73ed68b67c2a0")
PROBES = 4
UNPLUGGED_C = 320.0   # what the RF ThermoPro probes send for "nothing plugged in" (see spikes.UNPLUGGED_F)
_LEN, _CMD_TEMPS, _SLOTS_AT, _SLOTS = 20, 0x30, 5, 6


@dataclass(frozen=True)
class Frame:
    temps_c: tuple[float | None, ...]   # one per probe, None = nothing plugged in
    first_byte: int                     # payload byte 0; probably the battery percent, not confirmed


def decode_frame(data: bytes) -> Frame | None:
    """The temperatures in one notification, or None if it is not a temperature frame (the reply to the handshake,
    a short or damaged one: the checksum must match) or a slot is not two decimal digits and not ``ffff``."""
    b = bytes(data)
    if len(b) != _LEN or b[0] != _CMD_TEMPS or b[1] != 0x0F or sum(b[:17]) & 0xFF != b[17]:
        return None
    temps: list[float | None] = []
    for i in range(_SLOTS):
        raw = b[_SLOTS_AT + 2 * i: _SLOTS_AT + 2 * i + 2]
        if raw == b"\xff\xff":
            temps.append(None)
            continue
        digits = raw.hex()
        if not digits.isdigit():   # a nibble above 9: not a decimal value
            return None
        temps.append(int(digits) / 10)
    return Frame(tuple(temps[:PROBES]), b[2])


def to_line(device_id: str, frame: Frame, t: datetime) -> str:
    """The frame as one rtl_433-style JSON line. It has no signal level: rtl_433's own is relative to the receiver's full
    scale, a Bluetooth one is in dBm, and the two must not be mixed."""
    obj: dict[str, object] = {"time": t.isoformat(timespec="microseconds"), "model": MODEL, "id": device_id}
    for i, c in enumerate(frame.temps_c, 1):
        obj[f"temperature_{i}_C"] = UNPLUGGED_C if c is None else c
    return json.dumps(obj)
