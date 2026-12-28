"""Nixie configuration: paths, settings, and built-in provider templates."""
from __future__ import annotations

import json
import logging
import logging.handlers
import os
import re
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
# capabilities: what the provider's models are good at — chat | tools | vision
# | stt | reasoning | fast | large_context — used for routing hints in the UI
# and by the manager's model-control tools.
BUILTIN_PROVIDERS: dict[str, dict] = {
    "groq": {
        "label": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        "key_env": "GROQ_API_KEY",
        "models": [
            "qwen/qwen3.8-27b",       # chat + tools + vision — the daily driver
            "openai/gpt-oss-120b",    # chat + tools (no vision)
            "openai/gpt-oss-20b",     # careful: spends tokens on reasoning
        ],
        "capabilities": ["chat", "tools", "vision", "stt", "fast"],
    },
    "openai": {
        "label": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "key_env": "OPENAI_API_KEY",
        "models": ["gpt-4o-mini", "gpt-4o", "gpt-4.1-mini"],
        "capabilities": ["chat", "tools", "vision", "reasoning", "large_context"],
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
        "capabilities": ["chat", "tools", "vision", "large_context"],
    },
    "together": {
        "label": "Together AI",
        "base_url": "https://api.together.xyz/v1",
        "key_env": "TOGETHER_API_KEY",
        "models": ["meta-llama/Llama-3.3-70B-Instruct-Turbo"],
        "capabilities": ["chat", "tools"],
    },
    "mistral": {
        "label": "Mistral",
        "base_url": "https://api.mistral.ai/v1",
        "key_env": "MISTRAL_API_KEY",
        "models": ["mistral-large-latest", "mistral-small-latest"],
        "capabilities": ["chat", "tools", "vision"],
    },
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "key_env": "DEEPSEEK_API_KEY",
        "models": ["deepseek-chat"],
        "capabilities": ["chat", "tools", "reasoning"],
    },
    "ollama": {
        "label": "Ollama (local)",
        "base_url": "http://localhost:11434/v1",
        "key_env": "",
        "models": ["llama3.2", "qwen2.5:7b"],
        "capabilities": ["chat", "tools", "free"],
    },
}


DEAD_GROQ_MODELS: dict[str, str] = {
    # Models Groq removed/deprecated — every one of these returns HTTP 404
    # (verified live, Dec 2026). Bindings still pointing at them are swapped
    # to a verified live model on load so old settings.json files heal
    # themselves instead of failing every task.
    "llama-3.3-70b-versatile": "qwen/qwen3.8-27b",
    "llama-3.1-8b-instant": "qwen/qwen3.8-27b",
    "meta-llama/llama-4-scout-17b-16e-instruct": "qwen/qwen3.8-27b",
}


# ------------------------------------------------------------------ settings
DEFAULT_SETTINGS: dict = {
    "default_provider": "groq",
    "bindings": {
        # fallbacks: "provider/model-id" specs tried in order when the primary
        # fails (first "/" splits provider from model, so model ids containing
        # slashes like openai/gpt-oss-120b stay intact)
        "manager": {"provider": "groq", "model": "qwen/qwen3.8-27b", "fallbacks": ["groq/openai/gpt-oss-120b"]},
        # planner: fast, compact planning — no reasoning models (they burn
        # tokens on reasoning and sometimes return empty content)
        "planner": {"provider": "groq", "model": "qwen/qwen3.8-27b", "fallbacks": ["groq/openai/gpt-oss-120b"]},
        "coder": {"provider": "groq", "model": "qwen/qwen3.8-27b", "fallbacks": ["groq/openai/gpt-oss-120b"]},
        "writer": {"provider": "groq", "model": "qwen/qwen3.8-27b", "fallbacks": ["groq/openai/gpt-oss-120b"]},
        "scraper": {"provider": "groq", "model": "qwen/qwen3.8-27b", "fallbacks": ["groq/openai/gpt-oss-20b"]},
        "researcher": {"provider": "groq", "model": "qwen/qwen3.8-27b", "fallbacks": ["groq/openai/gpt-oss-120b"]},
        "analyst": {"provider": "groq", "model": "qwen/qwen3.8-27b", "fallbacks": ["groq/openai/gpt-oss-120b"]},
        "translator": {"provider": "groq", "model": "qwen/qwen3.8-27b", "fallbacks": ["groq/openai/gpt-oss-20b"]},
    },
    "vision_binding": {"provider": "groq", "model": "qwen/qwen3.8-27b", "fallbacks": ["groq/openai/gpt-oss-120b"]},
    "stt_binding": {"provider": "groq", "model": "whisper-large-v3-turbo"},
    "reflection_binding": {"provider": "groq", "model": "qwen/qwen3.8-27b", "fallbacks": ["groq/openai/gpt-oss-20b"]},
    "tts": {"engine": "edge", "voice": "en-IN-NeerjaNeural", "enabled": True,
            "input_device": None,   # null = system default mic (native fallback)
            "auto_send": True},     # voice input auto-sends after transcript
    "shell_mode": "full_auto",  # full_auto | smart_gate | always_ask
    "auto_reflect": True,  # learn a little after every task
    "browser_headless": True,
    "screen_monitor": 1,
    "language": "en",  # dashboard language: en | hi
    "max_task_tokens": 150_000,  # per-task token budget; 0 disables the check
    "routing_mode": "auto",  # auto | direct | planned — how the manager routes complex tasks
    # ── Phase 3.5: anti-loop guardrails & budget-aware handoff
    "tool_caps": {  # per-subtask / per-task call caps (agent loops stop burning tokens)
        "web_search": 4,          # per subtask
        "web_search_task": 8,     # across a whole planned task
        "web_scrape": 4,          # shared by web_scrape / _links / _tables
        "browser_navigate": 3,
        "delegate": 3,
    },
    "subtask_timeout_s": 45,   # wall-clock deadline per agent run (forced synthesis after)
    "task_timeout_s": 120,     # wall-clock deadline for the whole task tree
    "budget_handoff_threshold": 0.70,  # soft token threshold that triggers a model handoff (0 disables)
}


