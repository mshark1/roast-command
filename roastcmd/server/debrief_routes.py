"""Past cooks: the list, a cook's debrief, and its notes (docs/VIEW_STATE.md, "Past cooks")."""
from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import Response

from .. import debrief

class MissingFile(ValueError):
    """A file of the cook is gone. The message holds a bare file name, so it is safe to show."""


log = logging.getLogger(__name__)
BODY_MAX = 64 * 1024  # bytes: room for the longest note, whatever characters it uses


def add_debrief_routes(app: FastAPI, hub: Any, can_control: Callable[[Request], bool],
                       reply: Callable[..., Response]) -> None:
    """`hub` is the app's Hub, `can_control` checks a request's control key, `reply(obj, status)` is JSON."""

    def check_id(cook_id: str) -> None:
        # Only a name that is in the cooks folder: "..", a drive or a backslash never reach the disk.
        if cook_id not in hub.store.list_cooks():
            raise FileNotFoundError(f"no cook {cook_id!r}")

    def load(cook_id: str) -> dict[str, Any]:
        check_id(cook_id)
        try:
            return debrief.debrief(hub.store, cook_id)
        except FileNotFoundError as e:   # the cook is there, a file in it is not: as damaged as a bad one
            raise MissingFile(f"{Path(e.filename or '').name or 'a file'} is missing") from None

    def save(cook_id: str, text: Any) -> str:
        check_id(cook_id)
        return debrief.write_notes(hub.store.path(cook_id), text)

    @app.get("/api/cooks")
    async def get_cooks():
        try:
            return reply({"cooks": await asyncio.to_thread(debrief.list_cooks, hub.store)})
        except OSError as e:
            return reply({"ok": False, "message": f"the cooks folder could not be read: {e.strerror}"}, 500)

    @app.get("/api/cooks/{cook_id}/debrief")
    async def get_debrief(cook_id: str, request: Request):
        try:
            d = await asyncio.to_thread(load, cook_id)
        except FileNotFoundError:
            return reply({"ok": False, "message": f"no cook {cook_id!r}"}, 404)
        except MissingFile as e:
            return reply({"ok": False, "message": f"this cook's files could not be read ({e})"}, 400)
        except Exception:  # its files are there but hold something that does not load
            log.exception("debrief of %s failed", cook_id)  # details stay in the server log, not in the reply
            return reply({"ok": False, "message": "this cook's files could not be read; see the server window for details"}, 400)
        return reply({**d, "can_control": can_control(request)})

    @app.post("/api/cooks/{cook_id}/notes")
    async def post_notes(cook_id: str, request: Request):
        if not can_control(request):
            return reply({"ok": False, "message": "control key required"}, 403)
        raw = b""
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > BODY_MAX:
                return reply({"ok": False, "message": f"notes can be at most {debrief.NOTES_MAX:,} characters"}, 413)
        try:
            body = json.loads(raw)
            text = await asyncio.to_thread(save, cook_id, body.get("text") if isinstance(body, dict) else None)
        except FileNotFoundError:
            return reply({"ok": False, "message": f"no cook {cook_id!r}"}, 404)
        except (ValueError, RecursionError) as e:
            return reply({"ok": False, "message": str(e)}, 400)
        except OSError as e:
            return reply({"ok": False, "message": f"notes could not be saved: {e.strerror}"}, 500)
        return reply({"ok": True, "message": "notes saved", "notes": text})
