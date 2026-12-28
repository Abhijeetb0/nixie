"""Orchestrator — the task pipeline: user → (manager → specialists) → reply → learning.

Also keeps the CURRENT SESSION memory (recent conversation turns per agent) so
chat flows naturally — voice or text — instead of every message starting cold.
"""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field, replace

from .agent import AgentResult, BaseAgent
from .approvals import ApprovalManager
from .config import get_logger
from .eventbus import EventBus
from .guardrails import ToolLedger
from .llm.registry import ProviderRegistry
from .memory.learner import Learner
from .memory.store import Store

SESSION_MAX_TURNS = 10


def _task_timeout_s(settings: dict) -> float:
    try:
        return max(0.0, float((settings or {}).get("task_timeout_s", 120) or 120))
    except (TypeError, ValueError):
        return 120.0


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
    # shared token ledger for the whole task tree — a plain dict so
    # child() (dataclasses.replace) keeps sharing the SAME object
    usage: dict = field(
        default_factory=lambda: {"prompt": 0, "completion": 0, "calls": 0, "models": {}}
    )
    # Phase 3.5 — one anti-loop ledger shared by the whole agent tree
    # (dataclasses.replace copies the reference, so children see the same one)
    tool_ledger: ToolLedger = field(default_factory=ToolLedger)
    # Phase 3.5 — whole-task wall-clock deadline (monotonic seconds);
    # 0 = no deadline. Every agent in the tree stops looping past it.
    deadline: float = 0.0

    def child(self) -> "RunContext":
        # nested_tool_calls + usage stay shared references so delegated work
        # bubbles up to the top-level task result / token ledger
        return replace(self, depth=self.depth + 1)


