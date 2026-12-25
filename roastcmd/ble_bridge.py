"""Bluetooth probes for the radio pipeline: connects to TP930 thermometers and prints what they send as rtl_433-style lines.

Roast Command's radio reads JSON lines from one program (``--exe``), maps them to probes and cooks, and watches for
dropouts. This program is such a program for Bluetooth: it needs no change to the server, and Bluetooth (and its asyncio
and platform quirks) stays in its own process. It can also run rtl_433 next to it (and starts it again if it ends, leaving the Bluetooth side alone) and pass its lines through, so RF and
Bluetooth probes run together::

    python -m roastcmd.ble_bridge --ble TP930=1 --rtl433 rtl_433 -- -f 433.92M -R 84 -R 97 ...
    python -m roastcmd.ble_bridge --sim 1                   # a simulated thermometer, no hardware

``--ble NAME[=ID]`` connects to the device called NAME (or at that address) and reports it as id ID (default: NAME). It can
be repeated: each thermometer is its own device with its own id. In probes.json a Bluetooth probe is the same as an RF
one: ``{"model": "TP930", "id": "1", "probe": 1, "probe_id": "tp930-1", "role": "meat"}``.

It writes only the handshake, once per connection, to the one characteristic named in ``ingest/ble_tp930.py``
(never anywhere else: see ble_survey.py). A phone app and this program cannot both hold the thermometer: close the app.
If the connection drops or nothing arrives for ``STALE_S`` seconds it reconnects, with a growing wait, and prints nothing in
the meantime, so the radio's own dropout checks see a lost probe, never a stale number.
Nothing here is a food-safety check.
"""
from __future__ import annotations

import argparse
import asyncio
import random
import signal
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime

from . import ble_survey, childguard
from .ingest import ble_tp930 as tp
from .ingest.rtl433 import DEFAULT_SILENCE_TIMEOUT_S

STALE_S = 10.0        # no frame for this long: the link is dead, connect again
BACKOFF_S = (2.0, 4.0, 8.0, 15.0)   # waits between tries; the last one repeats
UP_S = 30.0           # a link that stayed up this long starts the waits again


def _now() -> datetime:
    return datetime.now().astimezone()


class Emitter:
    """Prints one line at a time, from any thread, flushed at once (the radio reads them as they come)."""

    def __init__(self, out=None):
        self.out, self.lock = out or sys.stdout, threading.Lock()

    def __call__(self, line: str) -> None:
        with self.lock:
            print(line, file=self.out, flush=True)


async def run_device(name: str, device_id: str, emit: Callable[[str], None], bleak=None, stop: asyncio.Event | None = None,
                     log: Callable[[str], None] = lambda s: print(s, file=sys.stderr, flush=True), backoff=BACKOFF_S) -> None:
    """Keep one thermometer connected and emit its readings, until `stop` is set."""
    bleak = bleak or ble_survey._bleak()
    stop = stop or asyncio.Event()
    tries = 0
    while not stop.is_set():
        started = time.monotonic()
        try:
            dev = await bleak.BleakScanner.find_device_by_name(name, timeout=15) or await bleak.BleakScanner.find_device_by_address(name, timeout=5)
            if dev is None:
                log(f"{name}: not found. Is it on and close, and is the phone app closed?")
            else:
                await _session(dev, device_id, emit, bleak, stop, log)
        except Exception as e:   # a failed connection is normal on Bluetooth: say it and try again
            log(f"{name}: {type(e).__name__}: {e}")
        if stop.is_set():
            return
        tries = 0 if time.monotonic() - started > UP_S else tries + 1
        wait = backoff[min(max(tries, 1) - 1, len(backoff) - 1)]
        log(f"{name}: reconnecting in {wait:g} s")
        try:
            await asyncio.wait_for(stop.wait(), wait)
        except asyncio.TimeoutError:
            pass


