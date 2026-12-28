"""All REST routes for the Nixie dashboard.

Security model:
- The server is meant for localhost. A middleware (see server/app.py) rejects
  requests whose Host header isn't localhost (DNS-rebinding guard) unless a
  valid token is presented (X-Nixie-Token / ?token=).
- /api/fs/read and /api/fs/download additionally refuse to serve secret files
  (.env, SSH keys, *.pem, cloud credentials…) — the agents themselves still
  have full disk access; only the raw HTTP surface is bounded. The requested
  path is RESOLVED (../, ./, trailing slashes and symlinks normalized) BEFORE
  the secret check, so `/home/u/.env/` or `x/../.env` or a symlink that points
  at a secret cannot dodge the patterns.
"""
from __future__ import annotations

import asyncio
import json
import re
import sys
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response

from .. import VERSION
from ..core.config import cache_dir, load_settings, save_settings, outputs_dir
from ..core.integrations import (
    load_integrations,
    notion_status,
    save_integrations,
    set_integration,
    telegram_approve_chat,
    telegram_status,
)
from ..tools import TOOLS
from ..tools.media import analyze_image_file, analyze_video_file, has_ffmpeg, speak_text, transcribe_file

router = APIRouter()

MAX_UPLOAD = 60 * 1024 * 1024  # 60 MB

# Files the HTTP layer must never serve, even with a token. (Agents using the
# fs tools directly are a different story — that is the whole point of Nixie —
# but the raw HTTP API shouldn't leak credentials to anything that can make a
# request to it.)
_SENSITIVE_PATTERNS = [
    r"(^|/)\.env(\.|$)",
    r"(^|/)(id_rsa|id_ed25519|id_ecdsa|id_dsa)(\.|$)",
    r"\.pem$",
    r"\.key$",
    r"\.npmrc$",
    r"\.netrc$",
    r"\.git-credentials$",
    r"(^|/)\.aws[/\\]credentials$",
    r"(^|/)\.docker[/\\]config\.json$",
    r"(^|/)\.kube[/\\]config$",
    r"(^|/)\.nixie[/\\]providers\.json$",
    r"(^|/)\.nixie[/\\]integrations\.json$",
    r"(^|/)\.nixie[/\\]\.token$",
    r"credentials\.json$",
    r"service[-_]?account.*\.json$",
    # env vars hold API keys — /proc/self/environ must never be served
    r"(^|/)proc/(self|[0-9]+)/(environ|mem|maps)$",
    r"(^|/)proc/kcore$",
    r"(^|/)dev/(mem|kmem)$",
    # hostnames, users and key comments in .ssh are worth keeping off HTTP too
    r"(^|/)\.ssh/",
]


def _sensitive_path(path: str) -> bool:
    p = str(path).replace("\\", "/").lower()
    return any(re.search(pat, p) for pat in _SENSITIVE_PATTERNS)


def _safe_fs_path(path: str):
    """Normalize a user-supplied path for the fs HTTP endpoints.

    SECURITY: `Path()` and the OS silently normalize `/home/u/.env/`,
    `/home/u/./.env`, `/home/u/x/../.env` and symlinks — while the RAW string
    evades the secret-file regexes (the char after `.env` is `/`, not a dot or
    end-of-string). So we must resolve FIRST and re-check the resolved target:
    the normalized path, not the raw one, decides whether the file is secret.

    Returns the resolved Path, or raises HTTPException(403/400).
    """
    try:
        p = Path(path).expanduser().resolve(strict=False)
    except (OSError, RuntimeError, ValueError):
        raise HTTPException(400, "bad path")
    # check BOTH the raw spelling and the resolved target — belt and braces
    if _sensitive_path(str(p)) or _sensitive_path(str(path)):
        raise HTTPException(403, "refusing to serve secret files (.env, keys, tokens) over HTTP")
    return p


# cached TTS files are only ever served by this exact name shape
# (mp3 from edge-tts/ffmpeg, wav from the espeak-ng offline fallback)
_TTS_NAME_RE = re.compile(r"tts-\w+\.(?:mp3|wav)")


