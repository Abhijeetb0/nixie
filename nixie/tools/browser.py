"""Browser tools — Nixie's own Chromium browser, driven by Playwright."""
from __future__ import annotations

import re

from . import tool

_session = None


class _BrowserSession:
    def __init__(self):
        self._pw = None
        self._browser = None
        self._page = None

    async def page(self, ctx):
        import os

        if self._page and not self._page.is_closed():
            return self._page
        from playwright.async_api import async_playwright

        headless = os.environ.get("NIXIE_BROWSER_HEADLESS")
        if headless is None:
            headless = bool(ctx.settings.get("browser_headless", True))
        else:
            headless = headless == "1"
        if self._browser is None or not self._browser.is_connected():
            self._pw = await async_playwright().start()
            self._browser = await self._pw.chromium.launch(
                headless=headless, args=["--disable-blink-features=AutomationControlled"]
            )
        self._page = await self._browser.new_page(viewport={"width": 1280, "height": 900})
        return self._page

    async def close(self):
        try:
            if self._browser:
                await self._browser.close()
            if self._pw:
                await self._pw.stop()
        except Exception:
            pass
        self._browser = None
        self._page = None


def session() -> _BrowserSession:
    global _session
    if _session is None:
        _session = _BrowserSession()
    return _session


async def close_browser() -> None:
    global _session
    if _session:
        await _session.close()


async def _shot_b64(page, quality: int = 65) -> str:
    import base64

    buf = await page.screenshot(type="jpeg", quality=quality)
    return base64.b64encode(buf).decode()


# tag with at least one class / id / attribute / pseudo-attached part,
# optionally comma-separated — e.g. "input[type=email]", "a.btn", "div > span"
_CSS_RE = re.compile(
    r"^[a-zA-Z][\w-]*(\.[\w-]+|#[\w-]+|\[[^\]]*\]|:[\w()-]+)+"
    r"(\s*,\s*[a-zA-Z][\w-]*(\.[\w-]+|#[\w-]+|\[[^\]]*\])*)*$"
)


def _looks_like_css(sel: str) -> bool:
    """True only for real selector syntax. Plain multi-word labels like
    'sign in', 'log in', 'click here' are NOT CSS — they are visible text."""
    s = sel.strip()
    if s.startswith(("#", ".", "[", "xpath=", "text=", "//", "@")):
        return True
    if ">" in s or "::" in s or " >> " in s:
        return True
    return bool(_CSS_RE.match(s))


async def _resolve(page, selector: str):
    """Accept a CSS selector or plain visible text."""
    sel = selector.strip()
    if _looks_like_css(sel) or sel.startswith(("xpath=", "text=")):
        return page.locator(sel).first
    return page.get_by_text(sel, exact=False).first


@tool(
    "browser_navigate",
    "Open a URL in Nixie's own Chromium browser and return the page title + main text.",
    {
        "type": "object",
        "properties": {"url": {"type": "string", "description": "Full URL, e.g. https://example.com"}},
        "required": ["url"],
    },
)
async def browser_navigate(ctx, url: str):
    try:
        page = await session().page(ctx)
        await page.goto(url.strip(), wait_until="domcontentloaded", timeout=45000)
        title = await page.title()
        try:
            text = (await page.inner_text("body"))[:3500]
        except Exception:
            text = ""
        return {"ok": True, "url": page.url, "title": title, "text": text}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:400]}


@tool(
    "browser_snapshot",
    "Snapshot the current browser page: outline (headings), link count, visible text and a screenshot.",
    {"type": "object", "properties": {}},
)
async def browser_snapshot(ctx):
    try:
        page = await session().page(ctx)
        outline = await page.evaluate(
            """() => {
                const out = [];
                for (const tag of ['h1','h2','h3','h4']) {
                    for (const el of document.querySelectorAll(tag)) {
                        out.push(tag.toUpperCase() + ': ' + el.innerText.trim().slice(0, 120));
                    }
                }
                return out.slice(0, 40);
            }"""
        )
        links = await page.evaluate("() => document.links.length")
        try:
            text = (await page.inner_text("body"))[:2500]
        except Exception:
            text = ""
        return {
            "ok": True,
            "url": page.url,
            "title": await page.title(),
            "outline": outline,
            "links": links,
            "text": text,
            "screenshot_b64": await _shot_b64(page),
        }
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:400]}


