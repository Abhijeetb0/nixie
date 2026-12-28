"""Nixie CLI — `nixie start | app | chat | voice | doctor | agents | config`."""
from __future__ import annotations

import argparse
import asyncio
import re
import sys
import uuid

from . import VERSION
from .core.config import DEFAULT_PORT, cache_dir, load_settings


def _print_header(url: str, app_mode: bool = False):
    mode = "desktop app" if app_mode else "dashboard"
    print(
        f"\n  ✨ Nixie v{VERSION} — {mode}: {url}  (Ctrl+C to stop)\n"
        f"  💬 terminal chat: nixie chat   |   health: nixie doctor\n"
    )


def _cmd_start(args):
    import threading
    import webbrowser

    import uvicorn

    from .server.app import create_app, get_or_create_token

    app = create_app()
    host = args.host
    port = args.port
    url = f"http://{'127.0.0.1' if host in ('0.0.0.0', '') else host}:{port}"
    if not args.no_browser:
        threading.Timer(1.4, lambda: webbrowser.open(url)).start()
    _print_header(url)
    if host not in ("127.0.0.1", "localhost"):
        token = get_or_create_token()
        print(f"  🔑 remote access ON — share this link: {url}/?token={token}\n")
    try:
        uvicorn.run(app, host=host, port=port, log_level="warning")
    except KeyboardInterrupt:
        print("\nbye bye~ 👋")


LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")  # the only origins allowed to use the mic


def _uri_host(uri: str) -> str:
    """Host of a URI ('http://127.0.0.1:8317/chat' → '127.0.0.1')."""
    return (uri or "").lower().split("//", 1)[-1].split("/", 1)[0].split(":")[0]


def _gtk_media_permission_hook():
    """Linux desktop app: enable WebKit2 media-stream + handle the
    permission-request signal so the mic works inside pywebview/WebKit2GTK.

    pywebview's GTK backend never touches these settings, so getUserMedia()
    always died with NotAllowedError and voice could never work in the app.
    We walk the GTK widget tree after the window exists, enable media on
    every WebKit2.WebView and allow mic requests ONLY for the local Nixie
    origin (127.0.0.1/localhost) — remote origins are denied. Non-GTK
    platforms (macOS/Windows) simply skip this hook.

    CRITICAL: every namespace is pinned BEFORE `from gi.repository import …`.
    The previous version imported Gtk unpinned, so on systems with GTK 4
    installed PyGI auto-loaded Gtk 4.0 here; when webview.start() later called
    gi.require_version('Gtk', '3.0') it crashed the whole app with:
        ValueError: Namespace Gtk is already loaded with version 4.0
        webview.errors.WebViewException: You must have either QT or GTK …
    Pinning first makes this hook and pywebview agree on GTK 3 + WebKit2
    (4.1 preferred, 4.0 as fallback — same order pywebview itself tries)."""
    try:
        import gi

        gi.require_version("Gtk", "3.0")  # must match pywebview's GTK backend
        gi.require_version("GLib", "2.0")
        try:
            gi.require_version("WebKit2", "4.1")
        except Exception:
            gi.require_version("WebKit2", "4.0")
        from gi.repository import GLib, Gtk, WebKit2
    except Exception:
        return  # not Linux/GTK3 — nothing to do

    def _allow_local_mic(webview, req):
        # ONLY user-media (mic/camera) requests from the local Nixie origin
        # are allowed. Geolocation, notifications, clipboard etc. from any
        # origin — and media requests from remote origins — are denied.
        # (Guarded getattr: older WebKit2 bindings may lack the class.)
        MediaReq = getattr(WebKit2, "UserMediaPermissionRequest", None)
        if MediaReq is None or not isinstance(req, MediaReq):
            try:
                req.deny()
            except Exception:
                pass
            return True
        try:
            if _uri_host(webview.get_uri() or "") in LOCAL_HOSTS:
                req.allow()
            else:
                req.deny()
        except Exception:
            req.deny()
        return True

    def _find_webviews(widget, found):
        if isinstance(widget, WebKit2.WebView):
            found.append(widget)
        for child in (widget.get_children() if hasattr(widget, "get_children") else []):
            _find_webviews(child, found)
        return found

    def _hook():
        try:
            for win in Gtk.Window.list_toplevels():
                for wv in _find_webviews(win, []):
                    try:
                        st = wv.get_settings()
                        st.set_enable_media_stream(True)
                        st.set_enable_webaudio(True)
                        st.set_media_playback_requires_user_gesture(False)
                    except Exception:
                        pass
                    try:
                        wv.connect("permission-request", _allow_local_mic)
                    except Exception:
                        pass
            return False  # one-shot once found
        except Exception:
            return True  # window not up yet — try again on the next tick

    # poll every 250ms for up to ~20s until the window + webview exist
    ticks = {"n": 0}

    def _poll():
        ticks["n"] += 1
        return _hook() if ticks["n"] <= 80 else False

    try:
        GLib.timeout_add(250, _poll)
    except Exception:
        pass


