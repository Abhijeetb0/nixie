"""Final UI polish (Phase 7): safe markdown rendering, cancel/retry wiring,
status badges, error banner, performance presets, timeout contract."""
import json
import os
import re
import subprocess
import sys
import tempfile

os.environ.setdefault("NIXIE_HOME", tempfile.mkdtemp(prefix="nixie-pytest-"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CHAT_JS = os.path.join(ROOT, "nixie", "server", "static", "js", "chat.js")
PANELS_JS = os.path.join(ROOT, "nixie", "server", "static", "js", "panels.js")


def _chat_src() -> str:
    return open(CHAT_JS, encoding="utf-8").read()


# The esc() dependency, exactly as api.js defines it — the stub node runs with.
_ESC_STUB = (
    "const esc = (s) => String(s ?? \"\").replace(/[&<>\"']/g, (c) => ({"
    '"&":"&amp;","<":"&lt;",">":"&gt;","\'":"&#39;","\\u0022":"\\u0022"'
    "}[c]));"
)


def _run_markdown(cases: list[str]) -> list[str]:
    """Extract renderMarkdown from chat.js and run it on the cases in node."""
    src = _chat_src()
    m = re.search(r"function renderMarkdown\(text\) \{[\s\S]*?\n\}", src)
    assert m, "renderMarkdown not found in chat.js"
    node_code = (
        _ESC_STUB.replace('\"', '"').replace('"\\u0022"', '"\\""')
        + "\n" + m.group(0) + "\n"
        + "console.log(JSON.stringify(process.argv.slice(1).map(renderMarkdown)));"
    )
    r = subprocess.run(
        ["node", "-e", node_code, *cases],
        capture_output=True, text=True, timeout=60,
    )
    assert r.returncode == 0, f"node failed: {r.stderr[:400]}"
    return json.loads(r.stdout)


def test_markdown_renders_rich_text():
    out = _run_markdown([
        "**bold** and *italic*",
        "# Title\n## Sub\n### Deep",
        "- alpha\n- beta",
        "`inline code`",
        "see [the docs](https://example.com/page) now",
    ])
    assert "<b>bold</b>" in out[0] and "<i>italic</i>" in out[0]
    assert '<div class="md-h1">Title</div>' in out[1]
    assert '<div class="md-li">• alpha</div>' in out[2]
    assert '<code class="md-code">inline code</code>' in out[3]
    assert '<a href="https://example.com/page" target="_blank" rel="noopener noreferrer">the docs</a>' in out[4]


def test_markdown_escapes_html_injection():
    """Agent output is untrusted — script/img/onerror must stay inert text."""
    out = _run_markdown([
        "<script>alert(1)</script>",
        "<img src=x onerror=alert(1)>",
        "[click](javascript:alert(1))",
        "```\n<script>inside code fence</script>\n```",
    ])
    assert "<script>" not in out[0] and "&lt;script&gt;" in out[0]
    assert "<img" not in out[1] and "&lt;img" in out[1]
    # javascript: URLs are not linkified (only https?:// matches)
    assert "javascript:" in out[2] and "<a href" not in out[2]
    # inside a code fence the raw text is escaped but preserved
    assert "<script>" not in out[3] and "&lt;script&gt;inside code fence&lt;/script&gt;" in out[3]
    assert '<pre class="md-pre">' in out[3]


def test_markdown_code_fence_not_formatted_inside():
    """Bold/list rules must NOT rewrite content inside ``` fences."""
    out = _run_markdown(["```\n**not bold**\n- not a list\n```"])
    assert "**not bold**" in out[0] and "<b>" not in out[0]
    assert "- not a list" in out[0] and "md-li" not in out[0]


def test_send_flow_has_cancel_retry_and_timeout():
    src = _chat_src()
    # cancellable request
    assert "AbortController" in src and "activeAbort?.abort()" in src
    assert "signal: activeAbort.signal" in src
    # hard timeout contract
    assert "5 * 60 * 1000" in src
    # stop button: ➤ flips to ⏹ while sending
    assert 'sendBtn.textContent = "⏹"' in src
    assert "if (sending) { activeAbort?.abort(); return; }" in src
    # retry resends the last payload
    assert "lastPayload = { text, agent }" in src
    assert '"🔄 Retry"' in src
    # error banner
    assert "showErrorBanner" in src and 'chat-error-banner' in src
    # status badges for partial/failed
    assert '"⚠ partial", "warn"' in src and '"❌ failed", "bad"' in src
    # replies render through the safe markdown path
    assert "body.innerHTML = renderMarkdown(reply)" in src
    # errors stay plain-text (never markdown-rendered)
    assert "body.textContent = reply" in src


def test_performance_presets_wired():
    src = open(PANELS_JS, encoding="utf-8").read()
    assert "set-preset" in src
    for name in ("fast", "balanced", "deep"):
        assert f"{name}:" in src
    # every preset sets routing + budget + both timeouts together
    assert 'routing_mode: "direct"' in src
    assert 'max_task_tokens: 80000' in src
    assert 'subtask_timeout_s: 90' in src and 'task_timeout_s: 300' in src
    # the preset control exists in the settings markup
    html = open(os.path.join(ROOT, "nixie", "server", "static", "index.html"), encoding="utf-8").read()
    assert 'id="set-preset"' in html
    for opt in ("fast", "balanced", "deep"):
        assert f'value="{opt}"' in html


def test_preset_keys_in_both_languages():
    src = open(os.path.join(ROOT, "nixie", "server", "static", "js", "i18n.js"), encoding="utf-8").read()
    assert src.count('"set.preset"') == 2  # en + hi


def test_phase7_styles_present():
    css = open(os.path.join(ROOT, "nixie", "server", "static", "style.css"), encoding="utf-8").read()
    for cls in (".md-pre", ".md-code", ".md-h1", ".md-li", ".status-badge.warn",
                ".status-badge.bad", ".chat-banner.err", ".retry-btn"):
        assert cls in css, f"{cls} missing from style.css"
