"""python -m roastcmd.server [--host 0.0.0.0] [--port 8433] [--radio] [--demo] [--replay ID] ..."""
from __future__ import annotations

import argparse
import socket
import sys
import tempfile

from ..cli import DEFAULT_RTL433_EXE
from ..store import CookStore
from .app import Hub, create_app


def lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 80))  # no packet is sent; picks the LAN interface
            return s.getsockname()[0]
    except OSError:
        return socket.gethostbyname(socket.gethostname())


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m roastcmd.server", description="Roast Command web server")
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8433)
    ap.add_argument("--radio", action="store_true", help="read the ThermoPro probes via rtl_433")
    ap.add_argument("--exe", default=DEFAULT_RTL433_EXE)
    ap.add_argument("--probes", default="data/probes.json")
    ap.add_argument("--gain", type=float)
    ap.add_argument("--demo", action="store_true", help="synthetic cook on a virtual clock")
    ap.add_argument("--replay", metavar="COOK_ID", help="replay a recorded cook on a virtual clock")
    ap.add_argument("--speed", type=float, default=60.0, help="demo/replay time multiplier")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--loop", action="store_true", help="demo/replay: start over after done")
    ap.add_argument("--resume", nargs="?", const="", metavar="COOK_ID",
                    help="resume a cook (default: most recent)")
    ap.add_argument("--data", help="cooks directory (default data/cooks; replay reads from it; demo writes to a temp dir unless given)")
    ap.add_argument("--key", help=argparse.SUPPRESS)
    a = ap.parse_args(argv)
    try:
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[attr-defined]
    except Exception:
        pass

    import uvicorn
    if a.demo or a.replay:
        from .demo import demo_driver, replay_driver
        tmp = tempfile.mkdtemp(prefix="roastcmd-")
        store = CookStore(a.data if a.demo and a.data else tmp)
        hub = Hub(store, mode="demo" if a.demo else "replay", key=a.key)
        if a.demo:
            hub.driver = demo_driver(hub, store, a.seed, a.speed, a.loop)
        else:
            hub.driver = replay_driver(hub, store, CookStore(a.data), a.replay, a.speed, a.probes, a.loop)
    else:
        store = CookStore(a.data)
        radio = {"exe": a.exe, "probes": a.probes, "gain": a.gain} if a.radio else None
        hub = Hub(store, mode="live", key=a.key, radio=radio)
        if a.resume is not None:
            try:
                hub.resume(a.resume or None)
            except (ValueError, FileNotFoundError) as e:
                print(f"  ! resume: {e}")
                return 1
    app = create_app(hub)
    host = lan_ip() if a.host in ("0.0.0.0", "::") else a.host
    base = f"http://{host}:{a.port}/"
    print(f"Roast Command server ({hub.mode}{f', {a.speed:g}x' if hub.mode != 'live' else ''})"
          f"  cooks in {store.root}")
    print(f"  view:    {base}")
    print(f"  control: {base}?key={hub.key}")
    if hub.session:
        print(f"  cook:    {hub.session.cid}")
    print("  Ctrl+C to stop.", flush=True)
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
