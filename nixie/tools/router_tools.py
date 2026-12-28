"""Router tools — the manager can inspect and steer model routing live.

list_available_models / test_model / switch_agent_model let the manager
answer "kaunsa model chal raha hai?", check a provider, and move an agent to
a different model — for this session only, or permanently (settings.json).
"""
from __future__ import annotations

from . import tool

_SPECIAL_BINDINGS = ("vision_binding", "stt_binding", "reflection_binding")


@tool(
    "list_available_models",
    "List configured AI providers, models and capabilities. Use before switch_agent_model.",
    {
        "type": "object",
        "properties": {
            "provider": {
                "type": "string",
                "description": "Only this provider (optional)",
            },
        },
    },
)
async def list_available_models(ctx, provider: str = ""):
    try:
        provs = ctx.providers.all()
    except Exception:
        provs = []
    if provider:
        want = provider.strip().lower()
        provs = [p for p in provs if p.get("name") == want or str(p.get("label", "")).lower() == want]
        if not provs:
            return {"ok": False, "error": f"No provider named '{provider}'. Use list_available_models() without a filter to see them all."}
    out = []
    for p in provs:
        out.append(
            {
                "provider": p.get("name"),
                "label": p.get("label"),
                "has_key": bool(p.get("has_key")),
                "is_local": bool(p.get("is_local")),
                "capabilities": p.get("capabilities", []),
                "models": (p.get("models") or [])[:40],
            }
        )
    return {
        "ok": True,
        "providers": out,
        "hint": "Pass provider + model from this list to switch_agent_model. Keyless providers won't work until a key is added in the Providers tab.",
    }


@tool(
    "test_model",
    "Test whether a provider (and optionally one specific model) responds right now, with latency.",
    {
        "type": "object",
        "properties": {
            "provider": {"type": "string", "description": "Provider key, e.g. groq / openai / ollama"},
            "model": {"type": "string", "description": "Optional model id to test with a tiny chat call"},
        },
        "required": ["provider"],
    },
)
async def test_model(ctx, provider: str, model: str = ""):
    import time as _t

    p = ctx.providers.get(provider) if getattr(ctx, "providers", None) else None
    if not p:
        return {"ok": False, "error": f"No provider named '{provider}'."}
    if not p.has_key:
        return {"ok": False, "error": f"'{provider}' has no API key configured — add one in the Providers tab."}
    t0 = _t.time()
    if model:
        try:
            res = await p.chat(
                [{"role": "user", "content": "Reply with exactly: pong"}],
                model=model,
                max_tokens=10,
            )
            return {
                "ok": True,
                "provider": provider,
                "model": model,
                "latency_ms": int((_t.time() - t0) * 1000),
                "reply": (res.text or "").strip()[:40] or "(empty reply)",
            }
        except Exception as e:
            return {
                "ok": False,
                "provider": provider,
                "model": model,
                "error": f"{type(e).__name__}: {e}"[:300],
                "latency_ms": int((_t.time() - t0) * 1000),
            }
    try:
        ok, detail = await p.ping()
    except Exception as e:
        return {"ok": False, "provider": provider, "error": f"{type(e).__name__}: {e}"[:300]}
    return {"ok": ok, "provider": provider, "detail": str(detail)[:200], "latency_ms": int((_t.time() - t0) * 1000)}


@tool(
    "switch_agent_model",
    "Switch the model an agent (or a special binding like vision_binding) uses. "
    "scope='session' lasts until the chat session is cleared; 'permanent' is saved.",
    {
        "type": "object",
        "properties": {
            "agent": {"type": "string", "description": "Agent key or vision_binding/stt_binding/reflection_binding"},
            "provider": {"type": "string", "description": "Provider key"},
            "model": {"type": "string", "description": "Model id"},
            "scope": {"type": "string", "enum": ["session", "permanent"], "description": "Default: session"},
        },
        "required": ["agent", "provider", "model"],
    },
)
async def switch_agent_model(ctx, agent: str, provider: str, model: str, scope: str = "session"):
    if not (agent and provider and model):
        return {"ok": False, "error": "agent, provider and model are all required."}
    if scope not in ("session", "permanent"):
        return {"ok": False, "error": "scope must be 'session' or 'permanent'."}

    p = ctx.providers.get(provider) if getattr(ctx, "providers", None) else None
    if not p:
        return {"ok": False, "error": f"No provider named '{provider}' — call list_available_models first."}
    if not p.has_key:
        return {"ok": False, "error": f"'{provider}' has no API key — add it in the Providers tab first."}

    bindings = ctx.settings.get("bindings") or {}
    valid = sorted(set(bindings) | set(_SPECIAL_BINDINGS))
    if agent not in valid:
        return {"ok": False, "error": f"Unknown agent '{agent}'. Valid: {', '.join(valid)}"}

    if scope == "permanent":
        from ..core.config import load_settings, save_settings

        s = load_settings()
        if agent in (s.get("bindings") or {}):
            old = dict((s.get("bindings") or {}).get(agent) or {})
            save_settings({"bindings": {agent: {**old, "provider": provider, "model": model}}})
        else:
            old = dict(s.get(agent) or {})
            save_settings({agent: {**old, "provider": provider, "model": model}})
    else:
        if getattr(ctx, "orchestrator", None) is not None:
            ctx.orchestrator.set_session_binding(agent, provider, model)

    # make it effective for the REST of this task too (later delegations,
    # vision calls etc. read ctx.settings)
    b = {"provider": provider, "model": model}
    if agent in bindings:
        ctx.settings["bindings"][agent] = {**(ctx.settings["bindings"].get(agent) or {}), **b}
    elif agent in ctx.settings:
        ctx.settings[agent] = {**(ctx.settings.get(agent) or {}), **b}

    await ctx.bus.emit(
        "model_switched", agent=agent, provider=provider, model=model,
        scope=scope, permanent=(scope == "permanent"),
    )
    return {
        "ok": True,
        "agent": agent,
        "provider": provider,
        "model": model,
        "scope": scope,
        "note": (
            "Permanent change saved to settings.json — new tasks use it immediately."
            if scope == "permanent"
            else "Session change active now and until the session is cleared."
        ),
    }