def _pywebview_start_kwargs(icon) -> dict:
    """The exact kwargs for webview.start() — separate so tests can check
    them without launching a GUI.

    private_mode=False + storage_path: WebKit2GTK 2.52 defaults pywebview to
    private_mode=True, which REMOVES localStorage entirely — the dashboard
    then dies with 'Can't find variable: localStorage' before it renders.
    With these two flags the profile persists in ~/.nixie/webview."""
    from .core.config import nixie_home

    kwargs = {
        "private_mode": False,
        "storage_path": str(nixie_home() / "webview"),
    }
    if icon:
        kwargs["icon"] = icon
    return kwargs


def _app_icon():
    """Best icon for this platform, or None when it hasn't been generated yet
    (install.sh / make_icons.py create them on first install — a fresh clone
    or a pip install may not have them, and that must not crash startup)."""
    from pathlib import Path

    icons_dir = Path(__file__).parent / "assets" / "icons"
    candidates = (("nixie-icon.ico", sys.platform == "win32"), ("nixie-icon.png", True))
    for name, wanted in candidates:
        if not wanted:  # .ico only helps on Windows
            continue
        p = icons_dir / name
        try:
            if p.is_file() and p.stat().st_size > 0:
                return str(p)
        except OSError:
            continue
    return None


def _cmd_app(args):
    """Launch Nixie as a desktop app window (pywebview). Falls back to the
    browser if pywebview isn't installed."""
    import threading
    import time

    import uvicorn

    from .server.app import create_app

    app = create_app()
    host, port = "127.0.0.1", args.port
    url = f"http://{host}:{port}"
    config = uvicorn.Config(app, host=host, port=port, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    _print_header(url, app_mode=True)

    try:
        import webview  # pywebview

        icon = _app_icon()

        webview.create_window(
            f"Nixie — Agent OS (v{VERSION})",
            url,
            width=1440,
            height=900,
            min_size=(980, 640),
            background_color="#070b12",
        )
        _gtk_media_permission_hook()  # mic + localStorage need this on Linux
        webview.start(**_pywebview_start_kwargs(icon))  # blocks until closed
        server.should_exit = True
        print("\napp band ho gaya — bye bye~ 👋")
    except ImportError:
        print("  ℹ️  pywebview nahi mila — browser me khol raha hun.")
        print("     Desktop app ke liye: pip install pywebview")
        import webbrowser

        webbrowser.open(url)
        try:
            while thread.is_alive():
                thread.join(3600)
        except KeyboardInterrupt:
            pass
    except KeyboardInterrupt:
        server.should_exit = True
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


def _voice_device(raw):
    """--device accepts a sounddevice index or an arecord device string."""
    if raw is None or raw == "":
        return None
    try:
        return int(raw)
    except ValueError:
        return raw


_WAKE_RE = re.compile(r"\b(?:hey|hello|hi|aye|oye)?\s*nixie\b", re.I)
_SLEEP_RE = re.compile(r"\b(?:so\s+jao|sleep|stop\s+listening|band\s+karo|bas)\b", re.I)


def _cmd_voice(args):
    """Phase 4: `nixie voice` — terminal voice mode.

    Enter = start recording, Enter again = stop → Whisper STT → the crew →
    the reply is spoken back through the first available player (ffplay /
    mpv / paplay / aplay). --wake goes hands-free: a universal energy-VAD +
    Whisper loop that only reacts to utterances containing the wake word —
    works even where the browser has no SpeechRecognition."""
    from .core.runtime import Runtime
    from .core.voice import NativeRecorder, VoiceError, WakeDetector, _write_wav, iter_frames, play_file

    rt = Runtime()
    key = args.agent or "manager"
    device = _voice_device(getattr(args, "device", None))
    tts_on = not args.no_tts

    async def speak_reply(text: str):
        if not tts_on or not text:
            return
        try:
            from .tools.media import speak_text

            audio = await speak_text(text, rt.settings)
            if not play_file(audio):
                print("  ⚠️ no audio player found (install ffmpeg/mpv for spoken replies)")
        except Exception as e:
            print(f"  ⚠️ TTS: {e}")

    async def handle(text: str):
        print("  🧚 nixie thinking…")
        result = await rt.orchestrator.handle(text, agent_key=key)
        reply = result.get("reply", "") or "(no reply)"
        print(f"\n  🧚 nixie > {reply}\n")
        await speak_reply(reply)

    async def transcribe(path) -> str:
        from .tools.media import transcribe_file

        try:
            return (await transcribe_file(path, rt.settings, rt.providers)).strip()
        finally:
            path.unlink(missing_ok=True)

    if args.wake:
        print("🎤 wake mode — 'Hey Nixie …' bolo (Ctrl+C = exit)")

        async def wake_run():
            det = WakeDetector()
            t_ms, buf, started = 0.0, [], False
            armed = False  # True after the wake word — next utterance IS the command
            for _frame, rms in iter_frames(device):
                t_ms += 100.0
                ev = det.feed(rms, t_ms)
                if ev == "start":
                    started, buf = True, []
                    print("  🎙 listening…")
                if started:
                    buf.append(_frame)
                if ev != "stop" or not buf:
                    continue
                path = cache_dir() / f"voice-{uuid.uuid4().hex[:8]}.wav"
                _write_wav(path, b"".join(buf))
                started, buf = False, []
                text = await transcribe(path)
                if not text:
                    continue
                print(f"  🗣 {text}")
                if _SLEEP_RE.search(text):
                    armed = False
                    print("  😴 (sleep word — wapas 'Hey Nixie' bolo)")
                    continue
                if armed:
                    armed = False
                    await handle(text)
                    continue
                m = _WAKE_RE.search(text)
                if not m:
                    continue  # chatter that isn't for Nixie
                cmd = text[m.end():].strip(" .,!?—-")
                if cmd:
                    await handle(cmd)
                else:
                    armed = True
                    print("  🎤 haan bolo…")

        try:
            asyncio.run(wake_run())
        except (KeyboardInterrupt, EOFError):
            print("\nbye~ 👋")
        except VoiceError as e:
            print(f"\n❌ {e}")
        return

    # push-to-talk mode: Enter = record, Enter = stop
    print(f"🎤 voice mode — Enter = record, Enter = stop • agent: {key} • type 'exit' + Enter to quit")
    while True:
        try:
            line = input("\n⏎ Enter to talk (ya 'exit') > ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nbye~ 👋")
            return
        if line.lower() == "exit":
            print("bye~ 👋")
            return
        rec = NativeRecorder(device)
        try:
            rec.start()
        except VoiceError as e:
            print(f"  ❌ {e}")
            return
        print("  🔴 recording… Enter = stop")
        try:
            input()
        except (EOFError, KeyboardInterrupt):
            pass
        try:
            res = rec.stop()
        except VoiceError as e:
            print(f"  ⚠️ {e}")
            continue
        print(f"  🎙 {res['duration_s']}s — transcribing…")
        text = asyncio.run(transcribe(rec.path))
        if not text:
            print("  (kuch samajh nahi aaya — phir se bolo)")
            continue
        print(f"  🗣 {text}")
        asyncio.run(handle(text))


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
        ("multipart", "pip install python-multipart"),  # FastAPI Form/UploadFile needs it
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
        ("webview", "pip install pywebview (optional, desktop app)"),
    ]
    for name, hint in mods:
        if name == "multipart":
            try:
                import python_multipart  # noqa: F401

                check("python-multipart", True)
            except ImportError:
                # fastapi re-exports it; try the way fastapi actually uses it
                try:
                    from multipart.multipart import parse_options_header  # noqa: F401

                    check("python-multipart", True)
                except ImportError:
                    check("python-multipart", False, hint)
            continue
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

    # server import (catches missing deps like python-multipart)
    try:
        from .server.app import create_app  # noqa: F401

        check("server imports", True)
    except Exception as e:
        check("server imports", False, f"{type(e).__name__}: {e}")

    print(f"  💾 data dir: {nixie_home()}")
    # database writability — actually WRITE, then clean up
    try:
        Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
        from .core.memory.store import Store

        probe = Store(DB_PATH)
        probe.conn.execute("SELECT 1")
        probe.close()
        check("database writable", True)
    except Exception as e:
        check("database writable", False, str(e)[:80])
    print("\n  " + ("🎉 All good! Run: nixie app  (ya: nixie start)" if ok_all else "⚠️  kuch cheezein missing hain — upar ke hints follow karo"))
    sys.exit(0 if ok_all else 1)


