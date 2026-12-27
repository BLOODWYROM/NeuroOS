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
from .queue_signal import notify

EFFORTS = {"instant": 4, "medium": 8, "high": 16, "extra_high": 24}
TERMINAL = {"answered", "delivered", "reported_done", "failed", "blocked", "cancelled", "interrupted"}
NOTIFIABLE = tuple(sorted(TERMINAL | {"awaiting_approval"}))


class WorkStore:
    """Single-host, single-user store; clients are not trusted with DB access."""

    def __init__(self, root: str | Path):
        self.root = Path(root).expanduser().resolve()
        self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.path = self.root / "work.sqlite3"
        fd = os.open(self.path, os.O_CREAT | os.O_WRONLY, 0o600)
        os.close(fd)
        hosted_enabled=True
        if (self.root.name=="work" and re.fullmatch(r"[0-9a-f]{32}",self.root.parent.name)
                and self.root.parent.parent.name=="tenants"):
            identity_path=self.root.parent.parent.parent/"identity.sqlite3"
            # Hosted identity is authoritative when disabled, including
            # legacy stores whose gate table was just migrated.
            identity=None
            try:
                identity=sqlite3.connect(identity_path.as_uri()+"?mode=ro",uri=True,timeout=2)
                allowed=identity.execute("SELECT enabled FROM users WHERE id=?",(self.root.parent.name,)).fetchone()
            except sqlite3.Error:
                allowed=None
            finally:
                if identity is not None:identity.close()
            hosted_enabled=bool(allowed and allowed[0]==1)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS workspace_gate(
                    id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL CHECK(enabled IN (0,1))
                );
                INSERT OR IGNORE INTO workspace_gate VALUES(1,1);
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, goal TEXT NOT NULL, effort TEXT NOT NULL,
                    status TEXT NOT NULL, created TEXT NOT NULL, updated TEXT NOT NULL,
                    approve_writes INTEGER NOT NULL, rounds INTEGER NOT NULL DEFAULT 0,
                    model TEXT, output TEXT, pending TEXT, network_allowed INTEGER NOT NULL DEFAULT 0
                );
                CREATE INDEX IF NOT EXISTS jobs_recent ON jobs(created DESC);
                CREATE INDEX IF NOT EXISTS jobs_claim ON jobs(status,created);
                CREATE TABLE IF NOT EXISTS work_events (
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, job_id TEXT NOT NULL,
                    at TEXT NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL,
                    FOREIGN KEY(job_id) REFERENCES jobs(id)
                );
                CREATE INDEX IF NOT EXISTS work_events_job ON work_events(job_id, seq);
                CREATE INDEX IF NOT EXISTS work_events_kind ON work_events(kind,seq);
                CREATE TABLE IF NOT EXISTS notification_reads(
                    seq INTEGER PRIMARY KEY REFERENCES work_events(seq) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS model_budget(
                    day TEXT PRIMARY KEY, local_calls INTEGER NOT NULL DEFAULT 0,
                    remote_calls INTEGER NOT NULL DEFAULT 0, reserved_usd TEXT NOT NULL DEFAULT '0'
                );
                CREATE TABLE IF NOT EXISTS voice_requests(
                    id TEXT PRIMARY KEY, job_id TEXT, cancelled INTEGER NOT NULL DEFAULT 0,
                    created TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS work_inputs(
                    job_id TEXT NOT NULL,name TEXT NOT NULL,kind TEXT NOT NULL,content BLOB NOT NULL,sha256 TEXT NOT NULL,
                    PRIMARY KEY(job_id,name)
                );
            """)
            # In-place migration for existing Phase 1/2 local databases.
            db.execute("BEGIN IMMEDIATE")
            columns={row[1] for row in db.execute("PRAGMA table_info(jobs)")}
            migrations={"connection_id":"TEXT","computer_mode":"TEXT","network_allowed":"INTEGER NOT NULL DEFAULT 0","memory_enabled":"INTEGER NOT NULL DEFAULT 0",
                        "parent_id":"TEXT","agent_id":"TEXT","agent_instructions":"TEXT","schedule_id":"TEXT","requested_model":"TEXT","connector_allowed":"INTEGER NOT NULL DEFAULT 0","skill_id":"TEXT","skill_instructions":"TEXT","connected_provider":"TEXT","direct_chat":"INTEGER NOT NULL DEFAULT 0","project_id":"TEXT","trigger_id":"TEXT","external_model_allowed":"INTEGER NOT NULL DEFAULT 0","mcp_allowed":"INTEGER NOT NULL DEFAULT 0","connected_write_allowed":"INTEGER NOT NULL DEFAULT 0",
                        "deep_research":"INTEGER NOT NULL DEFAULT 0"}
            for name,definition in migrations.items():
                if name not in columns:
                    db.execute(f"ALTER TABLE jobs ADD COLUMN {name} {definition}")
        if not hosted_enabled:self.set_execution_enabled(False)

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def execution_enabled(db):
        row=db.execute("SELECT enabled FROM workspace_gate WHERE id=1").fetchone()
        return bool(row and row[0]==1)

    @staticmethod
    def require_execution(db):
        if not WorkStore.execution_enabled(db):
            raise ValueError("Workspace execution is disabled by the operator")

    def set_execution_enabled(self, enabled):
        """Durably quarantine claims, admissions and pending approvals at the DB boundary."""
        if type(enabled) is not bool:
            raise ValueError("Invalid workspace state")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE workspace_gate SET enabled=? WHERE id=1",(enabled,))
            if not enabled:
                # PersonalStore exists for hosted tenants; avoid re-enabling
                # schedules or trigger authorizations on account recovery.
                for table in ("schedules","triggers"):
                    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(table,)).fetchone():
                        db.execute("UPDATE "+table+" SET enabled=0")
                for row in db.execute("SELECT id,status FROM jobs WHERE status IN ('queued','running','awaiting_approval','paused','pause_requested')").fetchall():
                    target="cancel_requested" if row["status"] in ("running","pause_requested") else "cancelled"
                    db.execute("UPDATE jobs SET status=?,updated=?,pending=NULL WHERE id=?",(target,now(),row["id"]))
                    self._event(db,row["id"],target,{"message":"Account access disabled by operator"})

    @staticmethod
    def _event(db, job_id, kind, data):
        db.execute("INSERT INTO work_events(job_id,at,kind,data) VALUES(?,?,?,?)",
                   (job_id, now(), kind, json.dumps(data, ensure_ascii=False, allow_nan=False)))

    @staticmethod
    def _public(row):
        job = dict(row)
        job["approve_writes"] = bool(job["approve_writes"])
        job["network_allowed"] = bool(job["network_allowed"])
        job["memory_enabled"] = bool(job["memory_enabled"])
        job["connector_allowed"] = bool(job["connector_allowed"])
        job["direct_chat"]=bool(job["direct_chat"])
        job["external_model_allowed"]=bool(job["external_model_allowed"])
        job["mcp_allowed"]=bool(job["mcp_allowed"])
        job["connected_write_allowed"]=bool(job["connected_write_allowed"])
        job["deep_research"] = bool(job["deep_research"])
        job["pending"] = json.loads(job["pending"]) if job["pending"] else None
        return job

    def create(self, goal: str, effort: str = "medium", approve_writes: bool = False, *, repo_path: Path | None = None, new_project: bool = False, network_allowed: bool = False, memory_enabled: bool = False, parent_id: str | None = None, agent_id: str | None = None, requested_model: str | None = None, connector_allowed: bool = False, attachments=None, skill_id=None, connected_provider=None, direct_chat=False, project_id=None, external_model_allowed=False, mcp_allowed=False, connected_write_allowed=False, connection_id=None, deep_research=False, continue_source=False, reuse_files=None, output_check=None, computer_mode=None, voice_request_id=None) -> dict:
        if voice_request_id is not None and (not isinstance(voice_request_id,str) or not re.fullmatch(r"[0-9a-f]{32}",voice_request_id)):
            raise ValueError("Invalid voice request ID")
        if not isinstance(goal, str) or not goal.strip() or len(goal) > 6000:
            raise ValueError("Goal must contain 1–6000 characters")
        from .workflow import select_outputs, short_chat, simple_calculation
        required = select_outputs(goal, output_check)
        if computer_mode not in (None,"manual","agent"):
            raise ValueError("Invalid computer mode")
        if computer_mode and any((direct_chat,network_allowed,mcp_allowed,external_model_allowed,
                                  connector_allowed,connected_provider,requested_model,deep_research)):
            raise ValueError("Desktop requires offline tool mode and automatic local model selection")
        if required and direct_chat:
            raise ValueError("Use tool mode to generate an output file")
        calculation = None
        if (output_check == "auto" and effort in ("auto", "instant") and direct_chat is False
                and not required and not any((computer_mode, attachments, agent_id, skill_id,
                    memory_enabled, repo_path, new_project, network_allowed, connected_provider,
                    connector_allowed, mcp_allowed, requested_model, continue_source, reuse_files))):
            if parent_id is None:
                calculation = simple_calculation(goal)
            if not calculation and short_chat(goal):
                direct_chat = parent_id is None or self.get(parent_id, events=False)["direct_chat"]
        if type(continue_source) is not bool or (continue_source and (new_project or repo_path is not None or direct_chat)):
            raise ValueError("Choose one source workspace and use tool mode")
        if continue_source or reuse_files is not None:
            if not parent_id or network_allowed or connector_allowed or connected_provider or external_model_allowed or mcp_allowed:
                raise ValueError("Continue files only from a finished parent in an offline local objective")
            if self.get(parent_id, events=False)["status"] not in TERMINAL - {"interrupted"}:
                raise ValueError("Finish the parent objective first")
        if reuse_files is not None:
            import base64
            from .work_tools import Workspace
            from .repository import digest as file_digest
            if not isinstance(reuse_files,list) or not 1 <= len(reuse_files) <= 3:
                raise ValueError("Select 1–3 earlier artifacts")
            if attachments is not None and not isinstance(attachments,list):
                raise ValueError("Invalid attachments")
            attachments = list(attachments or [])
            old_files = Workspace(self.artifact_dir(parent_id))
            for file in reuse_files:
                if not isinstance(file,dict) or set(file) != {"name","sha256"}:
                    raise ValueError("Select a named revision by hash")
                data = old_files.read(file["name"])
                if file_digest(data) != file["sha256"]:
                    raise ValueError("Artifact changed, select the revision again")
                attachments.append({"name":file["name"], "base64":base64.b64encode(data).decode("ascii")})
        if type(deep_research) is not bool or (deep_research and not network_allowed):
            raise ValueError("Deep research requires explicit public web permission")
        if effort=="auto" and (deep_research or len(required)>1):
            effort="extra_high"
        if effort=="auto":
            effort="extra_high" if len(goal)>2500 else "high" if required or network_allowed or new_project or repo_path or attachments or continue_source else "instant" if direct_chat and len(goal)<200 else "medium"
        if not isinstance(effort, str) or effort not in EFFORTS or type(approve_writes) is not bool or type(network_allowed) is not bool or type(memory_enabled) is not bool or type(connector_allowed) is not bool:
            raise ValueError("Invalid execution settings")
        if type(mcp_allowed) is not bool or (mcp_allowed and (network_allowed or connector_allowed or connected_provider or direct_chat or external_model_allowed or attachments or repo_path or memory_enabled)):
            raise ValueError("MCP requires exclusive authorization without private inputs or other external tools")
        if type(external_model_allowed) is not bool:raise ValueError("Invalid external model authorization")
        if isinstance(requested_model,str) and requested_model.startswith("openai:") and not external_model_allowed:raise ValueError("Explicit remote model authorization required")
        if external_model_allowed and (not isinstance(requested_model,str) or not requested_model.startswith("openai:") or attachments or repo_path or connected_provider or connector_allowed or memory_enabled or agent_id or skill_id or project_id):
            raise ValueError("Remote models require explicit selection and no private attachments, repository imports, memory, personal instructions, projects or connected apps")
        if type(direct_chat) is not bool or (direct_chat and (network_allowed or connector_allowed or connected_provider or repo_path is not None or new_project)):
            raise ValueError("Direct chat does not execute tools or access external providers")
        from .inputs import validate_inputs
        input_records=validate_inputs([] if attachments is None else attachments)
        if connection_id is not None and (not connected_provider or not isinstance(connection_id,str)
                or not re.fullmatch(r"[0-9a-f]{32}", connection_id)):
            raise ValueError("Invalid connection reference")
        if connected_provider is not None:
            from .oauth import PROVIDERS
            if not isinstance(connected_provider,str) or connected_provider not in PROVIDERS or network_allowed or connector_allowed:
                raise ValueError("Choose exactly one connected provider without public web or GitHub")
        if type(connected_write_allowed) is not bool or (connected_write_allowed and (connected_provider not in ("gmail","calendar","drive") or agent_id or skill_id or memory_enabled)):
            raise ValueError("Connector writes require explicit personal authorization without remembered or assistant instructions")
        if input_records and (network_allowed or connector_allowed or connected_provider):
            raise ValueError("Attachments are local-only; use a separate objective for network access")
        if connector_allowed and network_allowed:
            raise ValueError("GitHub connector and public web access cannot be combined in one objective")
        if parent_id is not None:
            parent=self.get(parent_id,events=False)
            if parent["status"] not in TERMINAL:
                raise ValueError("Continue only a finished objective")
            ancestor=parent
            if external_model_allowed:
                while ancestor:
                    if ancestor["computer_mode"] or ancestor["connector_allowed"] or ancestor["mcp_allowed"] or ancestor["connected_provider"] or ancestor["memory_enabled"] or ancestor["agent_id"] or ancestor["skill_id"] or ancestor["project_id"] or self.inputs(ancestor["id"]) or self.repository_dir(ancestor["id"]):
                        raise ValueError("Start a new conversation before using a remote model with private prior context")
                    ancestor=self.get(ancestor["parent_id"],events=False) if ancestor["parent_id"] else None
                ancestor=parent
            # Do not send prior connector-derived conversation content to public web tools.
            while (network_allowed or connector_allowed or connected_provider or mcp_allowed) and ancestor:
                if connected_provider and ancestor["connected_provider"] and (
                        not connection_id or connection_id != ancestor["connection_id"]):
                    raise ValueError("Start a new conversation after changing accounts")
                if ancestor["computer_mode"] or (ancestor["connector_allowed"] and (network_allowed or connected_provider or mcp_allowed)) or (ancestor["connected_provider"] and ancestor["connected_provider"]!=connected_provider) or (ancestor["mcp_allowed"] and not mcp_allowed) or (mcp_allowed and (ancestor["memory_enabled"] or self.repository_dir(ancestor["id"]))) or self.inputs(ancestor["id"]):
                    raise ValueError("Start a new conversation before enabling network access after private inputs or GitHub access")
                ancestor=self.get(ancestor["parent_id"],events=False) if ancestor["parent_id"] else None
            if project_id!=parent["project_id"]:raise ValueError("A conversation must remain within its project")
            if agent_id != parent["agent_id"]:
                raise ValueError("A conversation must remain within its assistant scope")
        if requested_model is not None and (not isinstance(requested_model,str) or not 1<=len(requested_model)<=100):
            raise ValueError("Invalid requested model")
        instructions=None
        if agent_id is not None:
            from .personal import PersonalStore
            agent=PersonalStore(self).agent(agent_id)
            if not agent["enabled"]:
                raise ValueError("Assistant disabled")
            instructions=agent["instructions"]
        skill_instructions=None
        if skill_id is not None:
            from .personal import PersonalStore
            skill=PersonalStore(self).skill(skill_id)
            skill_instructions=skill["instructions"]
        if project_id is not None:
            from .personal import PersonalStore
            PersonalStore(self).project(project_id)
        job_id = uuid.uuid4().hex
        timestamp = now()
        repo_dir = self.root / "repositories" / job_id
        repo_info = None
        if type(new_project) is not bool or (repo_path is not None and new_project):
            raise ValueError("Choose either a repository snapshot or a new project")
        if continue_source:
            from .repository import continue_project
            previous = self.repository_dir(parent_id)
            if not previous:
                raise ValueError("No previous source workspace")
            repo_info = continue_project(previous, repo_dir)
        elif new_project:
            from .repository import empty_project
            repo_info = empty_project(repo_dir)
        elif repo_path is not None:
            from .repository import snapshot
            repo_info = snapshot(Path(repo_path), repo_dir)
        try:
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                self.require_execution(db)
                if voice_request_id is not None:
                    if db.execute("SELECT 1 FROM voice_requests WHERE id=?", (voice_request_id,)).fetchone():
                        raise ValueError("Voice request already admitted or stopped")
                    db.execute("INSERT INTO voice_requests(id,job_id,created) VALUES(?,?,?)",
                               (voice_request_id,job_id,timestamp))
                if parent_id:
                    row = db.execute("SELECT status FROM jobs WHERE id=?", (parent_id,)).fetchone()
                    if not row or row["status"] != parent["status"]:
                        raise ValueError("Conversation changed during setup")
                if db.execute("SELECT count(*) FROM jobs").fetchone()[0]>=500:
                    raise RuntimeError("Workspace history limit reached; export or delete finished objectives")
                if db.execute("SELECT count(*) FROM jobs WHERE status IN ('queued','running','awaiting_approval','cancel_requested','paused','pause_requested')").fetchone()[0] >= 50:
                    raise RuntimeError("Active queue is full")
                if project_id is not None and not db.execute("SELECT 1 FROM projects WHERE id=?",(project_id,)).fetchone():raise ValueError("Project not found")
                if agent_id is not None and not db.execute("SELECT 1 FROM personal_agents WHERE id=? AND enabled=1",(agent_id,)).fetchone():
                    raise ValueError("Assistant disabled")
                db.execute("""INSERT INTO jobs(id,goal,effort,status,created,updated,approve_writes,network_allowed,memory_enabled,parent_id,agent_id,agent_instructions,requested_model,connector_allowed,skill_id,skill_instructions,connected_provider,direct_chat,project_id,external_model_allowed,mcp_allowed,connected_write_allowed)
                              VALUES(?,?,?,'queued',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                           (job_id, goal.strip(), effort, timestamp, timestamp, approve_writes, network_allowed,memory_enabled,parent_id,agent_id,instructions,requested_model,connector_allowed,skill_id,skill_instructions,connected_provider,direct_chat,project_id,external_model_allowed,mcp_allowed,connected_write_allowed))
                if connection_id:
                    db.execute("UPDATE jobs SET connection_id=? WHERE id=?", (connection_id, job_id))
                if deep_research:
                    db.execute("UPDATE jobs SET deep_research=1 WHERE id=?", (job_id,))
                for name,kind,content,sha in input_records:
                    db.execute("INSERT INTO work_inputs VALUES(?,?,?,?,?)",(job_id,name,kind,content,sha))
                if computer_mode:
                    status = "paused" if computer_mode=="manual" else "queued"
                    db.execute("UPDATE jobs SET computer_mode=?,status=? WHERE id=?", (computer_mode,status,job_id))
                if computer_mode=="manual":
                    self._event(db,job_id,"paused",{"message":"Take control to start a private desktop"})
                else:
                    self._event(db, job_id, "queued", {"message": "Objective queued for the work service"})
                if calculation:
                    self._event(db, job_id, "calculation", {"message":"Local arithmetic", "expression":calculation})
                if required:
                    self._event(db, job_id, "requirements", {"message":"Check output files: "+", ".join(required),
                                                            "formats":required})
                if repo_info:
                    self._event(db, job_id, "repository", {"message": "Continued source snapshot" if continue_source else "Source workspace prepared" if new_project else "Authorized committed source snapshot imported", **repo_info})
        except BaseException:
            if repo_info:
                shutil.rmtree(repo_dir)
            raise
        if computer_mode != "manual":
            notify(self.root)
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

    def event_page(self, db, job_id, since, limit=64):
        """Read a consistent status and only unseen events. Never hold a lock across I/O."""
        with db:
            db.execute("BEGIN")
            row = db.execute("SELECT status FROM jobs WHERE id=?", (job_id,)).fetchone()
            if row is None:
                return "cancelled", []
            rows = db.execute("""SELECT seq,at,kind,data FROM work_events
                WHERE job_id=? AND seq>? ORDER BY seq LIMIT ?""", (job_id, since, limit)).fetchall()
        return row["status"], [{"seq": r["seq"], "at": r["at"], "kind": r["kind"],
                                **json.loads(r["data"])} for r in rows]

    def summaries(self):
        with self.connect() as db:
            return [dict(r) for r in db.execute(
                "SELECT id,substr(goal,1,100) AS goal,status FROM jobs ORDER BY created DESC LIMIT 50")]

    def list(self) -> list[dict]:
        with self.connect() as db:
            return [self._public(row) for row in db.execute("SELECT * FROM jobs ORDER BY created DESC LIMIT 50")]

    def history(self, query, project_id=None):
        if not isinstance(query, str) or len(query) > 200 or (project_id is not None and not isinstance(project_id, str)):
            raise ValueError("Invalid history search")
        needle = query.strip().casefold()
        results = []
        with self.connect() as db:
            rows = db.execute("""SELECT id,project_id,goal,status,output FROM jobs
                              WHERE (? IS NULL OR project_id=?) ORDER BY created DESC LIMIT 500""",
                              (project_id, project_id))
            for row in rows:
                if needle in row["goal"].casefold() or needle in (row["output"] or "").casefold():
                    results.append({k:row[k] for k in ("id","project_id","status","goal")})
        return results

    def bind_connection(self, job_id, connection_id):
        """Bind trusted local callers on first claim. Never adopt a legacy approval."""
        with self.connect() as db:
            return db.execute("""UPDATE jobs SET connection_id=? WHERE id=? AND status='running'
                AND connected_provider IS NOT NULL AND connection_id IS NULL AND pending IS NULL
                AND rounds=0""", (connection_id,job_id)).rowcount == 1

    def claim(self) -> dict | None:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self.execution_enabled(db):return None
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
               *, output: str | None = None, pending: dict | None = None,
               final_events=()) -> bool:
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if status in ("queued","running","awaiting_approval","paused") and not self.execution_enabled(db):return False
            changed = db.execute("""UPDATE jobs SET status=?,updated=?,output=?,pending=?
                                  WHERE id=? AND status=?""",
                                 (status, now(), output, json.dumps(pending) if pending else None, job_id, expected)).rowcount
            if changed:
                for kind, payload in final_events:
                    self._event(db, job_id, kind, payload)
                self._event(db, job_id, status, {"message": message})
        if changed and status == "queued":
            notify(self.root)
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
            self.require_execution(db)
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
            self._event(db, job_id, state, {"message": "Operation approved" if allowed else "Approval declined"})
        if allowed:
            notify(self.root)
        return self.get(job_id)

    def cancel_voice_request(self, request_id: str) -> dict:
        """Stop admission and execution atomically, even if POST /voice arrives later."""
        if not isinstance(request_id,str) or not re.fullmatch(r"[0-9a-f]{32}",request_id):
            raise ValueError("Invalid voice request ID")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO voice_requests(id,cancelled,created) VALUES(?,1,?)",
                       (request_id,now()))
            row=db.execute("SELECT job_id FROM voice_requests WHERE id=?",(request_id,)).fetchone()
            db.execute("UPDATE voice_requests SET cancelled=1 WHERE id=?",(request_id,))
            job_id=row["job_id"]
            status="cancelled"
            if job_id:
                job=db.execute("SELECT status FROM jobs WHERE id=?",(job_id,)).fetchone()
                if job:
                    status=job["status"]
                    if status in ("queued","awaiting_approval","running","paused","pause_requested"):
                        status="cancel_requested" if status in ("running","pause_requested") else "cancelled"
                        db.execute("UPDATE jobs SET status=?,pending=NULL,updated=? WHERE id=?",(status,now(),job_id))
                        self._event(db,job_id,status,{"message":"Native voice stop requested"})
            return {"status":status,"id":job_id}

    def cancel(self, job_id: str) -> dict:
        job = self.get(job_id, events=False)
        status = job["status"]
        if status in ("queued", "awaiting_approval", "running","paused","pause_requested"):
            target = "cancel_requested" if status in ("running","pause_requested") else "cancelled"
            if not self.update(job_id, status, target, "Cancellation requested"):
                raise RuntimeError("Job state changed; refresh and retry")
        return self.get(job_id)

    def pause(self,job_id):
        job=self.get(job_id,events=False);state=job["status"]
        if state not in ("running","queued","awaiting_approval"):raise ValueError("Job cannot be paused")
        target="pause_requested" if state=="running" else "paused"
        if not self.update(job_id,state,target,"User requested manual pause"):
            raise RuntimeError("Job state changed; refresh and retry")
        return self.get(job_id)
    def manual_browser(self,job_id,call):
        from .work_tools import validate_call
        job=self.get(job_id,events=False)
        if job["status"]!="paused" or not job["network_allowed"]:
            raise ValueError("Pause a web-authorized objective before taking control")
        if not isinstance(call,dict) or call.get("tool") not in ("browser_navigate","browser_observe","browser_click","browser_click_at","browser_type","browser_scroll"):
            raise ValueError("Manual action must be a supported browser operation")
        validate_call(call)
        pending={"id":uuid.uuid4().hex,"call":call,"approved":True,"manual":True}
        if not self.update(job_id,"paused","queued","User queued exact browser operation",pending=pending):
            raise RuntimeError("Job state changed; refresh and retry")
        return self.get(job_id)
    def resume(self, job_id: str) -> dict:
        state=self.get(job_id,events=False)["status"]
        if state not in ("paused","interrupted") or not self.update(job_id,state,"queued","User resumed objective"):
            raise ValueError("Only paused or interrupted jobs can be resumed")
        return self.get(job_id)

    def recover_interrupted(self):
        """Call only under the exclusive worker lock; never replay pending writes."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            for row in db.execute("SELECT id,status FROM jobs WHERE status IN ('running','cancel_requested','pause_requested')").fetchall():
                state = {"running":"interrupted","cancel_requested":"cancelled","pause_requested":"paused"}[row["status"]]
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

    def conversation(self, job_id: str, limit=6, *, for_model=False):
        from .workflow import compact_thread
        job = self.get(job_id, events=False)
        with self.connect() as db:
            rows = db.execute("""WITH RECURSIVE thread(id,parent_id,depth) AS (
                SELECT id,parent_id,0 FROM jobs WHERE id=?
                UNION ALL
                SELECT j.id,j.parent_id,t.depth+1 FROM jobs j JOIN thread t ON j.id=t.parent_id
                WHERE j.agent_id IS ? AND j.project_id IS ? AND t.depth<?
            ) SELECT j.id,substr(j.goal,1,2500) AS goal,substr(coalesce(j.output,''),1,6000) AS output,
                     j.status FROM thread t JOIN jobs j ON j.id=t.id WHERE depth>0 ORDER BY depth DESC""",
                (job_id, job["agent_id"], job["project_id"], 500 if for_model else min(500,limit)))
            turns = [dict(row) for row in rows]
        return compact_thread(turns, job["goal"]) if for_model else turns

    def inputs(self,job_id):
        self.get(job_id,events=False)
        with self.connect() as db:
            return [dict(r) for r in db.execute("SELECT name,kind,content,sha256 FROM work_inputs WHERE job_id=? ORDER BY name",(job_id,))]

    def save_writing(self, job_id, title, content, format):
        """Copy a user-edited answer into a new artifact, retaining the original."""
        from .work_tools import Workspace
        from .work_documents import make_document
        if (not isinstance(title,str) or not 1<=len(title.strip())<=120 or not title.isprintable()
                or not isinstance(content,str) or not content.strip() or len(content)>30000
                or format not in ("txt","md","docx","pdf")):
            raise ValueError("Use a short title, 1–30000 characters and a supported format")
        job = self.get(job_id, events=False)
        if job["status"] not in ("answered","delivered","reported_done") or not job["output"]:
            raise ValueError("A finished answer is required")
        if format in ("txt","md"):
            data = content.encode("utf-8")
        else:
            sections = []
            remaining = content
            while remaining:
                end = min(6000,len(remaining))
                if len(remaining)>end:
                    for separator in ("\n"," "):
                        cut = remaining.rfind(separator,4000,end)
                        if cut>=0:
                            end=cut+1
                            break
                sections.append({"heading":"","text":remaining[:end]})
                remaining=remaining[end:]
            data = make_document("."+format,title.strip(),sections)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.require_execution(db)
            if not db.execute("SELECT 1 FROM jobs WHERE id=? AND status=?", (job_id,job["status"])).fetchone():
                raise ValueError("Original answer unavailable")
            folder = self.artifact_dir(job_id)
            info = Workspace(folder).create("writing-"+uuid.uuid4().hex[:12]+"."+format,data)
            self._event(db,job_id,"user_writing",{"message":"Saved edited answer","title":title.strip(),"artifact":info})
            return info

    def revise_artifact(self,job_id,name,expected_sha,content):
        from .work_tools import Workspace,name_check,text_artifact,TEXT_EXTENSIONS
        directory=self.artifact_dir(job_id)
        name=name_check(name)
        if Path(name).suffix.lower() not in TEXT_EXTENSIONS or not isinstance(content,str) or len(content)>150000:
            raise ValueError("Only bounded UTF-8 text artifacts can be edited")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT status FROM jobs WHERE id=?",(job_id,)).fetchone()
            if not row or row["status"] not in TERMINAL:raise ValueError("Finish or cancel the objective before revising artifacts")
            ws=Workspace(directory)
            if ws.info(name)["sha256"]!=expected_sha:raise ValueError("Original revision changed; reload")
            path=Path(name);new=path.stem[:70]+"-rev-"+uuid.uuid4().hex[:10]+path.suffix
            result=text_artifact(ws,{"name":new,"content":content})
            self._event(db,job_id,"artifact_revision",{"message":"User saved immutable artifact revision","parent":name,"parent_sha256":expected_sha,**result})
            return result["artifact"]

    def office_fields(self,job_id,name):
        from .office_edit import inspect_artifact
        from .work_tools import Workspace,name_check
        name=name_check(name)
        job=self.get(job_id,events=False)
        if job["status"] not in TERMINAL:
            raise ValueError("Finish or cancel the objective before editing")
        ws=Workspace(self.artifact_dir(job_id))
        raw=ws.read(name)
        import hashlib
        return {"name":name,"sha256":hashlib.sha256(raw).hexdigest(),**inspect_artifact(raw,Path(name).suffix.lower())}

    def revise_office(self,job_id,name,expected_sha,changes):
        from .office_edit import edit_artifact
        from .work_tools import Workspace,name_check
        import hashlib
        name=name_check(name)
        job=self.get(job_id,events=False)
        if job["status"] not in TERMINAL:raise ValueError("Finish or cancel the objective before editing")
        ws=Workspace(self.artifact_dir(job_id))
        raw=ws.read(name)
        if hashlib.sha256(raw).hexdigest()!=expected_sha:raise ValueError("Original revision changed; reload")
        # Parse and verify the new binary outside the SQLite write transaction.
        path=Path(name)
        edited=edit_artifact(raw,path.suffix.lower(),changes)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT status FROM jobs WHERE id=?",(job_id,)).fetchone()
            if not row or row["status"] not in TERMINAL:raise ValueError("Objective state changed")
            if ws.info(name)["sha256"]!=expected_sha:raise ValueError("Original revision changed; reload")
            new=path.stem[:70]+"-rev-"+uuid.uuid4().hex[:10]+path.suffix
            result=ws.create(new,edited)
            self._event(db,job_id,"artifact_revision",{"message":"User saved verified Office revision","parent":name,"parent_sha256":expected_sha,"artifact":result})
            return result

    @contextmanager
    def repository_guard(self, job_id):
        """Keep the audit trail available during a publication, without locking SQLite."""
        directory = self.repository_dir(job_id)
        if directory is None:
            yield
            return
        import fcntl
        fd = os.open(directory / "manifest.json", os.O_RDONLY | os.O_NOFOLLOW)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ValueError("Repository publication or deletion is in progress") from exc
            yield
        finally:
            os.close(fd)

    def delete_job(self,job_id):
        with self.repository_guard(job_id), self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT status FROM jobs WHERE id=?",(job_id,)).fetchone()
            if not row or row["status"] not in TERMINAL:
                raise ValueError("Only finished objectives can be deleted")
            if db.execute("SELECT 1 FROM jobs WHERE parent_id=?",(job_id,)).fetchone():
                raise ValueError("Delete conversation follow-ups before deleting this objective")
            for category in ("artifacts","repositories","research"):
                path=self.root/category/job_id
                if path.is_symlink():raise ValueError("Invalid workspace path")
                if path.exists():shutil.rmtree(path)
            db.execute("DELETE FROM work_inputs WHERE job_id=?",(job_id,))
            db.execute("DELETE FROM work_events WHERE job_id=?",(job_id,))
            db.execute("DELETE FROM jobs WHERE id=?",(job_id,))

    def export_job(self,job_id):
        import io,zipfile
        from .work_tools import Workspace
        job=self.get(job_id)
        if job["status"] not in TERMINAL:raise ValueError("Export a finished objective")
        buffer=io.BytesIO();total=0
        with zipfile.ZipFile(buffer,"w",zipfile.ZIP_DEFLATED) as archive:
            def add(name,data):
                nonlocal total
                total+=len(data)
                if total>50_000_000:raise ValueError("Export exceeds 50 MB")
                archive.writestr(name,data)
            add("objective.json",json.dumps(job,ensure_ascii=False,allow_nan=False,indent=2).encode())
            ws=Workspace(self.artifact_dir(job_id))
            for f in ws.list():add("artifacts/"+f["name"],ws.read(f["name"]))
            for x in self.inputs(job_id):add("inputs/"+x["name"]+(".txt" if x["kind"]=="text" and Path(x["name"]).suffix.lower() in (".pdf",".docx",".xlsx",".pptx") else ".jpg" if x["kind"]=="image" else ""),x["content"])
            from .research import Research,PublicHTTP
            research_path=self.root/"research"/job_id
            if research_path.is_dir() and not research_path.is_symlink():
                research=Research(research_path,PublicHTTP())
                for item in research.inventory():add("sources/"+item["id"]+".json",json.dumps(research.get(item["id"]),ensure_ascii=False).encode())
        return buffer.getvalue()

    def notifications(self):
        placeholders=",".join("?" for _ in NOTIFIABLE)
        with self.connect() as db:
            unread=db.execute(f"""SELECT count(*) FROM work_events e
                LEFT JOIN notification_reads n ON n.seq=e.seq
                WHERE e.kind IN ({placeholders}) AND n.seq IS NULL""",NOTIFIABLE).fetchone()[0]
            rows=db.execute(f"""SELECT e.seq,e.job_id,e.at,e.kind,j.goal,(n.seq IS NOT NULL) AS read
                FROM work_events e JOIN jobs j ON e.job_id=j.id
                LEFT JOIN notification_reads n ON n.seq=e.seq
                WHERE e.kind IN ({placeholders}) ORDER BY e.seq DESC LIMIT 30""",NOTIFIABLE).fetchall()
            return {"items":[{**dict(r),"read":bool(r["read"]),"goal":r["goal"][:180]} for r in rows],"unread":unread}

    def read_notifications(self,seq,*,through=False):
        if type(seq) is not int or not 1<=seq<=2**63-1 or type(through) is not bool:
            raise ValueError("Invalid notification cursor")
        placeholders=",".join("?" for _ in NOTIFIABLE)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute(f"SELECT 1 FROM work_events WHERE seq=? AND kind IN ({placeholders})",(seq,*NOTIFIABLE)).fetchone():
                raise ValueError("Notification not found")
            op="<=" if through else "="
            db.execute(f"INSERT OR IGNORE INTO notification_reads SELECT seq FROM work_events WHERE seq {op} ? AND kind IN ({placeholders})",(seq,*NOTIFIABLE))
        return self.notifications()

    def metrics(self):
        from decimal import Decimal,InvalidOperation
        from .operations import latency_metrics
        with self.connect() as db:
            statuses={r["status"]:r["n"] for r in db.execute("SELECT status,count(*) AS n FROM jobs GROUP BY status")}
            usage={"input_tokens":0,"output_tokens":0,"reported_rounds":0};cost=Decimal(0);estimated=False
            for row in db.execute("SELECT data FROM work_events WHERE kind='usage'"):
                item=json.loads(row[0]);usage["reported_rounds"]+=1
                usage["input_tokens"]+=item.get("input_tokens",item.get("prompt_eval_count",0))
                usage["output_tokens"]+=item.get("output_tokens",item.get("eval_count",0))
                if "estimated_usd" in item:
                    try:cost+=Decimal(item["estimated_usd"]);estimated=True
                    except InvalidOperation:pass
            from .quota import ModelBudget
            day=ModelBudget.day()
            daily=db.execute("SELECT day,local_calls,remote_calls,reserved_usd FROM model_budget WHERE day=?",(day,)).fetchone()
            return {"statuses":statuses,"latency_ms":latency_metrics(db),"usage":usage,"estimated_usd":str(cost) if estimated else None,
                    "today":dict(daily) if daily else {"day":day,"local_calls":0,"remote_calls":0,"reserved_usd":"0"}}
