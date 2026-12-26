"""Kept alerts (#203): every notice the server raises, saved so a page opened later can list it.

A cook's notices go in `notices.jsonl` in its own folder, one JSON object per line. Notices that belong to no
cook (the radio stopped, a question about a probe id) go in `app-notices.jsonl` in the cooks folder. Only that a
notice happened is kept: silencing or dismissing one is not recorded. A pull alarm keeps its `pull_alarm` id, which
its repeats share, so that a page can group them.

Writing must never hurt or delay a cook: the server loop only hands a notice to `NoticeWriter`, one background
thread with a bounded queue, so a slow or stuck disk cannot hold back a live alarm. A failed write is logged and
dropped. The app file is the one a repeating question could grow without end, so past `MAX_BYTES` it drops its
oldest lines (and says so in the log); a cook's own file keeps everything up to a very high ceiling. Reading is
forgiving: a damaged line is skipped, so one bad write does not hide the rest.

An exported cook takes its alerts along (archive.py). The folder a file is in says whose alerts they are, not the
`cook_id` in its lines: an imported cook may have a new id, and its old one may be another cook here.
"""
from __future__ import annotations

import json
import logging
import queue
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from .store import CookStore

NOTICES_FILE = "notices.jsonl"
APP_FILE = "app-notices.jsonl"
LEVELS = ("info", "warn", "alarm")
MAX_TEXT = 500
MAX_BYTES = 1_000_000          # the app file: past this its oldest lines go
COOK_MAX_BYTES = 20_000_000    # a cook's own file: kept whole; this only stops a runaway
QUEUE_MAX = 1000

log = logging.getLogger("roastcmd.server")
_lock = threading.Lock()
_warned: set[str] = set()


def _iso(t: Any) -> str | None:
    return t.isoformat() if isinstance(t, datetime) else (str(t) if t else None)


def _file_for(store: CookStore, cook_id: str | None) -> Path:
    if cook_id and (store.path(cook_id) / "roast.json").exists():
        return store.path(cook_id) / NOTICES_FILE
    return store.root / APP_FILE


def record(store: CookStore, notice: dict[str, Any]) -> bool:
    """Append one notice (the server's own dict: id, level, text, t, cook_id, cook_name). False when it was not kept.
    Never raises: whatever goes wrong here is a missing line in a list, not a cook that stops."""
    try:
        return _record(store, notice)
    except Exception as e:
        if "record" not in _warned:
            _warned.add("record")
            log.warning("could not keep a notice: %s: %s", type(e).__name__, e)
        return False


def _record(store: CookStore, notice: dict[str, Any]) -> bool:
    level = notice.get("level")
    text = str(notice.get("text") or "").strip()
    if level not in LEVELS or not text:
        return False
    cook_id = notice.get("cook_id") or None
    path = _file_for(store, cook_id)
    kept = {"id": str(notice.get("id") or ""), "level": level, "text": text[:MAX_TEXT], "t": _iso(notice.get("t")),
            "cook_id": cook_id, "cook_name": notice.get("cook_name") or None}
    if notice.get("pull_alarm"):
        kept["pull_alarm"] = str(notice["pull_alarm"])
    line = json.dumps(kept, ensure_ascii=False)
    try:
        with _lock:
            if path.exists():
                size = path.stat().st_size
                if path == store.root / APP_FILE and size > MAX_BYTES:
                    try:
                        _drop_oldest(path)
                    except OSError as e:     # Windows refuses the replace while a page is reading the file: save this alert, trim next time
                        log.warning("could not trim %s now (%s); the alert is kept and it is trimmed next time", path, e)
                elif path != store.root / APP_FILE and size > COOK_MAX_BYTES:
                    if str(path) not in _warned:
                        _warned.add(str(path))
                        log.warning("%s is past %d bytes: new alerts for this cook are not kept", path, COOK_MAX_BYTES)
                    return False
            with open(path, "ab") as fh:
                if fh.tell() and _last_byte(path) != b"\n":
                    fh.write(b"\n")      # a write cut short last time must not swallow this line
                fh.write(line.encode("utf-8") + b"\n")
        return True
    except OSError as e:
        if str(path) not in _warned:       # once per file, not once per notice
            _warned.add(str(path))
            log.warning("could not keep a notice in %s: %s", path, e)
        return False


def _last_byte(path: Path) -> bytes:
    with open(path, "rb") as fh:
        fh.seek(-1, 2)
        return fh.read(1)


