"""Nixie CLI — `nixie start | chat | doctor | agents | config`."""
from __future__ import annotations

import argparse
import asyncio
import os
import sys

from . import VERSION
from .core.config import DEFAULT_PORT, load_settings


def _cmd_start(args):
    import threading
    import time as _t
    import webbrowser

    import uvicorn

    from .server.app import create_app

    app = create_app()
    host = args.host
    port = args.port
    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '') else host}:{port}"
    if not args.no_browser:
        threading.Timer(1.4, lambda: webbrowser.open(url)).start()
    print(
        f"\n  ✨ Nixie v{VERSION} — dashboard: {url}  (Ctrl+C to stop)\n"
        f"  💬 terminal chat: nixie chat   |   health: nixie doctor\n"
    )
    try:
        uvicorn.run(app, host=host, port=port, log_level="warning")
    except KeyboardInterrupt:
        print("\nbye bye~ 👋")


def _cmd_chat(args):
    from .core.runtime import Runtime

    rt = Runtime()
    settings = load_settings()
    key = args.agent or "manager"

    try:
        from rich.console import Console
        from rich.markdown import Markdown
        from rich.panel import Panel

        console = Console()
        console.print(
            Panel.fit(
                f"[bold cyan]Nixie[/] v{VERSION} — terminal mode\n"
                f"agent: [bold]{key}[/] • model: {settings['bindings'].get(key, {}).get('model', 'default')}\n"
                "type 'exit' to quit • 'agent <key>' to switch",
                border_style="bright_cyan",
            )
        )
    except ImportError:
        console = None
        print(f"Nixie v{VERSION} — terminal mode (agent: {key}). type 'exit' to quit")

    async def loop():
        while True:
            try:
                user = input("\n🧑 you > ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nbye~ 👋")
                return
            if not user:
                continue
            if user == "exit":
                return
            if user.startswith("agent "):
                key = user.split(" ", 1)[1].strip()
                print(f"switched to: {key}")
                continue
            print("🧚 nixie thinking…")
            result = await rt.orchestrator.handle(user, agent_key=key)
            for tc in result.get("tool_calls", []):
                mark = "✅" if tc.get("ok") else "❌"
                line = f"   {mark} {tc.get('agent', '')}.{tc['tool']}"
                if console:
                    console.print(line, style="dim")
                else:
                    print(line)
            reply = result.get("reply", "")
            if console:
                console.print(Panel(Markdown(reply), title="nixie", border_style="bright_magenta"))
            else:
                print(f"\n🧚 nixie > {reply}\n")

    try:
        asyncio.run(loop())
    except KeyboardInterrupt:
        print("\nbye~ 👋")


