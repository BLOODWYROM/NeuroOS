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
import uuid
from pathlib import Path
from .sandbox import DockerConfig, DockerSandbox
from .research import BROWSER_TYPES, Research, public_url

MAX_LINE = 4_000_000
SESSION_LIMIT = 600
ACTION_LIMIT = 40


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
            if self._read(time.monotonic()+20).get("kind") != "ready":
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
                    raise RuntimeError("Browser operation rejected: "+str(response.get("error"))[:200])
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
    """One bounded session per local worker, always keyed to the owning job.

    An approval pause keeps the live context if no other job claims the browser.
    Session expiry/restart never replays a click against a fresh page.
    """
    def __init__(self, config: DockerConfig, recovery: Path):
        self.config, self.recovery = config, recovery
        self.session = None
        self.owner = None

    def recover(self):
        DockerSandbox(self.config,recovery_dir=self.recovery).recover()

    def close(self):
        if self.session:
            self.session.close()
            self.session = None
            self.owner = None

    def act(self, job_id, research, cancelled, ws, action, args):
        if action == "navigate":
            public_url(args["url"])
            if self.session and (self.owner != job_id or not self.session.alive()):
                self.close()
            if not self.session:
                self.session = BrowserSession(self.config,self.recovery,research,cancelled)
                self.owner = job_id
        if not self.session or self.owner != job_id or not self.session.alive():
            raise RuntimeError("No active browser for this objective; navigate first")
        # Refresh research object and cancel callback when the worker resumes a job.
        self.session.research, self.session.cancelled = research, cancelled
        if action in ("click","type","scroll") and args["observation_id"] != self.session.observation:
            raise ValueError("Browser observation is stale; observe again")
        try:
            value = self.session.action(action,args)
            png = base64.b64decode(value.pop("png"), validate=True)
            if len(png) > 2_000_000:
                raise ValueError("Browser screenshot exceeds size limit")
            from PIL import Image
            with Image.open(io.BytesIO(png)) as image:
                if image.format != "PNG" or image.size != (1280,800):
                    raise ValueError("Invalid browser screenshot")
                image.verify()
            artifact = ws.create("browser-"+uuid.uuid4().hex[:12]+".png",png)
            url = public_url(value["url"])
            record = research.register(url,value["title"],value.pop("text"),"browser_dom")
            reading = research.read(record["id"],0,5500)
            return {**value,"artifact":artifact,"web_source":record,"content":reading["content"],
                    "total_chars":reading["total_chars"]}
        except (OSError, RuntimeError, ValueError, KeyError):
            # A failed RPC may leave a response in flight. Never dispatch again on
            # an uncertain protocol stream. The next navigation starts fresh.
            self.close()
            raise

    def reap(self, store):
        if self.session and (not self.session.alive() or
            store.get(self.owner,events=False)["status"] not in ("running","awaiting_approval","queued")):
            self.close()