async def _session(dev, device_id, emit, bleak, stop, log) -> None:
    gone, last = asyncio.Event(), [time.monotonic()]

    def on_frame(_, data) -> None:
        f = tp.decode_frame(bytes(data))
        if f is not None:
            last[0] = time.monotonic()
            emit(tp.to_line(device_id, f, _now()))

    async with bleak.BleakClient(dev, timeout=20, disconnected_callback=lambda _c: gone.set()) as client:
        notify = [c for s in client.services if s.uuid.lower() == tp.SERVICE for c in s.characteristics if c.uuid.lower() == tp.NOTIFY]
        if len(notify) != 1:
            raise RuntimeError("this is not a TP930: its notify characteristic is missing")
        write = ble_survey.pick_write_target(client.services, tp.WRITE)   # the one write, and it cannot be the update service
        await client.start_notify(notify[0], on_frame)
        await client.write_gatt_char(write, tp.HANDSHAKE, response="write" in write.properties)
        log(f"{device_id}: connected")
        last[0] = time.monotonic()
        while not stop.is_set() and not gone.is_set() and time.monotonic() - last[0] < STALE_S:
            await asyncio.sleep(0.5)
        log(f"{device_id}: " + ("stopped" if stop.is_set() else "disconnected" if gone.is_set() else f"no frame for {STALE_S:g} s"))


async def run_sim(device_id: str, emit: Callable[[str], None], scenario: str = "rise", speed: float = 1.0, stop: asyncio.Event | None = None,
                  seed: int = 1) -> None:
    """A made-up thermometer: probes 1 and 2 warm up, probe 3 sits at room temperature, probe 4 is not plugged in.
    ``dropout``: the link is silent from 2 to 7 minutes in, as when the thermometer is out of range."""
    stop, rnd, t0 = stop or asyncio.Event(), random.Random(seed), time.monotonic()
    while not stop.is_set():
        el = (time.monotonic() - t0) * speed
        if not (scenario == "dropout" and 120 <= el < 420):
            temps = [20 + el * 0.02 + rnd.uniform(-.05, .05), 20 + el * 0.012 + rnd.uniform(-.05, .05), 21.0 + rnd.uniform(-.05, .05), None]
            emit(tp.to_line(device_id, tp.Frame(tuple(round(c, 1) if c is not None else None for c in temps), 93), _now()))
        try:
            await asyncio.wait_for(stop.wait(), 1.5 / max(speed, 0.1))
        except asyncio.TimeoutError:
            pass


def pass_through(cmd: list[str], emit: Callable[[str], None], stop: threading.Event,
                 on_line: Callable[[], None] | None = None) -> subprocess.Popen:
    """Run another program (rtl_433) and print every line it prints. Its errors go to ours. `on_line` is called for each
    line the program prints, so a caller can tell when it has gone quiet. The program is tied to this one where the
    system allows it (see childguard), so it does not outlive a bridge that is ended without a chance to stop it."""
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=sys.stderr, stdin=subprocess.DEVNULL, text=True, encoding="utf-8",
                            errors="replace", bufsize=1)
    if sys.platform == "win32" and not childguard.tie_to_parent(proc):
        print("rtl_433 could not be tied to the bridge: it may stay running if the bridge is ended without a chance to stop it",
              file=sys.stderr, flush=True)

    def pump():
        for line in proc.stdout:
            if on_line is not None:
                on_line()
            emit(line.rstrip("\r\n"))
    threading.Thread(target=pump, daemon=True, name="pass-through").start()
    return proc


def _end(proc: subprocess.Popen) -> None:
    proc.terminate()
    try:
        proc.wait(5)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(5)


