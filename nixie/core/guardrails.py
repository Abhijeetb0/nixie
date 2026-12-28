"""Anti-loop guardrails — the shared brain that stops runaway agents.

A real live run of "Research the top 3 AI news" burned 150k tokens over
8½ minutes with 50 tool calls: the manager delegated twice and THEN
planned, and researchers re-searched the same query in circles. This
module is the single place that makes that impossible:

- ToolLedger (one per task, shared across the whole agent tree):
  * exact-duplicate calls → 2nd returns the cached result + a "move
    forward" hint, 3rd is blocked outright
  * per-subtask per-tool caps (web_search 4, scrape family 4,
    browser_navigate 3, delegate 3 …) and per-task caps (web_search 8)
  * planning exclusivity: `delegate`→planner and `plan_and_run` are
    mutually exclusive per goal — a second planning dispatch for an
    already-planned goal is blocked (unless the first failed cleanly)
  * near-duplicate delegation (same goal, reworded) reuses the earlier
    specialist reply instead of re-running it
  * trivial requests (small talk) never reach the planner at all

Every guard returns a normal tool-result dict so the agent loop, the
dashboard and the tests all speak the same language. The agent loop
emits a `loop_guard_triggered` WebSocket event each time a guard
fires, and `budget_handoff` events come from agent.py's handoff logic.
"""
from __future__ import annotations

import difflib
import json
import re
from typing import Any

# ------------------------------------------------------------------ caps
# per-SUBTASK caps (one agent's run) — overridable via settings["tool_caps"]
DEFAULT_TOOL_CAPS: dict[str, int] = {
    "web_search": 4,        # per subtask
    "web_search_task": 8,   # per whole task (a planned task runs several subtasks)
    "web_scrape": 4,        # shared by the scrape family below
    "browser_navigate": 3,
    "delegate": 3,
}
# tools that share one budget (they hit the same websites)
CAP_GROUP_OF: dict[str, str] = {
    "web_scrape_links": "web_scrape",
    "web_scrape_tables": "web_scrape",
}
# tools that "do planning" — mutually exclusive per goal
PLANNER_AGENT_KEYS = ("planner",)


def caps_for(settings: dict | None) -> dict[str, int]:
    c = dict(DEFAULT_TOOL_CAPS)
    try:
        user = (settings or {}).get("tool_caps") or {}
        if isinstance(user, dict):
            for k, v in user.items():
                try:
                    c[str(k)] = int(v)
                except (TypeError, ValueError):
                    continue
    except Exception:
        pass
    return c


# ------------------------------------------------------------------ text helpers
_PUNCT_RE = re.compile(r"[^\w\s\u0900-\u097F]+", re.UNICODE)  # keep letters/digits/Hindi


def norm_text(text: str) -> str:
    """Lowercase, punctuation-free, whitespace-collapsed — for goal comparisons."""
    t = _PUNCT_RE.sub(" ", str(text or "").lower())
    return " ".join(t.split())


def _args_key(tool: str, args: dict | None) -> str:
    """Canonical identity of a tool call: tool + normalized JSON args.
    String values are lowercased/collapsed so 'AI News' and 'ai news' are
    the same call (that IS the loop we want to catch)."""
    try:
        clean = {
            k: (" ".join(str(v).lower().split()) if isinstance(v, str) else v)
            for k, v in (args or {}).items()
        }
        return tool + "|" + json.dumps(clean, sort_keys=True, ensure_ascii=False, default=str)
    except Exception:
        return f"{tool}|{sorted((args or {}).items(), key=lambda kv: str(kv[0]))!r}"


