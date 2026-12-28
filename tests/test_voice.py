"""Voice overhaul (Phase 4): TTS strip + offline fallback, VAD wake detector,
native recording state, device listing, playback."""
import os
import sys
import tempfile
import types
from pathlib import Path

os.environ.setdefault("NIXIE_HOME", tempfile.mkdtemp(prefix="nixie-pytest-"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402


@pytest.fixture()
def clean_state():
    """Reset the module singletons between tests."""
    from nixie.core import voice as v

    yield v
    v._RECORDER = None
    v._WAKE_STOP = None
    v._WAKE_THREAD = None


# ── strip_for_tts
def test_strip_for_tts():
    from nixie.core.voice import strip_for_tts

    out = strip_for_tts("Check **this** out: https://example.com/page?a=1 — cool na?")
    assert "https://" not in out and "link" in out
    assert "*" not in out and "Check this out" in out

    # code fences become a spoken placeholder, backticks vanish
    out2 = strip_for_tts("Result:\n```python\nprint('hi')\n```\ndone")
    assert "```" not in out2 and "print" not in out2 and "Code block" in out2 and "done" in out2

    # markdown links keep their title, lose the URL
    out3 = strip_for_tts("see [the docs](https://docs.example.com) for more")
    assert "the docs" in out3 and "https" not in out3 and "example.com" not in out3

    # headings / bullets / numbering are spoken as plain text
    out4 = strip_for_tts("# Title\n- point one\n- point two\n1. first\n2. second")
    assert "#" not in out4 and "-" not in out4.split("point")[0]
    assert "Title" in out4 and "point one" in out4 and "first" in out4

    # inline code keeps its content
    assert strip_for_tts("run `nixie voice` now") == "run nixie voice now"

    # empty / None-ish input is safe
    assert strip_for_tts("") == ""
    assert strip_for_tts("   ") == ""


def test_strip_for_tts_caps_length():
    from nixie.core.voice import strip_for_tts

    assert len(strip_for_tts("word " * 5000, max_chars=800)) <= 800


# ── frame RMS
def test_frame_rms_matches_energy():
    from nixie.core.voice import frame_rms

    silence = b"\x00\x00" * 1600
    loud = b"\x7f\x7f" * 1600  # ~32767 every sample
    assert frame_rms(silence) == 0.0
    assert frame_rms(loud) > 30000
    assert frame_rms(b"") == 0.0
    assert frame_rms(b"\x01") == 0.0  # odd byte count handled


# ── WakeDetector state machine
def test_wake_detector_speech_then_silence():
    from nixie.core.voice import WakeDetector

    det = WakeDetector()
    events = []
    t = 0.0
    # 1s of quiet (noise floor ~ 100)
    for _ in range(10):
        events.append(det.feed(100.0, t)); t += 100
    # speech burst: 1.5s loud
    for _ in range(15):
        events.append(det.feed(3000.0, t)); t += 100
    # 1.5s of quiet again → utterance ends
    for _ in range(15):
        events.append(det.feed(100.0, t)); t += 100
    assert events.count("start") == 1
    assert events.count("stop") == 1
    assert det.noise is not None and det.noise < 500  # floor stayed low


def test_wake_detector_ignores_short_blips():
    from nixie.core.voice import WakeDetector

    det = WakeDetector(min_ms=400)
    events = []
    t = 0.0
    for _ in range(10):
        events.append(det.feed(100.0, t)); t += 100
    # 300ms blip — long enough to start, too short to emit an utterance
    for _ in range(3):
        events.append(det.feed(3000.0, t)); t += 100
    for _ in range(15):
        events.append(det.feed(100.0, t)); t += 100
    assert events.count("start") == 1
    assert events.count("stop") == 0  # blip dropped


def test_wake_detector_marathon_cut():
    from nixie.core.voice import WakeDetector

    det = WakeDetector(max_ms=2000)
    events = []
    t = 0.0
    for _ in range(10):
        det.feed(100.0, t); t += 100
    for _ in range(40):  # 4s of nonstop speech > max_ms
        events.append(det.feed(4000.0, t)); t += 100
    assert events.count("stop") == 1  # cut at the 2s cap


def test_wake_detector_noise_adapts():
    from nixie.core.voice import WakeDetector

    det = WakeDetector()
    # 2s of medium hum → the floor learns it
    for i in range(20):
        det.feed(900.0, i * 100)
    floor = det.noise
    assert 800 < floor < 1200
    # the same hum no longer counts as speech (below enter threshold)
    t = 2000.0
    started = None
    for i in range(30):
        ev = det.feed(900.0, t); t += 100
        if ev:
            started = ev
    assert started is None  # hum got absorbed into the noise floor


# ── device listing
def test_list_input_devices_fake_sounddevice(monkeypatch):
    from nixie.core import voice as v

    fake = types.ModuleType("sounddevice")

    def query_devices():
        return [
            {"name": "Built-in Mic", "max_input_channels": 2},
            {"name": "HDMI Out", "max_input_channels": 0},  # output — skipped
            {"name": "USB Mic", "max_input_channels": 1},
        ]

    fake.query_devices = query_devices
    fake.default = types.SimpleNamespace(device=(0, 1))
    monkeypatch.setitem(sys.modules, "sounddevice", fake)

    res = v.list_input_devices()
    assert res["ok"] is True and res["backend"] == "sounddevice"
    names = [d["name"] for d in res["devices"]]
    assert names == ["Built-in Mic", "USB Mic"]
    assert res["devices"][0]["default"] is True
    assert all(d["backend"] == "sounddevice" for d in res["devices"])


def test_list_input_devices_arecord_fallback(monkeypatch):
    from nixie.core import voice as v

    monkeypatch.setitem(sys.modules, "sounddevice", None)  # import fails
    monkeypatch.setattr(v.shutil, "which", lambda n: n == "arecord")

    arecord_out = (
        "**** List of CAPTURE Hardware Devices ****\n"
        "card 0: PCH [HDA Intel PCH], device 0: ALC257 Analog [ALC257 Analog]\n"
    )

    class _R:
        stdout = arecord_out

    monkeypatch.setattr(v.subprocess, "run", lambda *a, **k: _R())
    res = v.list_input_devices()
    assert res["ok"] is True and res["backend"] == "arecord"
    assert res["devices"] == [
        {"index": 0, "name": "HDA Intel PCH — ALC257 Analog", "device": "plughw:0,0", "backend": "arecord"}
    ]


def test_list_input_devices_none_available(monkeypatch):
    from nixie.core import voice as v

    monkeypatch.setitem(sys.modules, "sounddevice", None)
    monkeypatch.setattr(v.shutil, "which", lambda n: False)
    res = v.list_input_devices()
    assert res["ok"] is False and res["devices"] == [] and res["error"]


# ── recording singleton state
def test_recording_singleton_guards(clean_state, monkeypatch):
    from nixie.core import voice as v

    class _FakeRec:
        def __init__(self, device=None):
            self.device = device

        def start(self):
            return {"ok": True, "backend": "fake", "path": "/tmp/fake.wav"}

        def stop(self):
            return {"ok": True, "backend": "fake", "path": "/tmp/fake.wav", "duration_s": 1.2}

    monkeypatch.setattr(v, "NativeRecorder", _FakeRec)
    res = v.start_recording(device=3)
    assert res["ok"] is True
    # second start while busy → VoiceError (the API maps this to 409)
    with pytest.raises(v.VoiceError, match="already"):
        v.start_recording()
    out = v.stop_recording()
    assert out["ok"] is True and out["duration_s"] == 1.2
    # stop with nothing running → VoiceError
    with pytest.raises(v.VoiceError, match="not recording"):
        v.stop_recording()


def test_native_recorder_no_backend_error():
    from nixie.core.voice import NativeRecorder, VoiceError

    rec = NativeRecorder()
    with pytest.raises(VoiceError, match="could not start recording"):
        rec.start()
    assert rec.backend is None
    with pytest.raises(VoiceError, match="not recording"):
        rec.stop()


# ── playback
def test_play_file_first_player_wins(monkeypatch):
    from nixie.core import voice as v

    calls = []
    monkeypatch.setattr(v.shutil, "which", lambda n: n == "ffplay")
    monkeypatch.setattr(v.subprocess, "run", lambda cmd, **k: calls.append(cmd) or types.SimpleNamespace(returncode=0))
    assert v.play_file("/tmp/a.mp3") is True
    assert len(calls) == 1 and calls[0][0] == "ffplay"


def test_play_file_no_players(monkeypatch):
    from nixie.core import voice as v

    monkeypatch.setattr(v.shutil, "which", lambda n: False)
    assert v.play_file("/tmp/a.mp3") is False


# ── TTS: strip + offline fallback chain
def test_speak_text_edge_success(monkeypatch, tmp_path):
    """A working edge-tts writes the mp3 directly — no offline fallback."""
    from nixie.tools import media as m
    from nixie.core.config import cache_dir

    monkeypatch.setattr(m, "cache_dir", lambda: tmp_path)
    fake = types.ModuleType("edge_tts")

    class _Comm:
        def __init__(self, text, voice):
            fake.last_text = text
            fake.last_voice = voice

        async def save(self, out):
            Path(out).write_bytes(b"\x00" * 500)  # big enough

    fake.Communicate = _Comm
    monkeypatch.setitem(sys.modules, "edge_tts", fake)

    import asyncio

    out = asyncio.run(m.speak_text("**Bold** reply with https://example.com link", {"tts": {}}))
    assert out.name.startswith("tts-") and out.suffix == ".mp3"
    # the spoken text was STRIPPED before synthesis
    assert fake.last_text == "Bold reply with link link"


def test_speak_text_falls_back_to_espeak(monkeypatch, tmp_path):
    """edge-tts failure (offline laptop) → espeak-ng speaks the stripped text."""
    from nixie.tools import media as m

    monkeypatch.setattr(m, "cache_dir", lambda: tmp_path)
    # import edge_tts raises → offline path
    monkeypatch.setitem(sys.modules, "edge_tts", None)
    monkeypatch.setattr(m, "has_ffmpeg", lambda: False)

    seen = {}

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        Path(cmd[cmd.index("-w") + 1]).write_bytes(b"RIFF" + b"\x00" * 500)
        return types.SimpleNamespace(returncode=0)

    monkeypatch.setattr(m.shutil, "which", lambda n: n == "espeak-ng")
    monkeypatch.setattr(m.subprocess, "run", fake_run)

    import asyncio

    out = asyncio.run(m.speak_text("# Heading\n`code` and https://x.io", {"tts": {}}))
    assert out.suffix == ".wav" and out.exists()
    # espeak got the CLEANED text, not the markdown
    espeak_text = seen["cmd"][-1]
    assert espeak_text == "Heading code and link"


def test_speak_text_no_engine_at_all(monkeypatch, tmp_path):
    from nixie.tools import media as m

    monkeypatch.setattr(m, "cache_dir", lambda: tmp_path)
    monkeypatch.setitem(sys.modules, "edge_tts", None)
    monkeypatch.setattr(m.shutil, "which", lambda n: False)

    import asyncio

    with pytest.raises(RuntimeError, match="espeak-ng"):
        asyncio.run(m.speak_text("hello", {"tts": {}}))


def test_speak_text_empty_after_strip(monkeypatch, tmp_path):
    from nixie.tools import media as m

    monkeypatch.setattr(m, "cache_dir", lambda: tmp_path)
    import asyncio

    with pytest.raises(RuntimeError, match="nothing to speak"):
        asyncio.run(m.speak_text("   ", {"tts": {}}))


# ── API-level regexes
def test_tts_regex_accepts_offline_wav():
    from nixie.server.api import _TTS_NAME_RE

    assert _TTS_NAME_RE.fullmatch("tts-aabbccdd.wav")
    assert _TTS_NAME_RE.fullmatch("tts-aabbccdd.mp3")
    assert not _TTS_NAME_RE.fullmatch("audio-aabbccdd.wav")
    assert not _TTS_NAME_RE.fullmatch("../tts-aabbccdd.wav")


def test_voice_file_regex():
    from nixie.core.voice import _VOICE_NAME_RE

    assert _VOICE_NAME_RE.fullmatch("voice-aabbccdd.wav")
    assert not _VOICE_NAME_RE.fullmatch("voice-aabbccdd.mp3")
    assert not _VOICE_NAME_RE.fullmatch("../voice-aabbccdd.wav")


# ── CLI helpers
def test_voice_device_parsing():
    from nixie.cli import _voice_device

    assert _voice_device("2") == 2
    assert _voice_device("plughw:1,0") == "plughw:1,0"
    assert _voice_device(None) is None
    assert _voice_device("") is None


def test_cli_voice_parser_registered():
    from nixie.cli import main
    import argparse  # noqa: F401

    # --help exits before touching the mic / Runtime
    with pytest.raises(SystemExit) as e:
        main(["voice", "--help"])
    assert e.value.code == 0
