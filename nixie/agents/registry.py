"""Agent registry — the built-in crew plus user-created custom agents."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from ..core.agent import BaseAgent
from ..core.config import (
    CUSTOM_AGENTS_PATH,
    load_settings,
    save_settings,
    outputs_dir,
    workspace_dir,
)
from ..tools import TOOLS
from .builtin import BUILTIN_AGENT_DEFS


class AgentRegistry:
    def __init__(self):
        self.agents: dict[str, BaseAgent] = {}
        self.reload()

    # ------------------------------------------------------------------ load
    def reload(self) -> None:
        self.agents = {}
        for d in BUILTIN_AGENT_DEFS:
            prompt = (
                d["system_prompt"]
                .replace("{workspace_dir}", str(workspace_dir()))
                .replace("{outputs_dir}", str(outputs_dir()))
            )
            self.agents[d["key"]] = BaseAgent(
                key=d["key"], name=d["name"], emoji=d["emoji"], role=d["role"],
                system_prompt=prompt, tools=d["tools"],
                temperature=d.get("temperature", 0.4), max_steps=d.get("max_steps", 12),
            )
        if CUSTOM_AGENTS_PATH.is_file():
            try:
                data = json.loads(CUSTOM_AGENTS_PATH.read_text(encoding="utf-8"))
                for key, cfg in data.items():
                    tools = [t for t in cfg.get("tools", []) if t in TOOLS and t != "delegate"]
                    self.agents[key] = BaseAgent(
                        key=key, name=cfg.get("name", key), emoji=cfg.get("emoji", "🤖"),
                        role=cfg.get("role", "Custom agent"), system_prompt=cfg.get(
                            "system_prompt", "You are a helpful specialist agent in Nixie's crew."
                        ),
                        tools=tools, temperature=float(cfg.get("temperature", 0.4)),
                        max_steps=int(cfg.get("max_steps", 10)), custom=True,
                    )
            except Exception:
                pass

    # ------------------------------------------------------------------ access
    def get(self, key: str) -> BaseAgent | None:
        return self.agents.get(key)

    def all(self) -> list[BaseAgent]:
        return list(self.agents.values())

    def enabled(self, key: str) -> bool:
        return bool((load_settings().get("agent_enabled") or {}).get(key, True))

    def set_enabled(self, key: str, on: bool) -> bool:
        if key not in self.agents:
            return False
        settings = load_settings()
        en = settings.get("agent_enabled") or {}
        en[key] = bool(on)
        settings["agent_enabled"] = en
        save_settings(settings)
        return True

    # ------------------------------------------------------------------ custom CRUD
    @staticmethod
    def _custom_defs() -> dict:
        if CUSTOM_AGENTS_PATH.is_file():
            try:
                data = json.loads(CUSTOM_AGENTS_PATH.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception:
                pass
        return {}

    def create_custom(self, name: str, emoji: str, role: str, system_prompt: str,
                      tools: list, provider: str = "", model: str = "") -> BaseAgent:
        base = "".join(ch for ch in name.lower().strip() if ch.isalnum() or ch in "-_")[:30] or "agent"
        key, i = base, 1
        while key in self.agents:
            i += 1
            key = f"{base}{i}"
        data = self._custom_defs()
        data[key] = {
            "name": name.strip()[:60], "emoji": emoji.strip()[:4] or "🤖",
            "role": role.strip()[:200], "system_prompt": system_prompt.strip()[:12000],
            "tools": [t for t in tools if t in TOOLS and t != "delegate"],
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        CUSTOM_AGENTS_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        if provider or model:
            settings = load_settings()
            settings.setdefault("bindings", {})[key] = {
                "provider": provider or load_settings().get("default_provider", ""),
                "model": model,
            }
            save_settings(settings)
        self.reload()
        return self.agents[key]

    def update_custom(self, key: str, **changes) -> BaseAgent | None:
        data = self._custom_defs()
        if key not in data:
            return None
        for field in ("name", "emoji", "role", "system_prompt"):
            if field in changes and changes[field]:
                data[key][field] = str(changes[field])[: (12000 if field == "system_prompt" else 200)]
        if "tools" in changes and isinstance(changes["tools"], list):
            data[key]["tools"] = [t for t in changes["tools"] if t in TOOLS and t != "delegate"]
        CUSTOM_AGENTS_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        self.reload()
        return self.agents.get(key)

    def delete_custom(self, key: str) -> bool:
        data = self._custom_defs()
        if key not in data:
            return False
        del data[key]
        CUSTOM_AGENTS_PATH.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        self.reload()
        return True

    # ------------------------------------------------------------------ dashboard view
    def overview(self, store) -> list[dict]:
        settings = load_settings()
        enabled_map = settings.get("agent_enabled") or {}
        bindings = settings.get("bindings") or {}
        stats = store.task_stats().get("by_agent", {})
        out = []
        for a in self.all():
            b = bindings.get(a.key) or {}
            out.append({
                "key": a.key, "name": a.name, "emoji": a.emoji, "role": a.role,
                "custom": a.custom, "enabled": enabled_map.get(a.key, True),
                "tools": a.tools, "tool_count": len(a.tools),
                # the real prompt — so the dashboard's Details drawer shows
                # what is actually saved, never a fake reconstruction
                "system_prompt": a.system_prompt,
                "model": f"{b.get('provider', settings.get('default_provider', ''))} / {b.get('model', 'default')}",
                "tasks": stats.get(a.key, 0),
            })
        return out
