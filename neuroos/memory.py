"""Privacy-minimal, local SQLite audit memory; no screen or typed text at rest."""
from __future__ import annotations
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Memory:
    def __init__(self, path: str | Path = "memory/neuroos.sqlite3"):
        self.path = str(path)
        if self.path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, mode TEXT, started TEXT, ended TEXT, status TEXT
            );
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, at TEXT,
                kind TEXT, outcome TEXT, duration_ms REAL
            );
        """)
        self.db.commit()

    def begin(self, run_id: str, mode: str) -> None:
        with self.db:
            self.db.execute("INSERT INTO runs VALUES (?, ?, ?, NULL, 'running')", (run_id, mode, now()))

    def event(self, run_id: str, kind: str, outcome: str, duration_ms: float = 0) -> None:
        with self.db:
            self.db.execute("INSERT INTO events(run_id,at,kind,outcome,duration_ms) VALUES(?,?,?,?,?)",
                            (run_id, now(), kind, outcome, duration_ms))

    def end(self, run_id: str, status: str) -> None:
        with self.db:
            self.db.execute("UPDATE runs SET ended=?,status=? WHERE id=?", (now(), status, run_id))

    def summary(self) -> dict:
        statuses = Counter(row[0] for row in self.db.execute("SELECT status FROM runs"))
        recent = [dict(zip(("id", "mode", "started", "ended", "status"), row))
                  for row in self.db.execute("SELECT * FROM runs ORDER BY started DESC LIMIT 8")]
        return {"runs": sum(statuses.values()), "statuses": dict(statuses), "recent": recent}

    def recall(self, mode: str) -> dict:
        """Aggregate prior outcomes without retrieving user text or screenshots."""
        rows = self.db.execute(
            "SELECT status,COUNT(*) FROM runs WHERE mode=? AND ended IS NOT NULL GROUP BY status",
            (mode,)
        ).fetchall()
        return dict(rows)

    def close(self) -> None:
        self.db.close()
