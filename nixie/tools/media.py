"""Voice & video tools — speech-to-text (Groq Whisper), text-to-speech (edge-tts),
video analysis (keyframes + audio → vision model).

Core functions are plain helpers so the server can call them directly for
uploads; the @tool wrappers expose them to the agents.
"""
from __future__ import annotations

import asyncio
import shutil
import subprocess
import time
import uuid
from pathlib import Path

from . import tool
from ..core.config import cache_dir

AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".ogg", ".opus", ".webm", ".flac", ".aac", ".wma"}
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".flv", ".wmv", ".ts"}


def has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


def _stt_binding(ctx_or_settings_providers):
    """Accept either (settings, providers) or a RunContext-like object."""
    if hasattr(ctx_or_settings_providers, "settings"):
        return ctx_or_settings_providers.settings, ctx_or_settings_providers.providers
    return ctx_or_settings_providers


async def _extract_audio_mp3(path: str | Path, max_secs: int = 600) -> Path | None:
    """Convert any media file's audio track to 16kHz mono mp3 via ffmpeg.

    SECURITY: never use a shell here. Filenames are attacker-controlled
    (uploads!) and a quoted-shell version allowed command injection
    (x" ; touch ... ; echo ".mp3). create_subprocess_exec passes each
    argument directly to the OS — no quoting issues possible."""
    if not has_ffmpeg():
        return None
    out = cache_dir() / f"audio-{uuid.uuid4().hex[:8]}.mp3"
    try:
        proc = await asyncio.create_subprocess_exec(
            "ffmpeg", "-y", "-i", str(Path(path)),
            "-t", str(int(max_secs)), "-vn", "-ac", "1", "-ar", "16000", "-b:a", "48k",
            str(out),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        await proc.wait()
    except (OSError, FileNotFoundError):
        return None
    if proc.returncode != 0 or not out.exists() or out.stat().st_size < 100:
        out.unlink(missing_ok=True)
        return None
    return out


async def transcribe_file(path: str | Path, settings: dict, providers) -> str:
    """STT core: convert then send to the configured whisper model."""
    binding = settings.get("stt_binding") or {}
    provider = providers.get(binding.get("provider", ""))
    if not provider or not provider.has_key:
        raise RuntimeError("No speech-to-text provider configured (check Settings → Providers).")
    p = Path(path)
    if p.suffix.lower() not in AUDIO_EXTS and p.suffix.lower() not in VIDEO_EXTS:
        raise RuntimeError(f"Unsupported audio format: {p.suffix}")
    audio = await _extract_audio_mp3(p)
    if audio is None:
        # ffmpeg missing → try the raw file (groq accepts mp3/wav/webm natively)
        if p.suffix.lower() in {".mp3", ".wav", ".webm"}:
            audio = p
        else:
            raise RuntimeError("ffmpeg is required to transcribe this format — install ffmpeg.")
    try:
        return await provider.transcribe(audio, model=binding.get("model", "whisper-large-v3-turbo"))
    finally:
        if audio != p:
            audio.unlink(missing_ok=True)


def _vision_binding(settings: dict, providers):
    binding = settings.get("vision_binding") or {}
    provider = providers.get(binding.get("provider", ""))
    if not provider or not provider.has_key:
        raise RuntimeError("No vision provider configured (check Settings → Providers).")
    return provider, binding.get("model")


async def analyze_image_file(path: str | Path, question: str, settings: dict, providers) -> str:
    import base64
    import io

    from PIL import Image

    provider, model = _vision_binding(settings, providers)
    img = Image.open(path)
    if img.width > 1400:
        img = img.resize((1400, int(img.height * 1400 / img.width)), Image.LANCZOS)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=75)
    b64 = base64.b64encode(buf.getvalue()).decode()
    prompt = (
        f"Look at this image and answer precisely.\n\nQuestion: {question or 'Describe this image in detail.'}"
    )
    return await provider.vision(prompt, [b64], model=model)


async def analyze_video_file(path: str | Path, question: str, settings: dict, providers) -> dict:
    """Video core: keyframes + audio transcript → vision summary."""
    import base64
    import io

    import cv2
    from PIL import Image

    p = Path(path)
    cap = cv2.VideoCapture(str(p))
    if not cap.isOpened():
        raise RuntimeError("Could not open video file.")
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
    duration = total / fps if total else 0

    n_frames = 6
    positions = [int(i * total / n_frames) for i in range(n_frames)] if total else [0]
    frames_b64 = []
    for pos in positions:
        cap.set(cv2.CAP_PROP_POS_FRAMES, min(pos, max(total - 1, 0)))
        ok, frame = cap.read()
        if not ok:
            continue
        h, w = frame.shape[:2]
        if w > 800:
            frame = cv2.resize(frame, (800, int(h * 800 / w)))
        ok, buf = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 70])
        if ok:
            frames_b64.append(base64.b64encode(buf.tobytes()).decode())
    cap.release()
    if not frames_b64:
        raise RuntimeError("Could not extract any frames from the video.")

    transcript = ""
    audio = await _extract_audio_mp3(p, max_secs=180)
    if audio:
        try:
            stt_binding = settings.get("stt_binding") or {}
            stt_provider = providers.get(stt_binding.get("provider", ""))
            if stt_provider and stt_provider.has_key:
                transcript = await stt_provider.transcribe(
                    audio, model=stt_binding.get("model", "whisper-large-v3-turbo")
                )
        except Exception:
            transcript = ""
        finally:
            audio.unlink(missing_ok=True)

    provider, model = _vision_binding(settings, providers)
    q = (
        question
        if question
        else "Describe this video in detail: what happens, what is shown, key moments."
    )
    prompt = (
        f"This is a video ({duration:.0f}s) shown as {len(frames_b64)} keyframes in chronological order. "
        + (f"Audio transcript: \"{transcript[:3000]}\"\n\n" if transcript else "(no audio)\n\n")
        + f"Question: {q}"
    )
    answer = await provider.vision(prompt, frames_b64, model=model, max_tokens=1500)
    return {"answer": answer, "transcript": transcript[:6000], "frames_used": len(frames_b64), "duration": duration}


