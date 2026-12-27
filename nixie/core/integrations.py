"""Integration config store (Telegram bot, Notion token).

Lives at ~/.nixie/integrations.json — never leaves the laptop, git-ignored.
"""
from __future__ import annotations

import json
import threading

from .config import nixie_home

INTEGRATIONS_PATH = nixie_home() / "integrations.json"
_LOCK = threading.RLock()

DEFAULTS: dict = {
    "telegram": {"bot_token": "", "approved_chats": {}, "pending_chats": {}},
    "notion": {"token": ""},
}


def load_integrations() -> dict:
    data = json.loads(json.dumps(DEFAULTS))
    if INTEGRATIONS_PATH.is_file():
        try:
            user = json.loads(INTEGRATIONS_PATH.read_text(encoding="utf-8"))
            for name, cfg in user.items():
                if name in data and isinstance(cfg, dict):
                    data[name].update(cfg)
                else:
                    data[name] = cfg
        except Exception:
            pass
    return data


def save_integrations(data: dict) -> None:
    with _LOCK:
        INTEGRATIONS_PATH.write_text(
            json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
        )


def get_integration(name: str) -> dict:
    return load_integrations().get(name) or {}


def set_integration(name: str, **fields) -> dict:
    with _LOCK:
        data = load_integrations()
        cfg = data.setdefault(name, {})
        cfg.update(fields)
        save_integrations(data)
        return cfg


# ------------------------------------------------------------- telegram
def telegram_approve_chat(chat_id: str | int, name: str = "", approve: bool = True) -> dict:
    """Move a chat between pending → approved (or remove it)."""
    with _LOCK:
        data = load_integrations()
        tg = data.setdefault("telegram", {"bot_token": "", "approved_chats": {}, "pending_chats": {}})
        approved: dict = tg.setdefault("approved_chats", {})
        pending: dict = tg.setdefault("pending_chats", {})
        cid = str(chat_id)
        if approve:
            info = pending.pop(cid, {})
            approved[cid] = {
                "name": name or info.get("name") or f"chat {cid}",
                "username": info.get("username", ""),
            }
        else:
            approved.pop(cid, None)
            pending.pop(cid, None)
        save_integrations(data)
        return tg


def telegram_pending_from_update(chat_id: str | int, name: str = "", username: str = "") -> None:
    """Register an unknown chat as pending approval (idempotent)."""
    with _LOCK:
        data = load_integrations()
        tg = data.setdefault("telegram", {"bot_token": "", "approved_chats": {}, "pending_chats": {}})
        approved: dict = tg.setdefault("approved_chats", {})
        pending: dict = tg.setdefault("pending_chats", {})
        cid = str(chat_id)
        if cid in approved:
            return
        pending[cid] = {"name": name or f"chat {cid}", "username": username or ""}
        save_integrations(data)


def telegram_status() -> dict:
    tg = get_integration("telegram")
    return {
        "configured": bool((tg.get("bot_token") or "").strip()),
        "approved_chats": [
            {"chat_id": cid, "name": info.get("name", ""), "username": info.get("username", "")}
            for cid, info in (tg.get("approved_chats") or {}).items()
        ],
        "pending_chats": [
            {"chat_id": cid, "name": info.get("name", ""), "username": info.get("username", "")}
            for cid, info in (tg.get("pending_chats") or {}).items()
        ],
    }


# ------------------------------------------------------------- notion
def notion_status() -> dict:
    nt = get_integration("notion")
    token = (nt.get("token") or "").strip()
    return {"configured": bool(token)}


def notion_token() -> str:
    """Integration token first, NOTION_TOKEN env as fallback."""
    import os

    token = (get_integration("notion").get("token") or "").strip()
    return token or os.environ.get("NOTION_TOKEN", "").strip()