@tool(
    "browser_click",
    "Click an element on the current page. Selector can be CSS ('#login', '.btn') or the visible text ('Sign in').",
    {
        "type": "object",
        "properties": {"selector": {"type": "string", "description": "CSS selector or visible text"}},
        "required": ["selector"],
    },
)
async def browser_click(ctx, selector: str):
    try:
        page = await session().page(ctx)
        loc = await _resolve(page, selector)
        await loc.click(timeout=10000)
        import asyncio as _a

        await _a.sleep(0.8)
        return {"ok": True, "clicked": selector, "url": page.url, "title": await page.title()}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:400]}


@tool(
    "browser_type",
    "Type text into a field on the current page. Optionally press Enter afterwards.",
    {
        "type": "object",
        "properties": {
            "selector": {"type": "string", "description": "CSS selector or label/placeholder text"},
            "text": {"type": "string"},
            "press_enter": {"type": "boolean", "description": "Press Enter after typing (default false)"},
        },
        "required": ["selector", "text"],
    },
)
async def browser_type(ctx, selector: str, text: str, press_enter: bool = False):
    try:
        page = await session().page(ctx)
        loc = await _resolve(page, selector)
        await loc.fill(text, timeout=10000)
        if press_enter:
            await loc.press("Enter")
            import asyncio as _a

            await _a.sleep(1.0)
        return {"ok": True, "typed_into": selector, "url": page.url}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:400]}


@tool(
    "browser_scroll",
    "Scroll the current page up or down.",
    {
        "type": "object",
        "properties": {
            "direction": {"type": "string", "enum": ["up", "down"]},
            "amount": {"type": "integer", "description": "Pixels (default 800)"},
        },
    },
)
async def browser_scroll(ctx, direction: str = "down", amount: int = 800):
    try:
        page = await session().page(ctx)
        dy = int(amount) if direction == "down" else -int(amount)
        await page.mouse.wheel(0, dy)
        import asyncio as _a

        await _a.sleep(0.6)
        return {"ok": True, "scrolled": direction}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:400]}


@tool(
    "browser_extract",
    "Extract data from the current page via a CSS selector (texts, or an attribute like href).",
    {
        "type": "object",
        "properties": {
            "selector": {"type": "string", "description": "CSS selector, e.g. 'a' or '.product-title'"},
            "attribute": {"type": "string", "description": "Attribute to read instead of text (e.g. href)"},
            "limit": {"type": "integer", "description": "Max items (default 30)"},
        },
        "required": ["selector"],
    },
)
async def browser_extract(ctx, selector: str, attribute: str = "", limit: int = 30):
    try:
        page = await session().page(ctx)
        locs = page.locator(selector)
        count = min(await locs.count(), int(limit))
        items = []
        for i in range(count):
            try:
                el = locs.nth(i)
                if attribute:
                    val = await el.get_attribute(attribute)
                else:
                    val = await el.inner_text()
                if val and val.strip():
                    items.append(val.strip()[:300])
            except Exception:
                continue
        return {"ok": True, "selector": selector, "count": len(items), "items": items}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:400]}


@tool(
    "browser_screenshot",
    "Take a screenshot of the current browser page.",
    {"type": "object", "properties": {}},
)
async def browser_screenshot(ctx):
    try:
        page = await session().page(ctx)
        return {"ok": True, "url": page.url, "screenshot_b64": await _shot_b64(page)}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"[:400]}


@tool(
    "browser_close",
    "Close Nixie's browser session.",
    {"type": "object", "properties": {}},
)
async def browser_close(ctx):
    await close_browser()
    return {"ok": True, "closed": True}
