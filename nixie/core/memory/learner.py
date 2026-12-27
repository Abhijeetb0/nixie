"""The learning loop — how Nixie gets better the more you use it.

1. Fast path: user says "yaad rakh / remember that ..." -> saved instantly.
2. Reflection: after each task, a small model extracts durable memories
   (preferences, facts, skills) from the transcript.
3. Everything learned is injected into every agent's system prompt, and
   boosted/decayed by usage so the system adapts to how you actually work.
"""
from __future__ import annotations

import json
import re

from .store import Store

EXPLICIT_PATTERNS = re.compile(
    r"\b(remember (this|that)|note that|yaad rakhna|yaad rakh|keep in mind|nixie remember)\b",
    re.IGNORECASE,
)

REFLECT_SYSTEM = """You are the memory extraction engine of an AI assistant called Nixie.
Given a short task transcript, extract DURABLE memories about the user — things that will
still matter next week (preferences, facts about them, their setup, feedback).
Rules:
- Output ONLY a JSON array (no prose, no code fences).
- Each item: {"kind": "preference"|"fact"|"skill", "key": "<short label>", "value": "<one sentence>", "importance": 1-5}
- Max 4 items. Skip anything that is not durable or not about the user or their machine.
- If nothing durable, output []"""


class Learner:
    def __init__(self, store: Store, providers, settings: dict):
        self.store = store
        self.providers = providers
        self.settings = settings

    # ---------------------------------------------------------------- explicit
    @staticmethod
    def is_explicit(text: str) -> bool:
        return bool(EXPLICIT_PATTERNS.search(text or ""))

    def save_explicit(self, text: str) -> dict:
        value = re.sub(
            r"^(nixie[,:\s]*|please\s+)?(please\s+)?(remember (this|that)|note that|yaad rakhna|yaad rakh|keep in mind)([:,\s]*)",
            "",
            text,
            flags=re.IGNORECASE,
        ).strip()
        if not value:
            value = text.strip()
        return self.store.add_memory("preference", value[:500], key="user said", importance=3.0)

    # ---------------------------------------------------------------- reflection
    async def reflect(self, task_id: int, user_msg: str, agent_key: str, agent_reply: str, tool_summary: str) -> list[dict]:
        binding = self.settings.get("reflection_binding") or {}
        provider = self.providers.get(binding.get("provider", ""))
        if not provider or not provider.has_key:
            return []
        transcript = (
            f"USER: {user_msg[:1500]}\n\n"
            f"AGENT ({agent_key}) used tools: {tool_summary[:600]}\n\n"
            f"AGENT REPLY: {agent_reply[:1500]}"
        )
        try:
            res = await provider.chat(
                messages=[
                    {"role": "system", "content": REFLECT_SYSTEM},
                    {"role": "user", "content": transcript},
                ],
                model=binding.get("model"),
                temperature=0.0,
                max_tokens=500,
            )
        except Exception:
            return []
        raw = res.text.strip()
        raw = re.sub(r"^```(json)?|```$", "", raw, flags=re.MULTILINE).strip()
        start, end = raw.find("["), raw.rfind("]")
        if start == -1 or end <= start:
            return []
        try:
            items = json.loads(raw[start : end + 1])
        except Exception:
            return []
        saved = []
        if isinstance(items, list):
            for item in items[:4]:
                if not isinstance(item, dict):
                    continue
                kind = str(item.get("kind", "fact"))
                if kind not in {"preference", "fact", "skill"}:
                    kind = "fact"
                value = str(item.get("value", "")).strip()
                if not value:
                    continue
                saved.append(
                    self.store.add_memory(
                        kind,
                        value[:500],
                        key=str(item.get("key", ""))[:80],
                        importance=float(item.get("importance", 2) or 2),
                    )
                )
        return saved

    # ---------------------------------------------------------------- prompt block
    def memory_context(self, query: str = "", limit: int = 12) -> str:
        rows = []
        if query:
            rows = self.store.search(query, limit=max(3, limit // 2))
        for r in self.store.top_memories(limit):
            if all(x["id"] != r["id"] for x in rows):
                rows.append(r)
            if len(rows) >= limit:
                break
        if not rows:
            return ""
        lines = ["### What Nixie remembers about the user (learned, can be wrong — verify when it matters)"]
        for r in rows[:limit]:
            lines.append(f"- [{r['kind']}] {r['value']}")
        return "\n".join(lines)
