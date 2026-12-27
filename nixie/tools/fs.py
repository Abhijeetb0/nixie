"""Filesystem tools — the agents have full access to the user's laptop."""
from __future__ import annotations

import fnmatch
from datetime import datetime
from pathlib import Path

from . import tool

_TEXT_SUFFIXES = {
    ".txt", ".md", ".py", ".js", ".ts", ".json", ".yaml", ".yml", ".toml", ".ini",
    ".cfg", ".csv", ".tsv", ".log", ".sh", ".bat", ".ps1", ".html", ".css", ".xml",
    ".rs", ".go", ".java", ".c", ".cpp", ".h", ".js", ".sql", ".env", ".conf",
}


def _is_probably_text(p: Path) -> bool:
    if p.suffix.lower() in _TEXT_SUFFIXES:
        return True
    try:
        with open(p, "rb") as f:
            return b"\0" not in f.read(2048)
    except Exception:
        return False


@tool(
    "fs_list",
    "List files and folders in a directory on the user's laptop.",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "Directory path. Default: user home."}
        },
    },
)
def fs_list(ctx, path: str = ""):
    p = Path(path).expanduser() if path else Path.home()
    if not p.is_dir():
        return {"ok": False, "error": f"Not a directory: {p}"}
    try:
        entries = []
        for e in sorted(p.iterdir(), key=lambda x: (x.is_file(), x.name.lower()))[:500]:
            try:
                st = e.stat()
                entries.append(
                    {
                        "name": e.name,
                        "type": "dir" if e.is_dir() else "file",
                        "size": st.st_size,
                        "modified": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M"),
                    }
                )
            except (PermissionError, OSError):
                continue
        parent = str(p.parent) if p.parent != p else ""
        return {"ok": True, "path": str(p), "parent": parent, "entries": entries}
    except PermissionError:
        return {"ok": False, "error": f"Permission denied: {p}"}


@tool(
    "fs_read",
    "Read a text file from the user's laptop.",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "File path"},
            "max_bytes": {"type": "integer", "description": "Max bytes to read (default 200000)"},
        },
        "required": ["path"],
    },
)
def fs_read(ctx, path: str, max_bytes: int = 200_000):
    p = Path(path).expanduser()
    if not p.is_file():
        return {"ok": False, "error": f"No such file: {p}"}
    if not _is_probably_text(p):
        return {
            "ok": False,
            "error": "Binary file — use the dashboard file browser to open it, or process it with media tools.",
        }
    # stream only what we need instead of pulling the whole file into RAM
    max_bytes = max(1000, min(int(max_bytes), 2_000_000))
    with open(p, "rb") as f:
        data = f.read(max_bytes)
    return {"ok": True, "path": str(p), "content": data.decode("utf-8", errors="replace")}


@tool(
    "fs_write",
    "Write/create a text file on the user's laptop (parents are created automatically).",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string", "description": "File path"},
            "content": {"type": "string", "description": "Full file content"},
        },
        "required": ["path", "content"],
    },
)
def fs_write(ctx, path: str, content: str):
    p = Path(path).expanduser()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return {"ok": True, "path": str(p), "bytes": len(content.encode('utf-8'))}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


@tool(
    "fs_find",
    "Find files/folders by glob pattern (e.g. '*.py', 'report*') under a directory.",
    {
        "type": "object",
        "properties": {
            "pattern": {"type": "string", "description": "Glob pattern, e.g. *.csv or notes*"},
            "root": {"type": "string", "description": "Where to search. Default: user home"},
            "limit": {"type": "integer", "description": "Max results (default 50)"},
        },
        "required": ["pattern"],
    },
)
def fs_find(ctx, pattern: str, root: str = "", limit: int = 50):
    base = Path(root).expanduser() if root else Path.home()
    base = base.resolve()
    hits = []
    for e in base.rglob(pattern):
        try:
            # hidden folders are skipped when they are BELOW the chosen root —
            # but if the user explicitly rooted the search inside a hidden
            # dir (e.g. ~/.nixie), its contents must be searchable.
            rel_parts = e.resolve().relative_to(base).parts[:-1]
        except ValueError:
            continue
        if any(part.startswith(".") and part not in (".", "..") for part in rel_parts):
            if not any(part.startswith(".") for part in base.parts):
                continue
        hits.append(str(e))
        if len(hits) >= int(limit):
            break
    return {"ok": True, "root": str(base), "pattern": pattern, "matches": hits}
