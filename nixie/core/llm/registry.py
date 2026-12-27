"""Provider registry — plug in ANY API, any provider.

- Built-in templates live in config.BUILTIN_PROVIDERS.
- User-added (or overridden) providers live in ~/.nixie/providers.json.
- Keys can be literal strings or "env:VAR_NAME" references.
"""
from __future__ import annotations

import json
import os

from ..config import BUILTIN_PROVIDERS, PROVIDERS_PATH
from .provider import Provider


def _resolve_key(cfg: dict) -> str:
    key = str(cfg.get("api_key", "") or "").strip()
    if key.startswith("env:"):
        key = os.environ.get(key[4:], "").strip()
    elif not key and cfg.get("key_env"):
        key = os.environ.get(cfg["key_env"], "").strip()
    return key


def _user_providers() -> dict:
    if PROVIDERS_PATH.is_file():
        try:
            data = json.loads(PROVIDERS_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


class ProviderRegistry:
    def __init__(self):
        self._providers: dict[str, Provider] = {}
        self.reload()

    def reload(self) -> None:
        self._providers = {}
        merged: dict[str, dict] = {}
        for name, cfg in BUILTIN_PROVIDERS.items():
            merged[name] = dict(cfg)
        for name, cfg in _user_providers().items():
            merged[name] = dict(cfg)
        for name, cfg in merged.items():
            self._providers[name] = Provider(
                name=name,
                label=cfg.get("label", name.title()),
                base_url=cfg.get("base_url", ""),
                api_key=_resolve_key(cfg),
                models=cfg.get("models", []),
            )

    def get(self, name: str) -> Provider | None:
        return self._providers.get(name)

    def default(self) -> Provider | None:
        """First provider that actually has a key (or is local)."""
        for p in self._providers.values():
            if p.has_key:
                return p
        return None

    async def default_alive(self) -> Provider | None:
        """Like default(), but verifies local providers actually respond —
        so the dashboard never shows 'API ok' when Ollama isn't even running."""
        for p in self._providers.values():
            if not p.has_key:
                continue
            if p.is_local:
                if await p.is_alive():
                    return p
            else:
                return p
        return None

    def all(self) -> list[dict]:
        user_cfgs = _user_providers()
        out = []
        for name, p in self._providers.items():
            out.append(
                {
                    "name": name,
                    "label": p.label,
                    "base_url": p.base_url,
                    "has_key": p.has_key,
                    "is_local": p.is_local,
                    "models": p.models,
                    "custom": name in user_cfgs,
                }
            )
        return out

    def add(self, name: str, label: str, base_url: str, api_key: str, models: list) -> dict:
        user = _user_providers()
        user[name] = {
            "label": label or name.title(),
            "base_url": base_url.rstrip("/"),
            "api_key": api_key,
            "models": models,
        }
        PROVIDERS_PATH.write_text(json.dumps(user, indent=2), encoding="utf-8")
        self.reload()
        # NEVER return the Provider object or its __dict__ — that leaks the
        # live AsyncOpenAI client (with the plaintext api_key inside).
        if name in self._providers:
            return {
                "name": name,
                "label": self._providers[name].label,
                "base_url": self._providers[name].base_url,
                "has_key": self._providers[name].has_key,
                "is_local": self._providers[name].is_local,
                "models": self._providers[name].models,
                "custom": True,
            }
        return {}

    def remove(self, name: str) -> bool:
        user = _user_providers()
        if name not in user:
            return False
        del user[name]
        PROVIDERS_PATH.write_text(json.dumps(user, indent=2), encoding="utf-8")
        self.reload()
        return True
