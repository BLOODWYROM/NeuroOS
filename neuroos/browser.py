"""Live browser controller: a persistent offline Chromium container with a
strict public-HTTPS relay. Every page request is brokered; no network fallback.
"""
from __future__ import annotations
import base64
import io
import json
import os
import re
import selectors
import subprocess
import time
import threading
import uuid
from pathlib import Path
from .sandbox import DockerConfig, DockerSandbox
from .research import BROWSER_TYPES, Research, public_url

MAX_LINE = 4_000_000
SESSION_LIMIT = 600
ACTION_LIMIT = 40


class BrowserRejected(ValueError):
    """A bounded browser action was rejected; the live session may be observed again."""


class BrowserSession:
    def __init__(self, config: DockerConfig, recovery: Path, research: Research, cancelled):
        self.sandbox = DockerSandbox(config, cancelled, recovery)
        self.research, self.cancelled = research, cancelled
        self.name = "neuroos-" + uuid.uuid4().hex
        self.process = None
        self.marker = None
        self.buffer = bytearray()
        self.started = time.monotonic()
        self.actions = 0
        self.observation = None
        self.sandbox.preflight()
        self.marker = self.sandbox._record(self.name)
        try:
            script = Path(__file__).with_name("browser_worker.py").read_text()
            # Reuse the strict OCI creation policy. Replace the trusted entrypoint
            # command (not model input) with a bounded long-lived browser RPC.
            base = self.sandbox.command(self.name, ["python"], SESSION_LIMIT)
            root = base.index("-c")
            command = base[:root] + ["-c", 'exec timeout -k 2s 600s python -u -c "$1"', "neuroos-browser", script]
            subprocess.run(command, capture_output=True, check=True, timeout=12, env=self.sandbox._env())
            process = subprocess.Popen(config.cli()+["start","--attach","--interactive",self.name],
                                       stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                       env=self.sandbox._env())
            self.process = process
            os.set_blocking(process.stdin.fileno(), False)
            os.set_blocking(process.stdout.fileno(), False)
            initial = self._read(time.monotonic()+20)
            if initial.get("kind") == "startup_error":
                raise RuntimeError("Isolated Chromium startup failed: "+str(initial.get("error","unknown"))[:2800])
            if initial.get("kind") != "ready":
                raise RuntimeError("Isolated browser did not initialize")
        except BaseException:
            self.close()
            raise

    def alive(self):
        return self.process is not None and self.process.poll() is None and time.monotonic()-self.started < SESSION_LIMIT-5

    def _wait(self, fd, event, deadline):
        with selectors.DefaultSelector() as selector:
            selector.register(fd, event)
            while time.monotonic() < deadline:
                if self.cancelled():
                    raise RuntimeError("Browser action cancelled")
                if selector.select(timeout=min(.2,max(0,deadline-time.monotonic()))):
                    return
        raise RuntimeError("Browser action timeout")

    def _read(self, deadline):
        fd = self.process.stdout.fileno()
        while True:
            at = self.buffer.find(b"\n")
            if at >= 0:
                line = bytes(self.buffer[:at]); del self.buffer[:at+1]
                result = json.loads(line)
                if not isinstance(result, dict):
                    raise ValueError("Invalid browser protocol frame")
                return result
            if len(self.buffer) >= MAX_LINE:
                raise ValueError("Browser protocol frame exceeds limit")
            self._wait(fd, selectors.EVENT_READ, deadline)
            chunk = os.read(fd, 65536)
            if not chunk:
                raise RuntimeError("Isolated browser disconnected")
            self.buffer.extend(chunk)

    def _write(self, value, deadline):
        payload = json.dumps(value, ensure_ascii=False).encode()+b"\n"
        if len(payload) > MAX_LINE:
            raise ValueError("Browser relay frame exceeds limit")
        fd = self.process.stdin.fileno()
        offset = 0
        while offset < len(payload):
            self._wait(fd, selectors.EVENT_WRITE, deadline)
            try:
                offset += os.write(fd, payload[offset:offset+65536])
            except BlockingIOError:
                continue

    def _relay(self, request):
        response = {"kind":"response","id":request.get("id"),"ok":False}
        try:
            # The browser cannot choose headers, request method, protocol or IP.
            url = public_url(request["url"])
            data = self.research.transport.request(url, types=BROWSER_TYPES, redirects=0)
            headers = {"content-type":data.content_type,
                       "referrer-policy":"no-referrer",
                       "x-content-type-options":"nosniff"}
            if data.location:
                headers["location"] = data.location
            response.update(ok=True,status=data.status,headers=headers,body=base64.b64encode(data.body).decode())
        except (OSError, ValueError, RuntimeError, KeyError):
            pass
        return response

    def action(self, action, args):
        if not self.alive() or self.actions >= ACTION_LIMIT:
            raise RuntimeError("Browser session expired; navigate again")
        if action == "navigate":
            args = {"url": public_url(args["url"])}
        self.actions += 1
        deadline = time.monotonic()+45
        self._write({"kind":"action","action":action,"args":args},deadline)
        while True:
            response = self._read(deadline)
            if response.get("kind") == "request":
                self._write(self._relay(response),deadline)
            elif response.get("kind") == "result":
                if not response.get("ok"):
                    self.observation=None
                    raise BrowserRejected("Browser operation rejected: "+str(response.get("error"))[:200])
                value = response["observation"]
                self.observation = value["observation_id"]
                return value
            else:
                raise ValueError("Unexpected browser protocol message")

    def close(self):
        process = self.process
        self.process = None
        if process is not None:
            if process.poll() is None:
                process.kill()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
            if process.stdin:
                process.stdin.close()
            if process.stdout:
                process.stdout.close()
        if self.marker is not None:
            self.sandbox._remove(self.name)
            self.marker.unlink()
            self.marker = None