def _similarity(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def similar(a: str, b: str, threshold: float = 0.82) -> bool:
    """Near-identical goal check — conservative so legit follow-ups never match."""
    return _similarity(a, b) >= threshold


# ------------------------------------------------------------------ trivial requests
_TRIVIAL_EXACT = re.compile(
    r"^(?:hi+|hell+o+|hey+|yo|namaste|hola|sup|bye|goodbye|tata|ciao"
    r"|thanks?(?:\s+(?:you|a lot|bahut|bohat|thx|boss))?|thx|ok(ay)?|great|cool|nice"
    r"|perfect|done|exit|stop|no|yes|haan?|nahi|acha|accha|theek hai|sahi hai"
    r"|kya haal(?: hai)?|kaise ho|kaisa hai|how are you|whats up|what's up)"
    r"(?:\s+nixie)?[\s!.\?，。]*$",
    re.IGNORECASE,
)
_QUICK_Q = re.compile(
    r"\b(?:kitna|kitni|kya|what'?s the|what is the|tell me the)\s+"
    r"(?:time|samay|time hua|date|din|day|battery|battery level|charge)"
    r"\b|\btime hua\b|\bbattery (?:kitni|level|status)\b|\bbattery kitni hai\b",
    re.IGNORECASE,
)
_RESEARCH_VERBS = re.compile(
    r"\b(research|search|find|scrape|analyze|analyse|write|create|build|plan|compare|"
    r"translate|download|summar|report|list|top\s*\d+|latest|news|sources?|links?)\b",
    re.IGNORECASE,
)


# a leading greeting that can precede another trivial phrase ("hi, kya haal?")
_GREETING_PREFIX = re.compile(
    r"^(?:hi+|hell+o+|hey+|yo|namaste|hola|sup)(?:\s+nixie)?[\s,.!?\u0904-\u0963]*",
    re.IGNORECASE,
)


def looks_trivial(text: str) -> bool:
    """Small talk / one-liner questions that must NEVER reach plan_and_run
    or the planner ('hi', 'abhi kitna time hua', 'battery kitni hai')."""
    t = " ".join(str(text or "").split())
    if not t:
        return False
    if _TRIVIAL_EXACT.match(t):
        return True
    if len(t.split()) <= 6 and _QUICK_Q.search(t):
        return True
    # greeting prefix + another trivial phrase ("hi, kya haal?")
    stripped = _GREETING_PREFIX.sub("", t, count=1).strip()
    if stripped and stripped != t:
        if _TRIVIAL_EXACT.match(stripped):
            return True
        if len(stripped.split()) <= 4 and _QUICK_Q.search(stripped):
            return True
    return False


# ------------------------------------------------------------------ the ledger
def _result_preview(res: Any, limit: int = 420) -> str:
    """Most informative compact line of a tool result (for packets/feeds)."""
    if not isinstance(res, dict):
        return str(res)[:limit]
    for key in ("result", "reply", "answer", "content", "stdout", "error", "title"):
        v = res.get(key)
        if v:
            s = str(v)
            return s if len(s) <= limit else s[: limit - 1] + "…"
    try:
        s = json.dumps(res, ensure_ascii=False, default=str)
    except Exception:
        s = str(res)
    return s[:limit]


class ToolLedger:
    """One per task tree — attached to RunContext.tool_ledger so every
    agent (manager, specialists, plan steps) shares the same counters."""

    def __init__(self) -> None:
        self.call_counts: dict[str, int] = {}      # args_key → attempts (incl. blocked)
        self.cached: dict[str, dict] = {}           # args_key → last ok result
        self.subtask_tool: dict[tuple, int] = {}    # (subtask_id, cap_group) → executed
        self.task_tool: dict[str, int] = {}         # tool → executed (whole task)
        self.planning: list[dict] = []              # [{"goal": norm, "ok": bool}]
        self.delegates: list[dict] = []             # [{"agent", "task", "ok", "result"}]
        self.handoff_done: bool = False
        self.guard_events: list[dict] = []          # last few guard hits (diagnostics)

    # -- the gate: return None to allow, or a dict verdict to hand back
    def check(self, agent_key: str, subtask_id: int, tool: str, args: dict | None, settings: dict | None) -> dict | None:
        args = dict(args or {})
        caps = caps_for(settings)

        # 1) planning-family guards — trivial goals never plan, and one
        #    planning dispatch per goal (retry only if the first failed)
        if tool == "plan_and_run" or (
            tool == "delegate" and str(args.get("agent", "")).strip() in PLANNER_AGENT_KEYS
        ):
            goal_raw = str(args.get("goal") or args.get("task") or "")
            goal = norm_text(goal_raw)
            if looks_trivial(goal_raw):
                return {
                    "ok": False, "blocked": True, "guard": "trivial_request",
                    "error": "This request is too small to plan — answer it directly yourself "
                             "without delegate/plan_and_run.",
                }
            for d in self.planning:
                if d["ok"] and similar(d["goal"], goal):
                    return {
                        "ok": False, "blocked": True, "guard": "double_dispatch",
                        "error": "Planning was already dispatched for this task and succeeded — "
                                 "use its result and write the final answer now. Do NOT plan or "
                                 "delegate this goal again.",
                    }

        # 2) near-duplicate delegation (same goal, reworded, any specialist)
        if tool == "delegate":
            task_n = norm_text(str(args.get("task") or ""))
            for d in self.delegates:
                if d["ok"] and similar(d["task"], task_n):
                    return {
                        "ok": True, "cached": True, "guard": "duplicate_delegate",
                        "agent": d["agent"], "result": d["result"],
                        "hint": "This task was already delegated and answered — here is the "
                                "earlier result. Use it instead of delegating again.",
                    }

        # 3) exact-duplicate calls — 2nd returns the cached result with a
        #    hint, 3rd+ is blocked outright
        key = _args_key(tool, args)
        n = self.call_counts.get(key, 0) + 1
        if n >= 3:
            return {
                "ok": False, "blocked": True, "guard": "repeat_call", "count": n - 1,
                "error": f"'{tool}' was already called {n - 1} times with identical arguments — "
                         "blocked. Move forward and synthesize the final answer from what you have.",
            }
        if n == 2 and key in self.cached:
            # the call is NOT executed, but it still counts as an attempt —
            # the next identical one must be blocked outright
            self.call_counts[key] = n
            out = dict(self.cached[key])
            out["cached"] = True
            out["hint"] = ("Already ran this exact call — here is the earlier result. "
                           "Move forward and synthesize.")
            return out

        # 4) per-subtask cap (cap-group aware)
        group = CAP_GROUP_OF.get(tool, tool)
        cap = caps.get(group)
        used = self.subtask_tool.get((subtask_id, group), 0)
        if cap and used >= cap:
            return {
                "ok": False, "blocked": True, "guard": "tool_cap_subtask", "limit": cap,
                "error": f"'{tool}' hit its per-subtask cap ({cap} calls) — you have enough "
                         "material. Synthesize the final answer now.",
            }

        # 5) per-task cap
        tcap = caps.get(f"{tool}_task")
        if tcap and self.task_tool.get(tool, 0) >= tcap:
            return {
                "ok": False, "blocked": True, "guard": "tool_cap_task", "limit": tcap,
                "error": f"'{tool}' hit the whole-task cap ({tcap} calls) — finish the "
                         "answer with what you have collected.",
            }
        return None  # allowed

    # -- the bookkeeping: call AFTER the tool actually executed
    def record(self, agent_key: str, subtask_id: int, tool: str, args: dict | None, result: dict | None) -> None:
        args = dict(args or {})
        key = _args_key(tool, args)
        self.call_counts[key] = self.call_counts.get(key, 0) + 1
        ok = bool(isinstance(result, dict) and result.get("ok"))
        if ok and key not in self.cached:
            self.cached[key] = result
        group = CAP_GROUP_OF.get(tool, tool)
        self.subtask_tool[(subtask_id, group)] = self.subtask_tool.get((subtask_id, group), 0) + 1
        self.task_tool[tool] = self.task_tool.get(tool, 0) + 1
        if tool == "plan_and_run" or (
            tool == "delegate" and str(args.get("agent", "")).strip() in PLANNER_AGENT_KEYS
        ):
            self.planning.append({"goal": norm_text(str(args.get("goal") or args.get("task") or "")), "ok": ok})
        if tool == "delegate":
            self.delegates.append(
                {
                    "agent": str(args.get("agent") or ""),
                    "task": norm_text(str(args.get("task") or "")),
                    "ok": ok,
                    "result": str((result or {}).get("result", ""))[:4000] if isinstance(result, dict) else "",
                }
            )

    def note_guard(self, event: dict) -> None:
        """Keep the last few guard hits around for diagnostics/API."""
        self.guard_events.append(event)
        del self.guard_events[:-20]


# ------------------------------------------------------------------ handoff packet
def handoff_packet(goal: str, tool_log: list | None, remaining: str = "") -> str:
    """Compact structured packet handed to the next model (budget handoff)
    or to forced synthesis: what the goal was, what was collected, what
    remains, which tools already ran."""
    facts: list[str] = []
    for t in (tool_log or [])[-12:]:
        mark = "✓" if t.get("ok") else "✗"
        facts.append(f"- {mark} {t.get('tool', '?')}: {_result_preview(t.get('result'))}")
    tools_used: list[str] = []
    for t in tool_log or []:
        n = t.get("tool", "?")
        if n not in tools_used:
            tools_used.append(n)
    return (
        "[HANDOFF PACKET — this task switched models to stay inside its token budget]\n"
        f"Goal: {goal}\n\n"
        "Completed work and collected facts/sources:\n"
        + ("\n".join(facts) if facts else "- (nothing collected yet)")
        + f"\n\nTools already used: {', '.join(tools_used) or 'none'}"
        + "\n\nRemaining work: "
        + (remaining or "finish the task from the facts above and write the final answer for "
                        "the user NOW. At most 1-2 tool calls if something essential is missing.")
    )


def collected_facts(tool_log: list | None, limit: int = 1800) -> str:
    """Plain digest of what the tools gathered — the deterministic
    best-effort answer when even the synthesis LLM call fails."""
    lines = [f"- {t.get('tool', '?')}: {_result_preview(t.get('result'), 240)}" for t in (tool_log or [])[-12:]]
    out = "\n".join(lines)
    return out[:limit]
