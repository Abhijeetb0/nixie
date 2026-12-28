"""OpenAI-compatible provider client — the single LLM layer for all agents.

Works with Groq, OpenAI, OpenRouter, Together, Mistral, DeepSeek, Ollama,
LM Studio, vLLM ... anything that speaks the OpenAI chat-completions API.

Also home of the token-budget machinery:
- HTTP 413 (payload too large) → compress the conversation and retry once
- HTTP 429 (rate limit) → honor Retry-After, back off, then let the agent's
  fallback chain take over
- transient 5xx → one quick retry
- per-provider health cooldown (failed providers cool down ~45s so routing
  skips them and recovers automatically)
- failed calls dump a debug payload (sizes + message heads) under
  ~/.nixie/cache/failed-calls/ — never the full secrets-bearing request
"""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from openai import AsyncOpenAI, BadRequestError, RateLimitError

# ------------------------------------------------------------------ health
# Module-level so cooldowns survive ProviderRegistry.reload()s.
_COOLDOWN_SECONDS = 45.0
_PROVIDER_COOLDOWNS: dict[str, float] = {}  # provider name → usable-again unix ts


def mark_provider_failure(name: str, seconds: float = _COOLDOWN_SECONDS) -> None:
    """Put a provider on cooldown after hard failures (429 storm, 5xx, auth)."""
    _PROVIDER_COOLDOWNS[name] = time.time() + max(1.0, float(seconds or _COOLDOWN_SECONDS))


def mark_provider_success(name: str) -> None:
    _PROVIDER_COOLDOWNS.pop(name, None)


def cooldown_remaining(name: str) -> float:
    until = _PROVIDER_COOLDOWNS.get(name, 0.0)
    return max(0.0, until - time.time())


def _is_local_url(url: str) -> bool:
    """True only for genuinely local hosts (http://localhost:PORT, 127.0.0.1, ::1).
    A substring check like 'localhost' in url is NOT safe — a remote URL such
    as https://evil.example/localhost/v1 would match too."""
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    if host in ("localhost", "127.0.0.1", "::1", "0.0.0.0"):
        return True
    # 127.x.x.x / 10.x / 192.168.x.x private ranges count as local too
    if host.startswith("127.") or host.startswith("10.") or host.startswith("192.168."):
        return True
    return False


def _status_code(e: BaseException) -> int | None:
    resp = getattr(e, "response", None)
    return getattr(resp, "status_code", None)


def _retry_after_seconds(e: BaseException) -> float | None:
    """Pull a server-provided wait hint (Retry-After / x-ratelimit headers)."""
    resp = getattr(e, "response", None)
    headers = getattr(resp, "headers", None)
    if not headers:
        return None
    try:
        v = headers.get("retry-after") or headers.get("Retry-After")
        if v:
            return max(0.5, float(str(v).strip()))
    except (TypeError, ValueError):
        pass
    try:
        v = headers.get("x-ratelimit-reset-requests")
        if v:  # e.g. "1s" / "12ms" (OpenAI style)
            s = str(v).strip()
            if s.endswith("ms"):
                return max(0.5, float(s[:-2]) / 1000.0)
            if s.endswith("s"):
                return max(0.5, float(s[:-1]))
    except (TypeError, ValueError):
        pass
    return None


def _truncate_messages(messages: list[dict], max_chars: int = 4000) -> list[dict]:
    """Hard-cap every message body so a single huge blob can't blow the limit."""

    def _tr(s: Any, cap: int) -> Any:
        if isinstance(s, str) and len(s) > cap:
            return s[: cap - 60] + f"\n[...truncated {len(s) - cap + 60} chars]"
        return s

    out = []
    for m in messages:
        mm = dict(m)
        if isinstance(mm.get("content"), str):
            mm["content"] = _tr(mm["content"], 8000 if mm.get("role") == "system" else max_chars)
        for tc in mm.get("tool_calls") or []:
            try:
                tc["function"]["arguments"] = _tr(tc["function"]["arguments"], max_chars)
            except (KeyError, TypeError):
                pass
        out.append(mm)
    return out


