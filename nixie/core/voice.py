"""Server-side voice: device listing, native recording, VAD wake loop, playback.

The browser's getUserMedia is the primary mic path, but pywebview/WebKit2 on
Linux often refuses it. These helpers give the dashboard a NATIVE fallback
(sounddevice -> arecord -> ffmpeg) plus an energy-VAD + Whisper wake loop that
works in ANY browser (no SpeechRecognition needed) and in the terminal
(`nixie voice`).

Everything is blocking-thread based; the FastAPI endpoints wrap the fast
parts with asyncio.to_thread and the wake loop posts transcripts onto the
event bus as `wake_transcript` events.
"""
from __future__ import annotations

import asyncio
import math
import re
import shutil
import subprocess
import threading
import time
import uuid
import wave
from array import array
from pathlib import Path

from .config import cache_dir

SAMPLE_RATE = 16_000
FRAME_MS = 100
FRAME_BYTES = SAMPLE_RATE * 2 * FRAME_MS // 1000  # s16le mono

_VOICE_NAME_RE = re.compile(r"voice-\w+\.wav")


class VoiceError(RuntimeError):
    """User-facing voice failure (no mic backend, not recording, ...)."""


# ------------------------------------------------------------------ text cleanup
_URL_RE = re.compile(r"https?://\S+|www\.\S+")
_MD_CODE_RE = re.compile(r"```[\s\S]*?```")
_MD_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")


def strip_for_tts(text: str, max_chars: int = 1000) -> str:
    """Markdown/URL/code stripped speech text — nobody wants to hear
    asterisks, backticks or 'h-t-t-p colon slash slash'."""
    text = _MD_CODE_RE.sub(" Code block. ", text or "")
    text = _MD_LINK_RE.sub(r"\1", text)  # [title](url) -> title
    text = _URL_RE.sub(" link ", text)
    text = re.sub(r"(?m)^\s{0,3}(?:#{1,6}|>|[-*+])\s+", "", text)  # headings/quotes/bullets
    text = re.sub(r"(?m)^\s{0,3}\d+\.\s+", "", text)  # numbered lists
    text = re.sub(r"\*\*?([^*\n]+)\*\*?", r"\1", text)  # bold/italic
    text = re.sub(r"`([^`\n]*)`", r"\1", text)  # inline code
    text = re.sub(r"[_*`#>|]+", " ", text)  # leftover symbol noise
    text = re.sub(r"\s*\n\s*", " ", text)  # newlines become pauses
    text = re.sub(r"\s{2,}", " ", text).strip()
    return text[:max_chars]


# ------------------------------------------------------------------ RMS / VAD
def frame_rms(frame: bytes) -> float:
    """RMS of an s16le mono frame — array module, no numpy/audioop (3.13 safe)."""
    if not frame:
        return 0.0
    samples = array("h")
    samples.frombytes(frame[: len(frame) - len(frame) % 2])
    if not samples:
        return 0.0
    acc = 0
    for s in samples:
        acc += s * s
    return math.sqrt(acc / len(samples))