async def _read_capped(f: UploadFile, cap: int = MAX_UPLOAD) -> bytes:
    """Stream an upload in 1MB chunks and abort as soon as the cap is exceeded —
    never load an oversized file into RAM first."""
    chunks, total = [], 0
    while True:
        chunk = await f.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > cap:
            raise HTTPException(413, f"'{f.filename}' is larger than the {cap // (1024 * 1024)}MB cap")
        chunks.append(chunk)
    return b"".join(chunks)


def _rt(request: Request):
    return request.app.state.rt


# ------------------------------------------------------------------ health / overview
@router.get("/api/health")
async def health():
    return {"status": "ok", "version": VERSION}


def _tool_status(rt) -> list[dict]:
    status = []
    try:
        import playwright  # noqa: F401

        status.append({"name": "browser", "label": "Browser (Chromium)", "ok": True, "detail": "Playwright ready"})
    except Exception:
        status.append({"name": "browser", "label": "Browser (Chromium)", "ok": False, "detail": "playwright missing"})
    try:
        import mss  # noqa: F401
        import os

        if sys.platform in ("win32", "darwin"):
            screen_ok, detail = True, "capture + vision"
        else:
            screen_ok = bool(os.environ.get("DISPLAY"))
            detail = "capture + vision" if screen_ok else "needs a display session ($DISPLAY)"
        status.append({"name": "screen", "label": "Screen", "ok": screen_ok, "detail": detail})
    except Exception:
        status.append({"name": "screen", "label": "Screen", "ok": False, "detail": "mss missing"})
    status.append({"name": "ffmpeg", "label": "ffmpeg", "ok": has_ffmpeg(), "detail": "audio/video processing" if has_ffmpeg() else "optional — install for video audio"})
    try:
        import yt_dlp  # noqa: F401

        status.append({"name": "ytdlp", "label": "yt-dlp", "ok": True, "detail": "media downloads"})
    except Exception:
        status.append({"name": "ytdlp", "label": "yt-dlp", "ok": False, "detail": "optional"})
    try:
        import ddgs  # noqa: F401

        status.append({"name": "search", "label": "Web search", "ok": True, "detail": "DuckDuckGo"})
    except Exception:
        status.append({"name": "search", "label": "Web search", "ok": False, "detail": "ddgs missing"})
    try:
        import edge_tts  # noqa: F401

        status.append({"name": "tts", "label": "Voice (TTS)", "ok": True, "detail": "edge-tts"})
    except Exception:
        status.append({"name": "tts", "label": "Voice (TTS)", "ok": False, "detail": "edge-tts missing"})
    try:
        import webview  # noqa: F401

        status.append({"name": "app", "label": "Desktop app", "ok": True, "detail": "pywebview ready"})
    except Exception:
        status.append({"name": "app", "label": "Desktop app", "ok": False, "detail": "pip install pywebview (optional)"})
    return status


@router.get("/api/overview")
async def overview(request: Request):
    rt = _rt(request)
    # verify the LLM is ACTUALLY reachable — with zero keys and Ollama not
    # running, the dashboard must say "no API", not "ok"
    live = await rt.providers.default_alive()
    tools = _tool_status(rt)
    tools.append({
        "name": "llm", "label": "LLM API",
        "ok": bool(live),
        "detail": live.label if live else "no provider available (add a key or start Ollama)",
    })
    tg = telegram_status()
    nt = notion_status()
    tools.append({
        "name": "telegram", "label": "Telegram",
        "ok": tg["configured"] and bool(tg["approved_chats"]),
        "detail": f"{len(tg['approved_chats'])} chat(s) connected" if tg["configured"] else "optional — Settings → Integrations",
    })
    tools.append({
        "name": "notion", "label": "Notion",
        "ok": nt["configured"],
        "detail": "connected" if nt["configured"] else "optional — Settings → Integrations",
    })
    return {
        "version": VERSION,
        "agents": rt.agents.overview(rt.store),
        "providers": rt.providers.all(),
        "memory": rt.store.memory_stats(),
        "tasks": rt.store.task_stats(),
        "events": rt.bus.recent(40),
        "settings": rt.settings,
        "tools": tools,
        "feedback": rt.store.list_feedback(20),
        "uptime": getattr(request.app.state, "started_at", None) or time.time(),
        "session_turns": len(rt.orchestrator.session_turns("manager")),
        "integrations": {"telegram": tg, "notion": nt},
    }