def compress_messages(messages: list[dict], keep_last: int = 6) -> list[dict]:
    """Fit a too-large conversation back into an API limit by dropping the
    middle of the history (system prompts + recent turns stay). Tool-call
    pairs are never split: the cut point only lands on a boundary that is NOT
    a tool result, so an assistant tool_calls message always keeps its
    matching tool replies."""
    if len(messages) <= keep_last + 1:
        return _truncate_messages(messages)
    cut = len(messages) - keep_last
    # never orphan a tool message from its assistant tool_calls parent
    while cut < len(messages) and str(messages[cut].get("role")) == "tool":
        cut += 1
    if cut <= 1:  # nothing safely droppable — just hard-truncate
        return _truncate_messages(messages)
    head = [m for m in messages[:cut] if m.get("role") == "system"]
    tail = messages[cut:]
    dropped = len(messages) - len(head) - len(tail)
    stub = {
        "role": "user",
        "content": (
            f"[{dropped} earlier messages were compacted to fit the API's request-size "
            "limit — the recent turns below are complete]"
        ),
    }
    return _truncate_messages(head + [stub] + tail)


def _dump_failed_request(provider: str, model: str, messages: list, error: BaseException) -> None:
    """When a call fails hard, save a debug dump of what we sent (roles, sizes,
    message heads) under ~/.nixie/cache/failed-calls/ so the raw payload can
    be inspected without re-sending it. Keeps only the 5 most recent."""
    try:
        from ..config import cache_dir

        out = cache_dir() / "failed-calls"
        out.mkdir(parents=True, exist_ok=True)
        payload = {
            "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
            "provider": provider,
            "model": model,
            "error": f"{type(error).__name__}: {str(error)[:500]}",
            "total_chars": sum(len(str(m.get("content") or "")) for m in messages),
            "messages": [
                {
                    "role": m.get("role"),
                    "chars": len(str(m.get("content") or "")),
                    "tool_calls": len(m.get("tool_calls") or []),
                    "head": str(m.get("content") or "")[:300],
                }
                for m in messages
            ],
        }
        f = out / f"failed-{int(time.time() * 1000)}.json"
        f.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
        old = sorted(out.glob("failed-*.json"))
        for p in old[:-5]:
            try:
                p.unlink()
            except OSError:
                pass
    except Exception:
        pass  # debug dumps must never break the retry path


@dataclass
class ChatResult:
    text: str = ""
    tool_calls: list = field(default_factory=list)  # [{id, name, arguments}]
    finish_reason: str = ""
    usage: dict = field(default_factory=dict)
    model: str = ""  # the model that actually answered (usage tracking)

    @property
    def assistant_msg(self) -> dict:
        msg: dict[str, Any] = {"role": "assistant", "content": self.text or ""}
        if self.tool_calls:
            msg["tool_calls"] = [
                {
                    "id": tc["id"],
                    "type": "function",
                    "function": {"name": tc["name"], "arguments": tc["arguments"]},
                }
                for tc in self.tool_calls
            ]
        return msg