class WakeDetector:
    """Energy-based voice activity detector.

    Adaptive noise floor (EMA while idle) + hysteresis: feed() returns
    "start" when speech begins and "stop" when the utterance ends. Too-short
    blips are dropped (min_ms), marathons are cut at max_ms.
    """

    def __init__(self, enter_ratio=3.0, exit_ratio=1.8, enter_ms=200,
                 exit_ms=1_200, min_ms=400, max_ms=20_000):
        self.enter_ratio = enter_ratio
        self.exit_ratio = exit_ratio
        self.enter_ms = enter_ms
        self.exit_ms = exit_ms
        self.min_ms = min_ms
        self.max_ms = max_ms
        self.noise: float | None = None
        self.in_speech = False
        self._speech_since: float | None = None
        self._quiet_since: float | None = None
        self._speech_started: float | None = None

    def feed(self, rms: float, t_ms: float) -> str | None:
        """Feed one frame's RMS + its timestamp; returns 'start' | 'stop' | None."""
        # adaptive noise floor: fast learning, slow forgetting (only while idle)
        if self.noise is None:
            self.noise = max(rms, 1.0)
        elif not self.in_speech:
            if rms > self.noise * self.enter_ratio:
                pass  # looks like SPEECH — must never be learned as noise
            elif rms > self.noise:
                self.noise = self.noise * 0.85 + rms * 0.15
            else:
                self.noise = self.noise * 0.995 + rms * 0.005
            self.noise = max(self.noise, 1.0)

        if not self.in_speech:
            if rms > self.noise * self.enter_ratio:
                if self._speech_since is None:
                    self._speech_since = t_ms
                elif t_ms - self._speech_since >= self.enter_ms:
                    self.in_speech = True
                    self._speech_started = self._speech_since  # when energy actually began
                    self._quiet_since = None
                    self._speech_since = None
                    return "start"
            else:
                self._speech_since = None
            return None

        # in speech: wait for a sustained quiet stretch
        if rms < self.noise * self.exit_ratio:
            if self._quiet_since is None:
                self._quiet_since = t_ms
            if t_ms - self._quiet_since >= self.exit_ms:
                self.in_speech = False
                self._speech_since = None
                quiet_at = self._quiet_since
                self._quiet_since = None
                # duration = energy span (start → first quiet frame), NOT
                # including the exit window — else a 300ms blip counts as 1.5s
                dur = quiet_at - (self._speech_started or quiet_at)
                self._speech_started = None
                if dur >= self.min_ms:
                    return "stop"
                return None  # blip — never really spoke
        else:
            self._quiet_since = None
        if t_ms - (self._speech_started or t_ms) >= self.max_ms:
            self.in_speech = False
            self._speech_started = None
            self._quiet_since = None
            return "stop"  # marathon cut
        return None


# ------------------------------------------------------------------ device listing
def list_input_devices() -> dict:
    """Input devices via sounddevice (cross-platform) or `arecord -l` (Linux)."""
    try:
        import sounddevice as sd

        devs = []
        default_in = None
        try:
            default_in = sd.default.device[0]
        except Exception:
            pass
        for i, d in enumerate(sd.query_devices()):
            if (d.get("max_input_channels") or 0) > 0:
                devs.append({
                    "index": i, "name": str(d.get("name", f"mic {i}")),
                    "default": i == default_in, "backend": "sounddevice",
                })
        if devs:
            return {"ok": True, "backend": "sounddevice", "devices": devs}
    except Exception:
        pass
    if shutil.which("arecord"):
        try:
            out = subprocess.run(
                ["arecord", "-l"], capture_output=True, text=True, timeout=5
            ).stdout
            devs = []
            for m in re.finditer(
                r"card (\d+)[^\[]*\[([^\]]+)\], device (\d+)[^\[]*\[([^\]]+)\]", out
            ):
                card, cname, dev, dname = m.groups()
                devs.append({
                    "index": len(devs), "name": f"{cname} — {dname}",
                    "device": f"plughw:{card},{dev}", "backend": "arecord",
                })
            if devs:
                return {"ok": True, "backend": "arecord", "devices": devs}
        except Exception:
            pass
    return {"ok": False, "backend": None, "devices": [],
            "error": "no microphone backend — pip install sounddevice (ya apt install alsa-utils)"}


