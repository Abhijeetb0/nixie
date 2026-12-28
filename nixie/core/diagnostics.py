"""One diagnostics engine behind `nixie doctor`, /api/diagnostics and the
Settings health panel.

Fast checks (no network, <1s):
  python, core deps, desktop stack (GTK3/WebKit2/pywebview), Playwright +
  chromium, screen capture, voice stack (TTS engines, ffmpeg, mic backend,
  players), STT binding, DB + cache writability, disk space, .desktop
  launcher, and the last errors from logs_dir()/nixie.log.

Deep checks (network, ~5-15s):
  live ping of every provider with a key (latency included) and a real
  Chromium launch probe.

self_repair() fixes what CAN be fixed without a package manager — zombie
tasks, stale cache files, dead models in settings.json, a missing .desktop
launcher. It is approval-gated: the HTTP layer only runs repairs when the
request explicitly says approve=true (the dashboard shows a confirm modal
first), and every run is announced on the event bus.
"""
from __future__ import annotations

import asyncio
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path

from .config import DB_PATH, cache_dir, load_settings, logs_dir, nixie_home, save_settings

# minimum free disk space we want under ~/.nixie (bytes)
MIN_FREE_DISK = 500 * 1024 * 1024


def _check(name: str, label: str, ok: bool, detail: str = "", *, optional: bool = False, fix: str | None = None) -> dict:
    return {"name": name, "label": label, "ok": bool(ok), "detail": detail,
            "optional": optional, "fix": fix}


# ------------------------------------------------------------------ fast checks
def _check_python() -> dict:
    v = sys.version_info
    ok = (v.major, v.minor) >= (3, 10)
    return _check("python", f"Python {v.major}.{v.minor}.{v.micro}", ok,
                  "3.10+ needed" if not ok else platform.system().lower(), fix=None)


_CORE_MODULES = [
    # (import name, label, install hint, optional)
    ("fastapi", "fastapi", "pip install fastapi", False),
    ("uvicorn", "uvicorn", "pip install uvicorn", False),
    ("openai", "openai", "pip install openai", False),
    ("httpx", "httpx", "pip install httpx", False),
    ("python_multipart", "python-multipart", "pip install python-multipart", False),
    ("bs4", "beautifulsoup4", "pip install beautifulsoup4 lxml markdownify", False),
    ("PIL", "Pillow", "pip install Pillow", False),
    ("cv2", "opencv (headless)", "pip install opencv-python-headless", False),
    ("psutil", "psutil", "pip install psutil", False),
    ("edge_tts", "edge-tts (cloud TTS)", "pip install edge-tts", False),
    ("rich", "rich (pretty CLI)", "pip install rich", True),
    ("ddgs", "ddgs (web search)", "pip install ddgs", True),
    ("yt_dlp", "yt-dlp (downloads)", "pip install yt-dlp", True),
    ("pandas", "pandas (analyst)", "pip install pandas", True),
    ("matplotlib", "matplotlib (analyst)", "pip install matplotlib", True),
]


def _check_deps() -> list[dict]:
    out = []
    for entry in _CORE_MODULES:
        mod, label, hint, optional = entry
        # python-multipart ships under two different import names depending
        # on the version — try both, exactly like the old doctor did
        candidates = (mod, "multipart.multipart") if mod == "python_multipart" else (mod,)
        err = None
        for cand in candidates:
            try:
                __import__(cand)
                err = None
                break
            except Exception as e:
                err = e
        if err is None:
            out.append(_check(f"dep:{mod}", label, True, "import ok", optional=optional))
        else:
            out.append(_check(f"dep:{mod}", label, False, f"{hint} ({type(err).__name__})", optional=optional))
    return out


