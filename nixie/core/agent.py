"""BaseAgent — every agent is an LLM + tools + memory in a loop.

The loop: chat → tool calls? → execute tools → feed results back → repeat,
until the model returns a final text (or steps run out).

Routing: the binding is an ordered CHAIN (primary first, then fallbacks).
When one model fails hard (HTTP error, rate-limit storm, repeated empty
replies) the agent hops to the next model in the chain, emitting a
model_fallback event each hop. Providers that recently failed are on
cooldown and get tried last until they recover.

Phase 3.5 hardening on top of that loop:
- anti-loop guardrails (core.guardrails.ToolLedger): duplicate calls get
  their cached result back with a hint, 3rd repeats are blocked, and
  per-tool caps stop runaway web_search storms
- wall-clock deadlines (subtask_timeout_s / task_timeout_s): instead of
  looping for 8+ minutes the agent stops and SYNTHESIZES what it has
- budget-aware handoff: crossing the SOFT token threshold (default 70%)
  mid-work compacts everything into a handoff packet and moves the rest
  of the task to the next healthy model in the chain with a tight step
  budget — the task finishes cleanly instead of dying at 100%
- forced synthesis: step/cap/deadline/budget exhaustion triggers ONE
  final LLM call with tools=None over the collected facts, so the user
  gets a real useful answer instead of "token_budget_exceeded"
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Any

from ..tools import execute, schemas_for
from ..core.config import get_logger
from .guardrails import ToolLedger, collected_facts, handoff_packet

# A reasoning model (gpt-oss-*) occasionally hides the answer in reasoning
# tokens and returns empty content. Retrying a couple of times is cheap, but
# silently burning ALL max_steps on empty replies is worse than failing fast
# with a clear error — so after this many consecutive empty replies (plus
# one more) the loop stops and reports ok=False/partial=True instead of
# silently exhausting max_steps.
MAX_CONSECUTIVE_EMPTY_REPLIES = 2

# the forced-synthesis turn: one final call, tools disabled
_SYNTH_SYSTEM_SUFFIX = (
    "\n\n[FINAL TURN — your tools are DISABLED for this reply. Write the final, useful "
    "answer for the user RIGHT NOW from the collected facts. If something essential "
    "is missing, say so honestly instead of pretending.]"
)


class ModelFailed(Exception):
    """One model in the chain gave up — the caller should try the next one."""

    def __init__(self, message: str, code: str = "llm_error"):
        super().__init__(message)
        self.code = code


@dataclass
class AgentResult:
    reply: str
    tool_calls: list
    agent: str
    ok: bool = True
    error: str = ""
    partial: bool = False  # True = ran out of steps before a final answer
    model: str = ""        # the model that actually answered
    provider: str = ""     # its provider name
    is_fallback: bool = False   # True = a fallback model answered, not the primary
    fallback_from: str = ""     # "provider/model" that failed before the hop
    handoff_from: str = ""      # "provider/model" that ran out of soft budget
    handoff_to: str = ""        # "provider/model" that finished the work
    handoff_reason: str = ""    # why the handoff happened ("soft_token_budget")
    usage: dict = field(default_factory=dict)  # token usage for this agent run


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


def _order_by_health(chain: list[tuple]) -> list[tuple]:
    """Healthy providers first, cooling-down ones last (order preserved in
    each group) — a provider that just 429'd shouldn't be retried first."""
    from .llm.provider import cooldown_remaining

    healthy = [c for c in chain if cooldown_remaining(getattr(c[0], "name", "")) <= 0]
    cooling = [c for c in chain if cooldown_remaining(getattr(c[0], "name", "")) > 0]
    return healthy + cooling


def _budget_limit(settings: dict) -> int:
    """Per-task token budget; 0 = unlimited."""
    try:
        return int((settings or {}).get("max_task_tokens", 150_000) or 0)
    except (TypeError, ValueError):
        return 0


def _track_usage(ctx, res, provider, model) -> None:
    """Add this reply's usage to the shared task ledger (sliding window:
    every agent in the task tree adds to the same dict)."""
    u = getattr(res, "usage", None) or {}
    try:
        p = int(u.get("prompt_tokens", 0) or 0)
        c = int(u.get("completion_tokens", 0) or 0)
    except (TypeError, ValueError):
        return
    if not (p or c):
        return
    ledger = getattr(ctx, "usage", None)
    if isinstance(ledger, dict):
        ledger["prompt"] = ledger.get("prompt", 0) + p
        ledger["completion"] = ledger.get("completion", 0) + c
        ledger["calls"] = ledger.get("calls", 0) + 1
        models = ledger.get("models")
        if not isinstance(models, dict):
            models = {}
            ledger["models"] = models
        mkey = f"{getattr(provider, 'name', '?')}/{model}"
        models[mkey] = models.get(mkey, 0) + 1


def _over_budget(ctx) -> bool:
    ledger = getattr(ctx, "usage", None)
    if not isinstance(ledger, dict):
        return False
    limit = _budget_limit(getattr(ctx, "settings", None))
    if not limit:
        return False
    return (ledger.get("prompt", 0) + ledger.get("completion", 0)) > limit


def _usage_totals(ctx) -> tuple[int, int]:
    """(tokens used by the whole task tree so far, budget limit — 0 = off)."""
    ledger = getattr(ctx, "usage", None)
    used = (ledger.get("prompt", 0) + ledger.get("completion", 0)) if isinstance(ledger, dict) else 0
    return used, _budget_limit(getattr(ctx, "settings", None))


def _handoff_threshold(settings: dict | None) -> float:
    """Soft budget fraction that triggers a model handoff (0 = disabled)."""
    try:
        v = float((settings or {}).get("budget_handoff_threshold", 0.70) or 0)
    except (TypeError, ValueError):
        v = 0.70
    return v


def _subtask_timeout(settings: dict | None) -> float:
    try:
        return max(0.0, float((settings or {}).get("subtask_timeout_s", 45) or 45))
    except (TypeError, ValueError):
        return 45.0


def _handoff_target(chain: list[tuple], cur_provider, cur_model):
    """Next healthy model for a budget handoff — prefers a DIFFERENT provider
    (fresh TPM headroom) and never picks the model we're already on or one
    on cooldown. The chain is user-configured, so every candidate already
    matches the binding's capabilities (vision work never lands here)."""
    from .llm.provider import cooldown_remaining

    cur_name = getattr(cur_provider, "name", "")
    cands = []
    for p, m in chain or []:
        if m == cur_model and getattr(p, "name", "") == cur_name:
            continue
        if not getattr(p, "has_key", True):
            continue
        if cooldown_remaining(getattr(p, "name", "")) > 0:
            continue
        cands.append((p, m, getattr(p, "name", "") != cur_name))
    for p, m, diff in (c for c in cands if c[2]):
        return p, m
    for p, m, _ in cands:
        return p, m
    return None


