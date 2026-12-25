"""Local durable job queue. Separate from the privacy-minimal desktop audit DB."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import shutil
import uuid
from contextlib import contextmanager
from pathlib import Path
from .memory import now

EFFORTS = {"instant": 4, "medium": 8, "high": 16, "extra_high": 24}
TERMINAL = {"answered", "delivered", "reported_done", "failed", "blocked", "cancelled", "interrupted"}


class WorkStore:
    """Single-host, single-user store; clients are not trusted with DB access."""

    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.path = self.root / "work.sqlite3"
        fd = os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, goal TEXT NOT NULL, effort TEXT NOT NULL,
                    status TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL,
                    approve_writes INTEGER NOT NULL, rounds INTEGER NOT NULL DEFAULT 0,
                    model TEXT, output TEXT, pending TEXT, network_allowed INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS work_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL,
                    at TEXT NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL,
                    FOREIGN KEY(job_id) REFERENCES jobs(id)
                );
                CREATE INDEX IF NOT EXISTS work_events_job ON work_events(job_id, seq);
            """)
            # In-place migration for existing Phase 1/2 local databases.
            if "network_allowed" not in {row[1] for row in db.execute("PRAGMA table_info(jobs)")}:
                db.execute("ALTER TABLE jobs ADD COLUMN network_allowed INTEGER NOT NULL DEFAULT 0")

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _event(db, job_id, kind, data):
        db.execute("INSERT INTO work_events(job_id,at,kind,data) VALUES(?,?,?,?)",
                   (job_id, now(), kind, json.dumps(data, ensure_ascii=False, allow_nan=False)))

    @staticmethod
    def _public(row):
        job = dict(row)
        job["approve_writes"] = bool(job["approve_writes"])
        job["network_allowed"] = bool(job["network_allowed"])
        job["pending"] = json.loads(job["pending"]) if job["pending"] else None
        return job

    def create(self, goal: str, effort: str = "medium", approve_writes: bool = False, *, repo_path: Path | None = None, new_project: bool = False, network_allowed: bool = False) -> dict:
        if not isinstance(goal, str) or not goal.strip() or len(goal) > 6000:
            raise ValueError("Goal must contain 1–6000 characters")
        if not isinstance(effort, str) or effort not in EFFORTS or type(approve_writes) is not bool or type(network_allowed) is not bool:
            raise ValueError("Invalid execution settings")
        job_id = uuid.uuid4().hex
        timestamp = now()
        repo_dir = self.root / "repositories" / job_id
        repo_info = None
        if type(new_project) is not bool or (repo_path is not None and new_project):
            raise ValueError("Choose either a repository snapshot or a new project")
        if new_project:
            from .repository import empty_project
            repo_info = empty_project(repo_dir)
        elif repo_path is not None:
            from .repository import snapshot
            repo_info = snapshot(Path(repo_path), repo_dir)
        try:
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT count(*) FROM jobs WHERE status IN ('queued','running','awaiting_approval','cancel_requested')").fetchone()[0] >= 50:
                    raise RuntimeError("Active queue is full")
                db.execute("""INSERT INTO jobs(id,goal,effort,status,created,updated,approve_writes,network_allowed)
                              VALUES(?,?,?,'queued',?,?,?,?)""",
                           (job_id, goal.strip(), effort, timestamp, timestamp, approve_writes, network_allowed))
                self._event(db, job_id, "queued", {"message": "Objective queued for the work service"})
                if repo_info:
                    self._event(db, job_id, "repository", {"message": "Source workspace prepared" if new_project else "Authorized committed source snapshot imported", **repo_info})
        except BaseException:
            if repo_info:
                shutil.rmtree(repo_dir)
            raise
        return self.get(job_id)

    def get(self, job_id: str, *, events: bool = True) -> dict:
        if not isinstance(job_id, str) or not re.fullmatch(r"[0-9a-f]{32}", job_id):
            raise ValueError("Invalid job ID")
        with self.connect() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                raise ValueError("Job not found")
            job = self._public(row)
            if events:
                job["events"] = [
                    {"seq": r["seq"], "at": r["at"], "kind": r["kind"], **json.loads(r["data"])}
                    for r in db.execute("SELECT * FROM work_events WHERE job_id=? ORDER BY seq", (job_id,))
                ]
            return job

    def list(self) -> list[dict]:
        with self.connect() as db:
            return [self._public(row) for row in db.execute("SELECT * FROM jobs ORDER BY created DESC LIMIT 50")]

    def claim(self) -> dict | None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM jobs WHERE status='queued' ORDER BY created LIMIT 1").fetchone()
            if row is None:
                return None
            job_id = row["id"]
            db.execute("UPDATE jobs SET status='running',updated=? WHERE id=?", (now(), job_id))
            self._event(db, job_id, "running", {"message": "Worker claimed objective"})
        return self.get(job_id)

    def event(self, job_id: str, kind: str, data: dict):
        with self.connect() as db:
            self._event(db, job_id, kind, data)

    def update(self, job_id: str, expected: str, status: str, message: str,
               *, output: str | None = None, pending: dict | None = None) -> bool:
        with self.connect() as db:
            changed = db.execute("""UPDATE jobs SET status=?,updated=?,output=?,pending=?
                                  WHERE id=? AND status=?""",
                                 (status, now(), output, json.dumps(pending) if pending else None, job_id, expected)).rowcount
            if changed:
                self._event(db, job_id, status, {"message": message})
            return bool(changed)

    def round(self, job_id: str, model: str) -> bool:
        with self.connect() as db:
            return bool(db.execute("""UPDATE jobs SET rounds=rounds+1,model=?,updated=?
                                   WHERE id=? AND status='running'""", (model, now(), job_id)).rowcount)

    def consume_approval(self, job_id: str, pending: dict) -> bool:
        with self.connect() as db:
            return bool(db.execute("UPDATE jobs SET pending=NULL WHERE id=? AND status='running' AND pending=?",
                                   (job_id, json.dumps(pending))).rowcount)

    def decide(self, job_id: str, allowed: bool, approval_id: str) -> dict:
        if type(allowed) is not bool or not isinstance(approval_id, str):
            raise ValueError("Approval must include the exact approval ID and a boolean")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status,pending FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None or row["status"] != "awaiting_approval" or not row["pending"]:
                raise ValueError("No pending approval")
            proposal = json.loads(row["pending"])
            if proposal["id"] != approval_id:
                raise ValueError("Approval is stale; review the current proposal")
            pending = {**proposal, "approved": True} if allowed else None
            state = "queued" if allowed else "cancelled"
            db.execute("UPDATE jobs SET status=?,updated=?,pending=? WHERE id=?",
                       (state, now(), json.dumps(pending) if pending else None, job_id))
            self._event(db, job_id, state, {"message": "Artifact write approved" if allowed else "Approval declined"})
        return self.get(job_id)

    def cancel(self, job_id: str) -> dict:
        job = self.get(job_id, events=False)
        status = job["status"]
        if status in ("queued", "awaiting_approval", "running"):
            target = "cancel_requested" if status == "running" else "cancelled"
            if not self.update(job_id, status, target, "Cancellation requested"):
                raise RuntimeError("Job state changed; refresh and retry")
        return self.get(job_id)

    def resume(self, job_id: str) -> dict:
        if not self.update(job_id, "interrupted", "queued", "User resumed interrupted objective"):
            raise ValueError("Only interrupted jobs can be resumed")
        return self.get(job_id)

    def recover_interrupted(self):
        """Call only under the exclusive worker lock; never replay pending writes."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT id,status FROM jobs WHERE status IN ('running','cancel_requested')").fetchall():
                state = "interrupted" if row["status"] == "running" else "cancelled"
                db.execute("UPDATE jobs SET status=?,updated=?,pending=NULL WHERE id=?", (state, now(), row["id"]))
                self._event(db, row["id"], state, {"message": "Previous worker exited; no automatic replay"})

    def artifact_dir(self, job_id: str) -> Path:
        self.get(job_id, events=False)
        directory = self.root / "artifacts" / job_id
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if directory.resolve() != directory:
            raise ValueError("Invalid artifact directory")
        return directory

    def repository_dir(self, job_id: str) -> Path | None:
        self.get(job_id, events=False)
        directory = self.root / "repositories" / job_id
        return directory if (directory / "manifest.json").is_file() else None

    def research_dir(self, job_id: str) -> Path:
        self.get(job_id, events=False)
        directory = self.root / "research" / job_id
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        if directory.resolve() != directory:
            raise ValueError("Invalid research directory")
        return directory
