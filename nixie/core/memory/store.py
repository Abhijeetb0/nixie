"""Nixie's long-term memory — a single SQLite file at ~/.nixie/data/nixie.db.

Tables:
  memories      durable facts / preferences / skills (FTS5-searchable)
  tasks         every task the crew has handled
  interactions  full transcripts
  feedback      user ratings + comments
  usage_logs    per-task token usage (Phase 6)
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS memories(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  kind TEXT NOT NULL,
  key TEXT DEFAULT '',
  value TEXT NOT NULL,
  importance REAL DEFAULT 1.0,
  hits INTEGER DEFAULT 0,
  created_at TEXT,
  updated_at TEXT
);
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT,
  title TEXT,
  agent TEXT,
  status TEXT DEFAULT 'running',
  reply TEXT DEFAULT '',
  tool_calls TEXT DEFAULT '[]',
  attachments TEXT DEFAULT '[]'
);
CREATE TABLE IF NOT EXISTS interactions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT,
  task_id INTEGER,
  agent TEXT,
  role TEXT,
  content TEXT
);
CREATE TABLE IF NOT EXISTS feedback(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT,
  task_id INTEGER,
  rating INTEGER,
  comment TEXT
);
CREATE TABLE IF NOT EXISTS usage_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ts TEXT,
  task_id INTEGER,
  agent TEXT,
  provider TEXT,
  model TEXT,
  prompt_tokens INTEGER DEFAULT 0,
  completion_tokens INTEGER DEFAULT 0,
  calls INTEGER DEFAULT 0
);
"""