# ------------------------------------------------------------------ chat
def _classify_upload(filename: str, content_type: str) -> str:
    """audio BEFORE video: an audio/webm voice note must be treated as audio,
    not run through cv2.VideoCapture (which fails on pure-audio webm)."""
    ct = (content_type or "").lower()
    name = filename.lower()
    if ct.startswith("image/") or any(name.endswith(e) for e in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")):
        return "image"
    if ct.startswith("audio/") or any(name.endswith(e) for e in (".mp3", ".wav", ".m4a", ".ogg", ".opus", ".flac", ".aac", ".wma")):
        return "audio"
    if ct.startswith("video/") or any(name.endswith(e) for e in (".mp4", ".mkv", ".mov", ".webm", ".avi")):
        return "video"
    return "file"


@router.post("/api/chat")
async def chat(
    request: Request,
    message: str = Form(""),
    agent: str = Form("manager"),
    voice: bool = Form(False),
    files: list[UploadFile] | None = File(None),
):
    rt = _rt(request)
    if not message.strip() and not files:
        return JSONResponse({"ok": False, "error": "empty message"}, status_code=400)

    attachments = []
    uploads_dir = cache_dir() / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    for f in files or []:
        data = await _read_capped(f)
        safe = re.sub(r"[^\w.\-]", "_", f.filename or "upload")[:120]
        path = uploads_dir / f"upload-{uuid.uuid4().hex[:8]}-{safe}"
        path.write_bytes(data)
        kind = _classify_upload(f.filename or "", f.content_type or "")
        try:
            if kind == "image":
                summary = await analyze_image_file(path, "Describe this image briefly.", rt.settings, rt.providers)
            elif kind == "audio":
                summary = "Transcript: " + (await transcribe_file(path, rt.settings, rt.providers))[:4000]
            elif kind == "video":
                res = await analyze_video_file(
                    path, "Summarize this video briefly: what happens and what is said.", rt.settings, rt.providers
                )
                summary = res["answer"][:4000] + (f"\nTranscript: {res['transcript'][:2000]}" if res.get("transcript") else "")
            else:
                summary = "(saved file)"
            attachments.append({"name": f.filename, "kind": kind, "summary": summary, "path": str(path)})
        except Exception as e:
            attachments.append({"name": f.filename, "kind": kind, "summary": f"(processing failed: {e})", "path": str(path)})

    result = await rt.orchestrator.handle(message, agent or "manager", attachments)
    result["attachments"] = [{"name": a["name"], "kind": a["kind"], "summary": a["summary"][:600]} for a in attachments]

    # voice chat: pre-generate the spoken reply so the client can play it instantly
    if voice and result.get("ok") and result.get("reply"):
        try:
            audio = await speak_text(result["reply"], rt.settings)
            result["audio_url"] = f"/api/tts/file/{audio.name}"
        except Exception:
            pass
    return result


@router.get("/api/tasks")
async def tasks(request: Request, limit: int = 50, agent: str = ""):
    rows = _rt(request).store.list_tasks(limit)
    if agent:
        rows = [r for r in rows if r.get("agent") == agent]
    return {"tasks": rows}


@router.get("/api/task/{task_id}")
async def task_detail(request: Request, task_id: int):
    rt = _rt(request)
    row = None
    with rt.store.lock:
        row = rt.store.conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    if not row:
        raise HTTPException(404, "task not found")
    task = dict(row)
    task["tool_calls"] = json.loads(task.get("tool_calls") or "[]")
    task["attachments"] = json.loads(task.get("attachments") or "[]")
    task["interactions"] = rt.store.get_interactions(task_id)
    return task


@router.post("/api/feedback")
async def feedback(request: Request, body: dict):
    rt = _rt(request)
    try:
        task_id = int(body.get("task_id", 0))
        rating = int(body.get("rating", 3))
    except (TypeError, ValueError):
        raise HTTPException(400, "task_id and rating must be numbers")
    if task_id <= 0:
        raise HTTPException(400, "task_id is required")
    if not 1 <= rating <= 5:
        raise HTTPException(400, "rating must be 1-5")
    with rt.store.lock:
        exists = rt.store.conn.execute("SELECT id FROM tasks WHERE id=?", (task_id,)).fetchone()
    if not exists:
        raise HTTPException(404, "no such task")
    comment = str(body.get("comment", "") or "")
    rt.store.add_feedback(task_id, rating, comment)
    if comment:
        rt.store.add_memory("feedback", comment[:500], key=f"task {task_id}", importance=2.5)
    return {"ok": True}


# ------------------------------------------------------------------ session (current memory)
@router.get("/api/session")
async def session_turns(request: Request, agent: str = "manager"):
    rt = _rt(request)
    return {"agent": agent or "manager", "turns": rt.orchestrator.session_turns(agent or "manager")}


@router.delete("/api/session")
async def session_clear(request: Request, agent: str = ""):
    _rt(request).orchestrator.clear_session(agent or None)
    return {"ok": True}


# ------------------------------------------------------------------ voice / media
@router.post("/api/voice/transcribe")
async def voice_transcribe(request: Request, file: UploadFile = File(...)):
    rt = _rt(request)
    data = await _read_capped(file)
    path = cache_dir() / f"voice-{uuid.uuid4().hex[:8]}-{re.sub(r'[^\w.\-]', '_', file.filename or 'v.webm')}"
    path.write_bytes(data)
    try:
        text = await transcribe_file(path, rt.settings, rt.providers)
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)[:300]}, status_code=500)
    finally:
        path.unlink(missing_ok=True)
    return {"ok": True, "text": text}