class Provider:
    def __init__(
        self,
        name: str,
        label: str,
        base_url: str,
        api_key: str,
        models: list | None = None,
    ):
        self.name = name
        self.label = label
        self.base_url = base_url.rstrip("/")
        self.models = models or []
        self.is_local = _is_local_url(self.base_url)
        # local servers (Ollama / LM Studio / vLLM) don't need a key — but a
        # local URL embedded inside a remote host must not count as local.
        self.has_key = bool(api_key) or self.is_local
        self.client = AsyncOpenAI(
            base_url=self.base_url or None,
            api_key=api_key or "not-set",
            timeout=180.0,
            default_headers={"User-Agent": "nixie/0.1.0"},
        )

    # health cooldown — read by the agent's fallback-chain router
    @property
    def is_cooling_down(self) -> bool:
        return cooldown_remaining(self.name) > 0

    async def chat(
        self,
        messages: list,
        model: str | None = None,
        tools: list | None = None,
        temperature: float = 0.4,
        max_tokens: int = 2048,
    ) -> ChatResult:
        model = model or (self.models[0] if self.models else "gpt-4o-mini")
        msgs = messages
        attempt = 0
        while True:
            attempt += 1
            kwargs: dict[str, Any] = dict(
                model=model,
                messages=msgs,
                temperature=temperature,
                max_tokens=max_tokens,
            )
            if tools:
                kwargs["tools"] = tools
            try:
                res = await self.client.chat.completions.create(**kwargs)
            except RateLimitError as e:
                # 429 — honor the server's Retry-After when given, else back
                # off exponentially. After 3 strikes mark the provider hot
                # and raise so the fallback chain takes over.
                wait = _retry_after_seconds(e) or float(2 ** attempt)
                if attempt >= 3:
                    mark_provider_failure(self.name)
                    _dump_failed_request(self.name, model, msgs, e)
                    raise
                await asyncio.sleep(min(wait, 20.0))
                continue
            except BadRequestError as e:
                if _status_code(e) == 413 and attempt == 1:
                    # payload too large → compress the conversation and retry
                    # once with a smaller completion budget
                    msgs = compress_messages(msgs)
                    max_tokens = max(512, max_tokens // 2)
                    continue
                _dump_failed_request(self.name, model, msgs, e)
                raise
            except Exception as e:
                code = _status_code(e)
                if code and 500 <= code < 600 and attempt <= 2:
                    await asyncio.sleep(1.0 * attempt)  # transient server hiccup
                    continue
                _dump_failed_request(self.name, model, msgs, e)
                raise
            mark_provider_success(self.name)
            choice = res.choices[0]
            tcs = []
            if choice.message.tool_calls:
                for tc in choice.message.tool_calls:
                    tcs.append(
                        {
                            "id": tc.id,
                            "name": tc.function.name,
                            "arguments": tc.function.arguments or "{}",
                        }
                    )
            usage = {}
            if res.usage:
                usage = {
                    "prompt_tokens": res.usage.prompt_tokens or 0,
                    "completion_tokens": res.usage.completion_tokens or 0,
                    "total_tokens": getattr(res.usage, "total_tokens", 0) or 0,
                }
            return ChatResult(
                text=choice.message.content or "",
                tool_calls=tcs,
                finish_reason=choice.finish_reason or "",
                usage=usage,
                model=model,
            )

    async def vision(self, prompt: str, images: list[str], model: str | None = None, max_tokens: int = 1200) -> str:
        """images: list of base64-encoded JPEGs (no data: prefix)."""
        model = model or (self.models[0] if self.models else "gpt-4o-mini")
        content: list[dict] = [{"type": "text", "text": prompt}]
        for b64 in images:
            content.append(
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}
            )
        res = await self.client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": content}],
            max_tokens=max_tokens,
        )
        return res.choices[0].message.content or ""

    async def transcribe(self, path: str | Path, model: str = "whisper-large-v3-turbo") -> str:
        with open(path, "rb") as f:
            tr = await self.client.audio.transcriptions.create(model=model, file=f)
        return getattr(tr, "text", str(tr))

    async def list_models(self) -> list[str]:
        try:
            res = await self.client.models.list()
            return sorted([m.id for m in res.data])
        except Exception:
            return []

    async def ping(self) -> tuple[bool, str]:
        try:
            res = await self.client.models.list()
            return True, f"{len(res.data)} models"
        except Exception as e:
            return False, str(e)[:200]

    async def is_alive(self, timeout: float = 1.5) -> bool:
        """Cheap liveness check (for local servers like Ollama) — does the
        endpoint answer at all? Never trust this for auth, only for status."""
        if not self.base_url:
            return False
        import httpx

        url = self.base_url.replace("/v1", "").rstrip("/") + "/api/tags"
        try:
            async with httpx.AsyncClient(timeout=timeout) as c:
                r = await c.get(url)
                return r.status_code < 500
        except Exception:
            # fall back to the OpenAI models list (vLLM / LM Studio style)
            try:
                ok, _ = await self.ping()
                return ok
            except Exception:
                return False
