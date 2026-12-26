"""Worker-owned desktops. Only the local dashboard talks to the private socket."""
from __future__ import annotations

import base64
import json
import os
import secrets
import socket
import socketserver
import stat
import threading
import uuid

from .computer import Computer, validate_input
from .sandbox import DockerSandbox
from .virtual_machine import VMConfig,VirtualComputer
from .work_store import TERMINAL

LIMIT = 720_000


def _receive(stream, limit):
    line = stream.readline(limit+1)
    if len(line)>limit or not line.endswith(b"\n"):
        raise ValueError("Incomplete computer operation")
    value = json.loads(line)
    if not isinstance(value,dict):
        raise ValueError("Expected an object")
    return value


def computer_request(store, job_id, data):
    if not store.get(job_id,events=False).get("computer_mode"):
        raise ValueError("This objective has no desktop")
    raw = json.dumps({"id":job_id,"request":data}).encode()+b"\n"
    if len(raw)>LIMIT:
        raise ValueError("Computer request too large")
    try:
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
            client.settimeout(85)
            client.connect(str(store.root/"computer.sock"))
            client.sendall(raw)
            with client.makefile("rb") as stream:
                result = _receive(stream,2_700_000)
    except OSError:
        raise ValueError("Computer unavailable. Recheck the screen before sending more input.") from None
    if "error" in result:
        raise ValueError(result["error"])
    return result


class _Handler(socketserver.StreamRequestHandler):
    timeout = 5

    def handle(self):
        try:
            data = _receive(self.rfile,LIMIT)
            result = self.server.service.manual(data["id"],data["request"])
        except ValueError as exc:
            result = {"error":str(exc)[:200]}
        except Exception:
            result = {"error":"Computer unavailable. Check the worker and review the latest screen."}
        self.wfile.write(json.dumps(result).encode()+b"\n")