@router.post("/api/media/analyze")
async def media_analyze(request: Request, file: UploadFile = File(...), question: str = Form("")):
    rt = _rt(request)
    data = await _read_capped(file)
    safe = re.sub(r"[^\w.\-]", "_", file.filename or "upload")[:120]
    path = cache_dir() / f"media-{uuid.uuid4().hex[:8]}-{safe}"
    path.write_bytes(data)
    kind = _classify_upload(file.filename or "", file.content_type or "")
    try:
        if kind == "video":
            res = await analyze_video_file(path, question, rt.settings, rt.providers)
            return {"ok": True, "kind": "video", **res}
        if kind == "image":
            answer = await analyze_image_file(path, question, rt.settings, rt.providers)
            return {"ok": True, "kind": "image", "answer": answer}
        if kind == "audio":
            text = await transcribe_file(path, rt.settings, rt.providers)
            return {"ok": True, "kind": "audio", "transcript": text}
        return {"ok": False, "error": "unsupported file type"}
    except Exception as e:
        return JSONResponse({"ok": False, "error": str(e)[:400]}, status_code=500)
    finally:
        path.unlink(missing_ok=True)


@router.post("/api/tts")
async def tts(request: Request, body: dict):
    rt = _rt(request)
    text = str(body.get("text", "")).strip()
    if not text:
        raise HTTPException(400, "empty text")
    try:
        path = await speak_text(text, rt.settings)
    except Exception as e:
        raise HTTPException(500, f"TTS failed: {e}"[:300])
    return FileResponse(path, media_type="audio/mpeg", filename=path.name)


@router.get("/api/tts/file/{name}")
async def tts_file(name: str):
    if not _TTS_NAME_RE.fullmatch(name) or "/" in name or ".." in name:
        raise HTTPException(400, "bad filename")
    path = cache_dir() / name
    if not path.is_file():
        raise HTTPException(404, "not found")
    media = "audio/wav" if name.endswith(".wav") else "audio/mpeg"
    return FileResponse(path, media_type=media)


