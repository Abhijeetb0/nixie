"""Planner + parallel DAG execution + lean manager toolset (Phase 3)."""
import os
import sys
import tempfile

os.environ.setdefault("NIXIE_HOME", tempfile.mkdtemp(prefix="nixie-pytest-"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

# ── Phase 3: planner + parallel DAG execution
def test_plan_validation_rejects_bad_plans():
    from nixie.tools.plan_tools import _validate_plan

    assert _validate_plan([]) != ""
    assert _validate_plan("not a list") != ""
    assert _validate_plan([{"id": "s1", "agent": "coder"}]) != ""  # no task
    assert _validate_plan([{"id": "s1", "task": "t"}]) != ""  # no agent
    assert _validate_plan([{"id": "s1", "agent": "coder", "task": "t"},
                           {"id": "s1", "agent": "coder", "task": "t"}]) != ""  # dup id
    assert _validate_plan([{"id": "s1", "agent": "coder", "task": "t", "depends_on": ["nope"]}]) != ""
    # dependency cycle: s1 → s2 → s1
    assert _validate_plan([
        {"id": "s1", "agent": "coder", "task": "t", "depends_on": ["s2"]},
        {"id": "s2", "agent": "coder", "task": "t", "depends_on": ["s1"]},
    ]) != ""
    # a valid plan passes
    assert _validate_plan([
        {"id": "s1", "agent": "coder", "task": "t"},
        {"id": "s2", "agent": "writer", "task": "t", "depends_on": ["s1"]},
    ]) == ""


@pytest.mark.asyncio
async def test_plan_and_run_executes_steps_in_parallel():
    """Independent steps (depends_on: []) must run CONCURRENTLY — that's the
    whole point of the planner — and dependent steps get compact summaries."""
    import asyncio
    from types import SimpleNamespace

    from nixie.tools.plan_tools import plan_and_run

    events = []

    class _Bus:
        async def emit(self, type_, **kw):
            events.append((type_, kw))

    concurrency = {"now": 0, "max": 0}
    calls = []

    class _Orch:
        async def run_agent(self, key, task, context, ctx):
            calls.append((key, task))
            concurrency["now"] += 1
            concurrency["max"] = max(concurrency["max"], concurrency["now"])
            await asyncio.sleep(0.05)
            concurrency["now"] -= 1
            return {"ok": True, "reply": f"result from {key}"}

    class _Agents:
        def get(self, key):
            return object()  # every specialist exists

    orch = _Orch()
    orch.agents = _Agents()

    ctx = SimpleNamespace(bus=_Bus(), orchestrator=orch)
    res = await plan_and_run(
        ctx=ctx, goal="research and write",
        steps=[
            {"id": "s1", "agent": "researcher", "task": "find a", "max_output_chars": 50},
            {"id": "s2", "agent": "scraper", "task": "find b", "max_output_chars": 50},
            {"id": "s3", "agent": "writer", "task": "synthesize", "depends_on": ["s1", "s2"]},
        ],
    )
    assert res["ok"] is True
    # s1 and s2 truly ran at the same time
    assert concurrency["max"] == 2, "independent steps must run in parallel"
    # the writer step received the compact summaries of s1 + s2
    writer_task = [t for k, t in calls if k == "writer"][0]
    assert "[Results from earlier plan steps" in writer_task
    assert "result from researcher" in writer_task and "result from scraper" in writer_task
    # step statuses
    by_id = {s["id"]: s for s in res["steps"]}
    assert all(by_id[s]["status"] == "done" for s in ("s1", "s2", "s3"))
    assert "result from writer" in res["final_brief"]
    # events: plan_created → step starts/dones → plan_done
    types = [e[0] for e in events]
    assert types[0] == "plan_created" and types[-1] == "plan_done"
    assert types.count("plan_step_start") == 3 and types.count("plan_step_done") == 3


@pytest.mark.asyncio
async def test_plan_skips_dependents_of_failed_steps():
    from types import SimpleNamespace

    from nixie.tools.plan_tools import plan_and_run

    events = []

    class _Bus:
        async def emit(self, type_, **kw):
            events.append((type_, kw))

    class _Orch:
        async def run_agent(self, key, task, context, ctx):
            if "boom" in task:
                return {"ok": False, "reply": "", "error": "exploded"}
            return {"ok": True, "reply": f"{key} ok"}

    class _Agents:
        def get(self, key):
            return object()

    orch = _Orch()
    orch.agents = _Agents()

    ctx = SimpleNamespace(bus=_Bus(), orchestrator=orch)
    res = await plan_and_run(
        ctx=ctx, goal="partial success",
        steps=[
            {"id": "s1", "agent": "researcher", "task": "boom"},
            {"id": "s2", "agent": "writer", "task": "needs s1", "depends_on": ["s1"]},
            {"id": "s3", "agent": "coder", "task": "independent"},
        ],
    )
    by_id = {s["id"]: s for s in res["steps"]}
    assert by_id["s1"]["status"] == "failed"
    assert by_id["s2"]["status"] == "skipped"  # never runs — its dep failed
    assert by_id["s3"]["status"] == "done"  # independent step still finishes
    assert res["ok"] is False
    assert res["failed"] == ["s1"] and res["skipped"] == ["s2"]
    skipped_ev = [e for e in events if e[0] == "plan_step_failed" and e[1].get("skipped")]
    assert skipped_ev, "skipped steps must emit a plan_step_failed(skipped=True) event"


@pytest.mark.asyncio
async def test_plan_rejects_nested_planning_and_unknown_agents():
    from types import SimpleNamespace

    from nixie.tools.plan_tools import plan_and_run

    class _Bus:
        async def emit(self, *a, **k):
            pass

    class _Agents:
        def get(self, key):
            return object() if key != "ghost" else None

    orch = SimpleNamespace(agents=_Agents())
    ctx = SimpleNamespace(bus=_Bus(), orchestrator=orch)

    r1 = await plan_and_run(ctx=ctx, goal="g", steps=[
        {"id": "s1", "agent": "planner", "task": "recurse"},
    ])
    assert r1["ok"] is False and "planner" in r1["error"]

    r2 = await plan_and_run(ctx=ctx, goal="g", steps=[
        {"id": "s1", "agent": "ghost", "task": "boo"},
    ])
    assert r2["ok"] is False and "ghost" in r2["error"]


def test_manager_toolset_is_lean():
    """The manager's fixed per-turn schema overhead was ~2,339 tokens with 30
    tools; the lean core (12 tools, every documented feature kept) keeps it
    well under that. Guards against accidental regrowth."""
    import json

    from nixie.agents.builtin import MANAGER_TOOLS
    from nixie.tools import schemas_for

    schemas = schemas_for(MANAGER_TOOLS)
    est_tokens = len(json.dumps(schemas)) // 4
    assert len(MANAGER_TOOLS) <= 14, "manager toolset crept back up"
    assert est_tokens < 1400, f"manager tool schemas ≈{est_tokens} tokens — too fat"
    # the documented manager powers are still all there
    for must in ("delegate", "plan_and_run", "screen_ask", "system_download_media",
                 "media_speak", "media_video_analyze", "media_image_analyze",
                 "switch_agent_model", "system_info"):
        assert must in MANAGER_TOOLS, f"{must} dropped from the manager!"


def test_routing_mode_hints_and_setting():
    from nixie.core.config import DEFAULT_SETTINGS
    from nixie.core.orchestrator import Orchestrator

    assert DEFAULT_SETTINGS["routing_mode"] == "auto"  # no hint in auto mode
    assert "planner" in Orchestrator.ROUTING_HINTS["planned"].lower()
    assert "not delegate" in Orchestrator.ROUTING_HINTS["direct"].lower()
    assert Orchestrator.ROUTING_HINTS.get("auto") is None
