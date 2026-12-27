"""OpenAI-compatible provider client — the single LLM layer for all agents.

Works with Groq, OpenAI, OpenRouter, Together, Mistral, DeepSeek, Ollama,
LM Studio, vLLM ... anything that speaks the OpenAI chat-completions API.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from openai import AsyncOpenAI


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


@dataclass
class ChatResult:
    text: str = ""
    tool_calls: list = field(default_factory=list)  # [{id, name, arguments}]
    finish_reason: str = ""
    usage: dict = field(default_factory=dict)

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

    async def chat(
        self,
        messages: list,
        model: str | None = None,
        tools: list | None = None,
        temperature: float = 0.4,
        max_tokens: int = 2048,
    ) -> ChatResult:
        model = model or (self.models[0] if self.models else "gpt-4o-mini")
        kwargs: dict[str, Any] = dict(
            model=model,
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        if tools:
            kwargs["tools"] = tools
        res = await self.client.chat.completions.create(**kwargs)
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
                "prompt_tokens": res.usage.prompt_tokens,
                "completion_tokens": res.usage.completion_tokens,
            }
        return ChatResult(
            text=choice.message.content or "",
            tool_calls=tcs,
            finish_reason=choice.finish_reason or "",
            usage=usage,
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
