"""Shell tool — run real commands on the user's laptop.

Modes (settings.shell_mode):
  full_auto    — everything runs, except the hard catastrophic block (default)
  smart_gate   — risky commands need an Approve/Deny in the dashboard
  always_ask   — every command needs approval

The classifier inspects EVERY sub-command (split on ; && || and newlines),
strips sudo/env wrappers, looks inside `bash -c \"...\"` quotes, and treats
recursive rm on system roots or root globs as catastrophic — so tricks like
`cd / && rm -rf /`, `/bin/rm -rf /home`, `rm -rf /*` or `bash -c \"rm -rf /\"`
are all refused.
"""
from __future__ import annotations

import asyncio
import os
import re
import signal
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
    r"\b(curl|wget)\b[^|]*\|\s*(sudo\s+)?(ba|z|da|k|tc|c)?sh\b",  # curl|sh, wget|sh
    r"\bapt(-get)?\s+purge\s+-y",
    r"\bmkfs",
    r"rm\s+-[a-z]*r[a-z]*f?[a-z]*f?\s+--no-preserve-root",
]

# major system locations — recursive rm on these (or globs of them) refuses outright
RM_ROOTS = {
    "/", "", "~", "$HOME", "/home", "/usr", "/etc", "/var", "/boot",
    "/bin", "/sbin", "/lib", "/lib64", "/root", "/opt", "/Users", "/System",
    "/Library", "/Windows", "/Program Files", "/dev", "/proc", "/sys",
}

# wrapper commands that may legitimately precede the real command
_WRAPPERS = {"sudo", "env", "nohup", "timeout", "nice", "command", "exec", "xargs", "watch", "stdbuf", "time"}

RISKY = [
    r"\brm\b", r"\bmv\b", r"\bcp\s+\S*\s+\S*\s+\S+", r"\bpip3?\s+(un)?install", r"\bpipx\b",
    r"\bapt(-get)?\b", r"\bsudo\b", r"\bnpm\s+(i|install|un)", r"\byarn\s+(add|remove)\b",
    r"\bgit\s+push\b", r"\bgit\s+reset\s+--hard\b", r"\bgit\s+clean\b", r"\bchmod\b", r"\bchown\b",
    r"\b(kill|pkill|killall)\b", r"\bpowershell\b", r"\breg(\.exe)?\s+(add|delete|query)\b", r"\bdel\b", r"\brd\b",
    r"\bwget\b", r"\bcurl\b", r"\byt-dlp\b", r"\bdocker\b", r"\bsystemctl\b", r"\bservice\b",
    r"\bbrew\b", r"\bchoco\b", r"\bwinget\b", r"\bpacman\b", r"\bdnf\b",
]


def _rm_catastrophic(segment: str) -> bool:
    """rm with a recursive flag targeting a system root / root glob → refuse."""
    tokens = segment.split()
    if not tokens:
        return False
    idx = None
    for i, tok in enumerate(tokens[:5]):
        base = tok.rsplit("/", 1)[-1].lower()
        if base == "rm":
            idx = i
            break
        if base in _WRAPPERS or base.startswith("timeout"):
            continue
        break  # something else entirely — not an rm command
    if idx is None:
        return False
    flags = ""
    for tok in tokens[idx + 1:]:
        if tok == "--recursive":
            flags += "r"
        elif tok.startswith("--"):
            continue  # e.g. --no-preserve-root is still just a flag
        elif tok.startswith("-") and len(tok) > 1:
            flags += tok[1:]
        else:
            target = tok.strip("'\"")
            if target in ("--",):
                continue
            target = target.rstrip("/") or "/"
            if target in ("~", "$HOME"):
                return True
            if target.startswith(("~/", "$HOME/")) and "r" in flags:
                return True  # rm -rf ~/  (whole home dir)
            if "r" not in flags:
                return False
            # glob like /* or /home/* → its base dir decides
            base_dir = re.sub(r"(/\*+)+$", "", target)
            if base_dir == "" or base_dir in RM_ROOTS:
                return True
            return False
    return False


def _segments(command: str) -> list[str]:
    """Split a command line into sub-commands. Single pipes stay intact so
    pipe-chains (curl | sh) can be matched as a whole per segment."""
    parts = re.split(r";|\n|&&|\|\|", command)
    return [p.strip(" \t") for p in parts if p.strip(" \t")]


_SH_C_RE = re.compile(r"""\b(?:ba|z|da|k|tc|c)?sh\s+(?:-[a-zA-Z]+\s+)*-c\s+(['\"])(.+?)\1""")


def _classify_segment(seg: str) -> str:
    if _rm_catastrophic(seg):
        return "blocked"
    for pat in CATASTROPHIC:
        if re.search(pat, seg):
            return "blocked"
    # look inside `bash -c "..."` / `sh -c '...'` quotes
    for m in _SH_C_RE.finditer(seg):
        if _classify_segment(m.group(2)) == "blocked":
            return "blocked"
    for pat in RISKY:
        if re.search(pat, seg):
            return "risky"
    return "safe"


def classify(command: str) -> str:
    """blocked | risky | safe — worst verdict across ALL sub-commands."""
    if not command or not command.strip():
        return "safe"
    # whole-string catastrophic patterns first (pipes: curl ... | sh)
    for pat in CATASTROPHIC:
        if re.search(pat, command):
            return "blocked"
    worst = "safe"
    for seg in _segments(command):
        v = _classify_segment(seg)
        if v == "blocked":
            return "blocked"
        if v == "risky":
            worst = "risky"
    return worst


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

    # Run the command in its own process group so that on timeout we can
    # kill the WHOLE tree — killing just the shell wrapper leaves children
    # (zombies / still-running orphans) behind.
    popen_kwargs: dict = {
        "cwd": cwd or None,
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.PIPE,
    }
    if os.name == "posix":
        popen_kwargs["start_new_session"] = True
    else:  # Windows
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP

    try:
        proc = await asyncio.create_subprocess_shell(command, **popen_kwargs)
    except Exception as e:
        return {"ok": False, "error": f"spawn failed: {e}"}
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        _kill_process_tree(proc)
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
        except Exception:
            pass
        return {"ok": False, "error": f"Timed out after {timeout}s (process group killed)."}
    stdout = out.decode("utf-8", errors="replace")[:20000]
    stderr = err.decode("utf-8", errors="replace")[:4000]
    return {
        "ok": proc.returncode == 0,
        "exit_code": proc.returncode,
        "stdout": stdout,
        "stderr": stderr,
    }


def _kill_process_tree(proc: asyncio.subprocess.Process) -> None:
    """Kill the wrapper AND its children (POSIX: process group, Windows: taskkill /T)."""
    try:
        if os.name == "posix":
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
                return
            except (ProcessLookupError, PermissionError):
                pass
        else:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                timeout=10,
            )
            return
    except Exception:
        pass
    try:
        proc.kill()
    except (ProcessLookupError, Exception):
        pass