# ------------------------------------------------------------------ native mic (Phase 4)
# When the browser can't getUserMedia (pywebview/WebKit2 on Linux often
# refuses), the server records natively: sounddevice -> arecord -> ffmpeg.
@router.get("/api/voice/devices")
async def voice_devices():
    from ..core.voice import list_input_devices

    return await asyncio.to_thread(list_input_devices)


@router.post("/api/voice/record/start")
async def voice_record_start(body: dict | None = None):
    from ..core import voice as _v

    device = (body or {}).get("device")
    try:
        return await asyncio.to_thread(_v.start_recording, device)
    except _v.VoiceError as e:
        raise HTTPException(409 if "already" in str(e) else 400, str(e))


@router.post("/api/voice/record/stop")
async def voice_record_stop():
    from ..core import voice as _v

    try:
        res = await asyncio.to_thread(_v.stop_recording)
    except _v.VoiceError as e:
        raise HTTPException(400, str(e))
    res["audio_url"] = f"/api/voice/file/{Path(res['path']).name}"
    return res


@router.post("/api/voice/wake/start")
async def voice_wake_start(request: Request, body: dict | None = None):
    from ..core import voice as _v

    try:
        return await _v.start_wake(_rt(request), (body or {}).get("device"))
    except _v.VoiceError as e:
        raise HTTPException(409, str(e))


@router.post("/api/voice/wake/stop")
async def voice_wake_stop():
    from ..core import voice as _v

    return await asyncio.to_thread(_v.stop_wake)


@router.get("/api/voice/wake")
async def voice_wake_status():
    from ..core.voice import wake_running

    return {"running": wake_running()}


@router.get("/api/voice/file/{name}")
async def voice_file(name: str):
    from ..core.voice import _VOICE_NAME_RE

    if not _VOICE_NAME_RE.fullmatch(name) or "/" in name or ".." in name:
        raise HTTPException(400, "bad filename")
    path = cache_dir() / name
    if not path.is_file():
        raise HTTPException(404, "not found")
    return FileResponse(path, media_type="audio/wav")


# ------------------------------------------------------------------ screen
@router.get("/api/screen")
async def screen(request: Request):
    rt = _rt(request)
    from ..tools.screen import _capture, _to_b64

    try:
        img = _capture(rt.settings.get("screen_monitor", 1))
    except Exception as e:
        return JSONResponse({"ok": False, "error": f"Screen capture failed: {e}"[:300]}, status_code=500)
    return {"ok": True, "image": _to_b64(img), "width": img.width, "height": img.height}


@router.post("/api/screen/ask")
async def screen_ask(request: Request, body: dict):
    rt = _rt(request)
    from ..tools.screen import _capture, _to_b64, _with_grid

    question = str(body.get("question", "")).strip()
    if not question:
        raise HTTPException(400, "empty question")
    try:
        img = _capture(rt.settings.get("screen_monitor", 1))
        b64 = _to_b64(_with_grid(img))
    except Exception as e:
        return JSONResponse({"ok": False, "error": f"Screen capture failed: {e}"[:300]}, status_code=500)
    binding = rt.settings.get("vision_binding") or {}
    provider = rt.providers.get(binding.get("provider", ""))
    if not provider or not provider.has_key:
        return JSONResponse({"ok": False, "error": "No vision provider configured"}, status_code=500)
    prompt = (
        "This is a screenshot of the user's screen with a coordinate grid overlay: columns A-H (left to right), "
        f"rows 1-6 (top to bottom). Reference grid cells and positions in your answer.\n\nQuestion: {question}"
    )
    try:
        answer = await provider.vision(prompt, [b64], model=binding.get("model"))
    except Exception as e:
        return JSONResponse({"ok": False, "error": f"Vision failed: {e}"[:300]}, status_code=500)
    return {"ok": True, "answer": answer, "image": _to_b64(img)}


# ------------------------------------------------------------------ memory
@router.get("/api/memory")
async def memory_list(request: Request, q: str = "", kind: str = "", limit: int = 200):
    return {"memories": _rt(request).store.list_memories(q=q, kind=kind or None, limit=limit)}


