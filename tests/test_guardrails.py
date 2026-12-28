"""Anti-loop guardrails + budget-aware handoff (Phase 3.5)."""
import os
import sys
import tempfile

os.environ.setdefault("NIXIE_HOME", tempfile.mkdtemp(prefix="nixie-pytest-"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

# ── Phase 3.5: anti-loop guardrails + budget-aware handoff
def test_tool_ledger_duplicate_cached_then_blocked():
    """1st call runs, 2nd identical call returns the cached result with a
    move-forward hint, 3rd identical call is blocked outright."""
    from nixie.core.guardrails import ToolLedger

    led = ToolLedger()
    args = {"query": "top AI news"}
    settings = {"tool_caps": {}}

    assert led.check("researcher", 1, "web_search", args, settings) is None  # allowed
    result = {"ok": True, "result": "news list"}
    led.record("researcher", 1, "web_search", args, result)

    second = led.check("researcher", 1, "web_search", args, settings)
    assert second is not None and second.get("cached") is True
    assert second.get("result") == "news list"
    assert "already ran" in second["hint"].lower()

    third = led.check("researcher", 1, "web_search", args, settings)
    assert third is not None and third.get("blocked") is True and third["ok"] is False


def test_tool_ledger_per_subtask_and_task_caps():
    """web_search cap 4 per subtask, 5 per task; parallel subtasks get
    separate subtask budgets but share the task budget."""
    from nixie.core.guardrails import ToolLedger

    led = ToolLedger()
    settings = {"tool_caps": {"web_search": 4, "web_search_task": 5}}

    for i in range(4):  # subtask 1: four different queries — all allowed
        a = {"query": f"q{i}"}
        assert led.check("researcher", 1, "web_search", a, settings) is None
        led.record("researcher", 1, "web_search", a, {"ok": True})
    # 5th search in the SAME subtask → blocked by the per-subtask cap
    fifth = led.check("researcher", 1, "web_search", {"query": "q-new"}, settings)
    assert fifth is not None and fifth.get("blocked") is True and "cap" in fifth["error"].lower()
    # a parallel subtask (different id) still has its own subtask budget…
    assert led.check("researcher", 2, "web_search", {"query": "other"}, settings) is None
    led.record("researcher", 2, "web_search", {"query": "other"}, {"ok": True})
    # …but the shared TASK budget (5, now exhausted) blocks both subtasks
    task_blocked = led.check("researcher", 2, "web_search", {"query": "another"}, settings)
    assert task_blocked is not None and task_blocked.get("blocked") is True
    assert task_blocked.get("guard") == "tool_cap_task"


def test_manager_blocked_from_double_dispatch():
    """delegate→planner and plan_and_run are mutually exclusive per goal:
    a second planning dispatch after a SUCCESS is blocked; after a FAILURE
    the other route is allowed; near-identical delegate goals reuse the
    earlier reply instead of re-running; trivial goals never plan."""
    from nixie.core.guardrails import ToolLedger

    led = ToolLedger()
    settings = {"tool_caps": {}}
    goal = {"agent": "planner", "task": "Research the top 3 AI news with sources"}

    assert led.check("manager", 1, "delegate", goal, settings) is None
    led.record("manager", 1, "delegate", goal, {"ok": True, "result": "the plan ran fine"})

    # same goal via delegate→planner AGAIN → BLOCKED (double dispatch), not re-run
    dup = led.check("manager", 1, "delegate", goal, settings)
    assert dup is not None and dup.get("blocked") is True
    assert dup.get("guard") == "double_dispatch"

    # same goal via plan_and_run → BLOCKED too (delegate and plan_and_run
    # are mutually exclusive per goal)
    blocked = led.check("manager", 1, "plan_and_run", {"goal": "Research the top 3 AI news with sources", "steps": []}, settings)
    assert blocked is not None and blocked.get("blocked") is True and blocked.get("guard") == "double_dispatch"

    # a reworded delegate to a normal specialist reuses the earlier reply
    res_goal = {"agent": "researcher", "task": "Find the latest AI headlines for me"}
    assert led.check("manager", 1, "delegate", res_goal, settings) is None
    led.record("manager", 1, "delegate", res_goal, {"ok": True, "result": "headline list"})
    again = led.check("manager", 1, "delegate", {"agent": "researcher", "task": "find the latest AI headlines for me!"}, settings)
    assert again is not None and again.get("cached") is True and again.get("result") == "headline list"

    # trivial request never plans
    triv = led.check("manager", 1, "plan_and_run", {"goal": "hi, kya haal?", "steps": []}, settings)
    assert triv is not None and triv.get("guard") == "trivial_request"

    # a FAILED planning dispatch allows a retry through the other route
    led2 = ToolLedger()
    fail = {"agent": "planner", "task": "build me a website with 5 pages"}
    assert led2.check("manager", 1, "delegate", fail, settings) is None
    led2.record("manager", 1, "delegate", fail, {"ok": False, "error": "no key"})
    retry = led2.check("manager", 1, "plan_and_run", {"goal": "build me a website with 5 pages", "steps": []}, settings)
    assert retry is None  # allowed — the first attempt failed cleanly


def test_guardrails_looks_trivial():
    from nixie.core.guardrails import looks_trivial

    for t in ("hi", "hello nixie", "thanks a lot", "ok", "bye", "acha", "theek hai"):
        assert looks_trivial(t), t
    for t in ("battery kitni hai", "abhi kitna time hua", "kya time hua hai"):
        assert looks_trivial(t), t
    # real work is never trivial
    for t in (
        "Research the top 3 AI news from this week with sources",
        "battery health report likho with stats and charts",
        "write a python script that checks battery and posts to notion",
    ):
        assert not looks_trivial(t), t


@pytest.mark.asyncio
async def test_tool_cap_triggers_forced_synthesis():
    """When the per-tool cap blocks every remaining search, the agent must
    stop calling tools and produce a real final answer via ONE forced
    synthesis call with tools=None (never a bare token_budget error)."""
    import json as _json
    from types import SimpleNamespace

    from nixie.core import agent as agent_mod
    from nixie.core.agent import BaseAgent
    from nixie.core.guardrails import ToolLedger

    class _Bus:
        def __init__(self):
            self.events = []

        async def emit(self, type_, **kw):
            self.events.append((type_, kw))

    class _Store:
        def add_interaction(self, *a, **k):
            pass

    class _Learner:
        def memory_context(self, *a, **k):
            return ""

    synth_calls = {"tools": []}
    n = {"i": 0}

    class _Prov:
        name = "groq"
        has_key = True
        models = ["m"]

        async def chat(self, msgs, model=None, tools=None, **k):
            synth_calls["tools"].append(tools)
            if tools:  # working turns: keep wanting NEW searches (no dup guard escape)
                q = f"ai news part {n['i']}"
                n["i"] += 1
                return SimpleNamespace(
                    tool_calls=[{"id": "c1", "name": "web_search", "arguments": _json.dumps({"query": q})}],
                    text="", usage={"prompt_tokens": 10, "completion_tokens": 5},
                    assistant_msg={"role": "assistant", "content": "", "tool_calls": []},
                )
            return SimpleNamespace(tool_calls=[], text="Here are the top 3 AI stories: …",
                                   usage={}, assistant_msg={})

    async def _fake_execute(name, args, ctx):
        return {"ok": True, "result": f"searched {args.get('query')}"}

    real_execute = agent_mod.execute
    agent_mod.execute = _fake_execute
    try:
        ctx = SimpleNamespace(
            task_id=1, depth=0, store=_Store(), bus=_Bus(), learner=_Learner(),
            providers=SimpleNamespace(get=lambda name: _Prov()),
            settings={"bindings": {"t": {"provider": "groq", "model": "m"}},
                      "default_provider": "groq",
                      "tool_caps": {"web_search": 1}, "subtask_timeout_s": 30},
            usage={"prompt": 0, "completion": 0, "calls": 0, "models": {}},
            tool_ledger=ToolLedger(),
        )
        agent = BaseAgent("t", "T", "x", "r", "sys", tools=["web_search"], max_steps=8)
        res = await agent.run("research ai news", ctx)
    finally:
        agent_mod.execute = real_execute
    assert res.ok is True and res.partial is True
    assert res.error == "forced_synthesis:ran_out_of_steps"
    assert res.reply.startswith("Here are the top 3")
    assert None in synth_calls["tools"], "the final turn must be a tools=None call"
    # the loop guard fired on the capped search (first block is the cap —
    # every search used fresh arguments, so only the CAP could stop them)
    guards = [e for e in ctx.bus.events if e[0] == "loop_guard_triggered"]
    assert guards and guards[0][1]["guard"] == "tool_cap_subtask"


@pytest.mark.asyncio
async def test_soft_budget_handoff_finishes_ok():
    """Crossing the SOFT token threshold mid-work must compact a handoff
    packet, switch to the fallback model and FINISH ok=True — not wait for
    the 100% hard fail."""
    from types import SimpleNamespace

    from nixie.core.agent import BaseAgent

    class _Bus:
        def __init__(self):
            self.events = []

        async def emit(self, type_, **kw):
            self.events.append((type_, kw))

    class _Store:
        def add_interaction(self, *a, **k):
            pass

    class _Learner:
        def memory_context(self, *a, **k):
            return ""

    class _P1:
        name = "groq"
        has_key = True
        models = ["m1"]

        async def chat(self, msgs, model=None, tools=None, **k):
            return SimpleNamespace(
                tool_calls=[{"id": "c1", "name": "web_search", "arguments": '{"query": "ai news"}'}],
                text="", usage={"prompt_tokens": 500, "completion_tokens": 250},
                assistant_msg={"role": "assistant", "content": "", "tool_calls": []},
            )

    class _P2:
        name = "openai"
        has_key = True
        models = ["m2"]

        async def chat(self, msgs, model=None, tools=None, **k):
            blob = str(msgs)
            assert "HANDOFF PACKET" in blob, "the handoff packet must seed the new model's context"
            return SimpleNamespace(tool_calls=[], text="finished via handoff model",
                                   usage={}, assistant_msg={})

    ctx = SimpleNamespace(
        task_id=1, depth=0, store=_Store(), bus=_Bus(), learner=_Learner(),
        providers=SimpleNamespace(get=lambda name: {"groq": _P1(), "openai": _P2()}[name]),
        settings={"bindings": {"t": {"provider": "groq", "model": "m1",
                                     "fallbacks": ["openai/m2"]}},
                  "default_provider": "groq",
                  "max_task_tokens": 1000, "budget_handoff_threshold": 0.70,
                  "subtask_timeout_s": 30},
        usage={"prompt": 0, "completion": 0, "calls": 0, "models": {}},
    )
    agent = BaseAgent("t", "T", "x", "r", "sys", tools=["web_search"], max_steps=6)
    res = await agent.run("research ai news", ctx)
    assert res.ok is True and res.reply == "finished via handoff model"
    assert res.model == "m2" and res.provider == "openai"
    assert res.handoff_from == "groq/m1" and res.handoff_to == "openai/m2"
    assert res.handoff_reason == "soft_token_budget"
    ho = [e for e in ctx.bus.events if e[0] == "budget_handoff"]
    assert ho and ho[0][1]["handoff_from"] == "groq/m1" and ho[0][1]["handoff_to"] == "openai/m2"


@pytest.mark.asyncio
async def test_wall_clock_deadline_partial_synthesis():
    """A looping agent past its subtask wall-clock deadline must return a
    best-effort partial synthesis quickly instead of hanging for minutes."""
    import asyncio
    import time as _time
    from types import SimpleNamespace

    from nixie.core import agent as agent_mod
    from nixie.core.agent import BaseAgent

    class _Bus:
        async def emit(self, *a, **k):
            pass

    class _Store:
        def add_interaction(self, *a, **k):
            pass

    class _Learner:
        def memory_context(self, *a, **k):
            return ""

    class _Prov:
        name = "groq"
        has_key = True
        models = ["m"]

        async def chat(self, msgs, model=None, tools=None, **k):
            if tools:  # working turns keep asking for (sleepy) tool calls
                await asyncio.sleep(0.05)
                return SimpleNamespace(
                    tool_calls=[{"id": "c1", "name": "web_search", "arguments": '{"query": "q"}'}],
                    text="", usage={},
                    assistant_msg={"role": "assistant", "content": "", "tool_calls": []},
                )
            return SimpleNamespace(tool_calls=[], text="best-effort partial answer",
                                   usage={}, assistant_msg={})

    async def _fake_execute(name, args, ctx):
        return {"ok": True, "result": "q results"}

    real_execute = agent_mod.execute
    agent_mod.execute = _fake_execute
    try:
        ctx = SimpleNamespace(
            task_id=1, depth=0, store=_Store(), bus=_Bus(), learner=_Learner(),
            providers=SimpleNamespace(get=lambda name: _Prov()),
            settings={"bindings": {"t": {"provider": "groq", "model": "m"}},
                      "default_provider": "groq", "subtask_timeout_s": 0.15},
        )
        agent = BaseAgent("t", "T", "x", "r", "sys", tools=["web_search"], max_steps=50)
        t0 = _time.monotonic()
        res = await agent.run("slow research task", ctx)
        elapsed = _time.monotonic() - t0
    finally:
        agent_mod.execute = real_execute
    assert res.ok is True and res.partial is True
    assert res.reply == "best-effort partial answer"
    assert "deadline" in res.error
    assert elapsed < 5.0, f"deadline guard must stop the loop fast (took {elapsed:.2f}s)"


@pytest.mark.asyncio
async def test_web_tool_ttl_cache():
    """Repeated/parallel identical searches and scrapes reuse a short-TTL
    cache instead of re-hitting DuckDuckGo or the same URL."""
    import sys
    import types as _types
    from types import SimpleNamespace

    from nixie.tools import scrape as sc

    sc.clear_tool_cache()
    calls = {"fetch": 0, "ddgs": 0}

    async def _fake_fetch(url):
        calls["fetch"] += 1
        return (f"<html><head><title>T {url}</title></head><body><p>hello {url}</p></body></html>", url)

    orig_fetch = sc._fetch_html
    sc._fetch_html = _fake_fetch

    fake_ddgs = _types.ModuleType("ddgs")

    class _DDGS:
        def __init__(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def text(self, query, max_results=6):
            calls["ddgs"] += 1
            return [{"title": "t", "href": "https://x", "body": "b"}]

    fake_ddgs.DDGS = _DDGS
    real_ddgs = sys.modules.get("ddgs")
    sys.modules["ddgs"] = fake_ddgs

    try:
        ctx = SimpleNamespace()
        r1 = await sc.web_search(ctx=ctx, query="top ai news", max_results=6)
        r2 = await sc.web_search(ctx=ctx, query="TOP   AI News", max_results=6)  # same query, reworded
        assert r1["ok"] and r2["ok"]
        assert r2.get("cached") is True
        assert calls["ddgs"] == 1, "identical searches must not re-hit DuckDuckGo"

        s1 = await sc.web_scrape(ctx=ctx, url="https://example.com/a")
        s2 = await sc.web_scrape(ctx=ctx, url="https://example.com/a")
        assert s1["ok"] and s2.get("cached") is True
        assert calls["fetch"] == 1, "identical scrapes must not re-fetch the URL"
    finally:
        sc._fetch_html = orig_fetch
        if real_ddgs is not None:
            sys.modules["ddgs"] = real_ddgs
        else:
            sys.modules.pop("ddgs", None)
        sc.clear_tool_cache()