MEMORY_KINDS = {"preference", "fact", "skill", "feedback"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path):
        self.path = str(path)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.conn.executescript(SCHEMA)
            self.conn.commit()
        self.fts = self._try_fts()

    def _try_fts(self) -> bool:
        try:
            with self.lock:
                self.conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5("
                    "value, key, content='memories', content_rowid='id')"
                )
                self.conn.execute(
                    "CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories "
                    "BEGIN INSERT INTO memory_fts(rowid, value, key) VALUES (new.id, new.value, new.key); END;"
                )
                self.conn.execute(
                    "CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories "
                    "BEGIN INSERT INTO memory_fts(memory_fts, rowid, value, key) "
                    "VALUES('delete', old.id, old.value, old.key); END;"
                )
                self.conn.execute(
                    "CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories "
                    "BEGIN INSERT INTO memory_fts(memory_fts, rowid, value, key) "
                    "VALUES('delete', old.id, old.value, old.key); "
                    "INSERT INTO memory_fts(rowid, value, key) VALUES (new.id, new.value, new.key); END;"
                )
                self.conn.commit()
            return True
        except Exception:
            return False

    # ------------------------------------------------------------ memories
    def add_memory(self, kind: str, value: str, key: str = "", importance: float = 1.0) -> dict:
        kind = kind if kind in MEMORY_KINDS else "fact"
        importance = max(0.5, min(10.0, float(importance)))
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO memories(kind, key, value, importance, created_at, updated_at) "
                "VALUES (?,?,?,?,?,?)",
                (kind, key or "", value, importance, _now(), _now()),
            )
            self.conn.commit()
            return self._memory_row(cur.lastrowid)

    def _memory_row(self, mid: int) -> dict:
        row = self.conn.execute("SELECT * FROM memories WHERE id=?", (mid,)).fetchone()
        return dict(row) if row else {}

    def list_memories(self, q: str = "", kind: str = "", limit: int = 200) -> list[dict]:
        sql, args = "SELECT * FROM memories WHERE 1=1", []
        if kind:
            sql += " AND kind=?"
            args.append(kind)
        if q:
            sql += " AND (value LIKE ? OR key LIKE ?)"
            args += [f"%{q}%", f"%{q}%"]
        sql += " ORDER BY importance DESC, updated_at DESC LIMIT ?"
        args.append(int(limit))
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def top_memories(self, limit: int = 14) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM memories ORDER BY importance DESC, hits DESC, updated_at DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [dict(r) for r in rows]

    def search(self, query: str, limit: int = 8) -> list[dict]:
        """FTS5 when available, LIKE fallback. Boosts importance on each hit."""
        if self.fts:
            tokens = [t for t in re.findall(r"\w+", query) if len(t) > 1][:6]
            if tokens:
                match = " OR ".join(f'"{t}"' for t in tokens)
                try:
                    with self.lock:
                        rows = self.conn.execute(
                            "SELECT m.* FROM memories m JOIN memory_fts f ON m.id=f.rowid "
                            "WHERE memory_fts MATCH ? ORDER BY rank LIMIT ?",
                            (match, int(limit)),
                        ).fetchall()
                    if rows:
                        return [self._touch(r) for r in rows]
                except Exception:
                    pass
        like = f"%{query.strip()}%"
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM memories WHERE value LIKE ? OR key LIKE ? "
                "ORDER BY importance DESC, updated_at DESC LIMIT ?",
                (like, like, int(limit)),
            ).fetchall()
            return [self._touch(r) for r in rows]

    def _touch(self, row) -> dict:
        try:
            with self.lock:
                self.conn.execute(
                    "UPDATE memories SET hits=hits+1, importance=MIN(10, importance+0.15), updated_at=? WHERE id=?",
                    (_now(), row["id"]),
                )
                self.conn.commit()
        except Exception:
            pass
        return dict(row)

    def delete_memory(self, mid: int) -> bool:
        with self.lock:
            cur = self.conn.execute("DELETE FROM memories WHERE id=?", (int(mid),))
            self.conn.commit()
            return cur.rowcount > 0

    def memory_stats(self) -> dict:
        with self.lock:
            rows = self.conn.execute(
                "SELECT kind, COUNT(*) c FROM memories GROUP BY kind"
            ).fetchall()
        return {r["kind"]: r["c"] for r in rows} | {"total": sum(r["c"] for r in rows)}

    # ------------------------------------------------------------ tasks
    def create_task(self, title: str, agent: str) -> int:
        with self.lock:
            cur = self.conn.execute(
                "INSERT INTO tasks(ts, title, agent, status) VALUES (?,?,?,'running')",
                (_now(), title[:200], agent),
            )
            self.conn.commit()
            return cur.lastrowid

    def finish_task(
        self, task_id: int, reply: str, tool_calls: list, attachments: list, status: str = "done"
    ) -> None:
        """Finish a task. status: done | failed | cancelled (stale 'running'
        rows from a crash are marked 'interrupted' at startup instead)."""
        with self.lock:
            self.conn.execute(
                "UPDATE tasks SET status=?, reply=?, tool_calls=?, attachments=? WHERE id=?",
                (
                    status if status in ("done", "failed", "cancelled", "interrupted") else "done",
                    reply,
                    json.dumps(tool_calls, ensure_ascii=False)[:60000],
                    json.dumps(attachments, ensure_ascii=False)[:60000],
                    int(task_id),
                ),
            )
            self.conn.commit()

    def clear_stale_running(self) -> int:
        """Startup recovery: a 'running' task found at boot can only be a
        leftover from a crash/force-quit — mark it 'interrupted' so the
        Requests tab never shows a task stuck in running forever.
        Returns how many rows were healed."""
        with self.lock:
            cur = self.conn.execute(
                "UPDATE tasks SET status='interrupted', "
                "reply=CASE WHEN reply='' THEN 'Nixie restart hui thi — ye task adhura reh gaya. "
                "Dobara try karo!' ELSE reply END "
                "WHERE status='running'"
            )
            self.conn.commit()
            return cur.rowcount

    def cancel_task(self, task_id: int) -> bool:
        with self.lock:
            cur = self.conn.execute(
                "UPDATE tasks SET status='cancelled' WHERE id=? AND status='running'", (int(task_id),)
            )
            self.conn.commit()
            return cur.rowcount > 0

    def get_task(self, task_id: int) -> dict | None:
        with self.lock:
            row = self.conn.execute(
                "SELECT id, ts, title, agent, status, reply, tool_calls, attachments "
                "FROM tasks WHERE id=?",
                (int(task_id),),
            ).fetchone()
            return dict(row) if row else None

    def list_tasks(self, limit: int = 50) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT id, ts, title, agent, status FROM tasks ORDER BY id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
            return [dict(r) for r in rows]

    def task_stats(self) -> dict:
        with self.lock:
            row = self.conn.execute("SELECT COUNT(*) c FROM tasks").fetchone()
            agent_rows = self.conn.execute(
                "SELECT agent, COUNT(*) c FROM tasks GROUP BY agent"
            ).fetchall()
        return {"total": row["c"] if row else 0, "by_agent": {r["agent"]: r["c"] for r in agent_rows}}

    # ------------------------------------------------------------ interactions
    def add_interaction(self, task_id: int, agent: str, role: str, content: str) -> None:
        with self.lock:
            self.conn.execute(
                "INSERT INTO interactions(ts, task_id, agent, role, content) VALUES (?,?,?,?,?)",
                (_now(), int(task_id), agent, role, content[:40000]),
            )
            self.conn.commit()

    def get_interactions(self, task_id: int) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM interactions WHERE task_id=? ORDER BY id", (int(task_id),)
            ).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------ feedback
    def add_feedback(self, task_id: int, rating: int, comment: str = "") -> None:
        with self.lock:
            self.conn.execute(
                "INSERT INTO feedback(ts, task_id, rating, comment) VALUES (?,?,?,?)",
                (_now(), int(task_id), int(rating), comment[:4000]),
            )
            self.conn.commit()

    def list_feedback(self, limit: int = 50) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT * FROM feedback ORDER BY id DESC LIMIT ?", (int(limit),)
            ).fetchall()
            return [dict(r) for r in rows]

    # ------------------------------------------------------------ usage (Phase 6)
    def record_usage(
        self, task_id: int, agent: str, provider: str, model: str,
        prompt_tokens: int, completion_tokens: int, calls: int = 0,
    ) -> None:
        """One row per finished task with any token spend — powers the Usage
        tab, `nixie usage` and the chat inline badge."""
        with self.lock:
            self.conn.execute(
                "INSERT INTO usage_logs(ts, task_id, agent, provider, model, "
                "prompt_tokens, completion_tokens, calls) VALUES (?,?,?,?,?,?,?,?)",
                (
                    _now(), int(task_id or 0), agent or "", provider or "", model or "",
                    int(prompt_tokens or 0), int(completion_tokens or 0), int(calls or 0),
                ),
            )
            self.conn.commit()

    def usage_days(self, days: int = 7) -> list[dict]:
        """Daily token totals for the last `days` days (date, prompt,
        completion, calls, tasks) — chart-ready."""
        with self.lock:
            rows = self.conn.execute(
                "SELECT substr(ts,1,10) AS d, SUM(prompt_tokens) p, "
                "SUM(completion_tokens) c, SUM(calls) n, COUNT(DISTINCT task_id) t "
                "FROM usage_logs WHERE ts >= datetime('now', ?) "
                "GROUP BY d ORDER BY d",
                (f"-{int(days)} days",),
            ).fetchall()
        return [
            {"date": r["d"], "prompt": r["p"] or 0, "completion": r["c"] or 0,
             "calls": r["n"] or 0, "tasks": r["t"] or 0}
            for r in rows
        ]

    def usage_by_model(self, days: int = 7) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT provider, model, SUM(prompt_tokens) p, SUM(completion_tokens) c, "
                "SUM(calls) n, COUNT(DISTINCT task_id) t "
                "FROM usage_logs WHERE ts >= datetime('now', ?) "
                "GROUP BY provider, model "
                "ORDER BY (SUM(prompt_tokens) + SUM(completion_tokens)) DESC",
                (f"-{int(days)} days",),
            ).fetchall()
        return [
            {"provider": r["provider"], "model": r["model"], "prompt": r["p"] or 0,
             "completion": r["c"] or 0, "calls": r["n"] or 0, "tasks": r["t"] or 0}
            for r in rows
        ]

    def usage_by_agent(self, days: int = 7) -> list[dict]:
        with self.lock:
            rows = self.conn.execute(
                "SELECT agent, SUM(prompt_tokens) p, SUM(completion_tokens) c, "
                "SUM(calls) n, COUNT(DISTINCT task_id) t "
                "FROM usage_logs WHERE ts >= datetime('now', ?) "
                "GROUP BY agent ORDER BY (SUM(prompt_tokens) + SUM(completion_tokens)) DESC",
                (f"-{int(days)} days",),
            ).fetchall()
        return [
            {"agent": r["agent"], "prompt": r["p"] or 0, "completion": r["c"] or 0,
             "calls": r["n"] or 0, "tasks": r["t"] or 0}
            for r in rows
        ]

    def usage_clear(self) -> int:
        """Wipe the usage history (DELETE /api/usage). Returns rows removed."""
        with self.lock:
            cur = self.conn.execute("DELETE FROM usage_logs")
            self.conn.commit()
            return cur.rowcount

    def close(self) -> None:
        with self.lock:
            self.conn.close()
