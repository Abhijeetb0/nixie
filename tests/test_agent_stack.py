"""Agent stack tests: loop caps, GTK mic permission hook, provider bindings,
token budget, model fallbacks (Phases 1-2)."""
import os
import sys
import tempfile

os.environ.setdefault("NIXIE_HOME", tempfile.mkdtemp(prefix="nixie-pytest-"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402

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
