"""BaseAgent — every agent is an LLM + tools + memory in a loop.

The loop: chat → tool calls? → execute tools → feed results back → repeat,
until the model returns a final text (or steps run out).

Routing: the binding is an ordered CHAIN (primary first, then fallbacks).
When one model fails hard (HTTP error, rate-limit storm, repeated empty
replies) the agent hops to the next model in the chain, emitting a
model_fallback event each hop. Providers that recently failed are on
cooldown and get tried last until they recover.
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
    ) -> AgentResult:
        """The agent loop against ONE provider/model. Raises ModelFailed when
        the model itself is unusable so run() can hop to the next one."""
        mem_block = ctx.learner.memory_context(task)
        system = self.system_prompt + (f"\n\n{mem_block}" if mem_block else "")
        msgs: list[dict] = [
            {"role": "system", "content": system},
            {"role": "user", "content": task},
        ]
        schemas = schemas_for(self.tools)
        final = ""
        empty_replies = 0  # consecutive empty-content replies (reasoning-model hiccup)

        for _step in range(self.max_steps):
            if _over_budget(ctx):
                limit = _budget_limit(ctx.settings)
                ledger = getattr(ctx, "usage", {}) or {}
                used = ledger.get("prompt", 0) + ledger.get("completion", 0)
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
                model=model,
                provider=getattr(provider, "name", ""),
            )
        ctx.store.add_interaction(ctx.task_id, self.key, "agent", final[:8000])
        await ctx.bus.emit("agent_done", agent=self.key, name=self.name, model=model)
        ledger = getattr(ctx, "usage", None)
        my_usage = {}
        if isinstance(ledger, dict):
            # this agent's calls = ledger minus what was already there at entry
            my_usage = dict(ledger)
        return AgentResult(
            reply=final,
            tool_calls=tool_log,
            agent=self.key,
            model=model,
            provider=getattr(provider, "name", ""),
            is_fallback=is_fallback,
            fallback_from=fallback_from,
            usage=my_usage,
        )
