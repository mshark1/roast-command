"""Kept alerts: `GET /api/notices` (every cook and the app) and `GET /api/cooks/{id}/notices` (docs/VIEW_STATE.md, "Alerts")."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Query

from .. import notices


def add_notices_routes(app: FastAPI, hub: Any, reply: Callable[..., Any]) -> None:
    @app.get("/api/notices")
    async def get_notices(limit: int = Query(300, ge=1, le=1000), info: bool = True):
        try:
            return reply(await asyncio.to_thread(notices.read_all, hub.store, limit, info))
        except OSError as e:
            return reply({"ok": False, "message": f"the cooks folder could not be read: {e.strerror}"}, 500)

    @app.get("/api/cooks/{cook_id}/notices")
    async def get_cook_notices(cook_id: str):
        if cook_id not in hub.store.list_cooks():     # only a name in the cooks folder ever reaches the disk
            return reply({"ok": False, "message": f"no cook {cook_id!r}"}, 404)
        return reply({"cook_id": cook_id, "notices": await asyncio.to_thread(notices.read_cook, hub.store.path(cook_id))})
