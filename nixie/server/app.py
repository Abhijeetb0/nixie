"""FastAPI app assembly: static dashboard + REST + WebSocket events.

Security middleware:
- localhost is trusted (Host header must be localhost/127.0.0.1 — this also
  defeats DNS-rebinding, where an attacker domain points at 127.0.0.1).
- any other Host (e.g. when started with --host 0.0.0.0, or a rebind attack)
  requires the token: X-Nixie-Token header or ?token= query param. The token
  is auto-generated at first run and printed by `nixie start` / lives in
  ~/.nixie/.token — the dashboard picks it up from the URL and stores it.
"""
from __future__ import annotations

import asyncio
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .. import VERSION
from ..core.config import get_logger, nixie_home
from ..core.runtime import Runtime
from . import api

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "[::1]", "0.0.0.0", ""}


def get_or_create_token() -> str:
    tok_file = nixie_home() / ".token"
    try:
        if tok_file.is_file():
            tok = tok_file.read_text(encoding="utf-8").strip()
            if tok:
                return tok
        tok = secrets.token_urlsafe(24)
        tok_file.write_text(tok, encoding="utf-8")
        try:
            import os

            os.chmod(tok_file, 0o600)
        except Exception:
            pass
        return tok
    except Exception:
        return "nixie-local"


def _is_local(request) -> bool:
    raw = (request.headers.get("host") or "").strip().lower()
    if raw.startswith("["):  # [::1]:8317
        host_header = raw.split("]")[0].lstrip("[")
    elif ":" in raw:  # localhost:8317
        host_header = raw.rsplit(":", 1)[0]
    else:
        host_header = raw
    client = ""
    try:
        client = (request.client.host if request.client else "") or ""
    except Exception:
        pass
    return host_header in _LOCAL_HOSTS and client in ("127.0.0.1", "::1", "localhost", "")


def _token_ok(request, token: str) -> bool:
    supplied = request.headers.get("x-nixie-token") or request.query_params.get("token") or ""
    return bool(supplied) and secrets.compare_digest(supplied, token)


def create_app() -> FastAPI:
    rt = Runtime()
    token = get_or_create_token()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.started_at = time.time()
        app.state.access_token = token
        log = get_logger()

        # startup recovery: any task still marked 'running' can only be a
        # leftover from a crash/force-quit — mark it interrupted so the
        # Requests tab never shows zombies like Task #8 stuck forever
        try:
            healed = rt.store.clear_stale_running()
            if healed:
                log.warning("startup: %d stale 'running' task(s) marked interrupted", healed)
                await rt.bus.emit(
                    "tasks_cleaned", count=healed, status="interrupted",
                    note="restart ke baad adhure tasks interrupt mark kar diye gaye",
                )
        except Exception as e:
            log.warning("startup stale-task cleanup failed: %s", e)
        log.info("server up (v%s)", VERSION)

        # housekeeping: clear old tts-* / upload-* files now and every 6h,
        # so ~/.nixie/cache never grows without bound
        async def _cache_loop():
            from ..tools.media import purge_cache

            while True:
                try:
                    purge_cache(max_age_hours=24, keep_last=8)
                except Exception:
                    pass
                await asyncio.sleep(6 * 3600)

        cache_task = asyncio.create_task(_cache_loop())

        # telegram bot (starts only if a bot token + an approved chat exist)
        tg_task = None
        try:
            from .telegram import TelegramBridge

            tg = TelegramBridge(rt)
            tg_task = asyncio.create_task(tg.run())
        except Exception:
            tg_task = None

        yield

        log.info("server shutting down")
        cache_task.cancel()
        if tg_task:
            tg_task.cancel()
        try:
            from ..tools.browser import close_browser

            await close_browser()
        except Exception:
            pass

    app = FastAPI(title="Nixie", version=VERSION, lifespan=lifespan)
    app.state.rt = rt

    # ───────────────────────────── security guard
    @app.middleware("http")
    async def _guard(request, call_next):
        path = request.url.path
        if not path.startswith("/api/"):
            return await call_next(request)  # static dashboard + index are public
        if _is_local(request) or _token_ok(request, token):
            return await call_next(request)
        return JSONResponse(
            {"detail": "unauthorized — open the dashboard with ?token=<your token> or set X-Nixie-Token"},
            status_code=401,
        )

    app.include_router(api.router)

    static_dir = Path(__file__).parent / "static"
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(static_dir / "index.html")

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
        token_param = ws.query_params.get("token", "")
        local = False
        try:
            client = (ws.client.host if ws.client else "") or ""
            local = client in ("127.0.0.1", "::1", "localhost", "")
        except Exception:
            pass
        if not (local or (token_param and secrets.compare_digest(token_param, token))):
            await ws.close(code=4401)
            return
        await ws.accept()
        bus = ws.app.state.rt.bus
        q = bus.subscribe()

        async def _sender():
            while True:
                event = await q.get()
                try:
                    await ws.send_json(event)
                except Exception:
                    return

        sender = asyncio.create_task(_sender())
        try:
            while True:
                await ws.receive_text()  # keepalive pings
        except WebSocketDisconnect:
            pass
        finally:
            sender.cancel()
            bus.unsubscribe(q)

    return app


app = create_app()
