"""FastAPI app assembly: static dashboard + REST + WebSocket events."""
from __future__ import annotations

import asyncio
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .. import VERSION
from ..core.runtime import Runtime
from . import api


def create_app() -> FastAPI:
    rt = Runtime()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.started_at = time.time()
        yield
        try:
            from ..tools.browser import close_browser

            await close_browser()
        except Exception:
            pass

    app = FastAPI(title="Nixie", version=VERSION, lifespan=lifespan)
    app.state.rt = rt

    app.include_router(api.router)

    static_dir = Path(__file__).parent / "static"
    app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/", include_in_schema=False)
    async def index():
        return FileResponse(static_dir / "index.html")

    @app.websocket("/ws")
    async def ws_endpoint(ws: WebSocket):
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
