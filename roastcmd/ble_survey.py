"""Survey of Bluetooth LE devices: what a thermometer advertises, and the raw bytes it sends once connected.

For finding out how a new Bluetooth probe set talks before Roast Command has a decoder for it. It knows nothing about
any one brand. Install the one optional dependency first (it is not in requirements.txt, so CI and cooks without
Bluetooth do not need it)::

    python -m pip install -r requirements-ble.txt

Then::

    python -m roastcmd.ble_survey scan --seconds 15 --name TP930 --out scan.jsonl
    python -m roastcmd.ble_survey watch TP930 --seconds 30 --out watch.jsonl                 # connect and listen; it writes no data
    python -m roastcmd.ble_survey watch TP930 --write-to 1086fff1-3343-4817-8bb2-b32206336ce8 --handshake "01 09 8A ..."

Safety, because this talks to a real device:

* ``scan`` only listens. ``watch`` subscribes to each characteristic that notifies (which is what a phone app does, and
  switches notifications on in the device) EXCEPT those of the firmware-update service, which it never subscribes to either.
  It writes nothing else unless told to.
* ``watch`` writes only when BOTH ``--write-to`` (one characteristic UUID) and ``--handshake`` (the bytes) are given, and
  writes once, to that characteristic and nowhere else. It refuses a characteristic of the firmware-update service
  (``fe59``): a write there put a TP930 into update mode while this was being tried. The thermometer came back after being
  switched off and on, but nothing here should ever do that.
* Nothing is fuzzed or guessed.
* Device addresses identify the device and the place it was used. Logs show a short label instead of the address unless
  ``--show-address`` is given, so a log can be shared. (A label is not strong anonymity: do not post logs with names you
  would rather keep private.)

Nothing here is a food-safety check. See docs/BLE_SURVEY.md.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import math
import os
import statistics
import sys
import time
from pathlib import Path

# Services a write must never go to: the maker's firmware update (Nordic "buttonless DFU" and its bootloader).
UPDATE_SERVICES = frozenset({"0000fe59-0000-1000-8000-00805f9b34fb"})
# ...and the one characteristic in it, named too, so it is refused even if a device lists it under another service.
UPDATE_CHARS = frozenset({"8ec90003-f315-4f60-9fb8-838830daea50"})
MISSING = "Bluetooth support is not installed. Run: python -m pip install -r requirements-ble.txt"


def parse_hex(text: str) -> bytes:
    """'01 09 8A' or '01098a' or '0x01,0x09' as bytes; ValueError if it is not whole bytes of hex."""
    s = text.replace("0x", " ").replace(",", " ").replace(":", " ")
    s = "".join(s.split())
    if not s or len(s) % 2:
        raise ValueError(f"not whole bytes of hex: {text!r}")
    try:
        return bytes.fromhex(s)
    except ValueError:
        raise ValueError(f"not hex: {text!r}") from None


class Labels:
    """A short, stable label for each address within one run, so a log can be shared without the addresses."""

    def __init__(self, show: bool = False, salt: bytes | None = None):
        self.show, self.salt = show, salt if salt is not None else os.urandom(8)

    def __call__(self, address: str) -> str:
        if self.show:
            return address
        return "dev-" + hashlib.sha256(self.salt + address.upper().encode()).hexdigest()[:6]


def refuse_update_char(want: str) -> None:
    """ValueError for the firmware update characteristic, by its UUID alone, so it can be refused before connecting."""
    if want.lower() in UPDATE_CHARS:
        raise ValueError(f"{want.lower()} is the firmware update characteristic: refusing to write")


def pick_write_target(services, want: str):
    """The one characteristic to write to: `want` (a UUID), found in `services`, not in the update service, that can be written.

    `services` is bleak's list: each has `.uuid` and `.characteristics`, each with `.uuid` and `.properties`.
    Raises ValueError, with the reason, when it would not be safe or does not exist."""
    refuse_update_char(want)
    want = want.lower()
    found = [(s, c) for s in services for c in s.characteristics if c.uuid.lower() == want]
    if not found:
        raise ValueError(f"no characteristic {want} on this device: not writing")
    if len(found) > 1:
        raise ValueError(f"more than one characteristic {want}: not writing")
    s, c = found[0]
    if s.uuid.lower() in UPDATE_SERVICES:
        raise ValueError(f"{want} belongs to the firmware update service ({s.uuid}): refusing to write")
    if not ({"write", "write-without-response"} & set(c.properties)):
        raise ValueError(f"{want} cannot be written: not writing")
    return c


def adv_record(t: float, label: str, name: str, rssi: int, services, manufacturer: dict) -> dict:
    return {"t": round(t, 3), "kind": "adv", "device": label, "name": name, "rssi": rssi,
            "services": sorted(u.lower() for u in services),
            "manufacturer": {f"0x{k:04x}": bytes(v).hex() for k, v in sorted(manufacturer.items())}}


def note_record(t: float, label: str, char: str, data: bytes) -> dict:
    return {"t": round(t, 3), "kind": "notify", "device": label, "char": char.lower(), "hex": bytes(data).hex()}


def disconnect_record(t: float, label: str) -> dict:
    return {"t": round(t, 3), "kind": "disconnect", "device": label}


def summarize_notes(records: list[dict]) -> list[str]:
    """Per characteristic: how many notifications, the typical gap, and how many distinct payloads."""
    out = []
    notes = [r for r in records if r.get("kind") == "notify"]
    for char in sorted({r["char"] for r in notes}):
        rs = [r for r in notes if r["char"] == char]
        gaps = [b["t"] - a["t"] for a, b in zip(rs, rs[1:])]
        typical = f"{statistics.median(gaps):.1f} s apart" if gaps else "one only"
        out.append(f"  {char}: {len(rs)} notifications, {typical}, {len({r['hex'] for r in rs})} different payloads")
    return out or ["  nothing was sent (some devices wait for a handshake)"]


def _bleak():
    try:
        import bleak
    except ImportError:
        raise ValueError(MISSING) from None
    return bleak


def say_safely(text: str, stream=None) -> None:
    """Print text a device chose (a name) even where the console cannot show every character, as on a Windows pipe."""
    stream = stream or sys.stdout
    enc = getattr(stream, "encoding", None) or "utf-8"
    print(text.encode(enc, "replace").decode(enc), file=stream)


def _write_lines(path: str | None, records: list[dict]) -> None:
    if path:
        Path(path).write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")


def _matches(name: str, want: str | None) -> bool:
    return not want or want.lower() in (name or "").lower()


async def scan(seconds: float, name: str | None, labels: Labels, bleak=None) -> list[dict]:
    """Listen for advertisements. Each distinct device is recorded each time it advertises (names, signal, services)."""
    bleak = bleak or _bleak()
    t0, records = time.monotonic(), []

    def on(device, adv):
        n = device.name or adv.local_name or ""
        if _matches(n, name):
            records.append(adv_record(time.monotonic() - t0, labels(device.address), n, adv.rssi, adv.service_uuids, adv.manufacturer_data))

    async with bleak.BleakScanner(on):
        await asyncio.sleep(seconds)
    return records


async def watch(target: str, seconds: float, labels: Labels, write_to: str | None = None, handshake: bytes | None = None,
                bleak=None, say=print, records: list[dict] | None = None) -> list[dict]:
    """Connect to a device (by name, or address) and log every notification. Writes once, only if told to (see the module note).
    Pass `records` to keep what was heard if this is cut short (Ctrl-C): it is filled as notifications arrive."""
    bleak = bleak or _bleak()
    if write_to is not None:
        refuse_update_char(write_to)   # before connecting to anything
    dev = await bleak.BleakScanner.find_device_by_name(target, timeout=15)
    if dev is None:
        dev = await bleak.BleakScanner.find_device_by_address(target, timeout=15)
    if dev is None:
        raise ValueError(f"{target} not found. Is it on and close, and is nothing else (a phone app) connected to it?")
    label = labels(dev.address)
    t0 = time.monotonic()
    records = [] if records is None else records
    gone = asyncio.Event()
    listening = True   # bleak also calls the callback when we close the link ourselves; that is not a drop

    def dropped(_client) -> None:
        if not listening:
            return
        records.append(disconnect_record(time.monotonic() - t0, label))
        say(f"disconnected after {time.monotonic() - t0:.1f} s")
        gone.set()

    async with bleak.BleakClient(dev, timeout=20, disconnected_callback=dropped) as client:
        say(f"connected to {label}")
        chars = [(s, c) for s in client.services for c in s.characteristics]
        for s, c in chars:
            say(f"  {s.uuid} / {c.uuid}  {','.join(c.properties)}")
        for s, c in chars:
            if s.uuid.lower() in UPDATE_SERVICES or c.uuid.lower() in UPDATE_CHARS:
                say(f"  not subscribing to {c.uuid}: firmware update")   # subscribing writes to the device, so not here either
            elif "notify" in c.properties or "indicate" in c.properties:
                try:
                    await client.start_notify(c, lambda ch, data, u=c.uuid: records.append(note_record(time.monotonic() - t0, label, u, data)))
                except Exception as e:   # a characteristic that refuses is skipped; the others are still worth hearing
                    say(f"  skipped {c.uuid}: {type(e).__name__}")
        if write_to is not None:
            c = pick_write_target(client.services, write_to)
            await client.write_gatt_char(c, handshake, response="write" in c.properties)
            say(f"wrote {len(handshake)} bytes to {c.uuid}")
        try:
            await asyncio.wait_for(gone.wait(), seconds)   # ends early if the link drops: there is nothing more to hear
        except asyncio.TimeoutError:
            pass
        finally:
            listening = False
    return records


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Survey Bluetooth LE devices: advertisements, and raw notifications from one device",
                                 epilog="Exit code: 0 fine, 1 nothing heard or the connection failed, 2 usage error or no Bluetooth support. See docs/BLE_SURVEY.md.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sc = sub.add_parser("scan", help="listen for advertisements (reads only)")
    sc.add_argument("--seconds", type=float, default=10)
    sc.add_argument("--name", help="only devices whose name contains this")
    wa = sub.add_parser("watch", help="connect to one device and log its notifications (writes only with --write-to and --handshake)")
    wa.add_argument("device", help="its name (for example TP930) or address")
    wa.add_argument("--seconds", type=float, default=30)
    wa.add_argument("--write-to", metavar="UUID", help="the one characteristic to write the handshake to")
    wa.add_argument("--handshake", metavar="HEX", help="the bytes to write, for example '01 09 8A'")
    for p in (sc, wa):
        p.add_argument("--out", help="write the records here as JSON lines")
        p.add_argument("--show-address", action="store_true", help="log real addresses instead of short labels")
    ns = ap.parse_args(argv)
    if not math.isfinite(ns.seconds) or ns.seconds <= 0:
        print("--seconds must be a number above 0", file=sys.stderr)
        return 2
    labels = Labels(ns.show_address)
    try:
        if ns.cmd == "scan":
            records = asyncio.run(scan(ns.seconds, ns.name, labels))
            _write_lines(ns.out, records)
            devs = {}
            for r in records:
                devs.setdefault(r["device"], []).append(r)
            for d, rs in sorted(devs.items(), key=lambda kv: -max(r["rssi"] for r in kv[1])):
                last = rs[-1]
                say_safely(f"{d}  {last['name'] or '(no name)':20}  {len(rs):3} adverts  best {max(r['rssi'] for r in rs)} dBm  {', '.join(last['services']) or 'no services listed'}")
            print(f"{len(devs)} device(s) heard in {ns.seconds:g} s")
            return 0 if devs else 1
        if (ns.write_to is None) != (ns.handshake is None):
            print("--write-to and --handshake go together: both, or neither (neither writes nothing)", file=sys.stderr)
            return 2
        hs = parse_hex(ns.handshake) if ns.handshake is not None else None
        if ns.write_to is not None:
            refuse_update_char(ns.write_to)   # before any connection
        records: list[dict] = []
        failure = None
        try:
            asyncio.run(watch(ns.device, ns.seconds, labels, ns.write_to, hs, records=records))
        except KeyboardInterrupt:
            print("stopped early; keeping what was heard", file=sys.stderr)
        except ValueError:
            raise
        except Exception as e:   # the link failed: what was heard so far is still saved below
            failure = type(e).__name__
        _write_lines(ns.out, records)
        heard = [r for r in records if r.get("kind") == "notify"]
        print(f"{len(heard)} notification(s) in {ns.seconds:g} s")
        print("\n".join(summarize_notes(records)))
        if failure:
            print(f"failed: {failure}. What was heard is saved. Is Bluetooth on, and is the thermometer on, close, and free of its phone app?",
                  file=sys.stderr)
            return 1
        return 0 if heard else 1
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    except Exception as e:   # a Bluetooth or file error: its text can hold a device address, so only the kind is shown
        print(f"failed: {type(e).__name__}. Is Bluetooth on, and is the thermometer on, close, and free of its phone app?", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
