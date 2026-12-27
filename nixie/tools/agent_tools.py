"""Agent-level tools — memory access + delegation to specialist agents."""
from __future__ import annotations

from . import tool


@tool(
    "memory_save",
    "Save a durable memory about the user (a preference, fact about them/their machine, or a skill). Use for things that matter next week too.",
    {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": ["preference", "fact", "skill"]},
            "value": {"type": "string", "description": "One clear sentence"},
            "key": {"type": "string", "description": "Short label (optional)"},
            "importance": {"type": "number", "description": "1-5, default 3"},
        },
        "required": ["kind", "value"],
    },
)
def memory_save(ctx, kind: str, value: str, key: str = "", importance: float = 3.0):
    mem = ctx.store.add_memory(kind, value[:500], key=key[:80], importance=importance)
    return {"ok": True, "saved": {"id": mem.get("id"), "kind": mem.get("kind")}}


@tool(
    "memory_search",
    "Search Nixie's long-term memory about the user.",
    {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "limit": {"type": "integer", "description": "Max results (default 5)"},
        },
        "required": ["query"],
    },
)
def memory_search(ctx, query: str, limit: int = 5):
    rows = ctx.store.search(query, limit=limit)
    return {
        "ok": True,
        "memories": [
            {"kind": r["kind"], "value": r["value"], "importance": r["importance"]} for r in rows
        ],
    }


@tool(
    "delegate",
    "Hand a task to a specialist agent and get their result. Include full context + file paths + what to return.",
    {
        "type": "object",
        "properties": {
            "agent": {
                "type": "string",
                "description": "Specialist key: coder | writer | scraper | researcher | analyst | translator (or a custom agent key)",
            },
            "task": {"type": "string", "description": "Complete, self-contained task for the specialist"},
            "context": {"type": "string", "description": "Extra context from the conversation (optional)"},
        },
        "required": ["agent", "task"],
    },
)
async def delegate(ctx, agent: str, task: str, context: str = ""):
    if ctx.depth >= 1:
        return {"ok": False, "error": "Only the manager can delegate (no nested delegation)."}
    if agent == ctx.orchestrator.manager_key:
        return {"ok": False, "error": "You are the manager — pick a specialist (coder/writer/scraper/researcher/analyst/translator)."}
    result = await ctx.orchestrator.run_agent(agent, task, context, ctx)
    if not result.get("ok"):
        return {"ok": False, "error": result.get("error", "delegation failed")}
    return {
        "ok": True,
        "agent": agent,
        "result": result.get("reply", ""),
        "tools_used": result.get("tools", []),
    }