async def _forced_synthesis(agent, ctx, provider, model, task, tool_log, reason: str) -> AgentResult:
    """The no-empty-failure final turn: ONE LLM call with tools=None over the
    compact collected facts, so step/cap/deadline/budget exhaustion still
    yields a real answer instead of discarding all the work. If even this
    call fails or comes back empty, falls back to the deterministic digest
    of what the tools collected (and only then to an honest failure)."""
    packet = handoff_packet(task, tool_log, remaining="write the final answer now")
    try:
        res = await provider.chat(
            [{"role": "system", "content": agent.system_prompt + _SYNTH_SYSTEM_SUFFIX},
             {"role": "user", "content": packet}],
            model=model,
            tools=None,
            temperature=agent.temperature,
            max_tokens=1024,
        )
        _track_usage(ctx, res, provider, model)
        text = str(getattr(res, "text", "") or "").strip()
    except Exception as e:
        get_logger().warning("agent=%s forced synthesis failed: %s", agent.key, e)
        text = ""

    if text:
        ctx.store.add_interaction(ctx.task_id, agent.key, "agent", text[:8000])
        await ctx.bus.emit("agent_done", agent=agent.key, name=agent.name, model=model)
        return AgentResult(
            reply=text, tool_calls=tool_log, agent=agent.key,
            ok=True, partial=True, error=f"forced_synthesis:{reason}",
            model=model, provider=getattr(provider, "name", ""),
        )
    facts = collected_facts(tool_log)
    if facts:
        reply = f"Best-effort answer (stopped early — {reason}):\n\n{facts}"
        ctx.store.add_interaction(ctx.task_id, agent.key, "agent", reply[:8000])
        await ctx.bus.emit("agent_done", agent=agent.key, name=agent.name, model=model)
        return AgentResult(
            reply=reply, tool_calls=tool_log, agent=agent.key,
            ok=True, partial=True, error=f"forced_synthesis:{reason}",
            model=model, provider=getattr(provider, "name", ""),
        )
    # nothing collected at all — keep the honest partial-failure semantics
    final = (
        "I worked on this but ran out of steps before a final answer — ask me to continue."
        if reason == "ran_out_of_steps"
        else f"I worked on this but hit the {reason} limit before finishing — ask me to continue."
    )
    ctx.store.add_interaction(ctx.task_id, agent.key, "agent", final[:8000])
    await ctx.bus.emit("agent_done", agent=agent.key, name=agent.name, ok=False)
    return AgentResult(
        reply=final, tool_calls=tool_log, agent=agent.key,
        ok=False, error=reason, partial=True,
        model=model, provider=getattr(provider, "name", ""),
    )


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

    def binding_chain(self, ctx) -> list[tuple]:
        """The binding as an ordered chain: primary first, then fallbacks.

        A binding may carry `fallbacks: ["groq/openai/gpt-oss-120b", ...]` —
        "provider/model-id" strings (the first / splits provider from model,
        so model ids containing slashes like openai/gpt-oss-120b stay intact).
        When the primary fails the agent moves down the chain instead of
        dying, emitting a model_fallback event each hop so the dashboard can
        tell the story. Only providers with a usable key enter the chain."""
        b = (ctx.settings.get("bindings") or {}).get(self.key) or {}
        chain: list[tuple] = []
        primary = ctx.providers.get(b.get("provider") or ctx.settings.get("default_provider", ""))
        model = b.get("model")
        if primary and primary.has_key and model:
            chain.append((primary, model))
        for spec in b.get("fallbacks") or []:
            try:
                prov_name, _, fmodel = str(spec).partition("/")
                fmodel = fmodel.strip()
                if not fmodel:
                    continue
                fp = ctx.providers.get(prov_name.strip())
                if fp and fp.has_key and (fp, fmodel) not in chain:
                    chain.append((fp, fmodel))
            except Exception:
                continue
        # nothing configured at all → primary provider's first model
        if not chain and primary and primary.has_key and primary.models:
            chain.append((primary, primary.models[0]))
        return chain

    # ------------------------------------------------------------- run
    async def run(self, task: str, ctx) -> AgentResult:
        await ctx.bus.emit("agent_start", agent=self.key, name=self.name, emoji=self.emoji)
        chain = _order_by_health(self.binding_chain(ctx))
        if not chain:
            err = (
                "No API provider with a key is configured. "
                "Add your API key in .env (GROQ_API_KEY=...) or in the dashboard's Providers tab, then retry."
            )
            await ctx.bus.emit("agent_done", agent=self.key, ok=False)
            return AgentResult(reply=err, tool_calls=[], agent=self.key, ok=False, error=err)

        tool_log: list[dict] = []  # shared across the chain — every attempt's calls count
        last_reason = ""
        last_code = ""
        fallback_from = ""

        for idx, (provider, model) in enumerate(chain):
            if idx > 0:
                prev_p, prev_m = chain[idx - 1]
                fallback_from = f"{prev_p.name}/{prev_m}"
                await ctx.bus.emit(
                    "model_fallback",
                    agent=self.key,
                    from_provider=prev_p.name,
                    from_model=prev_m,
                    provider=provider.name,
                    model=model,
                    reason=last_reason[:200],
                )
            try:
                return await self._run_once(
                    task, ctx, provider, model, tool_log,
                    is_fallback=idx > 0, fallback_from=fallback_from,
                    chain=chain,
                )
            except ModelFailed as e:
                last_reason = str(e)
                last_code = e.code
                get_logger().warning(
                    "agent=%s model=%s/%s failed (%s) — trying next in chain",
                    self.key, getattr(provider, "name", "?"), model, e.code,
                )
                continue

        # every model in the chain failed
        err = (
            f"All {len(chain)} model(s) in the routing chain failed. "
            f"Last error ({last_code}): {last_reason[:300]} "
            "Check the Providers tab (key valid? provider up?) or switch the model."
        )
        ctx.store.add_interaction(ctx.task_id, self.key, "agent", err[:8000])
        await ctx.bus.emit("agent_done", agent=self.key, name=self.name, ok=False)
        return AgentResult(
            reply=err, tool_calls=tool_log, agent=self.key, ok=False,
            error=last_code or "all_models_failed", partial=True,
        )

    # ------------------------------------------------------------- one model
    async def _run_once(
        self, task: str, ctx, provider, model, tool_log: list,
        is_fallback: bool = False, fallback_from: str = "",
        chain: list | None = None, step_cap: int | None = None,
        seed_messages: list | None = None, handoff_meta: dict | None = None,
    ) -> AgentResult:
        """The agent loop against ONE provider/model. Raises ModelFailed when
        the model itself is unusable so run() can hop to the next one.
        Phase 3.5: guarded tool calls, wall-clock deadlines, budget handoff
        and forced synthesis all live in this loop."""
        mem_block = ctx.learner.memory_context(task)
        system = self.system_prompt + (f"\n\n{mem_block}" if mem_block else "")
        msgs: list[dict] = seed_messages or [
            {"role": "system", "content": system},
            {"role": "user", "content": task},
        ]
        schemas = schemas_for(self.tools)
        ledger: ToolLedger | None = getattr(ctx, "tool_ledger", None)
        final = ""
        empty_replies = 0  # consecutive empty-content replies (reasoning-model hiccup)
        subtask_id = id(ctx)  # per-subtask cap scope (parallel plan steps get their own)
        steps = self.max_steps if step_cap is None else max(1, min(self.max_steps, step_cap))
        t0 = time.monotonic()
        sub_timeout = _subtask_timeout(getattr(ctx, "settings", None))
        task_deadline = float(getattr(ctx, "deadline", 0) or 0)

        for _step in range(steps):
            # wall-clock deadline (per-subtask or whole-task) — stop burning
            # time and synthesize the best-effort answer instead of hanging
            deadline = 0.0
            if task_deadline:
                deadline = min(task_deadline, t0 + sub_timeout) if sub_timeout else task_deadline
            elif sub_timeout:
                deadline = t0 + sub_timeout
            if deadline and time.monotonic() >= deadline:
                reason = "task_deadline" if task_deadline and time.monotonic() >= task_deadline else "subtask_deadline"
                return await _forced_synthesis(self, ctx, provider, model, task, tool_log, reason)

            if _over_budget(ctx):
                limit = _budget_limit(ctx.settings)
                ledger_u = getattr(ctx, "usage", {}) or {}
                used = ledger_u.get("prompt", 0) + ledger_u.get("completion", 0)
                err = (
                    f"Token budget exceeded: this task has used {used:,} tokens "
                    f"(limit: {limit:,}). Start a new task, simplify it, or raise "
                    "the budget in Settings → Model routing."
                )
                ctx.store.add_interaction(ctx.task_id, self.key, "agent", err[:8000])
                await ctx.bus.emit("agent_done", agent=self.key, name=self.name, ok=False)
                return AgentResult(
                    reply=err, tool_calls=tool_log, agent=self.key, ok=False,
                    error="token_budget_exceeded", partial=True,
                )

            try:
                res = await provider.chat(
                    msgs, model=model, tools=schemas, temperature=self.temperature
                )
            except Exception as e:
                err = f"LLM call failed: {e}"
                get_logger().warning("agent=%s model=%s %s", self.key, model, err)
                raise ModelFailed(err, code="llm_error") from e
            _track_usage(ctx, res, provider, model)

            # ---- budget-aware handoff: the SOFT threshold crossed mid-work
            # (still under the hard limit) → compact + hop to the next healthy
            # model with a tight step budget; no candidate → forced synthesis
            # on the current model right now.
            if res.tool_calls and not handoff_meta and not getattr(ctx, "handoff_done", False):
                used, limit = _usage_totals(ctx)
                thr = _handoff_threshold(getattr(ctx, "settings", None))
                if limit and thr and thr * limit <= used <= limit:
                    cur_label = f"{getattr(provider, 'name', '')}/{model}"
                    target = _handoff_target(chain or [(provider, model)], provider, model)
                    if target:
                        tp, tm = target
                        ctx.handoff_done = True  # one handoff per task tree, ever
                        await ctx.bus.emit(
                            "budget_handoff",
                            agent=self.key,
                            handoff_from=cur_label,
                            handoff_to=f"{getattr(tp, 'name', '')}/{tm}",
                            handoff_reason="soft_token_budget",
                            used=used, limit=limit,
                        )
                        get_logger().info(
                            "agent=%s budget handoff %s → %s/%s (%d/%d tokens)",
                            self.key, cur_label, getattr(tp, "name", ""), tm, used, limit,
                        )
                        return await self._run_once(
                            task, ctx, tp, tm, tool_log,
                            is_fallback=True, fallback_from=cur_label,
                            chain=chain, step_cap=3,
                            seed_messages=[
                                {"role": "system", "content": system},
                                {"role": "user", "content": handoff_packet(task, tool_log)},
                            ],
                            handoff_meta={
                                "from": cur_label,
                                "to": f"{getattr(tp, 'name', '')}/{tm}",
                                "reason": "soft_token_budget",
                            },
                        )
                    return await _forced_synthesis(
                        self, ctx, provider, model, task, tool_log, "token_budget_soft"
                    )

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
                    # anti-loop guardrails: duplicates return the cached
                    # result (with a hint), capped/repeat calls are blocked
                    out = None
                    verdict = (
                        ledger.check(self.key, subtask_id, tc["name"], args, getattr(ctx, "settings", None))
                        if ledger is not None
                        else None
                    )
                    if verdict is not None:
                        out = verdict
                        if verdict.get("blocked") or verdict.get("cached"):
                            guard_ev = {
                                "agent": self.key,
                                "tool": tc["name"],
                                "guard": verdict.get("guard", "duplicate"),
                                "message": str(verdict.get("error") or verdict.get("hint") or "")[:200],
                            }
                            if ledger is not None:
                                ledger.note_guard(guard_ev)
                            await ctx.bus.emit("loop_guard_triggered", **guard_ev)
                            get_logger().info(
                                "agent=%s loop_guard %s tool=%s — %s",
                                self.key, guard_ev["guard"], tc["name"], guard_ev["message"][:120],
                            )
                    else:
                        out = await execute(tc["name"], args, ctx)
                        if ledger is not None:
                            ledger.record(self.key, subtask_id, tc["name"], args, out)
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
            # then give up on THIS model so a fallback can take over.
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
                        "(reasoning models sometimes hide the answer in reasoning tokens)."
                    )
                    raise ModelFailed(err, code="model_empty_reply")
                continue
            break

        if not final:
            # steps (or the tight handoff step budget) ran out — one forced
            # synthesis turn instead of throwing the collected work away
            return await _forced_synthesis(
                self, ctx, provider, model, task, tool_log, "ran_out_of_steps"
            )
        ctx.store.add_interaction(ctx.task_id, self.key, "agent", final[:8000])
        await ctx.bus.emit("agent_done", agent=self.key, name=self.name, model=model)
        ledger_u = getattr(ctx, "usage", None)
        my_usage = {}
        if isinstance(ledger_u, dict):
            # this agent's calls = ledger minus what was already there at entry
            my_usage = dict(ledger_u)
        return AgentResult(
            reply=final,
            tool_calls=tool_log,
            agent=self.key,
            model=model,
            provider=getattr(provider, "name", ""),
            is_fallback=is_fallback,
            fallback_from=fallback_from,
            handoff_from=(handoff_meta or {}).get("from", ""),
            handoff_to=(handoff_meta or {}).get("to", ""),
            handoff_reason=(handoff_meta or {}).get("reason", ""),
            usage=my_usage,
        )
