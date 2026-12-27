"""Notion tools — let agents read, search and write the user's Notion workspace.

Setup: dashboard → Settings → Integrations → Notion → paste the internal
token from https://www.notion.so/my-integrations (and remember to connect
pages to the integration from Notion's page dots menu → Connections).
"""
from __future__ import annotations

import re

import httpx

from . import tool
from ..core.integrations import notion_token

_NOTION_API = "https://api.notion.com/v1"
_HEADERS_CACHE: dict = {}


def _headers() -> dict:
    token = notion_token()
    if not token:
        raise RuntimeError(
            "Notion not configured. Dashboard → Settings → Integrations → Notion → paste your internal token."
        )
    return {
        "Authorization": f"Bearer {token}",
        "Notion-Version": "2022-06-28",
        "Content-Type": "application/json",
    }


def _extract_page_id(page_or_url: str) -> str:
    s = str(page_or_url or "").strip()
    # bare 32-hex id
    if re.fullmatch(r"[0-9a-fA-F]{32}", s):
        return s
    # URL — take the 32-hex chunk (before query/fragment), or the slug's tail
    m = re.search(r"([0-9a-fA-F]{32})", s)
    if m:
        return m.group(1)
    raise ValueError("Notion page id ya URL nahi mila — poora page URL paste karo.")


async def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(headers=_headers(), timeout=40.0)


def _title_from_page(page: dict) -> str:
    props = page.get("properties") or {}
    for value in props.values():
        if value.get("type") == "title":
            parts = value.get("title") or []
            return "".join(p.get("plain_text", "") for p in parts)
    return ""


def _block_text(b: dict) -> tuple[str, str]:
    """(kind, markdown text) for a Notion block."""
    t = b.get("type", "paragraph")
    data = b.get(t) or {}
    rich = data.get("rich_text") or []
    text = "".join(p.get("plain_text", "") for p in rich)
    prefix = {
        "heading_1": "# ", "heading_2": "## ", "heading_3": "### ",
        "bulleted_list_item": "- ", "numbered_list_item": "1. ",
        "to_do": "- [ ] ", "quote": "> ", "code": "", "callout": "💡 ",
    }.get(t, "")
    return t, (prefix + text).strip()


def _parse_blocks(blocks: list[dict]) -> str:
    lines = []
    for b in blocks:
        kind, text = _block_text(b)
        if kind == "divider":
            lines.append("---")
        elif kind == "code":
            lang = ((b.get("code") or {}).get("language") or "")
            lines.append(f"```{lang}\n{text}\n```")
        elif text:
            lines.append(text)
        if b.get("has_children"):
            lines.append("    (nested blocks omitted — read the child page directly if needed)")
    return "\n".join(lines)


def _text_to_blocks(content: str) -> list[dict]:
    """Turn markdown-ish text into Notion blocks (max 100 per call)."""
    blocks = []
    for raw in content.splitlines()[:100]:
        line = raw.rstrip()
        if not line.strip():
            continue
        m = re.match(r"^(#{1,3})\s+(.*)$", line)
        if m:
            key = {1: "heading_1", 2: "heading_2", 3: "heading_3"}[len(m.group(1))]
            blocks.append({
                "object": "block", "type": key, key: {
                    "rich_text": [{"type": "text", "text": {"content": m.group(2)[:2000]}}]
                },
            })
        elif re.match(r"^[-*]\s+\[ \]\s+", line):
            todo = re.sub(r"^[-*]\s+\[ \]\s+", "", line)
            blocks.append({
                "object": "block", "type": "to_do", "to_do": {
                    "rich_text": [{"type": "text", "text": {"content": todo[:2000]}}], "checked": False,
                },
            })
        elif re.match(r"^[-*]\s+", line):
            item = re.sub(r"^[-*]\s+", "", line)
            blocks.append({
                "object": "block", "type": "bulleted_list_item", "bulleted_list_item": {
                    "rich_text": [{"type": "text", "text": {"content": item[:2000]}}]
                },
            })
        elif line.startswith("> "):
            blocks.append({
                "object": "block", "type": "quote", "quote": {
                    "rich_text": [{"type": "text", "text": {"content": line[2:][:2000]}}]
                },
            })
        elif line.strip() == "---":
            blocks.append({"object": "block", "type": "divider", "divider": {}})
        else:
            blocks.append({
                "object": "block", "type": "paragraph", "paragraph": {
                    "rich_text": [{"type": "text", "text": {"content": line[:2000]}}]
                },
            })
    return blocks


