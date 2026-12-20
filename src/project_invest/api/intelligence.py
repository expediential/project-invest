"""Dedicated private research session. No forwarded viewer or local auto-auth cookie."""
import asyncio
import logging
from pathlib import Path
import secrets
import sqlite3

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse

from project_invest.rie.engine import Engine, Note, Query, check_text
from project_invest.rie.hardware import discover
from project_invest.rie.inference import Unavailable

log = logging.getLogger(__name__)


def install(app, policy, token):
    if not token or len(token) < 32 or not token.isascii():
        raise ValueError("Provide a private RIE_TOKEN of at least 32 ASCII characters.")
    router = APIRouter()
    instance = None

    def local(request: Request):
        if (not request.client or request.client.host not in ("127.0.0.1", "::1", "testclient")
                or request.url.hostname not in ("localhost", "127.0.0.1", "::1", "testserver")
                or "x-invest-viewer" in request.headers):
            raise HTTPException(403, "Private research is loopback only.")

    async def session(request: Request):
        nonlocal instance
        local(request)
        if not secrets.compare_digest(request.headers.get("authorization", "").encode(),
                                      ("Bearer " + token).encode()):
            log.warning("RIE authentication denied")
            raise HTTPException(401, "Private research key required.")
        if instance is None:
            container = request.app.state.container
            instance = Engine(container.storage, container.settings.data_root / "rie", policy)
        log.info("RIE request %s %s", request.method, request.scope["route"].path)
        return instance

    @router.get("/intelligence", include_in_schema=False)
    def page(request: Request):
        local(request)
        html = (Path(__file__).parent / "templates/intelligence.html").read_text(encoding="utf8")
        return HTMLResponse(html, headers={"Cache-Control": "no-store",
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                                       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"})

    @router.get("/api/rie")
    async def status(request: Request, service=Depends(session)):
        hardware = await asyncio.to_thread(discover, request.app.state.container.settings.data_root)
        return dict(hardware=hardware, active=service.active, pending=service.pending,
                    profiles=[dict(name=p.name, roles=p.roles, model=p.model, device=p.device)
                              for p in policy.eligible(hardware) if p.roles != ["embedding"]],
                    symbols=request.app.state.container.settings.research_symbols)

    async def read_body(request, schema):
        # Authenticate before reading documents. Never reflect validation inputs.
        payload = bytearray()
        async for part in request.stream():
            if len(payload) + len(part) > 32768:
                raise HTTPException(413, "Request too large.")
            payload.extend(part)
        try:
            return schema.model_validate_json(payload)
        except ValueError:
            raise HTTPException(422, "Invalid research request.") from None

    @router.post("/api/rie/ask")
    async def ask(request: Request, service=Depends(session)):
        return await service.ask(await read_body(request, Query))

    @router.post("/api/rie/notes")
    async def save(request: Request, service=Depends(session)):
        note = await read_body(request, Note)
        if request.headers.get("x-confirm-save") != note.kind:
            raise HTTPException(409, "Confirm the note type before saving.")
        check_text(note.source + "\n" + note.body)
        return {"id": await asyncio.to_thread(service.book.save, note.symbol, note.kind, note.source, note.body)}

    @router.get("/api/rie/notes")
    def notes(service=Depends(session)):
        return service.book.export()

    @router.delete("/api/rie/notes/{note_id}")
    def remove(note_id: int, request: Request, service=Depends(session)):
        if request.headers.get("x-confirm-delete") != str(note_id):
            raise HTTPException(409, "Confirm deletion by note ID.")
        return {"deleted": service.book.remove(note_id)}

    @app.middleware("http")
    async def private(request, call_next):
        if not request.url.path.startswith("/api/rie"):
            return await call_next(request)
        try:
            response = await call_next(request)
        except Unavailable as e:
            response = JSONResponse({"detail": str(e)}, status_code=503)
        except (sqlite3.Error, ValueError, OSError):
            response = JSONResponse({"detail": "Invalid or unavailable evidence or notebook."}, status_code=503)
        response.headers["Cache-Control"] = "no-store"
        return response

    app.include_router(router)
