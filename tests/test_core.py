"""Unit tests: memory store, shell gate, agent defs, scraper parsing."""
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


# ───────────────────────────── memory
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


# ───────────────────────────── shell gate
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


# ───────────────────────────── agent/tool registry
def test_all_agent_tools_exist():
    missing = []
    for d in BUILTIN_AGENT_DEFS:
        for t in d["tools"]:
            if t not in TOOLS:
                missing.append((d["key"], t))
    assert not missing, f"missing tools: {missing}"


def test_seven_agents_defined():
    assert len(BUILTIN_AGENT_DEFS) == 7
    keys = {d["key"] for d in BUILTIN_AGENT_DEFS}
    assert keys == {"manager", "coder", "writer", "scraper", "researcher", "analyst", "translator"}


def test_tool_count():
    assert len(TOOLS) >= 25


# ───────────────────────────── scraper parsing (no network)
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


# ───────────────────────────── config
def test_default_settings():
    from nixie.core.config import DEFAULT_SETTINGS, load_settings

    assert load_settings()["default_provider"] == DEFAULT_SETTINGS["default_provider"]
    assert len(DEFAULT_SETTINGS["bindings"]) == 7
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
