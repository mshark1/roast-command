"""Kept alerts (#203): every notice the server raises, saved so a page opened later can list it.

A cook's notices go in `notices.jsonl` in its own folder, one JSON object per line. Notices that belong to no
cook (the radio stopped, a question about a probe id) go in `app-notices.jsonl` in the cooks folder. Only that a
notice happened is kept: silencing or dismissing one happens in the browser and is not recorded.

Writing must never hurt a cook: `record` is called from the server loop, so a failed write is reported and
dropped, and a file past `MAX_BYTES` stops growing (a repeating question cannot fill a disk). Reading is
forgiving: a damaged line is skipped, so one bad write does not hide the rest.
"""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime
from pathlib import Path
from typing import Any

from .store import CookStore

NOTICES_FILE = "notices.jsonl"
APP_FILE = "app-notices.jsonl"
LEVELS = ("info", "warn", "alarm")
MAX_TEXT = 500
MAX_BYTES = 1_000_000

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
    line = json.dumps({"id": str(notice.get("id") or ""), "level": level, "text": text[:MAX_TEXT], "t": _iso(notice.get("t")),
                       "cook_id": cook_id, "cook_name": notice.get("cook_name") or None}, ensure_ascii=False)
    try:
        with _lock:
            if path.exists() and path.stat().st_size > MAX_BYTES:
                return False
            with open(path, "a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        return True
    except OSError as e:
        if str(path) not in _warned:       # once per file, not once per notice
            _warned.add(str(path))
            log.warning("could not keep a notice in %s: %s", path, e)
        return False


def _read(path: Path) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    try:
        with open(path, encoding="utf-8") as fh:
            for raw in fh:
                try:
                    d = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(d, dict) and d.get("level") in LEVELS and isinstance(d.get("text"), str):
                    out.append({k: d.get(k) for k in ("id", "level", "text", "t", "cook_id", "cook_name")})
    except FileNotFoundError:
        pass
    return out


def read_cook(folder: Path) -> list[dict[str, Any]]:
    """A cook's notices, oldest first. A cook from before this existed has none."""
    return _read(folder / NOTICES_FILE)


def read_all(store: CookStore, limit: int = 300) -> dict[str, Any]:
    """Every kept notice, newest first: `cooks` (belonging to a cook) and `app` (belonging to none), each cut to `limit`."""
    cooks: list[dict[str, Any]] = []
    for cid in store.list_cooks():
        cooks += _read(store.path(cid) / NOTICES_FILE)
    app = _read(store.root / APP_FILE)
    # a notice for a cook whose folder is gone is kept in the app file with its cook_id: it is still a cook's
    cooks += [n for n in app if n["cook_id"]]
    app = [n for n in app if not n["cook_id"]]
    key = lambda n: n["t"] or ""   # noqa: E731  (ISO times in one offset sort as text; across offsets, close enough for a list)
    cooks.sort(key=key, reverse=True)
    app.sort(key=key, reverse=True)
    return {"cooks": cooks[:limit], "app": app[:limit], "truncated": len(cooks) > limit or len(app) > limit}