@router.post("/api/memory")
async def memory_add(request: Request, body: dict):
    value = str(body.get("value", "") or "").strip()
    if not value:
        raise HTTPException(400, "value is required")
    kind = str(body.get("kind", "fact") or "fact")
    if kind not in {"preference", "fact", "skill", "feedback"}:
        raise HTTPException(400, "kind must be preference | fact | skill | feedback")
    try:
        importance = float(body.get("importance", 3))
    except (TypeError, ValueError):
        raise HTTPException(400, "importance must be a number")
    mem = _rt(request).store.add_memory(
        kind, value, key=str(body.get("key", "")), importance=importance,
    )
    return {"ok": True, "memory": mem}


@router.delete("/api/memory/{mid}")
async def memory_delete(request: Request, mid: int):
    return {"ok": _rt(request).store.delete_memory(mid)}


# ------------------------------------------------------------------ agents
@router.get("/api/agents")
async def agents_list(request: Request):
    rt = _rt(request)
    return {"agents": rt.agents.overview(rt.store), "tools": sorted(TOOLS.keys())}


@router.post("/api/agents")
async def agents_create(request: Request, body: dict):
    rt = _rt(request)
    if not str(body.get("name", "")).strip():
        raise HTTPException(400, "name required")
    agent = rt.agents.create_custom(
        name=body["name"], emoji=body.get("emoji", "🤖"), role=body.get("role", ""),
        system_prompt=body.get("system_prompt", ""), tools=body.get("tools", []),
        provider=body.get("provider", ""), model=body.get("model", ""),
    )
    return {"ok": True, "agent": agent.key}


@router.patch("/api/agents/{key}")
async def agents_update(request: Request, key: str, body: dict):
    rt = _rt(request)
    if "enabled" in body:
        rt.agents.set_enabled(key, bool(body["enabled"]))
    if isinstance(body.get("binding"), dict) and body["binding"].get("model"):
        settings = load_settings()
        # preserve the rest of the binding (e.g. fallbacks chain) and only
        # override what the dashboard actually changed
        b = dict(settings.get("bindings", {}).get(key) or {})
        b.update(
            {
                "provider": body["binding"].get("provider", settings.get("default_provider", "")),
                "model": body["binding"]["model"],
            }
        )
        if "fallbacks" in body["binding"]:
            v = body["binding"]["fallbacks"]
            b["fallbacks"] = [str(x).strip() for x in v if str(x).strip()] if isinstance(v, list) else []
        settings.setdefault("bindings", {})[key] = b
        save_settings(settings)
        rt.refresh_settings()
    if any(k in body for k in ("name", "emoji", "role", "system_prompt", "tools")):
        if not rt.agents.update_custom(key, **{k: body[k] for k in ("name", "emoji", "role", "system_prompt", "tools") if k in body}):
            raise HTTPException(400, "only custom agents can be edited (model + enabled work for all)")
    return {"ok": True}


@router.delete("/api/agents/{key}")
async def agents_delete(request: Request, key: str):
    if not _rt(request).agents.delete_custom(key):
        raise HTTPException(400, "only custom agents can be deleted")
    return {"ok": True}


# ------------------------------------------------------------------ providers
@router.get("/api/providers")
async def providers_list(request: Request):
    return {"providers": _rt(request).providers.all()}


@router.post("/api/providers")
async def providers_add(request: Request, body: dict):
    rt = _rt(request)
    name = re.sub(r"[^a-z0-9\-]", "", str(body.get("name", "")).lower().strip())
    if not name or not str(body.get("base_url", "")).strip():
        raise HTTPException(400, "name and base_url required")
    models = [m.strip() for m in str(body.get("models", "")).replace("\n", ",").split(",") if m.strip()]
    rt.providers.add(name, body.get("label", ""), body["base_url"], body.get("api_key", ""), models)
    rt.refresh_settings()
    return {"ok": True}


@router.delete("/api/providers/{name}")
async def providers_delete(request: Request, name: str):
    if not _rt(request).providers.remove(name):
        raise HTTPException(400, "only user-added providers can be removed")
    return {"ok": True}