# ═════════════════════════════════════════════════════════ tools
@tool(
    "notion_search",
    "Search the user's Notion workspace — returns page titles + URLs.",
    {
        "type": "object",
        "properties": {
            "query": {"type": "string", "description": "Search words"},
            "limit": {"type": "integer", "description": "Max results (default 8)"},
        },
        "required": ["query"],
    },
)
async def notion_search(ctx, query: str, limit: int = 8):
    try:
        async with await _client() as c:
            r = await c.post(
                f"{_NOTION_API}/search",
                json={"query": query, "page_size": max(1, min(int(limit), 20))},
            )
            r.raise_for_status()
            results = r.json().get("results", [])
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": f"Notion search failed: {e}"}
    pages = [
        {"title": _title_from_page(p) or "(untitled)", "url": p.get("url", ""), "id": p.get("id", "")}
        for p in results
    ]
    return {"ok": True, "pages": pages, "count": len(pages)}


@tool(
    "notion_read",
    "Read a Notion page (URL or id) and return its content as clean markdown text.",
    {
        "type": "object",
        "properties": {
            "page": {"type": "string", "description": "Page URL or 32-char page id"},
        },
        "required": ["page"],
    },
)
async def notion_read(ctx, page: str):
    try:
        pid = _extract_page_id(page)
    except ValueError as e:
        return {"ok": False, "error": str(e)}
    try:
        async with await _client() as c:
            p = await c.get(f"{_NOTION_API}/pages/{pid}")
            if p.status_code == 404:
                return {"ok": False, "error": "Page nahi mila — Notion me page ko integration se Connect karo (page '...' menu → Connections)."}
            p.raise_for_status()
            meta = p.json()
            title = _title_from_page(meta)
            blocks = []
            cursor = None
            for _ in range(3):  # up to 300 blocks
                params = {"page_size": 100}
                if cursor:
                    params["start_cursor"] = cursor
                r = await c.get(f"{_NOTION_API}/blocks/{pid}/children", params=params)
                r.raise_for_status()
                data = r.json()
                blocks.extend(data.get("results", []))
                if not data.get("has_more"):
                    break
                cursor = data.get("next_cursor")
        return {
            "ok": True,
            "title": title,
            "url": meta.get("url", ""),
            "content": _parse_blocks(blocks)[:20000],
        }
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": f"Notion read failed: {e}"}


@tool(
    "notion_write",
    "Append content to a Notion page. Supports headings (#, ##, ###), bullets (-), to-dos (- [ ]), quotes (>), dividers (---) and plain paragraphs.",
    {
        "type": "object",
        "properties": {
            "page": {"type": "string", "description": "Page URL or id"},
            "content": {"type": "string", "description": "Markdown-ish lines to append"},
        },
        "required": ["page", "content"],
    },
)
async def notion_write(ctx, page: str, content: str):
    try:
        pid = _extract_page_id(page)
        blocks = _text_to_blocks(content)
        if not blocks:
            return {"ok": False, "error": "content khali hai"}
        async with await _client() as c:
            r = await c.patch(
                f"{_NOTION_API}/blocks/{pid}/children", json={"children": blocks}
            )
            if r.status_code == 404:
                return {"ok": False, "error": "Page nahi mila — page ko integration se Connect karo."}
            r.raise_for_status()
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}
    except Exception as e:
        return {"ok": False, "error": f"Notion write failed: {e}"}
    return {"ok": True, "appended": len(blocks), "note": "Content page ke end me add ho gaya."}
