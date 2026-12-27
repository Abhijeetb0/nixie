"""Web scraping tools — fast static fetch (httpx + BeautifulSoup).

For JavaScript-heavy pages, the agent should use the browser_* tools instead.
"""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx

from . import tool
from ..core.config import cache_dir

_UA = "Mozilla/5.0 (X11; Linux x86_64; rv:132.0) Gecko/20100101 Firefox/132.0 Nixie/0.1"


async def _fetch_html(url: str) -> tuple[str, str]:
    async with httpx.AsyncClient(
        follow_redirects=True, timeout=30.0, headers={"User-Agent": _UA}
    ) as client:
        r = await client.get(url)
        r.raise_for_status()
        return r.text, str(r.url)


def _clean(s: str) -> str:
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _soup(html: str):
    from bs4 import BeautifulSoup

    return BeautifulSoup(html, "lxml")


@tool(
    "web_scrape",
    "Fetch a web page and extract its clean text, markdown or raw links. Best for static pages.",
    {
        "type": "object",
        "properties": {
            "url": {"type": "string"},
            "mode": {"type": "string", "enum": ["text", "markdown"], "description": "text (default) or markdown"},
            "max_chars": {"type": "integer", "description": "Max characters to return (default 20000)"},
        },
        "required": ["url"],
    },
)
async def web_scrape(ctx, url: str, mode: str = "text", max_chars: int = 20000):
    try:
        html, final_url = await _fetch_html(url)
    except Exception as e:
        return {"ok": False, "error": f"Fetch failed: {type(e).__name__}: {e}"}
    soup = _soup(html)
    title = soup.title.get_text(strip=True) if soup.title else ""
    desc = ""
    if soup.find("meta", attrs={"name": "description"}):
        desc = soup.find("meta", attrs={"name": "description"}).get("content", "") or ""
    if mode == "markdown":
        from markdownify import markdownify as md

        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        content = _clean(md(str(soup)))[: int(max_chars)]
    else:
        for tag in soup(["script", "style", "noscript", "nav", "header", "footer", "aside", "form"]):
            tag.decompose()
        content = _clean(soup.get_text("\n"))[: int(max_chars)]
    return {"ok": True, "url": final_url, "title": title, "description": desc, "content": content}


@tool(
    "web_scrape_links",
    "Extract all links from a web page (absolute URLs + anchor text).",
    {
        "type": "object",
        "properties": {
            "url": {"type": "string"},
            "limit": {"type": "integer", "description": "Max links (default 60)"},
        },
        "required": ["url"],
    },
)
async def web_scrape_links(ctx, url: str, limit: int = 60):
    try:
        html, final_url = await _fetch_html(url)
    except Exception as e:
        return {"ok": False, "error": f"Fetch failed: {type(e).__name__}: {e}"}
    soup = _soup(html)
    links, seen = [], set()
    for a in soup.find_all("a", href=True):
        href = urljoin(final_url, a["href"])
        if urlparse(href).scheme not in ("http", "https"):
            continue
        if href in seen:
            continue
        seen.add(href)
        links.append({"text": a.get_text(strip=True)[:120], "url": href})
        if len(links) >= int(limit):
            break
    return {"ok": True, "url": final_url, "count": len(links), "links": links}


@tool(
    "web_scrape_tables",
    "Extract all HTML tables from a page as structured rows.",
    {
        "type": "object",
        "properties": {"url": {"type": "string"}, "limit": {"type": "integer", "description": "Max tables (default 5)"}},
        "required": ["url"],
    },
)
async def web_scrape_tables(ctx, url: str, limit: int = 5):
    try:
        html, final_url = await _fetch_html(url)
    except Exception as e:
        return {"ok": False, "error": f"Fetch failed: {type(e).__name__}: {e}"}
    soup = _soup(html)
    tables = []
    for t in soup.find_all("table")[: int(limit)]:
        headers = [th.get_text(strip=True) for th in t.find_all("th")]
        rows = []
        for tr in t.find_all("tr"):
            cells = [td.get_text(strip=True) for td in tr.find_all("td")]
            if not cells:
                continue
            if headers and len(cells) == len(headers):
                rows.append(dict(zip(headers, cells)))
            else:
                rows.append(cells)
        tables.append({"headers": headers, "rows": rows[:200]})
    return {"ok": True, "url": final_url, "tables": tables}


@tool(
    "web_search",
    "Search the web (DuckDuckGo) — returns titles, URLs and snippets.",
    {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "max_results": {"type": "integer", "description": "Max results (default 6)"},
        },
        "required": ["query"],
    },
)
async def web_search(ctx, query: str, max_results: int = 6):
    try:
        from ddgs import DDGS
    except ImportError:
        return {"ok": False, "error": "ddgs not installed — run: pip install ddgs"}
    import asyncio

    def _run():
        with DDGS() as ddgs:
            return list(ddgs.text(query, max_results=int(max_results)))

    try:
        results = await asyncio.to_thread(_run)
    except Exception as e:
        return {"ok": False, "error": f"Search failed: {e}"}
    return {
        "ok": True,
        "results": [
            {"title": r.get("title", ""), "url": r.get("href", ""), "snippet": r.get("body", "")[:300]}
            for r in results
        ],
    }


@tool(
    "web_download",
    "Download a file from a URL to Nixie's cache (for documents, images, datasets).",
    {
        "type": "object",
        "properties": {
            "url": {"type": "string"},
            "filename": {"type": "string", "description": "Filename to save as (optional)"},
        },
        "required": ["url"],
    },
)
async def web_download(ctx, url: str, filename: str = ""):
    try:
        async with httpx.AsyncClient(
            follow_redirects=True, timeout=120.0, headers={"User-Agent": _UA}
        ) as client:
            async with client.stream("GET", url) as r:
                r.raise_for_status()
                total = 0
                name = filename or Path(urlparse(url).path).name or "download.bin"
                target = cache_dir() / re.sub(r"[^\w.\-]", "_", name)
                with open(target, "wb") as f:
                    async for chunk in r.aiter_bytes(65536):
                        total += len(chunk)
                        if total > 200 * 1024 * 1024:
                            return {"ok": False, "error": "File too large (200MB cap)."}
                        f.write(chunk)
        return {"ok": True, "path": str(target), "bytes": total}
    except Exception as e:
        return {"ok": False, "error": f"Download failed: {e}"}