@router.post("/api/providers/{name}/test")
async def providers_test(request: Request, name: str):
    import time as _t

    rt = _rt(request)
    p = rt.providers.get(name)
    if not p:
        raise HTTPException(404, "no such provider")
    t0 = _t.time()
    ok, detail = await p.ping()
    return {"ok": ok, "detail": detail, "latency_ms": int((_t.time() - t0) * 1000)}


@router.get("/api/providers/{name}/models")
async def providers_models(request: Request, name: str, refresh: int = 0):
    rt = _rt(request)
    reg = rt.providers
    p = reg.get(name)
    if not p:
        raise HTTPException(404, "no such provider")
    if refresh:
        # live fetch + persist to ~/.nixie/cache/models.json for dropdowns
        models = await reg.refresh_models(name)
    else:
        models = reg.merged_models(name)
    return {"ok": True, "models": models, "cached_at": reg.models_cached_at(name)}


@router.get("/api/models")
async def models_index(request: Request):
    """The whole model index (template + cached) — used by the routing UI's
    searchable dropdowns."""
    reg = _rt(request).providers
    return {"models": {p["name"]: reg.merged_models(p["name"]) for p in reg.all()}}


# ------------------------------------------------------------------ settings
@router.get("/api/settings")
async def settings_get(request: Request):
    return {"settings": _rt(request).settings}


@router.put("/api/settings")
async def settings_put(request: Request, body: dict):
    rt = _rt(request)
    rt.settings = save_settings(body)
    rt.learner.settings = rt.settings
    return {"ok": True, "settings": rt.settings}


# ------------------------------------------------------------------ integrations
@router.get("/api/integrations")
async def integrations_get(request: Request):
    return {"telegram": telegram_status(), "notion": notion_status()}


@router.post("/api/integrations/telegram")
async def integrations_telegram(request: Request, body: dict):
    token = str(body.get("bot_token", "") or "").strip()
    if not token:
        raise HTTPException(400, "bot_token is required")
    set_integration("telegram", bot_token=token)
    # validate it right away
    def _peek():
        import urllib.request

        try:
            with urllib.request.urlopen(
                f"https://api.telegram.org/bot{token}/getMe", timeout=15
            ) as r:
                return json.loads(r.read().decode())
        except Exception as e:
            return {"ok": False, "description": str(e)[:200]}

    import asyncio as _a

    res = await _a.to_thread(_peek)
    if not res.get("ok"):
        return JSONResponse({"ok": False, "error": f"Telegram ne token reject kiya: {res.get('description', 'unknown')}"}, status_code=400)
    bot = res.get("result", {})
    return {"ok": True, "bot": {"username": bot.get("username", ""), "name": bot.get("first_name", "")}}


@router.post("/api/integrations/telegram/chats")
async def integrations_telegram_chats(request: Request, body: dict):
    chat_id = body.get("chat_id")
    if chat_id in (None, ""):
        raise HTTPException(400, "chat_id is required")
    approve = bool(body.get("approve", True))
    tg = telegram_approve_chat(chat_id, name=str(body.get("name", "")), approve=approve)
    # greet the newly approved chat
    if approve:
        token = (tg.get("bot_token") or "").strip()

        def _hello():
            import urllib.parse
            import urllib.request

            try:
                data = urllib.parse.urlencode({
                    "chat_id": chat_id,
                    "text": "✅ Connected! Ab main tumhari Nixie hun — kuch bhi poochho, ya bolo 'task updates on' (English/Hinglish dono chalega).",
                }).encode()
                with urllib.request.urlopen(
                    f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=15
                ):
                    pass
            except Exception:
                pass

        if token:
            import asyncio as _a

            await _a.to_thread(_hello)
    return {"ok": True, "telegram": telegram_status()}


@router.post("/api/integrations/notion")
async def integrations_notion(request: Request, body: dict):
    token = str(body.get("token", "") or "").strip()
    if not token:
        raise HTTPException(400, "token is required")
    set_integration("notion", token=token)
    return {"ok": True, "notion": notion_status()}


# ------------------------------------------------------------------ approvals
@router.get("/api/approvals")
async def approvals_pending(request: Request):
    return {"pending": _rt(request).approvals.pending()}


