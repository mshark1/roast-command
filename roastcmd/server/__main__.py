"""python -m roastcmd.server [--host 0.0.0.0] [--port 8433] [--radio] [--demo] [--replay ID] ..."""
from __future__ import annotations

import argparse
import logging
import math
import os
import shlex
import socket
import sys
import tempfile
from pathlib import Path

from ..cli import DEFAULT_RTL433_EXE
from ..ingest.rtl433 import setup_logging
from ..store import CookStore
from .app import Hub, create_app
from .guard import allowed_from_env, parse_allowed
from .launch import keep_awake, open_when_ready, port_in_use, unfinished_cooks
from .sim_rtl433 import SCENARIOS as SIM_SCENARIOS
from .sim_rtl433 import main as sim_main


def lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 80))  # no packet is sent; picks the LAN interface
            return s.getsockname()[0]
    except OSError:
        return socket.gethostbyname(socket.gethostname())


def split_args(text: str) -> list[str]:
    """`--radio-args` as a list. On Windows `shlex` keeps the quotes around a quoted path with spaces, so take them off."""
    parts = shlex.split(text, posix=os.name != "nt")
    if os.name == "nt":
        parts = [x[1:-1] if len(x) > 1 and x[0] == x[-1] and x[0] in "\"'" else x for x in parts]
    return parts


