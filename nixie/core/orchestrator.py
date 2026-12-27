"""Orchestrator — the task pipeline: user → (manager → specialists) → reply → learning."""
from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field, replace

from .agent import AgentResult, BaseAgent
from .approvals import ApprovalManager
from .eventbus import EventBus
from .llm.registry import ProviderRegistry
from .memory.learner import Learner
from .memory.store import Store


@dataclass
class RunContext:
    task_id: int
    depth: int
    settings: dict
    store: Store
    bus: EventBus
    providers: ProviderRegistry
    learner: Learner
    approvals: ApprovalManager
    orchestrator: "Orchestrator"
    nested_tool_calls: list = field(default_factory=list)

    def child(self) -> "RunContext":
        # nested_tool_calls stays a shared reference so delegated work
        # bubbles up to the top-level task result
        return replace(self, depth=self.depth + 1)


def _preview_result(res) -> str:
    """Pick the most informative field from a tool result for display."""
    if not isinstance(res, dict):
        return str(res)[:300]
    for key in ("result", "answer", "stdout", "reply", "content", "transcript", "error", "path", "title"):
        if res.get(key):
            return str(res[key])[:300]
    return json.dumps(res, ensure_ascii=False, default=str)[:300]


class Orchestrator:
    manager_key = "manager"

    def __init__(self, store, bus, providers, learner, approvals, agents):
        self.store = store
        self.bus = bus
        self.providers = providers
        self.learner = learner
        self.approvals = approvals
        self.agents = agents

    # ------------------------------------------------------------------ main entry
    async def handle(self, message: str, agent_key: str = "manager", attachments: list | None = None) -> dict:
        from ..core.config import load_settings  # local import to avoid cycles

        agent_key = agent_key or self.manager_key
        agent = self.agents.get(agent_key)
        if not agent:
            return {"ok": False, "error": f"Unknown agent: {agent_key}", "reply": ""}
        if not self.agents.enabled(agent_key):
            return {"ok": False, "error": f"Agent '{agent.name}' is disabled in the dashboard.", "reply": ""}

        task_id = self.store.create_task(message[:120], agent_key)
        ctx = RunContext(
            task_id=task_id, depth=0, settings=load_settings(), store=self.store, bus=self.bus,
            providers=self.providers, learner=self.learner, approvals=self.approvals,
            orchestrator=self,
        )

        composed = message
        notes = []
        if self.learner.is_explicit(message):
            self.learner.save_explicit(message)
            notes.append("[Nixie saved this to long-term memory ✦]")
        for a in attachments or []:
            notes.append(f"[User attached {a['kind']} '{a['name']}']\n{a['summary']}")
        if notes:
            composed = message + "\n\n" + "\n".join(notes)

        self.store.add_interaction(task_id, "user", "user", message[:8000])
        await self.bus.emit("task_start", task_id=task_id, agent=agent_key, title=message[:80])
        result: AgentResult = await agent.run(composed, ctx)

        attachments_meta = [{"name": a["name"], "kind": a["kind"]} for a in attachments or []]
        self.store.finish_task(
            task_id, result.reply,
            [{"tool": t["tool"], "ok": t["ok"]} for t in result.tool_calls],
            attachments_meta,
        )

        # ---- learning reflection (fire & forget)
        if ctx.settings.get("auto_reflect", True) and (result.tool_calls or len(message) > 60):
            async def _reflect():
                try:
                    from ..core.config import load_settings as ls
                    self.learner.settings = ls()
                    saved = await self.learner.reflect(
                        task_id, message, agent_key, result.reply,
                        ", ".join(t["tool"] for t in result.tool_calls),
                    )
                    if saved:
                        await self.bus.emit(
                            "memories_learned", count=len(saved),
                            memories=[{"kind": m["kind"], "value": m["value"]} for m in saved],
                        )
                except Exception:
                    pass
            asyncio.create_task(_reflect())

        await self.bus.emit("task_done", task_id=task_id, agent=agent_key, ok=result.ok)
        all_calls = list(result.tool_calls) + ctx.nested_tool_calls
        return {
            "ok": result.ok,
            "error": result.error,
            "task_id": task_id,
            "agent": agent.key,
            "agent_name": agent.name,
            "reply": result.reply,
            "tool_calls": [
                {
                    "tool": t["tool"],
                    "agent": t.get("agent", agent.key),
                    "ok": t["ok"],
                    "args_preview": json.dumps(t.get("args", {}), ensure_ascii=False, default=str)[:200],
                    "result_preview": _preview_result(t.get("result")),
                }
                for t in all_calls
            ],
        }

    # ------------------------------------------------------------------ delegation target
    async def run_agent(self, key: str, task: str, context: str, parent_ctx: RunContext) -> dict:
        agent: BaseAgent | None = self.agents.get(key)
        if not agent:
            return {"ok": False, "error": f"Unknown agent: {key}"}
        if not self.agents.enabled(key):
            return {"ok": False, "error": f"Agent '{agent.name}' is disabled."}
        composed = task + (f"\n\nContext from the manager: {context}" if context else "")
        ctx = parent_ctx.child()
        self.store.add_interaction(ctx.task_id, key, "user", task[:4000])
        result = await agent.run(composed, ctx)
        # bubble the specialist's tool calls up to the top-level task result
        parent_ctx.nested_tool_calls.extend(
            {"agent": agent.key, **{k: t[k] for k in ("tool", "args", "ok", "result")}}
            for t in result.tool_calls
        )
        return {
            "ok": result.ok,
            "reply": result.reply,
            "tools": [t["tool"] for t in result.tool_calls],
            "error": result.error,
        }
