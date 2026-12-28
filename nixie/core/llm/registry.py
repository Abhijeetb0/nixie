"""Provider registry — plug in ANY API, any provider.

- Built-in templates live in config.BUILTIN_PROVIDERS.
- User-added (or overridden) providers live in ~/.nixie/providers.json (chmod
  600 — it stores plaintext keys).
- Keys can be literal strings or "env:VAR_NAME" references.
- Model lists are live-refreshable: fetching models from a provider caches
  them in ~/.nixie/cache/models.json so dropdowns and the manager's model
  tools stay useful even when the provider is offline.
- The API NEVER returns plaintext keys — only a masked preview
  ("gsk_…Xf3q" / "env:GROQ_API_KEY(set)").
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

from ..config import BUILTIN_PROVIDERS, PROVIDERS_PATH, cache_dir
from .provider import Provider


# ------------------------------------------------------------------ key helpers
def _resolve_key(cfg: dict) -> str:
    key = str(cfg.get("api_key", "") or "").strip()
    if key.startswith("env:"):
        key = os.environ.get(key[4:], "").strip()
    elif not key and cfg.get("key_env"):
        key = os.environ.get(cfg["key_env"], "").strip()
    return key


def _mask_key(key: str) -> str:
    """First 4 … last 4 — enough to recognize a key, never enough to use it."""
    if not key:
        return ""
    if len(key) <= 10:
        return "••••"
    return f"{key[:4]}…{key[-4:]}"


def _key_label(cfg: dict, resolved: str) -> str:
    """A safe-to-display hint about which key a provider uses."""
    key = str(cfg.get("api_key", "") or "").strip()
    if key.startswith("env:"):
        var = key[4:]
        return f"env:{var}({'set' if resolved else 'missing'})"
    if key:
        return _mask_key(key)
    env_name = str(cfg.get("key_env", "") or "").strip()
    if env_name:
        return f"env:{env_name}({'set' if resolved else 'missing'})"
    return "local"


# ------------------------------------------------------------------ model cache
def _models_cache_path() -> Path:
    return cache_dir() / "models.json"


def _load_models_cache() -> dict:
    try:
        data = json.loads(_models_cache_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_models_cache(data: dict) -> None:
    try:
        _models_cache_path().write_text(
            json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8"
        )
    except Exception:
        pass


def _secure_write(path: Path, text: str) -> None:
    """Write + chmod 600 — this file holds plaintext API keys."""
    path.write_text(text, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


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
        self._caps: dict[str, list] = {}
        self._key_info: dict[str, str] = {}
        self.reload()

    def reload(self) -> None:
        self._providers = {}
        self._caps = {}
        self._key_info = {}
        merged: dict[str, dict] = {}
        for name, cfg in BUILTIN_PROVIDERS.items():
            merged[name] = dict(cfg)
        for name, cfg in _user_providers().items():
            merged[name] = dict(cfg)
        cached = _load_models_cache()
        for name, cfg in merged.items():
            resolved = _resolve_key(cfg)
            models = [m for m in cfg.get("models", []) if isinstance(m, str)]
            for m in (cached.get(name) or {}).get("models", []):
                if m not in models:
                    models.append(m)
            self._providers[name] = Provider(
                name=name,
                label=cfg.get("label", name.title()),
                base_url=cfg.get("base_url", ""),
                api_key=resolved,
                models=models,
            )
            caps = cfg.get("capabilities")
            self._caps[name] = list(caps) if isinstance(caps, list) and caps else ["chat", "tools"]
            self._key_info[name] = _key_label(cfg, resolved)

    # ------------------------------------------------------------- lookups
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

    # ------------------------------------------------------- models + cache
    def merged_models(self, name: str) -> list[str]:
        """Template models + cached live models (what dropdowns should show)."""
        p = self._providers.get(name)
        return list(p.models) if p else []

    def cached_models(self, name: str) -> list[str]:
        """Only the models fetched live from the provider (cache file)."""
        return list((_load_models_cache().get(name) or {}).get("models", []))

    def models_cached_at(self, name: str) -> str:
        return str((_load_models_cache().get(name) or {}).get("fetched_at", ""))

    async def refresh_models(self, name: str) -> list[str]:
        """Fetch the live model list from the provider and cache it."""
        p = self._providers.get(name)
        if not p:
            return []
        models = await p.list_models()
        if models:
            cache = _load_models_cache()
            cache[name] = {"models": models, "fetched_at": time.strftime("%Y-%m-%d %H:%M")}
            _save_models_cache(cache)
            # upgrade the in-memory provider so routing hints see them
            known = set(p.models)
            p.models = list(p.models) + [m for m in models if m not in known]
        return list(p.models)

    # ------------------------------------------------------------- metadata
    def capabilities(self, name: str) -> list[str]:
        return list(self._caps.get(name) or ["chat", "tools"])

    def key_preview(self, name: str) -> str:
        return self._key_info.get(name, "")

    def _card(self, name: str, custom: bool) -> dict:
        p = self._providers[name]
        return {
            "name": name,
            "label": p.label,
            "base_url": p.base_url,
            "has_key": p.has_key,
            "is_local": p.is_local,
            "models": list(p.models),
            "custom": custom,
            "capabilities": self.capabilities(name),
            "key_preview": self.key_preview(name),
            "models_cached": len(self.cached_models(name)),
            "models_cached_at": self.models_cached_at(name),
        }

    def all(self) -> list[dict]:
        user_cfgs = _user_providers()
        return [self._card(name, name in user_cfgs) for name in self._providers]

    # ------------------------------------------------------------- mutate
    def add(self, name: str, label: str, base_url: str, api_key: str, models: list) -> dict:
        user = _user_providers()
        user[name] = {
            "label": label or name.title(),
            "base_url": base_url.rstrip("/"),
            "api_key": api_key,
            "models": models,
        }
        _secure_write(PROVIDERS_PATH, json.dumps(user, indent=2))
        self.reload()
        # NEVER return the Provider object or its __dict__ — that leaks the
        # live AsyncOpenAI client (with the plaintext api_key inside).
        if name in self._providers:
            return self._card(name, True)
        return {}

    def remove(self, name: str) -> bool:
        user = _user_providers()
        if name not in user:
            return False
        del user[name]
        _secure_write(PROVIDERS_PATH, json.dumps(user, indent=2))
        self.reload()
        return True