def _check_desktop() -> list[dict]:
    checks = []
    try:
        import webview  # noqa: F401

        checks.append(_check("desktop:webview", "pywebview (desktop app)", True, "import ok"))
    except Exception as e:
        checks.append(_check("desktop:webview", "pywebview (desktop app)", False,
                             f"pip install pywebview ({type(e).__name__})", optional=True))
    if sys.platform.startswith("linux"):
        # the GTK hook pins Gtk 3.0 + WebKit2 BEFORE importing — verify both load
        try:
            import gi

            gi.require_version("Gtk", "3.0")
            try:
                gi.require_version("WebKit2", "4.1")
            except Exception:
                gi.require_version("WebKit2", "4.0")
            from gi.repository import WebKit2  # noqa: F401

            checks.append(_check("desktop:webkit", "GTK3 + WebKit2GTK", True, "mic + localStorage stack ready"))
        except Exception as e:
            checks.append(_check("desktop:webkit", "GTK3 + WebKit2GTK", False,
                                 f"sudo apt install gir1.2-webkit2-4.1 ({type(e).__name__})", optional=True))
    return checks


def _check_browser() -> list[dict]:
    checks = []
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            exe = p.chromium.executable_path
            checks.append(_check("browser:chromium", "Chromium (Playwright)",
                                 Path(exe).exists(), "playwright install chromium" if not Path(exe).exists() else str(exe)[:80]))
    except Exception as e:
        checks.append(_check("browser:playwright", "Playwright", False,
                             f"pip install playwright && playwright install chromium ({type(e).__name__})"))
    return checks


def _check_screen() -> dict:
    try:
        import mss  # noqa: F401
    except Exception as e:
        return _check("screen", "Screen capture", False, f"pip install mss ({type(e).__name__})")
    if sys.platform in ("win32", "darwin"):
        return _check("screen", "Screen capture", True, "capture + vision")
    has_display = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))
    return _check("screen", "Screen capture", has_display,
                  "capture + vision" if has_display else "needs a desktop session ($DISPLAY)")


def _check_voice() -> list[dict]:
    checks = []
    # cloud TTS module already covered by deps — here we care about an actual
    # SPEAKABLE engine: edge-tts (cloud) OR espeak-ng/piper (offline)
    engines = []
    try:
        import edge_tts  # noqa: F401

        engines.append("edge-tts (cloud)")
    except Exception:
        pass
    if shutil.which("espeak-ng"):
        engines.append("espeak-ng (offline)")
    tts_cfg = str((load_settings().get("tts") or {}).get("piper_cmd") or "")
    if tts_cfg and shutil.which(tts_cfg.split()[0]):
        engines.append("piper (offline)")
    checks.append(_check("voice:tts", "Text-to-speech engine", bool(engines),
                          " + ".join(engines) or "pip install edge-tts ya apt install espeak-ng"))
    # mic backend: sounddevice module or arecord binary (ffmpeg = last resort)
    try:
        import sounddevice  # noqa: F401

        mic = "sounddevice"
    except Exception:
        mic = "arecord" if shutil.which("arecord") else ("ffmpeg" if shutil.which("ffmpeg") else None)
    checks.append(_check("voice:mic", "Microphone backend", bool(mic),
                          mic or "pip install sounddevice / apt install alsa-utils"))
    # STT binding has a keyed provider?
    s = load_settings()
    b = s.get("stt_binding") or {}
    stt_ok = bool(b.get("provider"))  # the API layer reports key presence too
    checks.append(_check("voice:stt", "Speech-to-text (Whisper binding)", stt_ok,
                          f"{b.get('provider', '—')}/{b.get('model', '—')}" if stt_ok
                          else "Settings → Providers me key daalo (groq whisper)"))
    players = [p for p in ("ffplay", "mpv", "paplay", "aplay") if shutil.which(p)]
    checks.append(_check("voice:player", "Audio player (spoken replies)", bool(players),
                          players[0] if players else "sudo apt install ffmpeg (CLI voice ke liye)", optional=True))
    checks.append(_check("voice:ffmpeg", "ffmpeg (audio/video)", shutil.which("ffmpeg") is not None,
                          "audio/video processing" if shutil.which("ffmpeg") else
                          "sudo apt install ffmpeg — optional, par yt-dlp + media ke liye accha", optional=True))
    return checks