def _cmd_doctor(args):
    from pathlib import Path

    from .core.config import DB_PATH, nixie_home

    ok_all = True

    def check(label, ok, hint=""):
        nonlocal ok_all
        mark = "✅" if ok else "❌"
        if not ok:
            ok_all = False
        print(f"  {mark} {label}" + (f"  — {hint}" if hint and not ok else ""))

    v = sys.version_info
    print(f"\n  🩺 Nixie doctor v{VERSION}\n")
    check(f"Python {v.major}.{v.minor}.{v.micro}", (v.major, v.minor) >= (3, 10), "3.10+ needed")

    mods = [
        ("fastapi", "pip install fastapi"),
        ("uvicorn", "pip install uvicorn"),
        ("openai", "pip install openai"),
        ("httpx", "pip install httpx"),
        ("bs4", "pip install beautifulsoup4 lxml markdownify"),
        ("playwright", "pip install playwright && playwright install chromium"),
        ("mss", "pip install mss"),
        ("PIL", "pip install Pillow"),
        ("cv2", "pip install opencv-python-headless"),
        ("edge_tts", "pip install edge-tts"),
        ("psutil", "pip install psutil"),
        ("ddgs", "pip install ddgs (optional, web search)"),
        ("yt_dlp", "pip install yt-dlp (optional, downloads)"),
        ("pandas", "pip install pandas (analyst agent)"),
        ("matplotlib", "pip install matplotlib (analyst agent)"),
    ]
    for name, hint in mods:
        try:
            __import__(name)
            check(name, True)
        except ImportError:
            optional = "optional" in hint
            if optional:
                print(f"  ⚠️  {name}  — {hint}")
            else:
                check(name, False, hint)

    # playwright browsers
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            exe = p.chromium.executable_path
            check("chromium browser", Path(exe).exists(), "run: playwright install chromium")
    except Exception:
        print("  ⚠️  chromium browser — playwright install chromium")

    # ffmpeg
    import shutil

    check("ffmpeg (audio/video)", shutil.which("ffmpeg") is not None, "sudo apt install ffmpeg / winget install ffmpeg")

    # keys
    keys = ["GROQ_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY", "TOGETHER_API_KEY", "MISTRAL_API_KEY", "DEEPSEEK_API_KEY"]
    from .core import config as _cfg

    have = [k for k in keys if _cfg.env(k)]
    if have:
        print(f"  ✅ API keys found: {', '.join(have)}")
    else:
        print("  ⚠️  no API keys — add GROQ_API_KEY to .env (free: console.groq.com/keys)")

    # live ping
    if _cfg.env("GROQ_API_KEY"):
        from .core.llm.registry import ProviderRegistry

        prov = ProviderRegistry().get("groq")
        print("  🔄 pinging Groq…", end="", flush=True)
        try:
            ok, detail = asyncio.run(prov.ping())
            print(f"\r  {'✅' if ok else '❌'} Groq API {'ok' if ok else detail[:60]}")
        except Exception as e:
            print(f"\r  ❌ Groq API: {e}"[:80])

    print(f"  💾 data dir: {nixie_home()}")
    check("database writable", Path(DB_PATH).parent.exists() or Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True) is None)
    print("\n  " + ("🎉 All good! Run: nixie start" if ok_all else "⚠️  kuch cheezein missing hain — upar ke hints follow karo"))
    sys.exit(0 if ok_all else 1)


def _cmd_agents(args):
    from .agents.registry import AgentRegistry
    from .core.memory.store import Store
    from .core.config import DB_PATH

    reg = AgentRegistry()
    store = Store(DB_PATH)
    stats = store.task_stats().get("by_agent", {})
    for a in reg.all():
        en = "on " if reg.enabled(a.key) else "off"
        print(f"  {a.emoji} {a.name:<18} [{en}] {a.role[:52]}  · {stats.get(a.key, 0)} tasks")


def _cmd_config(args):
    from .core.llm.registry import ProviderRegistry

    print(f"  Nixie v{VERSION} — config\n  providers:")
    for p in ProviderRegistry().all():
        key = "🔑 key ✓" if p["has_key"] else "— no key"
        print(f"    • {p['label']:<14} {p['base_url']:<40} {key}")
        for m in p["models"][:4]:
            print(f"        - {m}")
    s = load_settings()
    print(f"\n  default provider: {s['default_provider']}")
    print(f"  shell mode: {s['shell_mode']}  |  auto-learn: {s['auto_reflect']}  |  tts: {s['tts']['voice']}")
    print(f"  config files: ~/.nixie/settings.json, ~/.nixie/providers.json, .env")


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="nixie",
        description="🧚 Nixie — a cute multi-agent OS for your laptop",
    )
    parser.add_argument("--version", action="version", version=f"nixie {VERSION}")
    sub = parser.add_subparsers(dest="cmd")

    p_start = sub.add_parser("start", help="launch the dashboard server")
    p_start.add_argument("--host", default="127.0.0.1")
    p_start.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_start.add_argument("--no-browser", action="store_true")
    p_start.set_defaults(func=_cmd_start)

    p_chat = sub.add_parser("chat", help="terminal chat with the crew")
    p_chat.add_argument("--agent", default="manager")
    p_chat.set_defaults(func=_cmd_chat)

    p_doc = sub.add_parser("doctor", help="health check")
    p_doc.set_defaults(func=_cmd_doctor)

    p_ag = sub.add_parser("agents", help="list agents")
    p_ag.set_defaults(func=_cmd_agents)

    p_cfg = sub.add_parser("config", help="show config")
    p_cfg.set_defaults(func=_cmd_config)

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return
    args.func(args)


if __name__ == "__main__":
    main()