def sim_radio(scenario: str, speed: float, probes: str | None) -> dict:
    """The `radio` setting for a simulated rtl_433. Its own probe map (in a temp folder) unless `probes` is given."""
    if probes is None:
        probes = str(Path(tempfile.mkdtemp(prefix="roastcmd-sim-")) / "probes.json")
        sim_main(["--write-probes", probes])
    return {"exe": sys.executable, "probes": probes, "gain": None,
            "args": [str(Path(__file__).with_name("sim_rtl433.py")), "--scenario", scenario, "--speed", f"{speed:g}"]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m roastcmd.server", description="Roast Command web server")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8433)
    ap.add_argument("--radio", action="store_true", help="read the ThermoPro probes via rtl_433")
    ap.add_argument("--exe", default=DEFAULT_RTL433_EXE)
    ap.add_argument("--radio-args", metavar="ARGS",
                    help="run the --exe with exactly these arguments, in place of the usual rtl_433 ones (a stand-in program)")
    ap.add_argument("--radio-sim", metavar="SCENARIO", choices=SIM_SCENARIOS,
                    help="a simulated radio, no dongle: " + ", ".join(SIM_SCENARIOS) + " (see roastcmd/server/sim_rtl433.py)")
    ap.add_argument("--sim-speed", type=float, default=None,
                    help="--radio-sim: packets this many times as often (default 1). The app's own time limits stay in "
                         "real time, so a probe only goes stale and the battery-change question only appears at speed 1 "
                         "or so (the question takes 10 real minutes)")
    ap.add_argument("--probes", default=None, help="probe map from `discover` (default data/probes.json)")
    ap.add_argument("--gain", type=float)
    ap.add_argument("--demo", action="store_true", help="synthetic cook on a virtual clock")
    ap.add_argument("--replay", metavar="COOK_ID", help="replay a recorded cook on a virtual clock")
    ap.add_argument("--speed", type=float, default=60.0, help="demo/replay time multiplier")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--loop", action="store_true", help="demo/replay: start over after done")
    ap.add_argument("--cooks", type=int, choices=(1, 2), default=1,
                    help="demo: how many simulated cooks, on one clock (2: a rib roast and a top loin)")
    ap.add_argument("--shared-oven", action="store_true",
                    help="demo with --cooks 2: both cooks in one oven, sharing its air probe")
    ap.add_argument("--resume", nargs="*", metavar="COOK_ID",
                    help="resume these cooks (default: the most recent one)")
    ap.add_argument("--ask-resume", action="store_true",
                    help="offer to resume the unfinished cooks from the last 24 h")
    ap.add_argument("--open", action="store_true", help="open the control page in the browser")
    ap.add_argument("--allow-sleep", action="store_true",
                    help="live mode: don't keep the PC and its display awake")
    ap.add_argument("--data", help="cooks directory (default data/cooks; replay reads from it; demo writes to a temp dir unless given)")
    ap.add_argument("--allow-host", action="append", default=[], metavar="NAME",
                    help="also answer to this host name (repeatable; a leading *. matches a domain). IP addresses, "
                         "localhost and local names (.local, .lan, .home, .internal) always work. Also ROAST_ALLOWED_HOSTS")
    ap.add_argument("--key", default=os.environ.get("ROAST_KEY"), help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    if a.cooks != 1 and not a.demo:
        ap.error("--cooks is for --demo")
    if a.shared_oven and a.cooks < 2:
        ap.error("--shared-oven needs --demo --cooks 2")
    if a.radio_sim and (a.demo or a.replay or a.radio):
        ap.error("--radio-sim is a radio of its own: not with --radio, --demo or --replay")
    if a.sim_speed is not None and not a.radio_sim:
        ap.error("--sim-speed is for --radio-sim")
    if a.sim_speed is not None and not (math.isfinite(a.sim_speed) and a.sim_speed > 0):
        ap.error("--sim-speed must be a number above 0")
    if a.radio_args and not a.radio:
        ap.error("--radio-args needs --radio (and cannot be used with --radio-sim)")
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass
    # Radio warnings (rtl_433 restarts, a dongle failing) with the time, so they line up with a cook (#143).
    # Only roastcmd's own loggers: uvicorn keeps its own handlers and levels.
    setup_logging(logging.INFO, logger="roastcmd")

    # Before touching a cook: a second server would fight the first for the radio and the log.
    if port_in_use(a.port):
        print(f"  ! Something is already running on port {a.port}, probably Roast Command in another window."
              "\n    Use that one, or close it first.")
        return 1

    import uvicorn
    if a.demo or a.replay:
        from .demo import demo_driver, multi_demo_driver, replay_driver
        tmp = tempfile.mkdtemp(prefix="roastcmd-")
        store = CookStore(a.data if a.demo and a.data else tmp)
        hub = Hub(store, mode="demo" if a.demo else "replay", key=a.key)
        if a.demo and a.cooks > 1:
            hub.driver = multi_demo_driver(hub, store, a.seed, a.speed, a.loop, a.shared_oven)
        elif a.demo:
            hub.driver = demo_driver(hub, store, a.seed, a.speed, a.loop)
        else:
            hub.driver = replay_driver(hub, store, CookStore(a.data), a.replay, a.speed, a.probes or "data/probes.json", a.loop)
    else:
        # A simulated radio never writes into the real data folder: its made-up readings would look real to the
        # awards check, and --resume would add them to the latest real cook. The radio log goes in the parent of
        # the cooks folder, so the cooks go in <temp>/cooks.
        sim_tmp = Path(tempfile.mkdtemp(prefix="roastcmd-radio-sim-")) if a.radio_sim and not a.data else None
        store = CookStore(a.data or (sim_tmp / "cooks" if sim_tmp else None))
        if a.ask_resume and a.resume is None:
            cids = unfinished_cooks(store)
            if cids and not input(f"Resume unfinished cook{'s' if len(cids) > 1 else ''} {', '.join(cids)}? "
                                  "(y/n) [y]: ").strip().lower().startswith("n"):
                a.resume = cids
        radio = {"exe": a.exe, "probes": a.probes or "data/probes.json", "gain": a.gain} if a.radio else None
        if a.radio_args and radio:
            radio["args"] = split_args(a.radio_args)
        if a.radio_sim:
            radio = sim_radio(a.radio_sim, a.sim_speed or 1.0, a.probes)
            print(f"  simulated radio: {a.radio_sim}, probes {radio['probes']}")
            if sim_tmp:
                print(f"  its cooks and radio log go in {sim_tmp}, not in data/")
        hub = Hub(store, mode="live", key=a.key, radio=radio)
        if a.resume is not None:
            try:
                for cid in a.resume or [None]:
                    hub.resume(cid)
            except (ValueError, FileNotFoundError) as e:
                print(f"  ! resume: {e}")
                return 1
    app = create_app(hub, allow_hosts=parse_allowed(*a.allow_host) + allowed_from_env())
    host = lan_ip() if a.host in ("0.0.0.0", "::") else a.host
    base = f"http://{host}:{a.port}/"
    print(f"Roast Command server ({hub.mode}{f', {a.speed:g}x' if hub.mode != 'live' else ''})"
          f"  cooks in {store.root}")
    print(f"  view:    {base}")
    print(f"  control: {base}?key={hub.key}")
    for cid in hub.cook_ids():
        print(f"  cook:    {cid}")
    print("  Ctrl+C to stop.", flush=True)
    if a.open:
        local = "localhost" if a.host in ("0.0.0.0", "::") else a.host
        open_when_ready(f"http://{local}:{a.port}/?key={hub.key}", a.port)
    if hub.mode != "live" or a.allow_sleep:
        uvicorn.run(app, host=a.host, port=a.port, log_level="warning")
        return 0
    with keep_awake() as awake:
        print("  This PC will stay awake while this window is open." if awake else
              "  ! Couldn't keep the PC awake: turn off sleep in Windows settings for the cook.", flush=True)
        uvicorn.run(app, host=a.host, port=a.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
