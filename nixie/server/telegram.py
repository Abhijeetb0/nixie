"""Telegram bridge — chat with Nixie on Telegram + get task updates there.

No extra dependency: pure stdlib long-polling against api.telegram.org.

Setup (dashboard → Settings → Integrations → Telegram):
1. Make a bot with @BotFather, paste the token.
2. Send /start to your bot from Telegram.
3. The chat appears as "pending" — approve it in the dashboard.
4. Done — Nixie replies there (English/Hinglish both fine, she mirrors you)
   and pushes task updates: 🆕 started / ✅ finished.

The user's "number" never needs to be typed anywhere — the approved Telegram
chat IS the identity, and it can be managed from the dashboard at any time.
"""
from __future__ import annotations

import asyncio
import json
import urllib.parse
import urllib.request

from ..core.integrations import (
    get_integration,
    telegram_pending_from_update,
)


class TelegramBridge:
    def __init__(self, rt):
        self.rt = rt
        self.offset = 0
        # task_id -> originating chat_id (so a Telegram request doesn't get its
        # own completion notification echoed back)
        self._own_tasks: dict[int, str] = {}

    # ------------------------------------------------------------- helpers
    def _token(self) -> str:
        return (get_integration("telegram").get("bot_token") or "").strip()

    def _approved_ids(self) -> set[str]:
        return set((get_integration("telegram").get("approved_chats") or {}).keys())

    async def _api(self, method: str, timeout: float = 30, **params) -> dict:
        token = self._token()
        if not token:
            return {"ok": False, "description": "no token"}

        def _call():
            url = f"https://api.telegram.org/bot{token}/{method}"
            data = urllib.parse.urlencode(params).encode()
            req = urllib.request.Request(url, data=data)
            with urllib.request.urlopen(req, timeout=timeout + 5) as r:
                return json.loads(r.read().decode())

        return await asyncio.to_thread(_call)

    async def _send(self, chat_id: str, text: str, notify: bool = False) -> None:
        text = (text or "").strip()
        if not text:
            return
        for chunk in [text[i : i + 3900] for i in range(0, len(text), 3900)]:
            try:
                await self._api(
                    "sendMessage", chat_id=chat_id, text=chunk,
                    disable_notification=not notify,
                )
            except Exception:
                return

    # ------------------------------------------------------------- main loop
    async def run(self) -> None:
        listener = asyncio.create_task(self._event_listener())
        try:
            while True:
                if not self._token():
                    await asyncio.sleep(15)
                    continue
                try:
                    res = await self._api("getUpdates", timeout=25, offset=self.offset)
                    if res.get("ok"):
                        for upd in res.get("result", []):
                            self.offset = max(self.offset, upd["update_id"] + 1)
                            await self._handle_update(upd)
                    else:
                        await asyncio.sleep(5)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    await asyncio.sleep(5)
        finally:
            listener.cancel()

    async def _handle_update(self, upd: dict) -> None:
        msg = upd.get("message") or upd.get("edited_message") or {}
        chat = msg.get("chat") or {}
        chat_id = str(chat.get("id", ""))
        if not chat_id:
            return
        text = (msg.get("text") or "").strip()
        first = (msg.get("from") or {}).get("first_name", "")
        username = (msg.get("from") or {}).get("username", "")

        if chat_id not in self._approved_ids():
            telegram_pending_from_update(chat_id, name=first, username=username)
            await self._send(
                chat_id,
                "🧚 Hi! Main Nixie hun — pehle mujhe approve karna hoga.\n\n"
                "Laptop pe dashboard → Settings → Integrations → Telegram me "
                f"mera chat ({first or 'you'}, id {chat_id}) approve kar do. "
                "Uske baad hum baat kar sakte hain!",
            )
            return

        if not text:
            return
        if text.startswith("/"):
            await self._command(chat_id, text)
            return

        # chat with the manager — she mirrors language, Hinglish included
        await self._send(chat_id, "🧚 soch rahi hun…")
        try:
            result = await self.rt.orchestrator.handle(text, "manager", source="telegram")
        except Exception as e:
            await self._send(chat_id, f"⚠️ error: {e}")
            return
        if result.get("task_id"):
            self._own_tasks[result["task_id"]] = chat_id
        reply = result.get("reply") or result.get("error") or "…"
        await self._send(chat_id, reply)

    async def _command(self, chat_id: str, text: str) -> None:
        cmd = text.split()[0].lower()
        if cmd in ("/start", "/help"):
            await self._send(
                chat_id,
                "🧚 Main Nixie hun — tumhari personal agent crew!\n"
                "• Kuch bhi poochho / kaam bolo (English, Hindi, Hinglish — jo comfortable ho)\n"
                "• \"research karo …\", \"ye code likho …\", \"mere laptop ka screen dekho\" — sab chalega\n"
                "• Task updates yahan apne aap aayenge",
            )
        elif cmd == "/status":
            s = self.rt.store.task_stats()
            await self._send(chat_id, f"📊 total tasks: {s.get('total', 0)}")
        else:
            await self._send(chat_id, "🤔 ye command nahi jaanta — bas message likho!")

    # ------------------------------------------------------------- task updates
    async def _event_listener(self) -> None:
        q = self.rt.bus.subscribe()
        try:
            while True:
                event = await q.get()
                try:
                    await self._forward(event)
                except Exception:
                    pass
        except asyncio.CancelledError:
            pass
        finally:
            self.rt.bus.unsubscribe(q)

    async def _forward(self, event: dict) -> None:
        if not self._approved_ids():
            return
        etype = event.get("type")
        if etype == "task_start":
            title = (event.get("title") or "")[:70]
            for cid in self._approved_ids():
                await self._send(cid, f"🆕 task shuru: {title}", notify=True)
        elif etype == "task_done":
            task_id = event.get("task_id")
            ok = event.get("ok", True)
            for cid in self._approved_ids():
                if self._own_tasks.get(task_id) == cid:
                    continue  # don't echo a Telegram-originated task back
                await self._send(cid, f"{'✅' if ok else '❌'} task #{task_id} done", notify=True)
            if task_id in self._own_tasks:
                del self._own_tasks[task_id]