# ------------------------------------------------------------------ native recorder
class NativeRecorder:
    """Record mic audio to a 16kHz mono WAV.

    Backends in order: sounddevice RawInputStream (own reader thread),
    `arecord` (Linux), `ffmpeg` (alsa/avfoundation/dshow). No shell, no
    attacker-controlled strings anywhere near a shell — filenames are ours.
    """

    def __init__(self, device=None):
        self.path = cache_dir() / f"voice-{uuid.uuid4().hex[:8]}.wav"
        self.device = device
        self.backend: str | None = None
        self.started_at: float | None = None
        self._proc: subprocess.Popen | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._error: str | None = None

    # ---- public API
    def start(self) -> dict:
        if self.backend:
            raise VoiceError("already recording")
        self.started_at = time.time()
        last_err = "no audio backend available"
        for attempt in (self._start_sounddevice, self._start_arecord, self._start_ffmpeg):
            try:
                attempt()
                if self.backend:
                    return {"ok": True, "backend": self.backend, "path": str(self.path)}
            except VoiceError:
                raise
            except Exception as e:  # try the next backend
                last_err = f"{type(e).__name__}: {e}"
        self.started_at = None
        raise VoiceError(f"could not start recording — {last_err}")

    def stop(self) -> dict:
        if not self.backend:
            raise VoiceError("not recording")
        backend = self.backend
        self.backend = None
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=5)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
        if self._thread is not None:
            self._stop.set()
            self._thread.join(timeout=5)
            self._thread = None
        if self._error:
            raise VoiceError(self._error)
        if not self.path.exists() or self.path.stat().st_size < 2000:
            raise VoiceError("recording produced no audio (mic muted / permission?)")
        dur = time.time() - (self.started_at or time.time())
        self.started_at = None
        return {"ok": True, "backend": backend, "path": str(self.path),
                "duration_s": round(dur, 2)}

    # ---- backends
    def _start_sounddevice(self):
        import sounddevice as sd  # noqa: F811 — may legitimately be absent

        dev = self.device if isinstance(self.device, int) else None
        wf = wave.open(str(self.path), "wb")
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)

        def reader():
            try:
                stream = sd.RawInputStream(
                    samplerate=SAMPLE_RATE, channels=1, dtype="int16", device=dev
                )
                stream.start()
            except Exception as e:  # backend dies mid-run
                self._error = f"sounddevice: {e}"
                try:
                    wf.close()
                except Exception:
                    pass
                return
            try:
                while not self._stop.is_set():
                    data, _overflow = stream.read(SAMPLE_RATE * FRAME_MS // 1000)
                    if data:
                        wf.writeframes(bytes(data))
            except Exception as e:
                self._error = f"sounddevice: {e}"
            finally:
                try:
                    stream.stop()
                    stream.close()
                except Exception:
                    pass
                try:
                    wf.close()
                except Exception:
                    pass

        self._thread = threading.Thread(target=reader, daemon=True)
        self._thread.start()
        # give the stream a beat to fail fast (bad device index etc.)
        time.sleep(0.15)
        if self._error:
            raise RuntimeError(self._error)
        self.backend = "sounddevice"

    def _arecord_device(self) -> str:
        if isinstance(self.device, str) and self.device:
            return self.device
        return "default"

    def _start_arecord(self):
        if not shutil.which("arecord"):
            raise RuntimeError("arecord not installed")
        self._proc = subprocess.Popen(
            ["arecord", "-D", self._arecord_device(), "-f", "S16_LE",
             "-r", str(SAMPLE_RATE), "-c", "1", "-t", "wav", str(self.path)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        time.sleep(0.2)
        if self._proc.poll() not in (None, 0):
            raise RuntimeError(f"arecord exited with {self._proc.returncode}")
        self.backend = "arecord"

    def _start_ffmpeg(self):
        if not shutil.which("ffmpeg"):
            raise RuntimeError("ffmpeg not installed")
        import sys as _sys

        if _sys.platform == "darwin":
            fa = ["-f", "avfoundation", "-i", ":0"]
        elif _sys.platform == "win32":
            fa = ["-f", "dshow", "-i", "audio=Microphone"]
        else:
            fa = ["-f", "alsa", "-i", "default"]
        self._proc = subprocess.Popen(
            ["ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *fa,
             "-ar", str(SAMPLE_RATE), "-ac", "1", str(self.path)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        time.sleep(0.25)
        if self._proc.poll() not in (None, 0):
            raise RuntimeError(f"ffmpeg exited with {self._proc.returncode}")
        self.backend = "ffmpeg"


# ------------------------------------------------------------------ frame iterator (VAD source)
def iter_frames(device=None, stop: threading.Event | None = None):
    """Yield (frame_bytes, rms) forever from the first working backend.

    Blocking generator — run it in a worker thread. Raises VoiceError when
    no backend can be opened (stop event checked between frames)."""
    stop = stop or threading.Event()
    # sounddevice first
    try:
        import sounddevice as sd

        dev = device if isinstance(device, int) else None
        stream = sd.RawInputStream(
            samplerate=SAMPLE_RATE, channels=1, dtype="int16", device=dev
        )
        stream.start()
        try:
            while not stop.is_set():
                data, _ = stream.read(SAMPLE_RATE * FRAME_MS // 1000)
                frame = bytes(data) if data else b""
                yield frame, frame_rms(frame)
        finally:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        return
    except Exception:
        pass
    # arecord raw on stdout
    if shutil.which("arecord"):
        dev = device if isinstance(device, str) and device else "default"
        proc = subprocess.Popen(
            ["arecord", "-D", dev, "-f", "S16_LE", "-r", str(SAMPLE_RATE),
             "-c", "1", "-t", "raw"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        try:
            while not stop.is_set():
                frame = proc.stdout.read(FRAME_BYTES)
                if not frame:
                    raise VoiceError("arecord stream ended")
                yield frame, frame_rms(frame)
        finally:
            try:
                proc.terminate()
            except Exception:
                pass
        return
    raise VoiceError("no microphone backend — pip install sounddevice or apt install alsa-utils")


# ------------------------------------------------------------------ singleton server state
_RECORDER: NativeRecorder | None = None
_REC_LOCK = threading.Lock()
_WAKE_STOP: threading.Event | None = None
_WAKE_THREAD: threading.Thread | None = None


def start_recording(device=None) -> dict:
    """One native recording at a time (409-style error when busy)."""
    global _RECORDER
    with _REC_LOCK:
        if _RECORDER is not None:
            raise VoiceError("a recording is already in progress")
        rec = NativeRecorder(device=device)
        res = rec.start()
        _RECORDER = rec
        return res


def stop_recording() -> dict:
    global _RECORDER
    with _REC_LOCK:
        if _RECORDER is None:
            raise VoiceError("not recording")
        rec, _RECORDER = _RECORDER, None
    return rec.stop()


def wake_running() -> bool:
    return _WAKE_THREAD is not None and _WAKE_THREAD.is_alive()


async def start_wake(rt, device=None) -> dict:
    """Background VAD loop: mic -> utterance WAV -> Whisper -> bus event.

    Every completed utterance is transcribed and emitted as
    `wake_transcript` ({text, duration_s}) — the FRONTEND decides whether it
    holds the wake word, so the same loop serves every browser.
    """
    global _WAKE_STOP, _WAKE_THREAD
    if wake_running():
        raise VoiceError("wake loop already running")
    stop = threading.Event()
    loop = asyncio.get_running_loop()

    async def _emit(path: Path, dur: float):
        try:
            from ..tools.media import transcribe_file

            text = await transcribe_file(path, rt.settings, rt.providers)
            await rt.bus.emit("wake_transcript", text=text.strip(), duration_s=round(dur, 2))
        except Exception as e:
            await rt.bus.emit("wake_error", error=str(e)[:300])
        finally:
            path.unlink(missing_ok=True)

    async def _fail(err: Exception):
        await rt.bus.emit("wake_error", error=str(err)[:300])

    def on_utterance(path: Path, dur: float):
        asyncio.run_coroutine_threadsafe(_emit(path, dur), loop)

    def worker():
        try:
            detector = WakeDetector()
            t_ms = 0.0
            buf: list[bytes] = []
            started = False
            started_at = 0.0
            for frame, rms in iter_frames(device, stop):
                if stop.is_set():
                    break
                t_ms += FRAME_MS
                ev = detector.feed(rms, t_ms)
                if ev == "start":
                    started, started_at, buf = True, t_ms, []
                if started:
                    buf.append(frame)
                if ev == "stop" and buf:
                    path = cache_dir() / f"voice-{uuid.uuid4().hex[:8]}.wav"
                    _write_wav(path, b"".join(buf))
                    on_utterance(path, (t_ms - started_at) / 1000.0)
                    started, buf = False, []
                if not started and buf and len(buf) > 400:  # cap idle memory
                    buf = []
        except Exception as e:
            if not stop.is_set():
                asyncio.run_coroutine_threadsafe(_fail(e), loop)

    _WAKE_STOP = stop
    _WAKE_THREAD = threading.Thread(target=worker, daemon=True, name="nixie-wake")
    _WAKE_THREAD.start()
    await rt.bus.emit("wake_started")
    return {"ok": True, "running": True}


def stop_wake() -> dict:
    global _WAKE_STOP, _WAKE_THREAD
    running = wake_running()
    if _WAKE_STOP is not None:
        _WAKE_STOP.set()
    th, _WAKE_THREAD = _WAKE_THREAD, None
    if th is not None:
        th.join(timeout=3)
    _WAKE_STOP = None
    return {"ok": True, "was_running": running}


def _write_wav(path: Path, raw: bytes) -> None:
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(raw)


# ------------------------------------------------------------------ playback (CLI)
def play_file(path: str | Path) -> bool:
    """Play an audio file with the first available player (CLI voice mode)."""
    p = str(path)
    players = (
        ["ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", p],
        ["mpv", "--no-video", "--really-quiet", p],
        ["paplay", p],
        ["aplay", "-q", p],
    )
    for cmd in players:
        if shutil.which(cmd[0]):
            try:
                subprocess.run(cmd, timeout=180, check=True)
                return True
            except Exception:
                continue
    return False