def _drop_oldest(path: Path) -> None:
    """The file is full: keep its newest three quarters. Caller holds `_lock`."""
    with open(path, "rb") as fh:
        lines = fh.read().splitlines(keepends=True)
    keep, total = [], 0
    for ln in reversed(lines):
        total += len(ln)
        if total > MAX_BYTES * 3 // 4:
            break
        keep.append(ln)
    keep.reverse()
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(b"".join(keep))
    tmp.replace(path)
    log.warning("%s was full: dropped its %d oldest alerts", path, len(lines) - len(keep))


class NoticeWriter:
    """Saves notices on one background thread. `submit` never waits: a full queue (a disk that has stopped
    answering) drops the notice and logs it once, and the live alarm has already gone out."""

    def __init__(self, store: CookStore, maxsize: int = QUEUE_MAX):
        self.store = store
        self._q: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize)
        self._thread: threading.Thread | None = None
        self._start_lock = threading.Lock()
        self._full_warned = False

    def submit(self, notice: dict[str, Any]) -> bool:
        with self._start_lock:
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="notice-writer", daemon=True)
                self._thread.start()
        try:
            self._q.put_nowait(notice)
            return True
        except queue.Full:
            if not self._full_warned:
                self._full_warned = True
                log.warning("alerts are not being saved fast enough: new ones are dropped until the disk catches up")
            return False

    def _run(self) -> None:
        while True:
            n = self._q.get()
            try:
                if n is None:
                    return
                record(self.store, n)
            finally:
                self._q.task_done()

    def flush(self, timeout: float = 5.0) -> bool:
        """Wait until everything handed in so far is written (tests; shutdown). False if it did not finish in time."""
        done = threading.Event()
        threading.Thread(target=lambda: (self._q.join(), done.set()), daemon=True).start()
        return done.wait(timeout)

    def stop(self, timeout: float = 3.0) -> None:
        if self._thread is None:
            return
        try:
            self._q.put_nowait(None)
        except queue.Full:
            return
        self._thread.join(timeout)


def _read(path: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    try:
        with open(path, "rb") as fh:
            for raw in fh:
                try:
                    d = json.loads(raw.decode("utf-8"))
                except (ValueError, RecursionError):   # not JSON, not UTF-8 (a ValueError), or nested too deeply
                    continue
                if not (isinstance(d, dict) and d.get("level") in LEVELS and isinstance(d.get("text"), str)):
                    continue
                n = {k: d.get(k) for k in ("id", "level", "text", "t", "cook_id", "cook_name")}
                if not (n["t"] is None or isinstance(n["t"], str)):
                    continue             # a time that is not text would break the sort and the pages
                for k in ("id", "cook_id", "cook_name"):
                    if n[k] is not None and not isinstance(n[k], str):
                        n[k] = None
                if d.get("pull_alarm") and isinstance(d["pull_alarm"], str):
                    n["pull_alarm"] = d["pull_alarm"]
                out.append(n)
    except FileNotFoundError:
        pass
    return out


def read_cook(folder: Path) -> list[dict[str, Any]]:
    """A cook's notices, oldest first, under the id its folder has now. A cook from before this existed has none."""
    return [{**n, "cook_id": folder.name} for n in _read(folder / NOTICES_FILE)]


def read_bytes(folder: Path) -> bytes:
    """A cook's notices file as it is, for an export. Not caught between two halves of a line being written."""
    with _lock:
        return (folder / NOTICES_FILE).read_bytes()


def read_all(store: CookStore, limit: int = 300, info: bool = True) -> dict[str, Any]:
    """Every kept notice, newest first: `cooks` (belonging to a cook) and `app` (belonging to none), each cut to `limit`.
    With `info=False` the info messages are left out before the cut, so hidden ones cannot use up the limit."""
    cooks: list[dict[str, Any]] = []
    for cid in store.list_cooks():
        cooks += read_cook(store.path(cid))
    app = _read(store.root / APP_FILE)
    # a notice for a cook whose folder is gone is kept in the app file with its cook_id: it is still a cook's
    cooks += [n for n in app if n["cook_id"]]
    app = [n for n in app if not n["cook_id"]]
    if not info:
        cooks = [n for n in cooks if n["level"] != "info"]
        app = [n for n in app if n["level"] != "info"]
    key = lambda n: n["t"] or ""   # noqa: E731  (ISO times in one offset sort as text; across offsets, close enough for a list)
    cooks.sort(key=key, reverse=True)
    app.sort(key=key, reverse=True)
    return {"cooks": cooks[:limit], "app": app[:limit], "truncated": len(cooks) > limit or len(app) > limit}