async def speak_text(text: str, settings: dict) -> Path:
    """TTS core: edge-tts (cloud) → espeak-ng / piper (offline fallback).

    The spoken text is stripped of markdown/URLs first (nobody wants to hear
    asterisks), and when edge-tts is unreachable — no internet, no module —
    an offline engine keeps voice replies alive.

    NOTE: edge-tts >= 6.1 Communicate is NOT an async context manager
    ('object does not support the asynchronous context manager protocol') —
    construct it and await .save() directly."""
    from ..core.voice import strip_for_tts

    tts = settings.get("tts", {})
    clean = strip_for_tts(text, max_chars=3000)
    if not clean:
        raise RuntimeError("nothing to speak (text was empty after cleanup)")
    out = cache_dir() / f"tts-{uuid.uuid4().hex[:8]}.mp3"

    if tts.get("engine", "edge") != "espeak":
        try:
            import edge_tts

            comm = edge_tts.Communicate(clean[:3000], tts.get("voice", "en-IN-NeerjaNeural"))
            await comm.save(out)
            if out.exists() and out.stat().st_size >= 200:
                return out
            raise RuntimeError("TTS produced no audio")
        except Exception as e:
            if tts.get("engine", "edge") == "edge":
                # offline fallback below — voice must survive a dead internet
                pass
            else:
                raise RuntimeError(f"TTS failed: {e}") from e
    return _speak_offline(clean, out, tts)


def _speak_offline(text: str, mp3_path: Path, tts: dict) -> Path:
    """espeak-ng → piper — writes a WAV (converted to mp3 when ffmpeg exists)."""
    import shlex

    wav = mp3_path.with_suffix(".wav")
    if shutil.which("espeak-ng"):
        subprocess.run(
            ["espeak-ng", "-v", "en", "-s", "155", "-w", str(wav), text[:1000]],
            check=True, timeout=60,
        )
    else:
        cmd = str(tts.get("piper_cmd") or "")
        if cmd and shutil.which(shlex.split(cmd)[0]):
            with open(wav, "wb") as f:
                subprocess.run(shlex.split(cmd), input=text[:1000].encode(),
                               stdout=f, timeout=120, check=True)
        else:
            raise RuntimeError(
                "TTS unavailable: edge-tts needs internet, and neither espeak-ng "
                "nor piper is installed (sudo apt install espeak-ng)"
            )
    if not wav.exists() or wav.stat().st_size < 200:
        raise RuntimeError("offline TTS produced no audio")
    if has_ffmpeg():  # same .mp3 URL shape as edge-tts output
        subprocess.run(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(wav),
             "-ar", "24000", "-ac", "1", "-b:a", "48k", str(mp3_path)],
            check=True, timeout=60,
        )
        wav.unlink(missing_ok=True)
        return mp3_path
    return wav


def purge_cache(max_age_hours: float = 24.0, keep_last: int = 8) -> int:
    """Delete old tts-*.mp3 / audio-*.mp3 / upload-* files from the cache so
    they don't accumulate forever. Keeps the most recent `keep_last` of each.
    Returns number of files deleted."""
    root = cache_dir()
    now = time.time()
    deleted = 0
    try:
        groups: dict[str, list[Path]] = {}
        for f in root.iterdir():
            if not f.is_file():
                continue
            if f.name.startswith(("tts-", "audio-", "upload-", "voice-")):
                groups.setdefault(f.name.split("-")[0], []).append(f)
        for prefix, files in groups.items():
            files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
            for f in files[keep_last:]:
                try:
                    if now - f.stat().st_mtime > max_age_hours * 3600:
                        f.unlink(missing_ok=True)
                        deleted += 1
                except OSError:
                    pass
    except OSError:
        pass
    return deleted


# ---------------------------------------------------------------- agent tools


@tool(
    "media_transcribe",
    "Transcribe an audio (or video) file on the laptop to text.",
    {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
)
async def media_transcribe(ctx, path: str):
    try:
        text = await transcribe_file(path, ctx.settings, ctx.providers)
        return {"ok": True, "transcript": text[:10000]}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


@tool(
    "media_video_analyze",
    "Analyze a video file (keyframes + audio) and answer a question about it.",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "question": {"type": "string", "description": "Optional (default: summarize)"},
        },
        "required": ["path"],
    },
)
async def media_video_analyze(ctx, path: str, question: str = ""):
    try:
        res = await analyze_video_file(path, question, ctx.settings, ctx.providers)
        res["ok"] = True
        return res
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


@tool(
    "media_image_analyze",
    "Look at an image file and answer a question about it.",
    {
        "type": "object",
        "properties": {
            "path": {"type": "string"},
            "question": {"type": "string", "description": "Optional (default: describe)"},
        },
        "required": ["path"]},
)
async def media_image_analyze(ctx, path: str, question: str = ""):
    try:
        answer = await analyze_image_file(path, question, ctx.settings, ctx.providers)
        return {"ok": True, "answer": answer}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}


@tool(
    "media_speak",
    "Say something out loud (text-to-speech). Returns an audio URL the dashboard plays.",
    {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
)
async def media_speak(ctx, text: str):
    try:
        out = await speak_text(text, ctx.settings)
        return {"ok": True, "audio_url": f"/api/tts/file/{out.name}", "note": "The dashboard plays this automatically."}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
