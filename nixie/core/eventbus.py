"""Tiny async event bus — server forwards events to the dashboard over WebSocket."""
from __future__ import annotations

import asyncio
import time


class EventBus:
    def __init__(self):
        self._subs: list[asyncio.Queue] = []
        self._history: list[dict] = []

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=400)
        self._subs.append(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        if q in self._subs:
            self._subs.remove(q)

    async def emit(self, type: str, **data) -> dict:
        event = {"type": type, "ts": time.time(), **data}
        self._history.append(event)
        if len(self._history) > 300:
            self._history = self._history[-300:]
        for q in list(self._subs):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                pass
        return event

    def recent(self, limit: int = 60) -> list[dict]:
        return self._history[-limit:]
