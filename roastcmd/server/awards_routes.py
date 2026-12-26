"""Ranks and trophies (docs/VIEW_STATE.md, "Awards"). Read only, except that a live server saves a look the first time it is earned."""
from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI

from .. import awards


def add_awards_routes(app: FastAPI, hub: Any, reply: Callable[..., Any]) -> None:
    @app.get("/api/awards")
    async def get_awards(reveal: str = ""):
        try:
            # a demo or replay server has only simulated cooks: count them there so the page has something to show
            return reply(await asyncio.to_thread(awards.awards, hub.store, hub.mode != "live", None, reveal == "hidden"))
        except OSError as e:
            return reply({"ok": False, "message": f"the cooks folder could not be read: {e.strerror}"}, 500)
