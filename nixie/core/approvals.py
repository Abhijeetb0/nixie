"""Approval flow for shell commands (used in smart_gate / always_ask modes).

full_auto mode skips approvals entirely (except the hard catastrophic block),
but the machinery is here so the mode can be flipped from the dashboard.
"""
from __future__ import annotations

import asyncio
import time
import uuid


class ApprovalManager:
    def __init__(self, bus):
        self.bus = bus
        self._pending: dict[str, dict] = {}
        self._events: dict[str, asyncio.Event] = {}
        self._results: dict[str, bool] = {}

    async def request(self, summary: str, detail: str, timeout: float = 120.0) -> bool:
        aid = uuid.uuid4().hex[:10]
        ev = asyncio.Event()
        record = {"id": aid, "summary": summary, "detail": detail[:2000], "ts": time.time()}
        self._pending[aid] = record
        self._events[aid] = ev
        await self.bus.emit("approval_requested", approval=record)
        approved = False
        timed_out = False
        try:
            await asyncio.wait_for(ev.wait(), timeout=timeout)
            approved = self._results.pop(aid, False)
        except asyncio.TimeoutError:
            approved = False
            timed_out = True
        finally:
            self._pending.pop(aid, None)
            self._events.pop(aid, None)
            self._results.pop(aid, None)
            await self.bus.emit(
                "approval_resolved", approval_id=aid, approved=approved, timed_out=timed_out
            )
        return approved

    def resolve(self, aid: str, approved: bool) -> bool:
        if aid not in self._pending:
            return False
        self._results[aid] = bool(approved)
        ev = self._events.get(aid)
        if ev:
            ev.set()
        return True

    def pending(self) -> list[dict]:
        return list(self._pending.values())
