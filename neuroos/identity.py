"""Single-host hosted identity, tenant isolation and revocable sessions.

Accounts are provisioned by an operator, not by a public registration API.
The admin role does not implicitly grant access to other users' workspaces.
"""
from __future__ import annotations
import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit
from .work_store import WorkStore
from .personal import PersonalStore

COOKIE="__Host-floki"
SESSION_SECONDS=12*3600

def username(value):
    if not isinstance(value,str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{2,39}",value):
        raise ValueError("Username must be 3–40 simple characters")
    return value.casefold()

def password_hash(password,salt):
    if not isinstance(password,str) or not 1<=len(password)<=256:
        raise ValueError("Invalid password")
    return hashlib.scrypt(password.encode(),salt=salt,n=2**15,r=8,p=1,maxmem=64*1024*1024,dklen=32)

@dataclass(frozen=True)
class Principal:
    id:str
    username:str
    role:str
    csrf:str

class IdentityStore:
    def __init__(self,root,origin):
        parts=urlsplit(origin)
        if parts.scheme!="https" or not parts.hostname or parts.path or parts.query or parts.fragment or parts.username or parts.password:
            raise ValueError("Hosted mode requires an exact HTTPS origin without trailing slash")
        self.origin=origin;self.host=parts.netloc
        self.root=Path(root).expanduser().resolve()
        self.root.mkdir(parents=True,mode=0o700,exist_ok=True)
        if self.root.stat().st_mode&0o077:
            raise ValueError("Identity root must be private (chmod 700)")
        self.path=self.root/"identity.sqlite3"
        fd=os.open(self.path,os.O_CREAT|os.O_WRONLY|os.O_NOFOLLOW,0o600);os.close(fd)
        self._cache={};self._cache_lock=threading.Lock();self._login_slots=threading.BoundedSemaphore(4);self._rate_lock=threading.Lock();self._rates={}
        with self.connect() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,username TEXT UNIQUE NOT NULL,
              salt BLOB NOT NULL,password BLOB NOT NULL,role TEXT NOT NULL,enabled INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY,uid TEXT NOT NULL,csrf TEXT NOT NULL,expires REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS attempts(key TEXT PRIMARY KEY,count INTEGER NOT NULL,window REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS identity_audit(at REAL NOT NULL,uid TEXT,action TEXT NOT NULL);
            """)
    @contextmanager
    def connect(self):
        db=sqlite3.connect(self.path,timeout=10);db.row_factory=sqlite3.Row
        try:
            with db:yield db
        finally:db.close()
    def provision(self,name,password,role="member"):
        name=username(name)
        if not isinstance(password,str) or not 12<=len(password)<=256 or role not in ("admin","member"):
            raise ValueError("Use a password of at least 12 characters and a valid role")
        salt=secrets.token_bytes(16);hashed=password_hash(password,salt);uid=uuid.uuid4().hex
        try:
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT count(*) FROM users").fetchone()[0]>=100:
                    raise ValueError("Hosted account limit reached")
                db.execute("INSERT INTO users VALUES(?,?,?,?,?,1)",(uid,name,salt,hashed,role))
                self._audit(db,uid,"account_created")
        except sqlite3.IntegrityError:
            raise ValueError("Account already exists")
        self.workspace(uid)
        return uid
    def _audit(self,db,uid,action):
        db.execute("INSERT INTO identity_audit VALUES(?,?,?)",(time.time(),uid,action))
    def workspace_path(self,uid):
        if not isinstance(uid,str) or not re.fullmatch(r"[0-9a-f]{32}",uid):
            raise ValueError("Invalid account ID")
        # User-controlled paths are never accepted.
        return self.root/"tenants"/uid/"work"
    def workspace(self,uid):
        with self._cache_lock:
            if uid not in self._cache:
                path=self.workspace_path(uid)
                path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
                store=WorkStore(path)
                self._cache[uid]=(store,PersonalStore(store))
            return self._cache[uid]
    def account(self,name):
        with self.connect() as db:
            row=db.execute("SELECT id,username,role,enabled FROM users WHERE username=?",(username(name),)).fetchone()
            if not row:raise ValueError("Account not found")
            return dict(row)
    def set_enabled(self,name,enabled):
        if type(enabled) is not bool:raise ValueError("Invalid state")
        # Serialize enable/disable across operator processes. Two SQLite
        # databases cannot commit atomically, so ordering fails closed.
        import fcntl
        fd=os.open(self.root/".account-state.lock",os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
        try:
            fcntl.flock(fd,fcntl.LOCK_EX)
            account=self.account(name)
            work,_=self.workspace(account["id"])
            if not enabled:
                # Close the execution gate BEFORE revoking identity, so an
                # already-authenticated HTTP request cannot race queue admission.
                work.set_execution_enabled(False)
            with self.connect() as db:
                db.execute("UPDATE users SET enabled=? WHERE id=?",(enabled,account["id"]))
                db.execute("DELETE FROM sessions WHERE uid=?",(account["id"],))
                self._audit(db,account["id"],"account_enabled" if enabled else "account_disabled")
            if enabled:
                # If the process dies before this, the workspace stays blocked.
                work.set_execution_enabled(True)
        finally:os.close(fd)
    def enabled_id(self,uid):
        if not isinstance(uid,str) or not re.fullmatch(r"[0-9a-f]{32}",uid):return False
        with self.connect() as db:return bool(db.execute("SELECT 1 FROM users WHERE id=? AND enabled=1",(uid,)).fetchone())
    def allow_request(self,uid):
        now=time.monotonic()
        with self._rate_lock:
            count,stamp=self._rates.get(uid,(0,now))
            if now-stamp>=60:count,stamp=0,now
            if count>=240:return False
            self._rates[uid]=(count+1,stamp);return True
    def diagnostics(self):
        from .operations import worker_status
        import shutil
        with self.connect() as db:
            ids=[row[0] for row in db.execute("SELECT id FROM users WHERE enabled=1")]
            sessions=db.execute("SELECT count(*) FROM sessions WHERE expires>?",(time.time(),)).fetchone()[0]
        workers={s:0 for s in ("online","offline","starting","unresponsive")}
        jobs={}
        unavailable=0
        deadline=time.monotonic()+1.0
        for uid in ids:
            path=self.workspace_path(uid)
            workers[worker_status(path)["state"]]+=1
            workdb=path/"work.sqlite3"
            if time.monotonic()>deadline or not workdb.is_file() or workdb.is_symlink():
                unavailable+=1;continue
            connection=None
            try:
                connection=sqlite3.connect(workdb.as_uri()+"?mode=ro",uri=True,timeout=.1)
                for status,count in connection.execute("SELECT status,count(*) FROM jobs GROUP BY status"):
                    jobs[status]=jobs.get(status,0)+count
            except sqlite3.Error:
                unavailable+=1
            finally:
                if connection is not None:connection.close()
        usage=shutil.disk_usage(self.root)
        return {"accounts":len(ids),"sessions":sessions,"workers":workers,"jobs":jobs,
                "unavailable_workspaces":unavailable,"filesystem":{"free_bytes":usage.free,"total_bytes":usage.total}}
    def rotate_password(self,name,password):
        if not isinstance(password,str) or not 12<=len(password)<=256:raise ValueError("Password too short")
        uid=self.account(name)["id"];salt=secrets.token_bytes(16);hashed=password_hash(password,salt)
        with self.connect() as db:
            db.execute("UPDATE users SET salt=?,password=? WHERE id=?",(salt,hashed,uid))
            db.execute("DELETE FROM sessions WHERE uid=?",(uid,));self._audit(db,uid,"password_rotated")
    def login(self,name,password,remote):
        try:name=username(name)
        except ValueError:name="invalid"
        if not isinstance(password,str) or not 1<=len(password)<=256:
            return None
        if not self._login_slots.acquire(blocking=False):
            raise RuntimeError("Login temporarily rate limited")
        try:
            current=time.time()
            # Bound both account and remote address across processes; no raw IPs stored.
            keys=[hashlib.sha256(x.encode()).hexdigest() for x in ("account:"+name,"remote:"+remote)]
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("DELETE FROM attempts WHERE window<?",(current-300,))
                db.execute("DELETE FROM sessions WHERE expires<?",(current,))
                for key,cap in zip(keys,(6,30)):
                    row=db.execute("SELECT count FROM attempts WHERE key=?",(key,)).fetchone()
                    if row and row[0]>=cap:
                        raise RuntimeError("Login temporarily rate limited")
                    db.execute("INSERT INTO attempts VALUES(?,1,?) ON CONFLICT(key) DO UPDATE SET count=count+1",(key,current))
                row=db.execute("SELECT * FROM users WHERE username=?",(name,)).fetchone()
            candidate=password_hash(password,row["salt"] if row else b"\0"*16)
            if not row or not row["enabled"] or not hmac.compare_digest(candidate,row["password"]):
                return None
            raw=secrets.token_urlsafe(32);digest=hashlib.sha256(raw.encode()).hexdigest();csrf=secrets.token_urlsafe(32)
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                latest=db.execute("SELECT enabled,password FROM users WHERE id=?",(row["id"],)).fetchone()
                if not latest or not latest["enabled"] or not hmac.compare_digest(candidate,latest["password"]):return None
                db.execute("DELETE FROM attempts WHERE key=?",(keys[0],))
                db.execute("INSERT INTO sessions VALUES(?,?,?,?)",(digest,row["id"],csrf,current+SESSION_SECONDS))
                self._audit(db,row["id"],"login")
            return raw
        finally:self._login_slots.release()
    def resolve(self,raw):
        if not isinstance(raw,str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}",raw):return None
        digest=hashlib.sha256(raw.encode()).hexdigest()
        with self.connect() as db:
            row=db.execute("""SELECT u.id,u.username,u.role,s.csrf FROM sessions s JOIN users u ON u.id=s.uid
                 WHERE s.token_hash=? AND s.expires>? AND u.enabled=1""",(digest,time.time())).fetchone()
            return Principal(**dict(row)) if row else None
    def logout(self,raw):
        principal=self.resolve(raw)
        if principal:
            with self.connect() as db:
                db.execute("DELETE FROM sessions WHERE token_hash=?",(hashlib.sha256(raw.encode()).hexdigest(),))
                self._audit(db,principal.id,"logout")