class ComputerService:
    """Single worker per work root. Serialize agent, user and cleanup operations."""
    def __init__(self,store,config,runtime="default"):
        self.store, self.config, self.runtime = store,config,runtime
        self.recovery = store.root/"computer-recovery"
        self.path = store.root/"computer.sock"
        self.sessions = {}
        self.controls = {}
        self.lock = threading.RLock()
        self.closed = False
        self.unhealthy = False
        self.server = None

    def _launch(self,owner,cancelled):
        if isinstance(self.config,VMConfig):
            return VirtualComputer(self.config,cancelled)
        return Computer(self.config,self.recovery/owner,cancelled,self.runtime)

    def start(self,*,probe=False):
        if self.recovery.exists():
            if isinstance(self.config,VMConfig) and any(self.recovery.rglob("neuroos-*.json")):
                raise RuntimeError("Recover pending OCI guests on the original Docker worker first")
            for child in self.recovery.iterdir():
                if not isinstance(self.config,VMConfig) and child.is_dir() and not child.is_symlink():
                    DockerSandbox(self.config,recovery_dir=child).recover()
        if not self.config:
            return
        if probe:
            # Advertise only after proving that the selected runtime can
            # launch, render a real frame and clean up an isolated guest.
            guest = self._launch("probe",lambda:False)
            try:
                guest.perform({"action":"view"})
            finally:
                guest.close()
        if self.path.is_symlink() or self.path.exists():
            if not stat.S_ISSOCK(self.path.lstat().st_mode):
                raise RuntimeError("Refusing to replace a non-socket")
            self.path.unlink()
        self.server = socketserver.UnixStreamServer(str(self.path),_Handler)
        os.chmod(self.path,0o600)
        self.server.service = self
        self.thread = threading.Thread(target=self.server.serve_forever,args=(.25,),daemon=True)
        self.thread.start()

    def _state(self,job_id):
        job = self.store.get(job_id,events=False)
        if self.closed or self.unhealthy or not job.get("computer_mode") or job["status"] in TERMINAL | {"cancel_requested"}:
            raise ValueError("Desktop unavailable for this objective")
        return job["status"]

    def _paused(self,job_id):
        if self._state(job_id)!="paused":
            raise ValueError("Pause Floki before taking control")
        with self.store.connect() as db:
            return db.execute("SELECT max(seq) FROM work_events WHERE job_id=? AND kind='paused'",(job_id,)).fetchone()[0]

    def _drop(self,job_id):
        self.controls.pop(job_id,None)
        try:
            self.sessions[job_id].close()
        except Exception:
            self.unhealthy = True
            raise
        del self.sessions[job_id]

    def _session(self,job_id,create):
        self._state(job_id)
        session = self.sessions.get(job_id)
        if session and not session.alive():
            self._drop(job_id)
            session = None
        if not session:
            if not create:
                raise ValueError("No active desktop. A new session starts with an empty workspace.")
            if len(self.sessions)>=2:
                raise ValueError("Two active desktops. End one to free capacity.")
            with self.store.connect() as db:
                count = db.execute("SELECT count(*) FROM work_events WHERE job_id=? AND kind='desktop_start'",
                                   (job_id,)).fetchone()[0]
            if count>=3:
                raise ValueError("Desktop session limit reached for this objective")
            self.store.event(job_id,"desktop_start",{"message":"Allocating an isolated computer"})
            def cancelled():
                return self.closed or self.store.get(job_id,events=False)["status"] in TERMINAL | {"cancel_requested"}
            session = self._launch(job_id,cancelled)
            self.sessions[job_id] = session
            self.store.event(job_id,"desktop",{"message":"Started isolated desktop with empty workspace"})
        return session

    def manual(self,job_id,data):
        with self.lock:
            if data=={"action":"view"}:
                return self._session(job_id,False).perform(data)
            pause = self._paused(job_id)
            if data=={"action":"take"}:
                session = self._session(job_id,True)
                session.epoch = uuid.uuid4().hex
                result = session.perform({"action":"view"})
                if self._paused(job_id)!=pause:
                    raise ValueError("Control changed while starting desktop")
                token = secrets.token_hex(32)
                self.controls[job_id] = (pause,token)
                self.store.event(job_id,"desktop",{"message":"User took desktop control"})
                return {**result,"control":token}
            if (not isinstance(data,dict) or set(data)!={"action","command","control","revision"}
                    or data["action"]!="input" or not isinstance(data["control"],str)
                    or self.controls.get(job_id)!=(pause,data["control"])):
                raise ValueError("Take control again in this tab")
            command = validate_input(data["command"],files=True)
            if command["action"]=="view":
                raise ValueError("Use view to observe")
            session = self._session(job_id,False)
            self.store.event(job_id,"desktop_input",{"message":"User requested "+command["action"]})
            result = session.perform(command,data["revision"])
            if isinstance(result,bytes):
                return {"file":base64.b64encode(result).decode()}
            return result

    def agent(self,job_id,command,revision=None):
        with self.lock:
            validate_input(command)
            if self._state(job_id)!="running":
                raise ValueError("Floki does not have control")
            # Never silently discard state after a guest expires or the
            # worker restarts. A new guest needs an explicit user takeover.
            with self.store.connect() as db:
                started = db.execute("SELECT 1 FROM work_events WHERE job_id=? AND kind='desktop_start'",
                                     (job_id,)).fetchone()
            session = self._session(job_id,not started and command["action"]=="view")
            if self.controls.pop(job_id,None):
                session.epoch = uuid.uuid4().hex
            return session.perform(command,revision)

    def current(self,job_id,revision):
        with self.lock:
            if self._state(job_id)!="running":
                raise ValueError("Desktop control has changed")
            session = self._session(job_id,False)
            return session.perform({"action":"view"})["revision"]==revision

    def export_text(self,job_id,name,revision):
        with self.lock:
            if self._state(job_id)!="running":
                raise ValueError("Desktop control has changed")
            session = self._session(job_id,False)
            return session.perform({"action":"read","name":name},revision).decode("utf-8")

    def reap(self):
        if not self.lock.acquire(blocking=False):
            return
        try:
            for job_id,session in list(self.sessions.items()):
                try:
                    self._state(job_id)
                    if session.alive():
                        continue
                except ValueError:
                    pass
                self._drop(job_id)
        finally:
            self.lock.release()

    def close(self):
        self.closed = True
        if self.server:
            self.server.shutdown()
            self.server.server_close()
            self.thread.join()
            self.path.unlink(missing_ok=True)
        with self.lock:
            for job_id in list(self.sessions):
                self._drop(job_id)
