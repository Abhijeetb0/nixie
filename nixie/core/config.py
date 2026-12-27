"""Nixie configuration: paths, settings, and built-in provider templates."""
from __future__ import annotations

import json
import os
from pathlib import Path

APP_NAME = "Nixie"
VERSION = "0.1.0"
DEFAULT_PORT = 8317

REPO_ROOT = Path(__file__).resolve().parents[2]


def nixie_home() -> Path:
    """All Nixie data lives here (DB, settings, cache, logs). Default: ~/.nixie"""
    home = os.environ.get("NIXIE_HOME")
    p = Path(home).expanduser() if home else Path.home() / ".nixie"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _sub(name: str) -> Path:
    p = nixie_home() / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def data_dir() -> Path:
    return _sub("data")


def cache_dir() -> Path:
    return _sub("cache")


def logs_dir() -> Path:
    return _sub("logs")


def workspace_dir() -> Path:
    """Coder agent's default workspace for writing/running code."""
    return _sub("workspace")


def outputs_dir() -> Path:
    """Charts, scraped data and other agent outputs."""
    return _sub("outputs")


DB_PATH = data_dir() / "nixie.db"
SETTINGS_PATH = nixie_home() / "settings.json"
PROVIDERS_PATH = nixie_home() / "providers.json"
CUSTOM_AGENTS_PATH = nixie_home() / "agents.json"

# ------------------------------------------------------------------ .env
def _parse_env_lines(text: str) -> dict:
    """Tiny KEY=VALUE parser (the fallback when python-dotenv is missing).
    Handles comments, quotes and export prefixes."""
    out: dict = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:]
        if "=" not in line:
            continue
        k, _, v = line.partition("=")
        k = k.strip()
        v = v.strip().strip("'\"")
        if k:
            out[k] = v
    return out


def _load_env_file(path: Path) -> None:
    """Load keys from a .env file. Empty values are ignored so a stray
    .env can never blank out a real key from another file. Works with OR
    without python-dotenv (no silent ImportError swallow — the manual
    parser is the fallback)."""
    values: dict = {}
    if path.is_file():
        try:
            text = path.read_text(encoding="utf-8")
        except Exception:
            text = ""
        try:
            from dotenv import dotenv_values

            values = {k: v for k, v in dotenv_values(path).items()}
        except Exception:
            values = _parse_env_lines(text)
    for k, v in values.items():
        if v is None:
            continue
        v = str(v).strip()
        if v and not os.environ.get(k, "").strip():
            os.environ[k] = v


for _candidate in (Path.cwd() / ".env", REPO_ROOT / ".env"):
    if _candidate.is_file():
        _load_env_file(_candidate)


def env(key: str, default: str = "") -> str:
    return os.environ.get(key, default).strip()


# ------------------------------------------------------------------ providers
# Any OpenAI-compatible API works. Add more via the dashboard (Providers tab),
# or by editing ~/.nixie/providers.json. api_key may be a literal key or
# "env:SOME_VAR" to reference an environment variable.
BUILTIN_PROVIDERS: dict[str, dict] = {
    "groq": {
        "label": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "key_env": "GROQ_API_KEY",
        "models": [
            "llama-3.3-70b-versatile",
            "llama-3.1-8b-instant",
            "openai/gpt-oss-120b",
            "openai/gpt-oss-20b",
        ],
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "key_env": "OPENAI_API_KEY",
        "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"],
    },
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "key_env": "OPENROUTER_API_KEY",
        "models": [
            "meta-llama/llama-3.3-70b-instruct",
            "anthropic/claude-3.5-haiku",
            "google/gemini-flash-1.5",
        ],
    },
    "together": {
        "label": "Together AI",
        "base_url": "https://api.together.xyz/v1",
        "key_env": "TOGETHER_API_KEY",
        "models": ["meta-llama/Llama-3.3-70B-Instruct-Turbo"],
    },
    "mistral": {
        "label": "Mistral",
        "base_url": "https://api.mistral.ai/v1",
        "key_env": "MISTRAL_API_KEY",
        "models": ["mistral-large-latest", "mistral-small-latest"],
    },
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "key_env": "DEEPSEEK_API_KEY",
        "models": ["deepseek-chat"],
    },
    "ollama": {
        "label": "Ollama (local)",
        "base_url": "http://localhost:11434/v1",
        "key_env": "",
        "models": ["llama3.2", "qwen2.5:7b"],
    },
}


# ------------------------------------------------------------------ settings
DEFAULT_SETTINGS: dict = {
    "default_provider": "groq",
    "bindings": {
        "manager": {"provider": "groq", "model": "llama-3.3-70b-versatile"},
        "coder": {"provider": "groq", "model": "llama-3.3-70b-versatile"},
        "writer": {"provider": "groq", "model": "llama-3.3-70b-versatile"},
        "scraper": {"provider": "groq", "model": "llama-3.1-8b-instant"},
        "researcher": {"provider": "groq", "model": "llama-3.3-70b-versatile"},
        "analyst": {"provider": "groq", "model": "llama-3.3-70b-versatile"},
        "translator": {"provider": "groq", "model": "llama-3.3-70b-versatile"},
    },
    "vision_binding": {"provider": "groq", "model": "meta-llama/llama-4-scout-17b-16e-instruct"},
    "stt_binding": {"provider": "groq", "model": "whisper-large-v3-turbo"},
    "reflection_binding": {"provider": "groq", "model": "llama-3.1-8b-instant"},
    "tts": {"engine": "edge", "voice": "en-IN-NeerjaNeural", "enabled": True},
    "shell_mode": "full_auto",  # full_auto | smart_gate | always_ask
    "auto_reflect": True,  # learn a little after every task
    "browser_headless": True,
    "screen_monitor": 1,
    "language": "en",  # dashboard language: en | hi
}


def load_settings() -> dict:
    s = json.loads(json.dumps(DEFAULT_SETTINGS))
    if SETTINGS_PATH.is_file():
        try:
            user = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            for k, v in user.items():
                if k == "bindings" and isinstance(v, dict) and isinstance(s.get("bindings"), dict):
                    s["bindings"].update(v)
                elif k == "tts" and isinstance(v, dict):
                    s["tts"].update(v)
                else:
                    s[k] = v
        except Exception:
            pass
    return s


def save_settings(new: dict) -> dict:
    current = load_settings()
    for k, v in new.items():
        if k == "bindings" and isinstance(v, dict) and isinstance(current.get("bindings"), dict):
            current["bindings"].update(v)
        elif k == "tts" and isinstance(v, dict):
            current["tts"].update(v)
        else:
            current[k] = v
    SETTINGS_PATH.write_text(
        json.dumps(current, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return current