def _migrate_dead_models(s: dict) -> None:
    """Swap bindings that point at Groq models that 404 today. Only Groq
    bindings carrying a known-dead model are touched — a deliberate custom
    model id on any provider is always left alone."""
    for b in list((s.get("bindings") or {}).values()) + [
        s.get(k) for k in ("vision_binding", "stt_binding", "reflection_binding")
    ]:
        if not isinstance(b, dict):
            continue
        if b.get("provider", "groq") == "groq":
            repl = DEAD_GROQ_MODELS.get(str(b.get("model") or ""))
            if repl:
                b["model"] = repl
        # fallback specs like "groq/llama-3.3-70b-versatile" heal too
        if isinstance(b.get("fallbacks"), list):
            healed = []
            for spec in b["fallbacks"]:
                if not isinstance(spec, str):
                    continue
                prov, _, fmodel = spec.partition("/")
                if prov == "groq" and DEAD_GROQ_MODELS.get(fmodel):
                    spec = f"groq/{DEAD_GROQ_MODELS[fmodel]}"
                healed.append(spec)
            b["fallbacks"] = healed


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
    _migrate_dead_models(s)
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


# ------------------------------------------------------------------ logging
# Secret-shaped tokens that must never reach the log file.
_TOKEN_RE = re.compile(
    r"\b("
    r"gsk_[A-Za-z0-9_\-]{8,}"          # Groq
    r"|sk-[A-Za-z0-9_\-]{8,}"          # OpenAI-style
    r"|sk_[A-Za-z0-9]{8,}"             # Anthropic-style
    r"|gh[pousr]_[A-Za-z0-9]{10,}"     # GitHub
    r"|ntn_[A-Za-z0-9]{10,}"           # Notion
    r"|xox[baprs]-[A-Za-z0-9\-]{10,}"  # Slack
    r"|[0-9]{8,10}:[A-Za-z0-9_\-]{30,}"  # Telegram bot tokens
    r")\b"
)
_KEYVAL_RE = re.compile(
    r"(?i)\b((?:api[_-]?key|token|secret|password|authorization|bearer)"
    r"[\"']?\s*[:=]\s*[\"']?)([A-Za-z0-9_\-.~+/]{8,})"
)


def redact_secrets(text: str) -> str:
    """Mask anything that looks like an API key / bot token."""
    text = _TOKEN_RE.sub(lambda m: m.group(0)[:4] + "…REDACTED", text)
    return _KEYVAL_RE.sub(lambda m: m.group(1) + "…REDACTED", text)


class _RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
            clean = redact_secrets(msg)
            if clean != msg:
                record.msg, record.args = clean, None
        except Exception:
            pass
        return True


_LOGGERS: set[str] = set()


def get_logger(name: str = "nixie") -> logging.Logger:
    """Logger writing to logs_dir()/nixie.log (2 MB × 3, rotating), secrets
    redacted. Safe to call from anywhere; falls back to a no-op logger if
    the disk isn't writable."""
    logger = logging.getLogger(name)
    if name in _LOGGERS:
        return logger
    logger.setLevel(logging.INFO)
    try:
        handler = logging.handlers.RotatingFileHandler(
            logs_dir() / "nixie.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s", "%Y-%m-%d %H:%M:%S")
        )
        handler.addFilter(_RedactingFilter())
        logger.addHandler(handler)
        logger.propagate = False
    except Exception:
        pass  # logging must never take the app down
    _LOGGERS.add(name)
    return logger
