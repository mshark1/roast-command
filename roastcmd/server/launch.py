"""Helpers for running the live server unattended on Windows: keep the PC awake, notice a
server that is already running, find an unfinished cook, open the browser."""
from __future__ import annotations

import sys
import threading
import time
import socket
import webbrowser
from contextlib import contextmanager
from datetime import datetime, timedelta

from ..archive import own_cooks
from ..models import Phase
from ..store import CookStore

ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x1, 0x2


def _set_execution_state(flags: int) -> bool:
    if sys.platform != "win32":
        return False
    import ctypes
    fn = ctypes.windll.kernel32.SetThreadExecutionState
    fn.argtypes, fn.restype = [ctypes.c_uint], ctypes.c_uint
    return fn(flags) != 0


@contextmanager
def keep_awake():
    """Block idle sleep and display-off while active. Yields True if Windows accepted it.

    The request belongs to the calling thread, so hold it on one that lives as long as the
    server does. Windows drops it if the process dies. It does not stop a manual sleep.
    """
    ok = _set_execution_state(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)
    try:
        yield ok
    finally:
        if ok:
            _set_execution_state(ES_CONTINUOUS)


def port_in_use(port: int, host: str = "127.0.0.1") -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(0.5)
        return s.connect_ex((host, port)) == 0


def unfinished_cook(store: CookStore, now: datetime | None = None, max_age_h: float = 24) -> str | None:
    """The most recent cook recorded here, if it went in the oven in the last day and never reached `done`."""
    cooks = own_cooks(store)
    if not cooks:
        return None
    try:
        events = store.load(cooks[-1])[3]
    except (OSError, ValueError, KeyError):
        return None
    if not events or any(e.phase == Phase.DONE for e in events):
        return None
    now = now or datetime.now().astimezone()
    return cooks[-1] if now - min(e.t for e in events) <= timedelta(hours=max_age_h) else None


def unfinished_cooks(store: CookStore, now: datetime | None = None, max_age_h: float = 24) -> list[str]:
    """Every cook recorded here that went in the oven in the last day and never reached `done`, oldest first."""
    now = now or datetime.now().astimezone()
    out = []
    for cid in own_cooks(store):
        try:
            # skip reading old cooks: the events of one not written to for a day are older still
            if (store.path(cid) / "events.jsonl").stat().st_mtime < now.timestamp() - max_age_h * 3600:
                continue
            events = store.load(cid)[3]
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if events and not any(e.phase == Phase.DONE for e in events) and \
                now - min(e.t for e in events) <= timedelta(hours=max_age_h):
            out.append(cid)
    return out


def open_when_ready(url: str, port: int, timeout_s: float = 20) -> None:
    def wait() -> None:
        end = time.monotonic() + timeout_s
        while time.monotonic() < end:
            if port_in_use(port):
                webbrowser.open(url)
                return
            time.sleep(0.25)
    threading.Thread(target=wait, daemon=True, name="open-browser").start()