class BrowserManager:
    """Bounded separate browser sessions, keyed to each job.

    Paused or approval-waiting jobs maintain their existing context until the
    hard session TTL expires. No silent replay or host-browser fallback.
    """
    def __init__(self,config:DockerConfig,recovery:Path,capacity=2):
        if not 1<=capacity<=4:raise ValueError("Invalid browser session capacity")
        self.config,self.recovery=config,recovery
        self.capacity=capacity;self.sessions={};self.lock=threading.RLock()
    def recover(self):
        DockerSandbox(self.config,recovery_dir=self.recovery).recover()
        if self.recovery.exists():
            for child in self.recovery.iterdir():
                if child.is_dir() and not child.is_symlink() and re.fullmatch(r"[0-9a-f]{32}",child.name):DockerSandbox(self.config,recovery_dir=child).recover()
    def close(self,job_id=None):
        with self.lock:self._close(job_id)
    def _close(self,job_id=None):
        for owner in list(self.sessions) if job_id is None else [job_id]:
            session=self.sessions.pop(owner,None)
            if session:session.close()
    def act(self,job_id,research,cancelled,ws,action,args):
        with self.lock:return self._act(job_id,research,cancelled,ws,action,args)
    def _act(self,job_id,research,cancelled,ws,action,args):
        session=self.sessions.get(job_id)
        if session and not session.alive():
            self.close(job_id);session=None
        if action=="navigate":
            public_url(args["url"])
            if not session:
                if len(self.sessions)>=self.capacity:
                    raise RuntimeError("Browser capacity reached; wait for another session to finish or expire")
                session=BrowserSession(self.config,self.recovery/job_id,research,cancelled)
                self.sessions[job_id]=session
        if not session:raise RuntimeError("No active browser for this objective; navigate first")
        session.research,session.cancelled=research,cancelled
        if action in ("click","click_at","type","scroll") and args["observation_id"]!=session.observation:
            raise ValueError("Browser observation is stale; observe again")
        try:
            value=session.action(action,args)
            png=base64.b64decode(value.pop("png"),validate=True)
            if len(png)>2_000_000:raise ValueError("Browser screenshot exceeds size limit")
            from PIL import Image
            with Image.open(io.BytesIO(png)) as image:
                if image.format!="PNG" or image.size!=(1280,800):raise ValueError("Invalid browser screenshot")
                image.verify()
            artifact=ws.create("browser-"+uuid.uuid4().hex[:12]+".png",png)
            url=public_url(value["url"])
            record=research.register(url,value["title"],value.pop("text"),"browser_dom")
            reading=research.read(record["id"],0,5500)
            return {**value,"artifact":artifact,"web_source":record,"content":reading["content"],"total_chars":reading["total_chars"]}
        except BrowserRejected:
            # An invalid click does not destroy the entire isolated session.
            # The worker invalidates its observation, requiring a new capture.
            raise
        except (OSError,RuntimeError,ValueError,KeyError):
            self.close(job_id);raise
    def reap(self,store):
        if not self.lock.acquire(blocking=False):return
        try:
            for job_id,session in list(self.sessions.items()):
                try:state=store.get(job_id,events=False)["status"]
                except ValueError:state="deleted"
                if not session.alive() or state not in ("running","awaiting_approval","queued","paused","pause_requested"):
                    self._close(job_id)
        finally:self.lock.release()