def _cmd_agents(args):
    from .agents.registry import AgentRegistry
    from .core.config import DB_PATH
    from .core.memory.store import Store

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
    print(f"  shell mode: {s['shell_mode']}}  |  auto-learn: {s['auto_reflect']}  |  tts: {s['tts']['voice']}")
    print(f"  config files: ~/.nixie/settings.json, ~/.nixie/providers.json, .env")


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="nixie",
        description="🧚 Nixie — a cute multi-agent OS for your laptop",
    )
    parser.add_argument("--version", action="version", version=f"nixie {VERSION}")
    sub = parser.add_subparsers(dest="cmd")

    p_start = sub.add_parser("start", help="launch the dashboard server (browser)")
    p_start.add_argument("--host", default="127.0.0.1")
    p_start.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_start.add_argument("--no-browser", action="store_true")
    p_start.set_defaults(func=_cmd_start)

    p_app = sub.add_parser("app", help="launch Nixie as a desktop app window")
    p_app.add_argument("--port", type=int, default=DEFAULT_PORT)
    p_app.set_defaults(func=_cmd_app)

    p_chat = sub.add_parser("chat", help="terminal chat with the crew")
    p_chat.add_argument("--agent", default="manager")
    p_chat.set_defaults(func=_cmd_chat)

    p_voice = sub.add_parser("voice", help="terminal VOICE chat (Enter = talk)")
    p_voice.add_argument("--agent", default="manager")
    p_voice.add_argument("--wake", action="store_true", help="hands-free: VAD + Whisper wake loop ('Hey Nixie …')")
    p_voice.add_argument("--device", default=None, help="mic: sounddevice index or arecord device")
    p_voice.add_argument("--no-tts", dest="no_tts", action="store_true", help="print replies without speaking")
    p_voice.set_defaults(func=_cmd_voice)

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
