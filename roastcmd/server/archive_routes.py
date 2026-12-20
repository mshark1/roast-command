"""HTTP routes to download a cook as a zip and import one (roastcmd/archive.py does the work)."""
from __future__ import annotations

import asyncio
from collections.abc import Callable

from fastapi import FastAPI, Request
from fastapi.responses import Response

from ..archive import MAX_ZIP, MB, ArchiveError, TooLarge, export_cook, export_name, import_cook


def add_archive_routes(app: FastAPI, hub, may_control: Callable[[Request], bool],
                       j: Callable[..., Response]) -> None:
    """`may_control` is the control key check and `j` the JSON response, both from create_app."""

    def fail(e: Exception) -> Response:
        status = (404 if isinstance(e, FileNotFoundError) else 413 if isinstance(e, TooLarge) else
                  400 if isinstance(e, ArchiveError) else 500)
        return j({"ok": False, "message": str(e)}, status)

    def export(cook_id: str, raw: bool) -> bytes:
        s = hub.find(cook_id)  # a live cook is copied under its own session's lock
        return export_cook(hub.store, cook_id, raw=raw, lock=s.lock if s is not None else None)

    @app.get("/api/cooks/{cook_id}/export")
    async def get_export(request: Request, cook_id: str):
        if not may_control(request):
            return j({"ok": False, "message": "control key required"}, 403)
        raw = request.query_params.get("raw", "").lower() in ("1", "true", "yes")
        try:
            data = await asyncio.to_thread(export, cook_id, raw)
        except (ArchiveError, OSError) as e:
            return fail(e)
        return Response(data, media_type="application/zip", headers={
            "Content-Disposition": f'attachment; filename="{export_name(cook_id)}"', "Cache-Control": "no-store"})

    @app.post("/api/cooks/import")
    async def post_import(request: Request):
        if not may_control(request):
            return j({"ok": False, "message": "control key required"}, 403)
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > MAX_ZIP:
                return fail(TooLarge(f"the zip is larger than {MAX_ZIP // MB} MB"))
        try:
            done = await asyncio.to_thread(import_cook, hub.store, bytes(body))
        except (ArchiveError, OSError) as e:
            return fail(e)
        return j({"ok": True, "message": done.message, "cook_id": done.cook_id, "original_id": done.original_id})
