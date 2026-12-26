"""Local, inspectable personal agents, optional memory, and durable interval scheduling."""
from __future__ import annotations
import http.client
import hashlib
import hmac
import secrets
import json
import math
import re
import time
import uuid
from collections import Counter
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from .memory import now
from .work_store import EFFORTS

ACTIVE = ("queued","running","awaiting_approval","cancel_requested","paused","pause_requested")


def text(value, limit, label):
    if not isinstance(value,str) or not 1 <= len(value.strip()) <= limit:
        raise ValueError(f"Invalid {label}")
    return value.strip()


def identity(value):
    if not isinstance(value,str) or not re.fullmatch(r"[0-9a-f]{32}",value):
        raise ValueError("Invalid record ID")
    return value


def next_run(timestamp, interval_seconds, calendar=None):
    """Calendar uses local wall time, once per selected day, across DST changes."""
    if calendar is None:
        return timestamp + interval_seconds
    if not isinstance(calendar, dict) or set(calendar) != {"time", "timezone", "days"}:
        raise ValueError("Specify the local time, timezone and weekdays")
    zone, clock, days = calendar["timezone"], calendar["time"], calendar["days"]
    if (not isinstance(zone,str) or not re.fullmatch(r"[A-Za-z0-9_+/-]{1,80}",zone)
            or not isinstance(clock,str) or not re.fullmatch(r"([01][0-9]|2[0-3]):[0-5][0-9]",clock)
            or not isinstance(days,list) or not 1<=len(days)<=7
            or any(type(d) is not int or not 0<=d<=6 for d in days) or len(set(days))!=len(days)):
        raise ValueError("Choose valid weekdays, IANA timezone and HH:MM time")
    try:
        tz = ZoneInfo(zone)
    except (ZoneInfoNotFoundError,ValueError) as exc:
        raise ValueError("Timezone unavailable on this worker") from exc
    hour,minute = map(int,clock.split(":"))
    today = datetime.fromtimestamp(timestamp,tz).date()
    for offset in range(8):
        day = today + timedelta(days=offset)
        if day.weekday() in days:
            # First occurrence on a fold. A missing time advances by the DST gap.
            candidate = datetime(day.year,day.month,day.day,hour,minute,tzinfo=tz,fold=0).timestamp()
            if candidate > timestamp:
                return candidate
    raise ValueError("Could not compute next schedule")


def advance(row, timestamp):
    calendar = json.loads(row["calendar_rule"]) if row["calendar_rule"] else None
    return next_run(timestamp, row["interval_seconds"], calendar)