def _preview_result(res) -> str:
    """Pick the most informative field from a tool result for display."""
    if not isinstance(res, dict):
        return str(res)[:300]
    for key in (
        "result", "answer", "stdout", "reply", "content", "transcript",
        "error", "path", "title", "audio_url",
    ):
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
        # current-session memory: {agent_key: [{"role": "user"|"nixie", "text": ...}]}
        self.session: dict[str, list[dict]] = {}
        # session-scoped model bindings set by the switch_agent_model tool
        # (cleared when the session clears; permanent switches go to settings.json)
        self.session_bindings: dict[str, dict] = {}

    # ------------------------------------------------------- session bindings
    def set_session_binding(self, key: str, provider: str, model: str) -> dict:
        """Override an agent's (or a special binding's) model for the rest of
        this session — e.g. "use gpt-oss-120b for the coder until I say so"."""
        b = {"provider": provider, "model": model}
        self.session_bindings[key] = b
        return b

    def _apply_session_bindings(self, settings: dict) -> None:
        for key, b in self.session_bindings.items():
            if key in (settings.get("bindings") or {}):
                settings["bindings"][key] = {**(settings["bindings"].get(key) or {}), **b}
            elif key in settings:
                settings[key] = {**(settings.get(key) or {}), **b}

    # ------------------------------------------------------- session memory
    def session_turns(self, agent_key: str = "manager") -> list[dict]:
        return list(self.session.get(agent_key, []))

    def clear_session(self, agent_key: str | None = None) -> None:
        if agent_key:
            self.session.pop(agent_key, None)
            self.session_bindings.pop(agent_key, None)  # session model switch dies with the session
        else:
            self.session.clear()
            self.session_bindings.clear()

    def _remember_turn(self, agent_key: str, user_text: str, reply: str) -> None:
        turns = self.session.setdefault(agent_key, [])
        turns.append({"role": "user", "text": user_text[:600]})
        turns.append({"role": "nixie", "text": (reply or "")[:600]})
        del turns[:-SESSION_MAX_TURNS]

    def _session_context(self, agent_key: str) -> str:
        turns = self.session.get(agent_key) or []
        if not turns:
            return ""
        lines = ["[Recent conversation this session — for context, the user is talking to you]"]
        for t in turns[-6:]:
            who = "User" if t["role"] == "user" else "Nixie"
            lines.append(f"{who}: {t['text']}")
        return "\n".join(lines)

    # ------------------------------------------------------------------ main entry
    ROUTING_HINTS = {
        "direct": "[Routing mode: direct — handle this task yourself with your own tools; do NOT delegate to the planner.]",
        "planned": "[Routing mode: planned — hand this task to the planner agent unless it is trivial small talk.]",
    }

    async def handle(
        self,
        message: str,
        agent_key: str = "manager",
        attachments: list | None = None,
        source: str = "dashboard",
    ) -> dict:
        from ..core.config import load_settings  # local import to avoid cycles

        agent_key = agent_key or self.manager_key
        agent = self.agents.get(agent_key)
        if not agent:
            return {"ok": False, "error": f"Unknown agent: {agent_key}", "reply": ""}
        if not self.agents.enabled(agent_key):
            return {"ok": False, "error": f"Agent '{agent.name}' is disabled in the dashboard.", "reply": ""}

        task_id = self.store.create_task(message[:120], agent_key)
        settings = load_settings()
        self._apply_session_bindings(settings)
        ctx = RunContext(
            task_id=task_id, depth=0, settings=settings, store=self.store, bus=self.bus,
            providers=self.providers, learner=self.learner, approvals=self.approvals,
            orchestrator=self,
        )

        composed = message
        notes = []
        # routing-mode hint (Settings → Task routing) nudges the manager
        # without touching its saved system prompt
        if agent_key == self.manager_key:
            hint = self.ROUTING_HINTS.get(str(settings.get("routing_mode") or "auto"))
            if hint:
                notes.append(hint)
        if self.learner.is_explicit(message):
            self.learner.save_explicit(message)
            notes.append("[Nixie saved this to long-term memory ✦]")
        for a in attachments or []:
            notes.append(f"[User attached {a['kind']} '{a['name']}']\n{a['summary']}")
        if notes:
            composed = message + "\n\n" + "\n".join(notes)
        session_block = self._session_context(agent_key)
        if session_block:
            composed = f"{session_block}\n\n[New message]\n{message}" + (
                "\n\n" + "\n".join(notes) if notes else ""
            )

        self.store.add_interaction(task_id, "user", "user", message[:8000])
        get_logger().info("task_start id=%s agent=%s title=%r", task_id, agent_key, message[:80])
        await self.bus.emit("task_start", task_id=task_id, agent=agent_key, title=message[:80])
        # Phase 3.5 — the whole task tree shares one wall-clock deadline
        # (subagents synthesize best-effort answers instead of hanging past it)
        timeout = _task_timeout_s(settings)
        ctx.deadline = time.monotonic() + timeout if timeout else 0.0
        try:
            # safety net: inner subtask deadlines normally fire first and
            # synthesize; this only catches a truly stuck tree
            result: AgentResult = await asyncio.wait_for(agent.run(composed, ctx), timeout=timeout + 15.0 if timeout else None)
        except asyncio.TimeoutError:
            result = AgentResult(
                reply=(
                    "I hit the task time limit before finishing — the work I managed to do "
                    "is in the tool log. Ask me to continue with a fresh task."
                ),
                tool_calls=list(ctx.nested_tool_calls),
                agent=agent.key,
                ok=False, error="task_deadline", partial=True,
            )
        self._remember_turn(agent_key, message, result.reply)

        # which binding actually answered (for the dashboard to show) — a
        # fallback hop means result.model != the configured primary
        provider, model = agent.binding(ctx)
        provider_label = provider.label if provider else ""
        if result.model:
            model = result.model
        if result.provider:
            answering = self.providers.get(result.provider)
            provider_label = answering.label if answering else result.provider

        # merge delegated (nested) tool calls so the DB and the dashboard
        # both see the full picture of who did what
        all_calls = list(result.tool_calls) + ctx.nested_tool_calls
        attachments_meta = [{"name": a["name"], "kind": a["kind"]} for a in attachments or []]
        self.store.finish_task(
            task_id, result.reply,
            [
                {
                    "tool": t["tool"],
                    "agent": t.get("agent", agent_key),
                    "ok": t["ok"],
                }
                for t in all_calls
            ],
            attachments_meta,
            status="done" if result.ok else "failed",
        )
        get_logger().info(
            "task_done id=%s agent=%s ok=%s partial=%s tools=%d",
            task_id, agent_key, result.ok, result.partial, len(all_calls),
        )
        # token usage for the whole task tree (manager + specialists share ctx.usage)
        used = ctx.usage.get("prompt", 0) + ctx.usage.get("completion", 0)
        if used:
            await self.bus.emit(
                "task_usage", task_id=task_id, agent=agent_key,
                usage={k: (dict(v) if isinstance(v, dict) else v) for k, v in ctx.usage.items()},
            )
            # Phase 6: persist per-task usage so the Usage tab / `nixie usage`
            # survive restarts — and tell live dashboards a new row landed.
            try:
                self.store.record_usage(
                    task_id, agent_key, provider_label or "", model or "",
                    ctx.usage.get("prompt", 0), ctx.usage.get("completion", 0),
                    ctx.usage.get("calls", 0),
                )
                await self.bus.emit("usage_recorded", task_id=task_id, agent=agent_key, tokens=used)
            except Exception:
                pass

        # ---- learning reflection (fire & forget)
        if ctx.settings.get("auto_reflect", True) and (result.tool_calls or len(message) > 60):
            async def _reflect():
                try:
                    from ..core.config import load_settings as ls
                    self.learner.settings = ls()
                    saved = await self.learner.reflect(
                        task_id, message, agent_key, result.reply,
                        ", ".join(t["tool"] for t in all_calls),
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
        return {
            "ok": result.ok,
            "error": result.error,
            "task_id": task_id,
            "agent": agent.key,
            "agent_name": agent.name,
            "provider": provider_label,
            "model": model or "",
            "model_answered": result.model,
            "is_fallback": result.is_fallback,
            "fallback_from": result.fallback_from,
            "handoff_from": getattr(result, "handoff_from", ""),
            "handoff_to": getattr(result, "handoff_to", ""),
            "handoff_reason": getattr(result, "handoff_reason", ""),
            "source": source,
            "reply": result.reply,
            "usage": {
                "prompt": ctx.usage.get("prompt", 0),
                "completion": ctx.usage.get("completion", 0),
                "calls": ctx.usage.get("calls", 0),
                "models": dict(ctx.usage.get("models", {})),
            },
            "tool_calls": [
                {
                    "tool": t["tool"],
                    "agent": t.get("agent", agent.key),
                    "ok": t["ok"],
                    "args_preview": json.dumps(t.get("args", {}), ensure_ascii=False, default=str)[:200],
                    "result_preview": _preview_result(t.get("result")),
                    "audio_url": (t.get("result") or {}).get("audio_url", ""),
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
