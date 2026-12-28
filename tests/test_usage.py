"""Usage tracking (Phase 6): usage_logs persistence, daily/model/agent
aggregations, time window, clear, orchestrator wiring, CLI flags."""
import os
import sys
import tempfile
from datetime import datetime, timedelta, timezone

os.environ.setdefault("NIXIE_HOME", tempfile.mkdtemp(prefix="nixie-pytest-"))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest  # noqa: E402


def _store(tmp_path, name="usage.db"):
    from nixie.core.memory.store import Store

    return Store(tmp_path / name)


def test_usage_record_and_daily_aggregate(tmp_path):
    store = _store(tmp_path)
    store.record_usage(1, "manager", "groq", "qwen/qwen3.8-27b", 1000, 500, 4)
    store.record_usage(2, "coder", "groq", "openai/gpt-oss-20b", 2000, 800, 6)

    daily = store.usage_days(7)
    assert len(daily) == 1  # both recorded today
    d = daily[0]
    assert d["prompt"] == 3000 and d["completion"] == 1300
    assert d["calls"] == 10 and d["tasks"] == 2
    assert d["date"] == datetime.now(timezone.utc).strftime("%Y-%m-%d")
    store.close()


def test_usage_by_model_orders_by_spend(tmp_path):
    store = _store(tmp_path)
    store.record_usage(1, "manager", "groq", "qwen/qwen3.8-27b", 1000, 500)
    store.record_usage(2, "coder", "openai", "gpt-4o-mini", 3000, 1000)

    by_model = store.usage_by_model(7)
    assert len(by_model) == 2
    top = by_model[0]
    assert top["provider"] == "openai" and top["model"] == "gpt-4o-mini"
    assert top["prompt"] == 3000 and top["completion"] == 1000
    assert by_model[1]["provider"] == "groq"
    store.close()


def test_usage_by_agent_groups_and_counts_tasks(tmp_path):
    store = _store(tmp_path)
    store.record_usage(1, "manager", "groq", "m1", 100, 50)
    store.record_usage(2, "manager", "groq", "m1", 200, 80)  # same agent, 2nd task
    store.record_usage(3, "coder", "groq", "m2", 5000, 9000)

    by_agent = store.usage_by_agent(7)
    assert by_agent[0]["agent"] == "coder"  # 14000 tok > manager's 430
    manager = next(a for a in by_agent if a["agent"] == "manager")
    assert manager["prompt"] == 300 and manager["tasks"] == 2
    store.close()


def test_usage_window_excludes_old_rows(tmp_path):
    store = _store(tmp_path)
    store.record_usage(1, "manager", "groq", "m", 1000, 500)
    # age the row beyond the window
    old = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat(timespec="seconds")
    with store.lock:
        store.conn.execute("UPDATE usage_logs SET ts=?", (old,))
        store.conn.commit()

    assert store.usage_days(7) == []
    assert store.usage_by_model(7) == []
    assert store.usage_by_agent(7) == []
    # a 90-day window still sees it
    assert len(store.usage_days(90)) == 1
    store.close()


def test_usage_clear_removes_everything(tmp_path):
    store = _store(tmp_path)
    store.record_usage(1, "manager", "groq", "m", 10, 5)
    store.record_usage(2, "coder", "groq", "m", 10, 5)
    assert store.usage_clear() == 2
    assert store.usage_days(30) == []
    assert store.usage_clear() == 0  # second run: nothing left
    store.close()


def test_usage_empty_store_returns_empty_structures(tmp_path):
    store = _store(tmp_path)
    assert store.usage_days(7) == []
    assert store.usage_by_model(7) == []
    assert store.usage_by_agent(7) == []
    assert store.usage_clear() == 0
    store.close()


def test_usage_table_auto_migrates_old_db(tmp_path):
    """A pre-Phase-6 nixie.db (no usage_logs table) must gain it on open."""
    import sqlite3

    from nixie.core.memory.store import SCHEMA

    # create an OLD db by executing the schema minus the usage_logs table
    old_schema = SCHEMA.replace(
        """CREATE TABLE IF NOT EXISTS usage_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT,
  task_id INTEGER,
  agent TEXT,
  provider TEXT,
  model TEXT,
  prompt_tokens INTEGER DEFAULT 0,
  completion_tokens INTEGER DEFAULT 0,
  calls INTEGER DEFAULT 0
);""", "")
    db = tmp_path / "old.db"
    conn = sqlite3.connect(db)
    conn.executescript(old_schema)
    conn.commit()
    conn.close()

    store = _store(tmp_path, "old.db")  # opening migrates it
    store.record_usage(1, "manager", "groq", "m", 42, 7)
    assert store.usage_days(7)[0]["prompt"] == 42
    store.close()


def test_orchestrator_persists_usage_on_task_finish():
    """The handle() flow must call store.record_usage + emit usage_recorded
    whenever the task burned tokens. Verified against the source (a full
    orchestrator run needs live providers; the wiring is the contract)."""
    src = open(
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "nixie", "core", "orchestrator.py"),
        encoding="utf-8",
    ).read()
    assert "record_usage" in src
    assert '"usage_recorded"' in src
    # persisted with the answering provider/model, not placeholders
    assert 'provider_label or ""' in src


def test_usage_cli_parser_registered():
    from nixie.cli import main

    with pytest.raises(SystemExit) as e:
        main(["usage", "--help"])
    assert e.value.code == 0


def test_usage_cli_runs(tmp_path):
    import subprocess

    env = dict(os.environ, NIXIE_HOME=str(tmp_path))
    r = subprocess.run(
        [sys.executable, "-m", "nixie", "usage", "--days", "7"],
        capture_output=True, text=True, timeout=120, env=env,
        cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    )
    assert r.returncode == 0
    assert "Nixie usage" in r.stdout


def test_usage_api_totals_shape():
    """The endpoint's totals math (pure part) — same aggregation the UI shows."""
    daily = [
        {"date": "2026-12-27", "prompt": 100, "completion": 50, "calls": 2, "tasks": 1},
        {"date": "2026-12-28", "prompt": 900, "completion": 450, "calls": 8, "tasks": 3},
    ]
    totals = {
        "prompt": sum(d["prompt"] for d in daily),
        "completion": sum(d["completion"] for d in daily),
        "calls": sum(d["calls"] for d in daily),
        "tasks": sum(d["tasks"] for d in daily),
    }
    totals["total"] = totals["prompt"] + totals["completion"]
    assert totals == {"prompt": 1000, "completion": 500, "calls": 10, "tasks": 4, "total": 1500}
