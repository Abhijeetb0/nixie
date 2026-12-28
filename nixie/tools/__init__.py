"""Tool registry — every tool is a JSON-schema function the agents can call."""
from __future__ import annotations

import asyncio
import inspect
import time
from dataclasses import dataclass
from typing import Any, Callable


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    handler: Callable


TOOLS: dict[str, Tool] = {}


def tool(name: str, description: str, parameters: dict):
    def deco(fn):
        TOOLS[name] = Tool(name, description, parameters, fn)
        return fn

    return deco


def schemas_for(names: list[str]) -> list[dict]:
    out = []
    for n in names:
        t = TOOLS.get(n)
        if t:
            out.append(
                {
                    "type": "function",
                    "function": {
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.parameters,
                    },
                }
            )
    return out


def _short(value: Any, limit: int = 400) -> str:
    s = str(value)
    return s if len(s) <= limit else s[: limit - 1] + "…"


async def execute(name: str, args: dict, ctx) -> dict:
    """Run a tool for an agent. Always returns a JSON-safe dict."""
    t = TOOLS.get(name)
    if not t:
        return {"ok": False, "error": f"Unknown tool: {name}"}
    args = dict(args or {})
    try:
        params = set(inspect.signature(t.handler).parameters)
    except (TypeError, ValueError):
        params = set()
    clean = {k: v for k, v in args.items() if k in params}
    dropped = [k for k in args if k not in params]
    start = time.time()
    try:
        if asyncio.iscoroutinefunction(t.handler):
            res = await t.handler(ctx=ctx, **clean)
        else:
            res = await asyncio.to_thread(t.handler, ctx=ctx, **clean)
    except TypeError as e:
        return {"ok": False, "error": f"Bad arguments for {name}: {e}"}
    except Exception as e:  # tools must never crash an agent loop
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
    ms = int((time.time() - start) * 1000)
    if isinstance(res, dict) and "ok" in res:
        res.setdefault("ms", ms)
        if dropped:
            res.setdefault("ignored_args", dropped)
        return res
    return {"ok": True, "result": res, "ms": ms}


# Import all tool modules so their @tool decorators fire.
from . import agent_tools, browser, fs, media, notion, plan_tools, router_tools, scrape, screen, shell, system  # noqa: E402,F401

__all__ = ["TOOLS", "tool", "schemas_for", "execute"]
