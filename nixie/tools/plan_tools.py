"""Plan tools — decompose complex tasks into a fast parallel DAG of steps.

`plan_and_run` takes a compact plan (goal + steps with dependencies) and
executes it: steps with no pending dependencies run in PARALLEL
(asyncio.gather, width-capped), results are compacted per step and injected
into dependent steps as context — never raw dumps — and the whole thing
emits live WebSocket events so the dashboard & chat show step-by-step
progress:

    plan_created → (plan_step_start → plan_step_done | plan_step_failed)*
                → plan_done

The final brief (compact per-step summaries) goes back to the caller
(the planner agent) to hand the manager a crisp aggregated answer.
"""
from __future__ import annotations

import asyncio
import time

from . import tool
from ..core.guardrails import looks_trivial

# planning can't nest inside itself
FORBIDDEN_STEP_AGENTS = ("manager", "planner")
# cap concurrent steps — keeps parallel bursts friendly to per-provider
# rate limits (Groq free tier especially) instead of tripping 429 storms
MAX_PLAN_PARALLELISM = 4
DEFAULT_STEP_CHARS = 1800


def _compact(text: str, limit: int) -> str:
    text = (text or "").strip()
    if limit <= 0:
        limit = DEFAULT_STEP_CHARS
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _validate_plan(steps) -> str:
    """Structural validation + cycle detection (Kahn). Returns "" when ok."""
    if not isinstance(steps, list) or not steps:
        return "steps must be a non-empty list"
    ids = []
    for i, s in enumerate(steps):
        if not isinstance(s, dict):
            return f"step {i} is not an object"
        sid = str(s.get("id", "")).strip()
        if not sid:
            return f"step {i} is missing its id"
        if sid in ids:
            return f"duplicate step id: {sid}"
        ids.append(sid)
        if not str(s.get("agent", "")).strip():
            return f"step {sid} has no agent"
        if not str(s.get("task", "")).strip():
            return f"step {sid} has no task"
    known = set(ids)
    for s in steps:
        deps = s.get("depends_on") or []
        if not isinstance(deps, list):
            return f"step {s.get('id')}: depends_on must be a list of step ids"
        for d in deps:
            if str(d) not in known:
                return f"step {s.get('id')} depends on unknown step '{d}'"
    # cycle check (Kahn's algorithm) — a cycle would deadlock the executor
    indeg = {sid: 0 for sid in ids}
    children: dict[str, list[str]] = {sid: [] for sid in ids}
    for s in steps:
        for d in s.get("depends_on") or []:
            indeg[str(s["id"])] += 1
            children[str(d)].append(str(s["id"]))
    queue = [sid for sid, n in indeg.items() if n == 0]
    seen = 0
    while queue:
        sid = queue.pop()
        seen += 1
        for c in children[sid]:
            indeg[c] -= 1
            if indeg[c] == 0:
                queue.append(c)
    if seen != len(ids):
        return "the plan has a dependency cycle (a step waits on itself)"
    return ""


@tool(
    "plan_and_run",
    "Split a complex task into steps and run them — independent steps run in "
    "PARALLEL. Returns compact per-step summaries.",
    {
        "type": "object",
        "properties": {
            "goal": {"type": "string", "description": "One line: the overall task"},
            "steps": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "string", "description": "s1, s2…"},
                        "agent": {"type": "string", "description": "coder|writer|scraper|researcher|analyst|translator"},
                        "task": {"type": "string", "description": "Small self-contained brief"},
                        "depends_on": {"type": "array", "items": {"type": "string"}, "description": "Ids that must finish first ([] = parallel)"},
                        "max_output_chars": {"type": "integer", "description": "Compact result to ~chars (default 1800)"},
                    },
                    "required": ["id", "agent", "task"],
                },
            },
        },
        "required": ["goal", "steps"],
    },
)
async def plan_and_run(ctx, goal: str, steps: list):
    goal = str(goal or "").strip()
    if not goal:
        return {"ok": False, "error": "goal is required"}
    # zero-LLM fast-path: trivial requests must never spawn a plan
    if looks_trivial(goal):
        return {
            "ok": False, "blocked": True, "guard": "trivial_request",
            "error": "This request is too small to plan — answer it directly, no plan_and_run.",
        }
    err = _validate_plan(steps)
    if err:
        return {"ok": False, "error": f"Invalid plan: {err}"}

    agents_reg = getattr(ctx.orchestrator, "agents", None) if getattr(ctx, "orchestrator", None) else None
    for s in steps:
        agent_key = str(s["agent"]).strip()
        if agent_key in FORBIDDEN_STEP_AGENTS:
            return {"ok": False, "error": f"Step {s['id']}: '{agent_key}' can't be a plan step (no nested planning)."}
        if agents_reg is not None and agents_reg.get(agent_key) is None:
            return {"ok": False, "error": f"Step {s['id']}: unknown agent '{agent_key}'."}

    return await _run_plan(goal, steps, ctx)


