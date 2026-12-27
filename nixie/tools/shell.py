"""Shell tool — run real commands on the user's laptop.

Modes (settings.shell_mode):
  full_auto    — everything runs, except the hard catastrophic block (default)
  smart_gate   — risky commands need an Approve/Deny in the dashboard
  always_ask   — every command needs approval
"""
from __future__ import annotations

import asyncio
import re
import subprocess

from . import tool

CATASTROPHIC = [
    r"mkfs",
    r"\bdd\b[^|]*of=/dev/",
    r":\(\)\s*\{",                            # fork bomb
    r">\s*/dev/sd[a-z]",
    r"\b(shutdown|reboot|halt|poweroff)\b",
    r"format\s+[cC]:",
    r"del\s+/[fF]\s+/[sS]\s+/[qQ]",
    r"chmod\s+-R\s+777\s+/",
    r"\bcurl\b[^|]*\|\s*(sudo\s+)?(ba|z|)sh",  # curl | sh
    r"\bapt(-get)?\s+remove\s+--purge\s+-y",
]

# major system locations — recursive rm on these refuses outright
RM_ROOTS = {
    "/", "", "~", "$HOME", "/home", "/usr", "/etc", "/var", "/boot",
    "/bin", "/sbin", "/lib", "/lib64", "/root", "/opt", "/Users", "/System", "/Windows",
}

RISKY = [
    r"^rm\b", r"^mv\b", r"^cp\s+\S*\s+\S*\s+\S+", r"^pip3?\s+(un)?install", r"^pipx\b",
    r"^apt(-get)?\b", r"^sudo\b", r"^npm\s+(i|install|un)", r"^yarn\s+(add|remove)",
    r"^git\s+push", r"^git\s+reset\s+--hard", r"^git\s+clean\b", r"^chmod\b", r"^chown\b",
    r"^(kill|pkill|killall)\b", r"^powershell\b", r"^reg\b", r"^del\b", r"^rd\b",
    r"^wget\b", r"^curl\b", r"^yt-dlp\b", r"^docker\b", r"^systemctl\b",
]


def _rm_catastrophic(command: str) -> bool:
    """rm with recursive flag targeting a major system root → refuse."""
    m = re.match(r"^rm\s+(--recursive\s+)?(.*)$", command)
    if not m:
        return False
    flags = "r" if m.group(1) else ""
    for tok in m.group(2).split():
        if tok.startswith("--recursive"):
            flags += "r"
        elif tok.startswith("-") and len(tok) > 1 and not tok.startswith("--"):
            flags += tok[1:]
        else:
            path = tok.rstrip("/") or "/"
            return "r" in flags and (path in RM_ROOTS or path in {p.rstrip("/") for p in RM_ROOTS})
    return False


def classify(command: str) -> str:
    """blocked | risky | safe"""
    if _rm_catastrophic(command):
        return "blocked"
    for pat in CATASTROPHIC:
        if re.search(pat, command):
            return "blocked"
    for pat in RISKY:
        if re.search(pat, command):
            return "risky"
    return "safe"


@tool(
    "shell",
    "Run a shell command on the user's laptop and return stdout/stderr/exit code.",
    {
        "type": "object",
        "properties": {
            "command": {"type": "string", "description": "The command to run"},
            "cwd": {"type": "string", "description": "Working directory (optional)"},
            "timeout": {"type": "number", "description": "Seconds, max 300 (default 90)"},
        },
        "required": ["command"],
    },
)
async def shell(ctx, command: str, cwd: str = "", timeout: float = 90):
    command = command.strip()
    mode = ctx.settings.get("shell_mode", "full_auto")

    verdict = classify(command)
    if verdict == "blocked":
        return {
            "ok": False,
            "error": "Blocked: this command looks catastrophic (disk-wipe / shutdown / fork-bomb class). Refusing for your safety.",
        }
    if mode == "always_ask" or (mode == "smart_gate" and verdict == "risky"):
        approved = await ctx.approvals.request("Run shell command", command)
        if not approved:
            return {"ok": False, "error": "User denied this command."}

    timeout = max(5, min(float(timeout or 90), 300))
    try:
        proc = await asyncio.create_subprocess_shell(
            command,
            cwd=cwd or None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except Exception as e:
        return {"ok": False, "error": f"spawn failed: {e}"}
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        return {"ok": False, "error": f"Timed out after {timeout}s (process killed)."}
    stdout = out.decode("utf-8", errors="replace")[:20000]
    stderr = err.decode("utf-8", errors="replace")[:4000]
    return {
        "ok": proc.returncode == 0,
        "exit_code": proc.returncode,
        "stdout": stdout,
        "stderr": stderr,
    }