def _check_data() -> list[dict]:
    checks = []
    # DB actually writable (open + write probe on the real DB)
    try:
        Path(DB_PATH).parent.mkdir(parents=True, exist_ok=True)
        from .memory.store import Store

        probe = Store(DB_PATH)
        probe.conn.execute("SELECT 1")
        probe.close()
        checks.append(_check("data:db", "Database", True, str(DB_PATH)[:90]))
    except Exception as e:
        checks.append(_check("data:db", "Database", False, f"{type(e).__name__}: {e}"[:110],
                             fix="heal_tasks"))
    # cache dir writable
    try:
        c = cache_dir()
        probe = c / f".diag-{int(time.time())}"
        probe.write_bytes(b"ok")
        probe.unlink(missing_ok=True)
        checks.append(_check("data:cache", "Cache dir", True, str(c)[:90]))
    except Exception as e:
        checks.append(_check("data:cache", "Cache dir", False, f"{type(e).__name__}: {e}"[:110]))
    # disk space
    try:
        usage = shutil.disk_usage(nixie_home())
        free_mb = usage.free // (1024 * 1024)
        checks.append(_check("data:disk", "Free disk space", usage.free >= MIN_FREE_DISK,
                              f"{free_mb} MB free under {nixie_home()}"[:100]))
    except Exception as e:
        checks.append(_check("data:disk", "Free disk space", False, str(e)[:100]))
    return checks


def _check_launcher() -> dict | None:
    if not sys.platform.startswith("linux"):
        return None
    path = launcher_path()
    return _check("launcher", ".desktop launcher", path.is_file(),
                  str(path) if path.is_file() else "app menu me Nixie nahi hai",
                  optional=True, fix="install_launcher")


def launcher_path(home: Path | None = None) -> Path:
    base = home if home is not None else Path.home()
    return base / ".local" / "share" / "applications" / "nixie.desktop"


# ------------------------------------------------------------------ log errors
def recent_errors(limit: int = 10) -> list[str]:
    """Last `limit` ERROR lines from the Nixie log (newest last)."""
    log = logs_dir() / "nixie.log"
    if not log.is_file():
        return []
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    errs = [ln.strip() for ln in text.splitlines() if " ERROR " in ln]
    return errs[-limit:]


# ------------------------------------------------------------------ deep checks
def _ping_all(providers) -> list[dict]:
    """Live ping every provider with a key. Blocking (own event loop)."""
    checks = []
    try:
        listing = providers.all()
    except Exception as e:
        return [_check("deep:providers", "Live provider ping", False, f"{type(e).__name__}: {e}"[:110])]

    async def _ping_one(p):
        t0 = time.time()
        try:
            ok, detail = await p.ping()
            return ok, detail, int((time.time() - t0) * 1000)
        except Exception as e:
            return False, f"{type(e).__name__}: {e}"[:110], int((time.time() - t0) * 1000)

    for row in listing:
        if not row.get("has_key"):
            continue
        prov = providers.get(row["name"])
        if prov is None:
            continue
        try:
            ok, detail, ms = asyncio.run(_ping_one(prov))
        except RuntimeError:  # loop already running (shouldn't happen in to_thread)
            ok, detail, ms = False, "cannot ping inside a running loop", 0
        checks.append(_check(f"deep:ping:{row['name']}", f"Ping {row.get('label') or row['name']}",
                             ok, f"{detail} ({ms} ms)"))
    if not checks:
        checks.append(_check("deep:providers", "Live provider ping", False,
                             "koi keyed provider nahi mila (Settings → Providers)"))
    return checks


def _probe_chromium_launch() -> dict:
    """Deep: does Chromium actually LAUNCH (not just exist on disk)?"""
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            browser.close()
        return _check("deep:chromium", "Chromium launch probe", True, "launched + closed cleanly")
    except Exception as e:
        return _check("deep:chromium", "Chromium launch probe", False, str(e)[:110])


