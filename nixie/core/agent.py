"""BaseAgent — every agent is an LLM + tools + memory in a loop.

The loop: chat → tool calls? → execute tools → feed results back → repeat,
until the model returns a final text (or steps run out).
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from ..tools import execute, schemas_for
from ..core.config import get_logger

# A reasoning model (gpt-oss-*) occasionally hides the answer in reasoning
# tokens and returns empty content. Retrying a couple of times is cheap, but
# silently burning ALL max_steps on empty replies is worse than failing fast
# with a clear error — so after this many consecutive empty replies (plus
# one more) the loop stops and reports ok=False/partial=True instead of
# silently exhausting max_steps.
MAX_CONSECUTIVE_EMPTY_REPLIES = 2


@dataclass
class AgentResult:
    reply: str
    tool_calls: list
    agent: str
    ok: bool = True
    error: str = ""
    partial: bool = False  # True = ran out of steps before a final answer


def _compact_tool_output(out: dict, max_chars: int = 16000) -> str:
    """Serialize a tool result for the LLM, replacing huge base64 blobs with a
    short placeholder. Sending raw base64 to the model both corrupts it
    (mid-string truncation) and wastes tokens — the full payload stays
    available in the tool log / dashboard."""
    try:
        s = json.dumps(out, ensure_ascii=False, default=str)
    except Exception:
        return str(out)[:max_chars]
    if len(s) <= max_chars:
        return s

    def _shrink(obj):
        if isinstance(obj, dict):
            return {
                k: (f"<base64 data: {len(v)} chars, stored on disk>" if isinstance(v, str) and len(v) > 4000 else _shrink(v))
                for k, v in obj.items()
            }
        if isinstance(obj, list):
            return [_shrink(x) for x in obj]
        if isinstance(obj, str) and len(obj) > 4000:
            return f"<long text: {len(obj)} chars, truncated>"
        return obj

    try:
        s = json.dumps(_shrink(out), ensure_ascii=False, default=str)
    except Exception:
        return str(out)[:max_chars]
    return s[:max_chars]


class BaseAgent:
    def __init__(
        self,
        key: str,
        name: str,
        emoji: str,
        role: str,
        system_prompt: str,
        tools: list,
        temperature: float = 0.4,
        max_steps: int = 12,
        custom: bool = False,
    ):
        self.key = key
        self.name = name
        self.emoji = emoji
        self.role = role
        self.system_prompt = system_prompt
        self.tools = list(tools)
        self.temperature = temperature
        self.max_steps = max_steps
        self.custom = custom

    # ------------------------------------------------------------- binding
    def binding(self, ctx) -> tuple:
        b = (ctx.settings.get("bindings") or {}).get(self.key) or {}
        provider = ctx.providers.get(b.get("provider") or ctx.settings.get("default_provider", ""))
        model = b.get("model") or (provider.models[0] if provider and provider.models else None)
        return provider, model

    # ------------------------------------------------------------- run
    async def run(self, task: str, ctx) -> AgentResult:
        await ctx.bus.emit("agent_start", agent=self.key, name=self.name, emoji=self.emoji)
        provider, model = self.binding(ctx)
        if not provider or not provider.has_key:
            err = (
                "No API provider with a key is configured. "
                "Add your API key in .env (GROQ_API_KEY=...) or in the dashboard's Providers tab, then retry."
            )
            await ctx.bus.emit("agent_done", agent=self.key, ok=False)
            return AgentResult(reply=err, tool_calls=[], agent=self.key, ok=False, error=err)

        mem_block = ctx.learner.memory_context(task)
        system = self.system_prompt + (f"\n\n{mem_block}" if mem_block else "")
        msgs: list[dict] = [
            {"role": "system", "content": system},
            {"role": "user", "content": task},
        ]
        schemas = schemas_for(self.tools)
        tool_log: list[dict] = []
        final = ""
        empty_replies = 0  # consecutive empty-content replies (reasoning-model hiccup)

        for _step in range(self.max_steps):
            try:
                res = await provider.chat(
                    msgs, model=model, tools=schemas, temperature=self.temperature
                )
            except Exception as e:
                err = f"LLM call failed: {e}"
                get_logger().warning("agent=%s model=%s %s", self.key, model, err)
                await ctx.bus.emit("agent_done", agent=self.key, ok=False)
                return AgentResult(reply=err, tool_calls=tool_log, agent=self.key, ok=False, error=err)

            if res.tool_calls:
                msgs.append(res.assistant_msg)
                for tc in res.tool_calls:
                    try:
                        args = json.loads(tc.get("arguments") or "{}")
                        if not isinstance(args, dict):
                            args = {}
                    except Exception:
                        args = {}
                    await ctx.bus.emit(
                        "tool_call",
                        agent=self.key,
                        tool=tc["name"],
                        args=json.dumps(args, ensure_ascii=False, default=str)[:300],
                    )
                    out = await execute(tc["name"], args, ctx)
                    ok_flag = bool(out.get("ok"))
                    tool_log.append({"tool": tc["name"], "args": args, "ok": ok_flag, "result": out})
                    await ctx.bus.emit(
                        "tool_result",
                        agent=self.key,
                        tool=tc["name"],
                        ok=ok_flag,
                        preview=json.dumps(
                            out.get("result", out.get("error", "")), ensure_ascii=False, default=str
                        )[:250],
                    )
                    msgs.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc["id"],
                            "content": _compact_tool_output(out),
                        }
                    )
                continue

            # no tool calls — this should be the final answer. But some
            # reasoning models (gpt-oss-*) occasionally return an empty
            # content with the answer hidden in reasoning tokens; treat an
            # empty reply as "not done yet" and retry a couple of times,
            # then stop with a clear error instead of silently burning all
            # max_steps.
            final = res.text
            if not final.strip():
                empty_replies += 1
                get_logger().warning(
                    "agent=%s model=%s empty reply (%d/%d)",
                    self.key, model, empty_replies, MAX_CONSECUTIVE_EMPTY_REPLIES,
                )
                if empty_replies > MAX_CONSECUTIVE_EMPTY_REPLIES:
                    n = MAX_CONSECUTIVE_EMPTY_REPLIES
                    err = (
                        f"The model returned an empty reply {n}+ times in a row "
                        "(reasoning models sometimes hide the answer in reasoning tokens). "
                        "Please retry, or switch the model in Settings → Model Routing."
                    )
                    ctx.store.add_interaction(ctx.task_id, self.key, "agent", err[:8000])
                    await ctx.bus.emit("agent_done", agent=self.key, name=self.name, ok=False)
                    return AgentResult(
                        reply=err,
                        tool_calls=tool_log,
                        agent=self.key,
                        ok=False,
                        error="model_empty_reply",
                        partial=True,
                    )
                continue
            break

        if not final:
            final = "I worked on this but ran out of steps before a final answer — ask me to continue."
            ctx.store.add_interaction(ctx.task_id, self.key, "agent", final[:8000])
            await ctx.bus.emit("agent_done", agent=self.key, name=self.name, ok=False)
            return AgentResult(
                reply=final,
                tool_calls=tool_log,
                agent=self.key,
                ok=False,
                error="ran_out_of_steps",
                partial=True,
            )
        ctx.store.add_interaction(ctx.task_id, self.key, "agent", final[:8000])
        await ctx.bus.emit("agent_done", agent=self.key, name=self.name)
        return AgentResult(reply=final, tool_calls=tool_log, agent=self.key)