@router.post("/api/approvals/{aid}")
async def approvals_resolve(request: Request, aid: str, body: dict):
    return {"ok": _rt(request).approvals.resolve(aid, bool(body.get("approve")))}


# ------------------------------------------------------------------ diagnostics (Phase 5)
@router.get("/api/diagnostics")
async def diagnostics_report(request: Request, deep: int = 0):
    from ..core import diagnostics as _d

    rt = _rt(request)
    return await asyncio.to_thread(_d.run_diagnostics, bool(deep), rt.providers if deep else None)


@router.get("/api/diagnostics/repair")
async def diagnostics_repairs_list():
    from ..core.diagnostics import list_repairs

    return {"repairs": list_repairs()}


@router.post("/api/diagnostics/repair")
async def diagnostics_repair_run(request: Request, body: dict):
    from ..core import diagnostics as _d

    if not body.get("approve"):
        # approval gate — the dashboard shows the confirm modal BEFORE this
        return JSONResponse(
            {"ok": False, "error": "approval required (send approve: true)",
             "repairs": _d.list_repairs()},
            status_code=400,
        )
    actions = body.get("actions") or [r["id"] for r in _d.list_repairs()]
    res = await asyncio.to_thread(_d.self_repair, actions)
    await _rt(request).bus.emit("self_repair", actions=actions, results=res["results"])
    return res


# ------------------------------------------------------------------ usage (Phase 6)
@router.get("/api/usage")
async def usage_report(request: Request, days: int = 7):
    store = _rt(request).store
    try:
        days = max(1, min(int(days or 7), 90))
    except (TypeError, ValueError):
        days = 7
    daily = store.usage_days(days)
    by_model = store.usage_by_model(days)
    by_agent = store.usage_by_agent(days)
    totals = {
        "prompt": sum(d["prompt"] for d in daily),
        "completion": sum(d["completion"] for d in daily),
        "calls": sum(d["calls"] for d in daily),
        "tasks": sum(d["tasks"] for d in daily),
    }
    totals["total"] = totals["prompt"] + totals["completion"]
    return {"days": daily, "by_model": by_model, "by_agent": by_agent,
            "totals": totals, "range_days": days}


@router.delete("/api/usage")
async def usage_clear(request: Request):
    removed = _rt(request).store.usage_clear()
    return {"ok": True, "removed": removed}


# ------------------------------------------------------------------ files
@router.get("/api/fs/list")
async def fs_list_route(request: Request, path: str = ""):
    rt = _rt(request)
    from ..tools.fs import fs_list as _fs_list

    ctx = _file_ctx(rt)
    res = await _maybe_async(_fs_list, ctx, path=path or None)
    if not res.get("ok"):
        raise HTTPException(400, res.get("error", "cannot list"))
    return res


@router.get("/api/fs/read")
async def fs_read_route(request: Request, path: str):
    rt = _rt(request)
    from ..tools.fs import fs_read as _fs_read

    # resolve + secret-check here (fs_read itself is unguarded by design —
    # agents may read anything; the HTTP surface may not)
    p = _safe_fs_path(path)
    res = await _maybe_async(_fs_read, ctx=_file_ctx(rt), path=str(p), max_bytes=500_000)
    return res


@router.get("/api/fs/download")
async def fs_download(request: Request, path: str):
    p = _safe_fs_path(path)
    if not p.is_file():
        raise HTTPException(404, "no such file")
    return FileResponse(p, filename=p.name)


def _file_ctx(rt):
    class _Ctx:
        pass

    c = _Ctx()
    c.settings, c.providers, c.bus, c.store = rt.settings, rt.providers, rt.bus, rt.store
    c.learner, c.approvals, c.orchestrator, c.task_id, c.depth = rt.learner, rt.approvals, rt.orchestrator, 0, 0
    return c


async def _maybe_async(fn, *args, **kwargs):
    import asyncio as _a
    import inspect as _i

    if _i.iscoroutinefunction(fn):
        return await fn(*args, **kwargs)
    return await _a.to_thread(fn, *args, **kwargs)