# ------------------------------------------------------------------ report
def run_diagnostics(deep: bool = False, providers=None) -> dict:
    """The full health report. Sync + blocking — call from a worker thread
    when you're inside an event loop (the API does this via to_thread)."""
    checks: list[dict] = [_check_python()]
    checks += _check_deps()
    checks += _check_desktop()
    checks += _check_browser()
    checks.append(_check_screen())
    checks += _check_voice()
    checks += _check_data()
    launcher = _check_launcher()
    if launcher:
        checks.append(launcher)
    if deep:
        checks += _ping_all(providers)
        checks.append(_probe_chromium_launch())
    ok = all(c["ok"] for c in checks if not c["optional"])
    return {
        "ok": ok,
        "deep": bool(deep),
        "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "checks": checks,
        "errors": recent_errors(10),
        "summary": {
            "total": len(checks),
            "failed": sum(1 for c in checks if not c["ok"]),
            "failed_required": sum(1 for c in checks if not c["ok"] and not c["optional"]),
        },
    }


# ------------------------------------------------------------------ self repair
def list_repairs() -> list[dict]:
    return [
        {"id": "heal_tasks", "label": "Interrupt zombie tasks",
         "description": "Crash ke baad 'running' atke tasks → interrupted (Requests tab saaf dikhega)"},
        {"id": "purge_cache", "label": "Purge old cache files",
         "description": "24h se purane tts/audio/voice/upload cache files delete"},
        {"id": "heal_settings", "label": "Heal settings.json",
         "description": "Dead Groq models → live models; missing keys → defaults"},
        {"id": "install_launcher", "label": "Install .desktop launcher",
         "description": "App menu me Nixie shortcut (Linux only)"},
    ]


def install_launcher(home: Path | None = None) -> tuple[bool, str]:
    path = launcher_path(home)
    icon = Path(__file__).resolve().parents[1] / "assets" / "icons" / "nixie-icon.png"
    icon_line = f"Icon={icon}\n" if icon.is_file() and icon.stat().st_size > 0 else ""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=Nixie\n"
        "Comment=Your cute multi-agent OS\n"
        "Exec=nixie app\n"
        "Terminal=false\n"
        "Categories=Utility;System;\n"
        + icon_line,
        encoding="utf-8",
    )
    return True, str(path)


def self_repair(actions: list[str] | None = None) -> dict:
    """Run the requested repairs (approval was granted upstream). Unknown
    actions are reported, never crash the run."""
    available = {r["id"] for r in list_repairs()}
    todo = [a for a in (actions or []) if a in available]
    skipped = [a for a in (actions or []) if a not in available]
    results: dict[str, dict] = {}

    if "heal_tasks" in todo:
        try:
            from .memory.store import Store

            store = Store(DB_PATH)
            healed = store.clear_stale_running()
            store.close()
            results["heal_tasks"] = {"ok": True, "detail": f"{healed} zombie task(s) → interrupted"}
        except Exception as e:
            results["heal_tasks"] = {"ok": False, "detail": f"{type(e).__name__}: {e}"[:110]}

    if "purge_cache" in todo:
        try:
            from ..tools.media import purge_cache

            # a REPAIR is explicit user-approved cleanup — drop the keep-last
            # cushion so old files actually go away (age window still applies)
            deleted = purge_cache(keep_last=0)
            results["purge_cache"] = {"ok": True, "detail": f"{deleted} cache file(s) deleted"}
        except Exception as e:
            results["purge_cache"] = {"ok": False, "detail": f"{type(e).__name__}: {e}"[:110]}

    if "heal_settings" in todo:
        try:
            save_settings(load_settings())  # load heals, save persists
            results["heal_settings"] = {"ok": True, "detail": "settings.json re-saved (models healed)"}
        except Exception as e:
            results["heal_settings"] = {"ok": False, "detail": f"{type(e).__name__}: {e}"[:110]}

    if "install_launcher" in todo:
        if sys.platform.startswith("linux"):
            try:
                ok, detail = install_launcher()
                results["install_launcher"] = {"ok": ok, "detail": detail}
            except Exception as e:
                results["install_launcher"] = {"ok": False, "detail": f"{type(e).__name__}: {e}"[:110]}
        else:
            results["install_launcher"] = {"ok": False, "detail": "Linux-only repair"}

    return {
        "ok": all(r.get("ok") for r in results.values()) if results else False,
        "ran": list(results.keys()),
        "skipped": skipped,
        "results": results,
    }