async def _run_plan(goal: str, steps: list, ctx) -> dict:
    orch = ctx.orchestrator
    by_id = {str(s["id"]): s for s in steps}
    order = [str(s["id"]) for s in steps]
    # pending → running → done | failed | skipped
    state: dict[str, str] = {sid: "pending" for sid in order}
    summaries: dict[str, str] = {}
    errors: dict[str, str] = {}
    timings: dict[str, int] = {}
    # Phase 3.5 — wall-clock deadlines: each step is capped by the
    # subtask timeout (+margin safety net) and the whole plan stops
    # launching new steps past the task deadline
    try:
        step_timeout = max(0.0, float((getattr(ctx, "settings", None) or {}).get("subtask_timeout_s", 45) or 45))
    except (TypeError, ValueError):
        step_timeout = 45.0
    task_deadline = float(getattr(ctx, "deadline", 0) or 0)

    await ctx.bus.emit(
        "plan_created",
        goal=goal[:120],
        steps=[{"id": sid, "agent": by_id[sid].get("agent"), "task": str(by_id[sid].get("task"))[:100]} for sid in order],
    )

    sem = asyncio.Semaphore(max(1, MAX_PLAN_PARALLELISM))

    async def _one(sid: str) -> None:
        s = by_id[sid]
        agent_key = str(s["agent"]).strip()
        try:
            limit = int(s.get("max_output_chars") or DEFAULT_STEP_CHARS)
        except (TypeError, ValueError):
            limit = DEFAULT_STEP_CHARS
        # compact summaries of finished dependencies (never raw dumps)
        deps = [str(d) for d in (s.get("depends_on") or [])]
        dep_ctx = ""
        if deps:
            dep_ctx = "\n\n[Results from earlier plan steps — use these]\n" + "\n\n".join(
                f"- {d} ({by_id[d].get('agent')}): {summaries.get(d, '')}" for d in deps
            )
        async with sem:
            await ctx.bus.emit("plan_step_start", step=sid, agent=agent_key, task=str(s.get("task"))[:100])
            t0 = time.time()
            try:
                # safety net: the step's agents synthesize best-effort answers
                # at their own subtask deadline; this catches anything hung
                # (network stall, browser lock) so one step can't eat the task
                res = await asyncio.wait_for(
                    orch.run_agent(agent_key, str(s["task"]) + dep_ctx, f"plan step {sid} — goal: {goal}", ctx),
                    timeout=step_timeout + 15.0 if step_timeout else None,
                )
            except asyncio.TimeoutError:
                res = {"ok": False, "reply": "", "error": "step timed out (wall-clock deadline)"}
            except Exception as e:  # a step crashing must never kill the plan
                res = {"ok": False, "reply": "", "error": f"{type(e).__name__}: {e}"}
            timings[sid] = int((time.time() - t0) * 1000)
        if res.get("ok"):
            state[sid] = "done"
            summaries[sid] = _compact(str(res.get("reply", "")), limit)
            await ctx.bus.emit(
                "plan_step_done", step=sid, agent=agent_key, ms=timings[sid],
                summary=summaries[sid][:250],
            )
        else:
            state[sid] = "failed"
            errors[sid] = str(res.get("error", "step failed"))[:200]
            await ctx.bus.emit("plan_step_failed", step=sid, agent=agent_key, ms=timings[sid], error=errors[sid])

    while True:
        pending = [sid for sid in order if state[sid] == "pending"]
        if not pending:
            break
        # past the task deadline? skip everything still pending — the
        # caller gets the compacted best-effort brief of finished steps
        if task_deadline and time.monotonic() >= task_deadline:
            for sid in pending:
                state[sid] = "skipped"
                errors[sid] = "skipped — task deadline reached"
                await ctx.bus.emit(
                    "plan_step_failed", step=sid, agent=by_id[sid].get("agent"),
                    error="skipped — task deadline reached", skipped=True,
                )
            break
        runnable = [
            sid for sid in pending
            if all(state.get(str(d)) == "done" for d in (by_id[sid].get("depends_on") or []))
        ]
        # steps whose dependencies failed (or were skipped) can never run
        blocked = [
            sid for sid in pending
            if sid not in runnable
            and any(state.get(str(d)) in ("failed", "skipped") for d in (by_id[sid].get("depends_on") or []))
        ]
        for sid in blocked:
            state[sid] = "skipped"
            await ctx.bus.emit(
                "plan_step_failed", step=sid, agent=by_id[sid].get("agent"),
                error="skipped — a dependency failed", skipped=True,
            )
        if not runnable:
            if blocked:
                continue  # state changed, re-evaluate
            # dependency deadlock (shouldn't happen after cycle validation)
            for sid in pending:
                state[sid] = "skipped"
            break
        await asyncio.gather(*[_one(sid) for sid in runnable])

    done = [sid for sid in order if state[sid] == "done"]
    failed = [sid for sid in order if state[sid] == "failed"]
    skipped = [sid for sid in order if state[sid] == "skipped"]
    lines = []
    for sid in order:
        s = by_id[sid]
        if state[sid] == "done":
            lines.append(f"[{sid} · {s.get('agent')} · ok] {summaries.get(sid, '')}")
        elif state[sid] == "failed":
            lines.append(f"[{sid} · {s.get('agent')} · FAILED] {errors.get(sid, '')}")
        else:
            lines.append(f"[{sid} · {s.get('agent')} · skipped] (dependency failed)")
    final_brief = f"Goal: {goal}\n\n" + "\n\n".join(lines)

    await ctx.bus.emit(
        "plan_done", goal=goal[:120], done=len(done), failed=len(failed), skipped=len(skipped),
    )
    return {
        "ok": bool(done) and not failed and not skipped,
        "goal": goal,
        "steps": [
            {
                "id": sid,
                "agent": by_id[sid].get("agent"),
                "status": state[sid],
                "ms": timings.get(sid, 0),
                "summary": summaries.get(sid, ""),
                "error": errors.get(sid, ""),
            }
            for sid in order
        ],
        "final_brief": final_brief[:6000],
        "failed": failed,
        "skipped": skipped,
    }
