"""System tools — laptop info (with live date/time), media downloads (yt-dlp)."""
from __future__ import annotations

import asyncio
import platform as pyplatform
from datetime import datetime

from . import tool


@tool(
    "system_info",
    "Get info about the user's laptop AND the current local date/time: OS, CPU, RAM, disk, battery, top processes, plus today's date, weekday, time and timezone.",
    {"type": "object", "properties": {}},
)
def system_info(ctx):
    import psutil

    # current local date/time — without this the agent literally could not
    # answer 'abhi kitna time hua hai'
    now = datetime.now().astimezone()
    tzname = now.tzname() or ""

    procs = []
    for p in sorted(
        psutil.process_iter(["pid", "name", "cpu_percent"]),
        key=lambda x: (x.info.get("cpu_percent") or 0),
        reverse=True,
    )[:8]:
        try:
            procs.append(
                {
                    "pid": p.info["pid"],
                    "name": (p.info["name"] or "")[:40],
                    "cpu": round(p.info["cpu_percent"] or 0, 1),
                }
            )
        except Exception:
            continue

    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("/")
    info = {
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M:%S"),
        "weekday": now.strftime("%A"),
        "iso_time": now.isoformat(timespec="seconds"),
        "timezone": f"{tzname} (UTC{now.strftime('%z')})",
        "os": f"{pyplatform.system()} {pyplatform.release()}",
        "hostname": pyplatform.node(),
        "cpu_cores": psutil.cpu_count(),
        "cpu_percent": psutil.cpu_percent(interval=0.3),
        "ram_total_gb": round(mem.total / 1e9, 1),
        "ram_used_percent": mem.percent,
        "disk_total_gb": round(disk.total / 1e9, 1),
        "disk_used_percent": round(100 - disk.free / disk.total * 100, 1),
        "python": pyplatform.python_version(),
        "top_processes": procs,
    }
    try:
        bat = psutil.sensors_battery()
        if bat:
            info["battery_percent"] = bat.percent
            info["plugged_in"] = bool(bat.power_plugged)
    except Exception:
        pass
    return {"ok": True, **info}


@tool(
    "system_download_media",
    "Download a video (e.g. a YouTube URL) to ~/Downloads/nixie using yt-dlp. audio_only=true for MP3.",
    {
        "type": "object",
        "properties": {
            "url": {"type": "string"},
            "audio_only": {"type": "boolean", "description": "Download only audio as mp3 (default false)"},
        },
        "required": ["url"],
    },
)
async def system_download_media(ctx, url: str, audio_only: bool = False):
    try:
        import yt_dlp
    except ImportError:
        return {"ok": False, "error": "yt-dlp is not installed — run: pip install yt-dlp"}

    from pathlib import Path

    target = Path.home() / "Downloads" / "nixie"
    target.mkdir(parents=True, exist_ok=True)
    opts = {
        "outtmpl": str(target / "%(title).80s.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
    }
    if audio_only:
        opts["format"] = "bestaudio/best"
        opts["postprocessors"] = [
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}
        ]
    else:
        opts["format"] = "bv*[height<=1080]+ba/b"

    def _run():
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            return info.get("title", ""), info.get("duration", 0)

    try:
        title, duration = await asyncio.to_thread(_run)
    except Exception as e:
        return {"ok": False, "error": f"Download failed: {e}"}
    return {"ok": True, "title": title, "duration": duration, "folder": str(target)}