async def keep_child(cmd: list[str], emit: Callable[[str], None], stop: asyncio.Event,
                     log: Callable[[str], None] = lambda s: print(s, file=sys.stderr, flush=True), wait=(5.0, 15.0),
                     silence_s: float | None = DEFAULT_SILENCE_TIMEOUT_S) -> None:
    """Run rtl_433 and start it again when it ends, without touching the Bluetooth side: if this program ended with it, the
    server would restart the bridge and every thermometer would connect and handshake again. A missing program is tried again
    at the longer wait, and said once per try.

    The server's own silence check cannot see a hung rtl_433 here, since Bluetooth lines keep it quiet, so this watches the
    lines of rtl_433 alone: after `silence_s` without one (the server's own limit; None turns it off) it is ended and started
    again, as the server does. Like the server it starts counting at the first line of a run: rtl_433 prints nothing at all
    until a transmitter is on, and that is not a hang."""
    while not stop.is_set():
        last: list[float | None] = [None]   # None until rtl_433 has printed a line
        try:
            proc = pass_through(cmd, emit, threading.Event(), lambda: last.__setitem__(0, time.monotonic()))
        except OSError as e:
            log(f"rtl_433: cannot start {cmd[0]!r}: {e}")
            delay = wait[1]
        else:
            hung = False
            while not stop.is_set() and proc.poll() is None:
                if silence_s is not None and last[0] is not None and time.monotonic() - last[0] > silence_s:
                    hung = True
                    break
                await asyncio.sleep(0.5)
            if hung:
                log(f"rtl_433 printed nothing for {silence_s:.0f} s; ending it and starting it again")
                await asyncio.to_thread(_end, proc)
                delay = wait[0]
            elif proc.poll() is None:
                await asyncio.to_thread(_end, proc)
                return
            else:
                log(f"rtl_433 ended with code {proc.returncode}; starting it again")
                delay = wait[0]
        try:
            await asyncio.wait_for(stop.wait(), delay)
        except asyncio.TimeoutError:
            pass


def parse_ble(items: list[str]) -> list[tuple[str, str]]:
    """['TP930=1', 'TP930-2'] -> [('TP930', '1'), ('TP930-2', 'TP930-2')]: the name to look for and the id to report it as."""
    out = []
    for s in items:
        name, _, did = s.partition("=")
        if not name or (_ and not did):
            raise ValueError(f"--ble wants NAME or NAME=ID, not {s!r}")
        out.append((name, did or name))
    ids = [d for _, d in out]
    if len(set(ids)) != len(ids):
        raise ValueError("two thermometers cannot share an id: give each its own, for example --ble TP930=1 --ble TP930-B=2")
    return out


async def _main(ns, rest, emit) -> int:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, ValueError):   # Windows: the parent ends this program with terminate
            pass
    tasks = [asyncio.create_task(keep_child([ns.rtl433, *rest], emit, stop))] if ns.rtl433 else []
    tasks += [asyncio.create_task(run_device(n, i, emit, stop=stop)) for n, i in parse_ble(ns.ble)]
    tasks += [asyncio.create_task(run_sim(i, emit, ns.sim_scenario, ns.sim_speed, stop)) for i in ns.sim]
    try:
        while not stop.is_set() and not all(t.done() for t in tasks):
            await asyncio.sleep(0.5)
        return 0
    finally:
        stop.set()
        await asyncio.gather(*tasks, return_exceptions=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Print Bluetooth thermometer readings as rtl_433-style lines (see the module note)",
                                 usage="%(prog)s [--ble NAME[=ID]]... [--sim ID]... [--rtl433 EXE [--] rtl_433 args...]")
    ap.add_argument("--ble", action="append", default=[], metavar="NAME[=ID]", help="a TP930 to connect to (repeat for more)")
    ap.add_argument("--sim", action="append", default=[], metavar="ID", help="a simulated TP930 with this id (repeat for more)")
    ap.add_argument("--sim-scenario", choices=["rise", "dropout"], default="rise")
    ap.add_argument("--sim-speed", type=float, default=1.0)
    ap.add_argument("--rtl433", metavar="EXE", help="also run rtl_433 and pass its lines through; its arguments follow --")
    ns, rest = ap.parse_known_args(argv)
    rest = [a for a in rest if a != "--"]
    if rest and not ns.rtl433:
        ap.error(f"unknown arguments {rest}: arguments after -- are for rtl_433, which needs --rtl433 EXE")
    if not (ns.ble or ns.sim or ns.rtl433):
        ap.error("nothing to do: give --ble, --sim or --rtl433")
    if ns.sim_speed <= 0:
        ap.error("--sim-speed must be above 0")
    try:
        parse_ble(ns.ble)
        if ns.ble:
            ble_survey._bleak()
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    return asyncio.run(_main(ns, rest, Emitter()))


if __name__ == "__main__":
    sys.exit(main())
