"""All REST routes for the Nixie dashboard."""
from __future__ import annotations

import json
import re
import time
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response

from .. import VERSION
from ..core.config import cache_dir, load_settings, save_settings, outputs_dir
from ..tools import TOOLS
from ..tools.media import analyze_image_file, analyze_video_file, has_ffmpeg, speak_text, transcribe_file

router = APIRouter()

MAX_UPLOAD = 60 * 1024 * 1024  # 60 MB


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

        status.append({
            "name": "screen", "label": "Screen", "ok": bool(os.environ.get("DISPLAY") or os.name == "nt"),
            "detail": "capture + vision" if os.name == "nt" else "needs a display session",
        })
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
    key = rt.providers.default()
    status.append({
        "name": "llm", "label": "LLM API", "ok": bool(key),
        "detail": f"{key.label}" if key else "no provider key set",
    })
    return status


@router.get("/api/overview")
async def overview(request: Request):
    rt = _rt(request)
    return {
        "version": VERSION,
        "agents": rt.agents.overview(rt.store),
        "providers": rt.providers.all(),
        "memory": rt.store.memory_stats(),
        "tasks": rt.store.task_stats(),
        "events": rt.bus.recent(40),
        "settings": rt.settings,
        "tools": _tool_status(rt),
        "feedback": rt.store.list_feedback(20),
        "uptime": getattr(request.app.state, "started_at", None) or time.time(),
    }


# ------------------------------------------------------------------ chat
def _classify_upload(filename: str, content_type: str) -> str:
    ct = (content_type or "").lower()
    name = filename.lower()
    if ct.startswith("image/") or any(name.endswith(e) for e in (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")):
        return "image"
    if ct.startswith("video/") or any(name.endswith(e) for e in (".mp4", ".mkv", ".mov", ".webm", ".avi")):
        return "video"
    if ct.startswith("audio/") or any(name.endswith(e) for e in (".mp3", ".wav", ".m4a", ".ogg", ".opus", ".webm", ".flac")):
        return "audio"
    return "file"


@router.post("/api/chat")
async def chat(
    request: Request,
    message: str = Form(...),
    agent: str = Form("manager"),
    files: list[UploadFile] | None = File(None),
):
    rt = _rt(request)
    if not message.strip() and not files:
        return JSONResponse({"ok": False, "error": "empty message"}, status_code=400)

    attachments = []
    uploads_dir = cache_dir() / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    for f in files or []:
        data = await f.read()
        if len(data) > MAX_UPLOAD:
            return JSONResponse({"ok": False, "error": f"{f.filename} too large (60MB cap)"}, status_code=413)
        safe = re.sub(r"[^\w.\-]", "_", f.filename or "upload")[:120]
        path = uploads_dir / f"{uuid.uuid4().hex[:8]}-{safe}"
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
    return result


@router.get("/api/tasks")
async def tasks(request: Request, limit: int = 50):
    return {"tasks": _rt(request).store.list_tasks(limit)}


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
    rt.store.add_feedback(int(body.get("task_id", 0)), int(body.get("rating", 3)), str(body.get("comment", "")))
    if body.get("comment"):
        rt.store.add_memory("feedback", str(body["comment"])[:500], key=f"task {body.get('task_id')}", importance=2.5)
    return {"ok": True}


# ------------------------------------------------------------------ voice / media
@router.post("/api/voice/transcribe")
async def voice_transcribe(request: Request, file: UploadFile = File(...)):
    rt = _rt(request)
    data = await file.read()
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "too large")
    path = cache_dir() / f"voice-{uuid.uuid4().hex[:8]}-{re.sub(r'[^\w.\-]', '_', file.filename or 'v.webm')}"
    path.write_bytes(data)
    try:
        text = await transcribe_file(path, rt.settings, rt.providers)
    except Exception as e:
        raise HTTPException(500, str(e)[:300])
    finally:
        path.unlink(missing_ok=True)
    return {"ok": True, "text": text}


@router.post("/api/media/analyze")
async def media_analyze(request: Request, file: UploadFile = File(...), question: str = Form("")):
    rt = _rt(request)
    data = await file.read()
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "too large")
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
    if "/" in name or ".." in name or not re.fullmatch(r"tts-[\w]+\.mp3", name):
        raise HTTPException(400, "bad filename")
    path = cache_dir() / name
    if not path.is_file():
        raise HTTPException(404, "not found")
    return FileResponse(path, media_type="audio/mpeg")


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
    mem = _rt(request).store.add_memory(
        str(body.get("kind", "fact")), str(body.get("value", "")), key=str(body.get("key", "")),
        importance=float(body.get("importance", 3)),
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
        settings.setdefault("bindings", {})[key] = {
            "provider": body["binding"].get("provider", settings.get("default_provider", "")),
            "model": body["binding"]["model"],
        }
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
async def providers_models(request: Request, name: str):
    rt = _rt(request)
    p = rt.providers.get(name)
    if not p:
        raise HTTPException(404, "no such provider")
    return {"ok": True, "models": await p.list_models()}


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


# ------------------------------------------------------------------ approvals
@router.get("/api/approvals")
async def approvals_pending(request: Request):
    return {"pending": _rt(request).approvals.pending()}


@router.post("/api/approvals/{aid}")
async def approvals_resolve(request: Request, aid: str, body: dict):
    return {"ok": _rt(request).approvals.resolve(aid, bool(body.get("approve")))}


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

    res = await _maybe_async(_fs_read, ctx=_file_ctx(rt), path=path, max_bytes=500_000)
    return res


@router.get("/api/fs/download")
async def fs_download(path: str):
    p = Path(path).expanduser()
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