class PersonalStore:
    def __init__(self, store):
        self.store=store
        with store.connect() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS personal_agents (
                    id TEXT PRIMARY KEY,name TEXT NOT NULL,instructions TEXT NOT NULL,
                    created TEXT NOT NULL,updated TEXT NOT NULL,enabled INTEGER NOT NULL DEFAULT 1
                );
                CREATE TABLE IF NOT EXISTS personal_memory (
                    id TEXT PRIMARY KEY,scope TEXT NOT NULL,content TEXT NOT NULL,
                    created TEXT NOT NULL,updated TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS projects(id TEXT PRIMARY KEY,name TEXT NOT NULL,created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS triggers(
                    id TEXT PRIMARY KEY,agent_id TEXT NOT NULL,goal TEXT NOT NULL,effort TEXT NOT NULL,
                    secret_hash TEXT NOT NULL,enabled INTEGER NOT NULL,network_allowed INTEGER NOT NULL,
                    memory_enabled INTEGER NOT NULL,created TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS trigger_events(
                    trigger_id TEXT NOT NULL,event_id TEXT NOT NULL,job_id TEXT,created TEXT NOT NULL,
                    PRIMARY KEY(trigger_id,event_id)
                );
                CREATE TABLE IF NOT EXISTS personal_skills (
                    id TEXT PRIMARY KEY,name TEXT NOT NULL,instructions TEXT NOT NULL,
                    created TEXT NOT NULL,updated TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS schedules (
                    id TEXT PRIMARY KEY,agent_id TEXT NOT NULL,goal TEXT NOT NULL,
                    effort TEXT NOT NULL,interval_seconds INTEGER NOT NULL,next_run REAL NOT NULL,
                    enabled INTEGER NOT NULL,network_allowed INTEGER NOT NULL,memory_enabled INTEGER NOT NULL,
                    created TEXT NOT NULL,last_job_id TEXT
                );
            """)
            db.execute("BEGIN IMMEDIATE")
            columns={row["name"] for row in db.execute("PRAGMA table_info(schedules)")}
            if "calendar_rule" not in columns:
                db.execute("ALTER TABLE schedules ADD COLUMN calendar_rule TEXT")
            if "deep_research" not in columns:
                db.execute("ALTER TABLE schedules ADD COLUMN deep_research INTEGER NOT NULL DEFAULT 0")

    def list(self):
        with self.store.connect() as db:
            return {key:[dict(row) for row in db.execute(query)] for key,query in {
                "agents":"SELECT * FROM personal_agents ORDER BY created DESC",
                "memory":"SELECT * FROM personal_memory ORDER BY updated DESC",
                "schedules":"SELECT * FROM schedules ORDER BY created DESC",
                "skills":"SELECT * FROM personal_skills ORDER BY updated DESC",
                "projects":"SELECT * FROM projects ORDER BY created DESC",
                "triggers":"SELECT id,agent_id,goal,effort,enabled,network_allowed,memory_enabled,created FROM triggers ORDER BY created DESC"}.items()}

    def agent(self, agent_id):
        identity(agent_id)
        with self.store.connect() as db:
            row=db.execute("SELECT * FROM personal_agents WHERE id=?",(agent_id,)).fetchone()
            if row is None:
                raise ValueError("Agent not found")
            return dict(row)

    def save_agent(self, name, instructions, agent_id=None):
        name=text(name,80,"assistant name");instructions=text(instructions,3000,"assistant instructions")
        with self.store.connect() as db:
            if agent_id:
                identity(agent_id)
                if not db.execute("UPDATE personal_agents SET name=?,instructions=?,updated=? WHERE id=? AND enabled=1",
                                  (name,instructions,now(),agent_id)).rowcount:
                    raise ValueError("Assistant not found or disabled")
            else:
                if db.execute("SELECT count(*) FROM personal_agents").fetchone()[0]>=50:
                    raise ValueError("Assistant limit reached")
                agent_id=uuid.uuid4().hex
                db.execute("INSERT INTO personal_agents VALUES(?,?,?,?,?,1)",(agent_id,name,instructions,now(),now()))
        return self.agent(agent_id)

    def disable_agent(self, agent_id):
        identity(agent_id)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("UPDATE personal_agents SET enabled=0,updated=? WHERE id=? AND enabled=1",(now(),agent_id)).rowcount:
                raise ValueError("Assistant not enabled")
            db.execute("UPDATE schedules SET enabled=0 WHERE agent_id=?",(agent_id,))
            db.execute("UPDATE triggers SET enabled=0 WHERE agent_id=?",(agent_id,))

    def save_memory(self, scope, content, memory_id=None):
        content=text(content,1500,"memory content")
        if scope!="global":
            if not isinstance(scope,str):raise ValueError("Invalid memory scope")
            if scope.startswith("agent:"):self.agent(scope[6:])
            elif scope.startswith("project:"):self.project(scope[8:])
            else:raise ValueError("Invalid memory scope")
        with self.store.connect() as db:
            if memory_id:
                identity(memory_id)
                if not db.execute("UPDATE personal_memory SET scope=?,content=?,updated=? WHERE id=?",
                                  (scope,content,now(),memory_id)).rowcount:
                    raise ValueError("Memory not found")
            else:
                if db.execute("SELECT count(*) FROM personal_memory").fetchone()[0]>=250:
                    raise ValueError("Memory limit reached")
                memory_id=uuid.uuid4().hex
                db.execute("INSERT INTO personal_memory VALUES(?,?,?,?,?)",(memory_id,scope,content,now(),now()))
        return {"id":memory_id,"scope":scope,"content":content}

    def delete_memory(self, memory_id):
        identity(memory_id)
        with self.store.connect() as db:
            if not db.execute("DELETE FROM personal_memory WHERE id=?",(memory_id,)).rowcount:
                raise ValueError("Memory not found")

    def retrieve(self, query, agent_id=None, embedding=None,project_id=None):
        scopes=("global","agent:"+agent_id if agent_id else "global","project:"+project_id if project_id else "global")
        with self.store.connect() as db:
            rows=[dict(x) for x in db.execute("SELECT * FROM personal_memory WHERE scope IN (?,?,?) ORDER BY updated DESC LIMIT 80",scopes)]
        words=set(re.findall(r"\w+",query.casefold()))
        texts=[set(re.findall(r"\w+",r["content"].casefold())) for r in rows]
        counts=Counter(word for terms in texts for word in terms)
        scores=[sum(math.log(1+len(rows)/(1+counts[w])) for w in words & terms) for terms in texts]
        mode="lexical"
        if embedding and rows:
            try:
                vectors=embedding.embed([query,*[r["content"] for r in rows]])
                q=vectors[0]
                for i,v in enumerate(vectors[1:]):
                    denominator=math.sqrt(sum(x*x for x in q)*sum(x*x for x in v))
                    cosine=sum(a*b for a,b in zip(q,v))/denominator if denominator else 0
                    scores[i]+=max(0,cosine)*2
                mode="hybrid"
            except (OSError,RuntimeError,ValueError,KeyError,TypeError):
                mode="lexical (embedding unavailable)"
        ranked=sorted(zip(scores,rows),key=lambda p:p[0],reverse=True)
        # Scope filtering precedes ranking; no memory is retrieved unless opted in.
        return {"mode":mode,"entries":[{**r,"score":round(s,3)} for s,r in ranked[:6] if s>0]}

    def create_project(self,name):
        name=text(name,80,"project name");project_id=uuid.uuid4().hex
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT count(*) FROM projects").fetchone()[0]>=100:raise ValueError("Project limit reached")
            db.execute("INSERT INTO projects VALUES(?,?,?)",(project_id,name,now()))
        return {"id":project_id,"name":name}
    def project(self,project_id):
        identity(project_id)
        with self.store.connect() as db:
            row=db.execute("SELECT * FROM projects WHERE id=?",(project_id,)).fetchone()
            if not row:raise ValueError("Project not found")
            return dict(row)
    def delete_project(self,project_id):
        identity(project_id)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM jobs WHERE project_id=?",(project_id,)).fetchone():raise ValueError("Export or delete project objectives first")
            if not db.execute("DELETE FROM projects WHERE id=?",(project_id,)).rowcount:raise ValueError("Project not found")
            db.execute("DELETE FROM personal_memory WHERE scope=?",("project:"+project_id,))
    def create_trigger(self,agent_id,goal,effort,network_allowed=False,memory_enabled=False):
        agent=self.agent(agent_id);goal=text(goal,6000,"trigger objective")
        if not agent["enabled"] or not isinstance(effort,str) or effort not in EFFORTS or type(network_allowed) is not bool or type(memory_enabled) is not bool:
            raise ValueError("Invalid trigger permissions")
        token=secrets.token_urlsafe(32);trigger_id=uuid.uuid4().hex
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.store.require_execution(db)
            if not db.execute("SELECT 1 FROM personal_agents WHERE id=? AND enabled=1",(agent_id,)).fetchone():raise ValueError("Assistant disabled")
            if db.execute("SELECT count(*) FROM triggers").fetchone()[0]>=50:raise ValueError("Trigger limit reached")
            db.execute("INSERT INTO triggers VALUES(?,?,?,?,?,1,?,?,?)",(trigger_id,agent_id,goal,effort,hashlib.sha256(token.encode()).hexdigest(),network_allowed,memory_enabled,now()))
        return {"id":trigger_id,"token":token}
    def delete_trigger(self,trigger_id):
        identity(trigger_id)
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("DELETE FROM triggers WHERE id=?",(trigger_id,)).rowcount:raise ValueError("Trigger not found")
            db.execute("DELETE FROM trigger_events WHERE trigger_id=?",(trigger_id,))
    def fire_trigger(self,trigger_id,token,event_id):
        identity(trigger_id)
        if not isinstance(token,str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}",token) or not isinstance(event_id,str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}",event_id):
            raise PermissionError("Invalid trigger authorization")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self.store.execution_enabled(db):raise PermissionError("Workspace execution disabled")
            t=db.execute("SELECT t.*,a.instructions,a.enabled AS agent_enabled FROM triggers t JOIN personal_agents a ON a.id=t.agent_id WHERE t.id=?",(trigger_id,)).fetchone()
            if not t or not t["enabled"] or not t["agent_enabled"] or not hmac.compare_digest(t["secret_hash"],hashlib.sha256(token.encode()).hexdigest()):
                raise PermissionError("Invalid trigger authorization")
            existing=db.execute("SELECT job_id FROM trigger_events WHERE trigger_id=? AND event_id=?",(trigger_id,event_id)).fetchone()
            if existing:return {"job_id":existing["job_id"],"duplicate":True}
            if db.execute("SELECT count(*) FROM trigger_events WHERE trigger_id=?",(trigger_id,)).fetchone()[0]>=2000:raise RuntimeError("Trigger event quota reached; create a new trigger")
            if db.execute("SELECT count(*) FROM jobs").fetchone()[0]>=500 or db.execute("SELECT count(*) FROM jobs WHERE status IN ('queued','running','paused','pause_requested','awaiting_approval','cancel_requested')").fetchone()[0]>=50:raise RuntimeError("Workspace queue limit reached")
            if db.execute("SELECT 1 FROM jobs WHERE trigger_id=? AND status IN ('queued','running','paused','pause_requested','awaiting_approval','cancel_requested')",(trigger_id,)).fetchone():raise RuntimeError("Trigger already has an active objective")
            job_id=uuid.uuid4().hex;stamp=now()
            db.execute("""INSERT INTO jobs(id,goal,effort,status,created,updated,approve_writes,network_allowed,memory_enabled,agent_id,agent_instructions,trigger_id)
                      VALUES(?,?,?,'queued',?,?,0,?,?,?,?,?)""",(job_id,t["goal"],t["effort"],stamp,stamp,t["network_allowed"],t["memory_enabled"],t["agent_id"],t["instructions"],trigger_id))
            db.execute("INSERT INTO trigger_events VALUES(?,?,?,?)",(trigger_id,event_id,job_id,stamp))
            self.store._event(db,job_id,"queued",{"message":"Authenticated event triggered objective","trigger_id":trigger_id,"event_id":event_id})
            return {"job_id":job_id,"duplicate":False}

    def save_skill(self,name,instructions,skill_id=None):
        name=text(name,80,"skill name");instructions=text(instructions,3000,"skill instructions")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if skill_id:
                identity(skill_id)
                if not db.execute("UPDATE personal_skills SET name=?,instructions=?,updated=? WHERE id=?",(name,instructions,now(),skill_id)).rowcount:
                    raise ValueError("Skill not found")
            else:
                if db.execute("SELECT count(*) FROM personal_skills").fetchone()[0]>=50:
                    raise ValueError("Skill limit reached")
                skill_id=uuid.uuid4().hex
                db.execute("INSERT INTO personal_skills VALUES(?,?,?,?,?)",(skill_id,name,instructions,now(),now()))
        return {"id":skill_id,"name":name,"instructions":instructions}
    def skill(self,skill_id):
        identity(skill_id)
        with self.store.connect() as db:
            row=db.execute("SELECT * FROM personal_skills WHERE id=?",(skill_id,)).fetchone()
            if row is None:
                raise ValueError("Skill not found")
            return dict(row)
    def delete_skill(self,skill_id):
        identity(skill_id)
        with self.store.connect() as db:
            if not db.execute("DELETE FROM personal_skills WHERE id=?",(skill_id,)).rowcount:
                raise ValueError("Skill not found")

    def create_schedule(self, agent_id, goal, effort, interval_seconds, network_allowed=False,memory_enabled=False, calendar=None, deep_research=False):
        agent=self.agent(agent_id)
        if not agent["enabled"]:
            raise ValueError("Assistant disabled")
        goal=text(goal,6000,"scheduled objective")
        if not isinstance(effort,str) or effort not in EFFORTS or type(interval_seconds) is not int or not 900<=interval_seconds<=604800 or type(network_allowed) is not bool or type(memory_enabled) is not bool:
            raise ValueError("Schedule must be 15 minutes to seven days with explicit permissions")
        if type(deep_research) is not bool or (deep_research and not network_allowed):
            raise ValueError("Scheduled research needs explicit public web permission")
        due = next_run(time.time(),interval_seconds,calendar)
        schedule_id=uuid.uuid4().hex
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            self.store.require_execution(db)
            if not db.execute("SELECT 1 FROM personal_agents WHERE id=? AND enabled=1",(agent_id,)).fetchone():
                raise ValueError("Assistant disabled")
            if db.execute("SELECT count(*) FROM schedules").fetchone()[0]>=100:
                raise ValueError("Schedule limit reached")
            db.execute("""INSERT INTO schedules (id,agent_id,goal,effort,interval_seconds,next_run,enabled,
                        network_allowed,memory_enabled,created,last_job_id,calendar_rule,deep_research)
                        VALUES(?,?,?,?,?,?,1,?,?,?,NULL,?,?)""",
                       (schedule_id,agent_id,goal,effort,interval_seconds,due,network_allowed,memory_enabled,now(),
                        json.dumps(calendar) if calendar else None,deep_research))
        return {"id":schedule_id}

    def set_schedule(self, schedule_id, enabled):
        identity(schedule_id)
        if type(enabled) is not bool:
            raise ValueError("Invalid schedule state")
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if enabled:self.store.require_execution(db)
            row=db.execute("SELECT s.*,a.enabled AS agent_enabled FROM schedules s JOIN personal_agents a ON s.agent_id=a.id WHERE s.id=?",(schedule_id,)).fetchone()
            if row is None or (enabled and not row["agent_enabled"]):
                raise ValueError("Schedule or active assistant not found")
            db.execute("UPDATE schedules SET enabled=?,next_run=? WHERE id=?",
                       (enabled,advance(row,time.time()) if enabled else row["next_run"],schedule_id))

    def delete_schedule(self,schedule_id):
        identity(schedule_id)
        with self.store.connect() as db:
            if not db.execute("DELETE FROM schedules WHERE id=?",(schedule_id,)).rowcount:
                raise ValueError("Schedule not found")

    def enqueue_due(self, timestamp=None):
        """Single transaction: durable interval + job insertion; coalesce missed runs."""
        t=time.time() if timestamp is None else timestamp
        enqueued=[]
        with self.store.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            if not self.store.execution_enabled(db):return []
            due=db.execute("""SELECT s.*,a.name,a.instructions FROM schedules s JOIN personal_agents a ON s.agent_id=a.id
                              WHERE s.enabled=1 AND a.enabled=1 AND s.next_run<=? ORDER BY s.next_run LIMIT 10""",(t,)).fetchall()
            for s in due:
                if db.execute("SELECT count(*) FROM jobs").fetchone()[0]>=500:break
                if db.execute("SELECT count(*) FROM jobs WHERE status IN ('queued','running','awaiting_approval','cancel_requested','paused','pause_requested')").fetchone()[0]>=50:
                    break
                try:
                    due_at=advance(s,t)
                except ValueError:
                    # A migrated host may lack the previous timezone. Never run
                    # the task at a guessed local time or stop unrelated jobs.
                    db.execute("UPDATE schedules SET enabled=0 WHERE id=?",(s["id"],))
                    continue
                active=db.execute("SELECT 1 FROM jobs WHERE schedule_id=? AND status IN ('queued','running','awaiting_approval','cancel_requested','paused','pause_requested')",(s["id"],)).fetchone()
                if active:
                    db.execute("UPDATE schedules SET next_run=? WHERE id=?",(due_at,s["id"]))
                    continue
                job_id=uuid.uuid4().hex;stamp=now()
                db.execute("""INSERT INTO jobs(id,goal,effort,status,created,updated,approve_writes,network_allowed,
                            memory_enabled,agent_id,agent_instructions,schedule_id) VALUES(?,?,?,'queued',?,?,0,?,?,?,?,?)""",
                           (job_id,s["goal"],s["effort"],stamp,stamp,s["network_allowed"],s["memory_enabled"],
                            s["agent_id"],s["instructions"],s["id"]))
                if s["deep_research"]:
                    db.execute("UPDATE jobs SET deep_research=1 WHERE id=?",(job_id,))
                self.store._event(db,job_id,"queued",{"message":"Scheduled objective queued","schedule_id":s["id"],"agent":s["name"]})
                db.execute("UPDATE schedules SET next_run=?,last_job_id=? WHERE id=?",(due_at,job_id,s["id"]))
                enqueued.append(job_id)
        return enqueued


class EmbeddingGateway:
    """Optional real local Ollama embeddings; never fabricate semantic vectors."""
    def __init__(self, model, port=11434):
        self.model=text(model,100,"embedding model")
        self.port=port

    def embed(self, inputs):
        conn=http.client.HTTPConnection("127.0.0.1",self.port,timeout=30)
        try:
            conn.request("POST","/api/embed",json.dumps({"model":self.model,"input":inputs}),{"Content-Type":"application/json"})
            r=conn.getresponse()
            if r.status!=200:
                raise RuntimeError("Embedding model unavailable")
            data=r.read(4_000_001)
            if len(data)>4_000_000:
                raise ValueError("Embedding output too large")
            vectors=json.loads(data)["embeddings"]
            if not isinstance(vectors,list) or len(vectors)!=len(inputs) or not vectors or not isinstance(vectors[0],list):
                raise ValueError("Invalid embedding result")
            width=len(vectors[0])
            if not 1<=width<=4096 or any(not isinstance(v,list) or len(v)!=width or any(type(x) not in (int,float) or not math.isfinite(x) for x in v) for v in vectors):
                raise ValueError("Invalid embedding vectors")
            return vectors
        finally:
            conn.close()
