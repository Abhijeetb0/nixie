"""Diagnostics engine (Phase 5): report shape, deep pings, self-repair
actions, log error extraction, launcher install, doctor CLI flags."""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("NIXIE_HOME", tempfile.mkdtemp(prefix="nixie-pytest-"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402


# ── report shape
def test_fast_report_shape():
    from nixie.core.diagnostics import run_diagnostics

    rep = run_diagnostics(deep=False)
    assert isinstance(rep["ok"], bool)
    assert rep["deep"] is False
    assert rep["checked_at"]
    assert isinstance(rep["checks"], list) and len(rep["checks"]) >= 10
    for c in rep["checks"]:
        assert set(c) >= {"name", "label", "ok", "detail", "optional"}
        assert isinstance(c["ok"], bool) and isinstance(c["optional"], bool)
    # summary counts agree with the checks
    s = rep["summary"]
    assert s["total"] == len(rep["checks"])
    assert s["failed"] == sum(1 for c in rep["checks"] if not c["ok"])
    # known groups present
    names = [c["name"] for c in rep["checks"]]
    assert any(n.startswith("dep:") for n in names)
    assert any(n.startswith("voice:") for n in names)
    assert any(n.startswith("data:") for n in names)
    assert "errors" in rep


def test_ok_flag_only_counts_required_checks():
    from nixie.core.diagnostics import run_diagnostics

    rep = run_diagnostics(deep=False)
    required_bad = [c for c in rep["checks"] if not c["ok"] and not c["optional"]]
    assert rep["ok"] == (len(required_bad) == 0)
    assert rep["summary"]["failed_required"] == len(required_bad)


# ── deep mode with fake providers
def test_deep_report_pings_providers(monkeypatch):
    from nixie.core import diagnostics as d

    calls = []

    class _Prov:
        name = "groq"

        async def ping(self):
            calls.append("ping")
            return True, "3 models"

    class _Reg:
        def all(self):
            return [
                {"name": "groq", "label": "Groq", "has_key": True},
                {"name": "nokey", "label": "NoKey", "has_key": False},  # skipped
            ]

        def get(self, n):
            return _Prov() if n == "groq" else None

    monkeypatch.setattr(d, "_probe_chromium_launch",
                        lambda: d._check("deep:chromium", "Chromium launch probe", True, "stubbed"))
    rep = d.run_diagnostics(deep=True, providers=_Reg())
    names = [c["name"] for c in rep["checks"]]
    assert "deep:ping:groq" in names
    assert "deep:ping:nokey" not in names  # keyless providers aren't pinged
    assert "deep:chromium" in names
    ping = next(c for c in rep["checks"] if c["name"] == "deep:ping:groq")
    assert ping["ok"] is True and "ms" in ping["detail"]
    assert calls == ["ping"]
    assert rep["deep"] is True


def test_deep_report_no_providers_at_all(monkeypatch):
    from nixie.core import diagnostics as d

    class _EmptyReg:
        def all(self):
            return []

        def get(self, n):
            return None

    monkeypatch.setattr(d, "_probe_chromium_launch",
                        lambda: d._check("deep:chromium", "Chromium launch probe", True, "stubbed"))
    rep = d.run_diagnostics(deep=True, providers=_EmptyReg())
    assert any(c["name"] == "deep:providers" and not c["ok"] for c in rep["checks"])


# ── log error extraction
def test_recent_errors_reads_log_tail(monkeypatch, tmp_path):
    from nixie.core import diagnostics as d

    monkeypatch.setenv("NIXIE_HOME", str(tmp_path))
    log = tmp_path / "logs" / "nixie.log"
    log.parent.mkdir(parents=True)
    log.write_text(
        "2026-12-28 10:00:00 INFO nixie: fine\n"
        "2026-12-28 10:00:01 ERROR nixie: boom one\n"
        "2026-12-28 10:00:02 INFO nixie: fine\n"
        "2026-12-28 10:00:03 ERROR nixie: boom two\n",
        encoding="utf-8",
    )
    errs = d.recent_errors()
    assert errs == ["2026-12-28 10:00:01 ERROR nixie: boom one",
                    "2026-12-28 10:00:03 ERROR nixie: boom two"]
    # limit respected
    assert len(d.recent_errors(limit=1)) == 1


def test_recent_errors_no_log_file(monkeypatch, tmp_path):
    from nixie.core import diagnostics as d

    monkeypatch.setenv("NIXIE_HOME", str(tmp_path))
    assert d.recent_errors() == []


# ── self-repair actions
def test_self_repair_heal_tasks():
    from nixie.core import diagnostics as d
    from nixie.core.config import DB_PATH
    from nixie.core.memory.store import Store

    store = Store(DB_PATH)
    tid = store.create_task("zombie task", "manager")  # left as 'running'
    store.close()

    res = d.self_repair(["heal_tasks"])
    assert res["ok"] is True and "heal_tasks" in res["ran"]
    assert "interrupted" in res["results"]["heal_tasks"]["detail"]

    store = Store(DB_PATH)
    assert store.get_task(tid)["status"] == "interrupted"
    store.close()


def test_self_repair_purge_cache(tmp_path):
    from nixie.core import diagnostics as d
    from nixie.core.config import cache_dir

    old = cache_dir() / "tts-deadbeef.mp3"
    old.write_bytes(b"x" * 300)
    fresh = cache_dir() / f"tts-fresh{uuid8()}.mp3"
    fresh.write_bytes(b"x" * 300)
    # make `old` older than the purge window, keep `fresh` new
    stale_ts = time.time() - 25 * 3600
    os.utime(old, (stale_ts, stale_ts))

    res = d.self_repair(["purge_cache"])
    assert res["ok"] is True
    assert not old.exists()
    assert fresh.exists()
    fresh.unlink(missing_ok=True)


def uuid8():
    import uuid

    return uuid.uuid4().hex[:8]


def test_self_repair_heal_settings(tmp_path, monkeypatch):
    from nixie.core import diagnostics as d
    from nixie.core import config

    monkeypatch.setattr(config, "SETTINGS_PATH", tmp_path / "settings.json")
    (tmp_path / "settings.json").write_text(
        '{"bindings": {"manager": {"provider": "groq", "model": "llama-3.3-70b-versatile"}}}',
        encoding="utf-8",
    )
    res = d.self_repair(["heal_settings"])
    assert res["ok"] is True
    saved = (tmp_path / "settings.json").read_text(encoding="utf-8")
    assert "llama-3.3-70b-versatile" not in saved
    assert "qwen/qwen3.8-27b" in saved


def test_self_repair_unknown_action_is_skipped():
    from nixie.core import diagnostics as d

    res = d.self_repair(["nope"])
    assert res["ok"] is False  # nothing actually ran
    assert res["skipped"] == ["nope"] and res["ran"] == []


def test_self_repair_lists_actions():
    from nixie.core.diagnostics import list_repairs

    repairs = list_repairs()
    ids = {r["id"] for r in repairs}
    assert ids == {"heal_tasks", "purge_cache", "heal_settings", "install_launcher"}
    for r in repairs:
        assert r["label"] and r["description"]


def test_install_launcher_writes_desktop_file(tmp_path):
    from nixie.core.diagnostics import install_launcher, launcher_path

    ok, detail = install_launcher(home=tmp_path)
    assert ok is True
    p = launcher_path(home=tmp_path)
    assert p.is_file()
    text = p.read_text(encoding="utf-8")
    assert "[Desktop Entry]" in text and "Exec=nixie app" in text and "Name=Nixie" in text


def test_launcher_check_only_on_linux():
    from nixie.core import diagnostics as d
    import sys as _sys

    check = d._check_launcher()
    if _sys.platform.startswith("linux"):
        assert check is not None and check["name"] == "launcher"
        # the launcher repair IS advertised as fixable
        assert check.get("fix") == "install_launcher"
    else:
        assert check is None


# ── CLI
def test_doctor_flags_registered():
    from nixie.cli import main

    with pytest.raises(SystemExit) as e:
        main(["doctor", "--help"])
    assert e.value.code == 0


def test_doctor_runs_and_exits(tmp_path):
    """The real doctor run against a tmp NIXIE_HOME — must produce a report
    and exit 0/1 without crashing (no --fix → no interactive prompt)."""
    import subprocess

    env = dict(os.environ, NIXIE_HOME=str(tmp_path))
    r = subprocess.run(
        [sys.executable, "-m", "nixie", "doctor"],
        capture_output=True, text=True, timeout=180, env=env, cwd=os.getcwd(),
    )
    assert r.returncode in (0, 1)
    assert "Nixie doctor" in r.stdout
    assert "─" in r.stdout  # grouped check output
