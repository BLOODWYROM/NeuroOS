"""Isolated graphical computer. No VNC listener, shared directory or host desktop."""
from __future__ import annotations

import base64
import hashlib
import io
import os
from pathlib import Path
import re
import subprocess
import time
import uuid

from PIL import Image

from .guest_channel import GuestChannel
from .sandbox import DockerSandbox

WIDTH, HEIGHT = 1120, 700
LIFETIME = 900
MAX_ACTIONS = 600
RUNTIMES = ("default", "io.containerd.kata.v2", "kata-runtime")
KEY = re.compile(r"(?:(?:ctrl|alt|shift)\+){0,3}(?:[a-zA-Z0-9]|Return|Escape|Tab|BackSpace|Delete|"
                 r"space|Left|Right|Up|Down|Home|End|Prior|Next|Insert|F[1-9]|F1[0-2])")
FIELDS = {"view":(), "launch":("app",), "click":("x","y","button","count"), "move":("x","y"),
          "drag":("x","y","end_x","end_y"), "scroll":("x","y","steps"), "key":("key",),
          "type":("text",), "read":("name",), "put":("name","file")}


def validate_input(cmd, *, files=False):
    if not isinstance(cmd,dict) or not isinstance(cmd.get("action"),str):
        raise ValueError("Expected a desktop operation")
    op = cmd["action"]
    if (op not in FIELDS or set(cmd) != {"action",*FIELDS[op]} or
            (not files and op in ("read","put"))):
        raise ValueError("Unknown or malformed desktop operation")
    for k,limit in (("x",WIDTH),("y",HEIGHT),("end_x",WIDTH),("end_y",HEIGHT)):
        if k in cmd and (type(cmd[k]) is not int or not 0<=cmd[k]<limit):
            raise ValueError("Point outside the desktop")
    if op=="click" and (type(cmd["button"]) is not int or cmd["button"] not in (1,2,3)
                        or type(cmd["count"]) is not int or cmd["count"] not in (1,2)):
        raise ValueError("Invalid mouse button or click count")
    if op=="scroll" and (type(cmd["steps"]) is not int or not 1<=abs(cmd["steps"])<=12):
        raise ValueError("Scroll 1–12 steps")
    if op=="type" and (not isinstance(cmd["text"],str) or not re.fullmatch(r"[ -~]{1,500}",cmd["text"])):
        raise ValueError("Type 1–500 printable ASCII characters, send Return separately")
    if op=="key" and (not isinstance(cmd["key"],str) or not KEY.fullmatch(cmd["key"])):
        raise ValueError("Unsupported key or shortcut")
    if op=="launch" and cmd["app"] not in ("editor","terminal","calculator"):
        raise ValueError("Unsupported desktop application")
    if op in ("read","put"):
        if not isinstance(cmd["name"],str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_. -]{0,99}",cmd["name"]):
            raise ValueError("Use a single filename in /workspace")
        if op=="put" and (not isinstance(cmd["file"],str) or not 1<=len(cmd["file"])<=666668
                          or len(base64.b64decode(cmd["file"],validate=True))>500_000):
            raise ValueError("Transfer limited to 500 KB")
    return cmd


def checked_frame(raw):
    if not isinstance(raw,str) or len(raw)>2_600_000:
        raise ValueError("Frame exceeds size limit")
    png = base64.b64decode(raw,validate=True)
    with Image.open(io.BytesIO(png)) as img:
        if img.format!="PNG" or img.size!=(WIDTH,HEIGHT):
            raise ValueError("Unexpected frame format")
        img.verify()
    return png


class Computer(GuestChannel):
    def __init__(self, config, recovery, cancelled, runtime="default"):
        if runtime not in RUNTIMES:
            raise ValueError("Unknown computer runtime")
        self.name = "neuroos-"+uuid.uuid4().hex
        self.cancelled = cancelled
        self.sandbox = DockerSandbox(config,cancelled,recovery)
        self.process = self.marker = None
        self.buffer = bytearray()
        self.epoch = uuid.uuid4().hex
        self.actions = 0
        self.sandbox.preflight()
        self.marker = self.sandbox._record(self.name)
        try:
            base = self.sandbox.command(self.name,["python3"],LIFETIME)
            command = base[:base.index("-c")]
            if runtime!="default":
                command.insert(command.index("create")+1,"--runtime="+runtime)
            script = Path(__file__).with_name("computer_worker.py").read_text(encoding="utf-8")
            command.extend(["-c", 'exec timeout -k 2s "$1" python3 -I -u -c "$2"',
                            "floki-computer",str(LIFETIME)+"s",script])
            self.sandbox.create_stopped(command)
            if runtime!="default":
                inspect = subprocess.run(config.cli()+["container","inspect","--format",
                                         "{{.HostConfig.Runtime}}",self.name],env=self.sandbox._env(),
                                         capture_output=True,timeout=10)
                if inspect.returncode or inspect.stdout.strip()!=runtime.encode():
                    raise RuntimeError("Container runtime mismatch. Refusing to start desktop.")
            self.started = time.monotonic()
            self.process = subprocess.Popen(config.cli()+["start","--attach","--interactive",self.name],
                env=self.sandbox._env(),stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
            for file in (self.process.stdin,self.process.stdout):
                os.set_blocking(file.fileno(),False)
            frame = self._read(self.started+25)
            if frame.get("kind")!="ready":
                raise RuntimeError("Computer startup failed: "+str(frame.get("error","unknown"))[:180])
        except BaseException:
            self.close()
            raise

    def alive(self):
        return self.process is not None and self.process.poll() is None and self.remaining()>0

    def remaining(self):
        return max(0,int(LIFETIME - (time.monotonic()-self.started)))

    def _rpc(self, cmd):
        if not self.alive():
            raise RuntimeError("Desktop expired")
        try:
            deadline=time.monotonic()+10
            self._write(cmd,deadline)
            result=self._read(deadline)
        except BaseException:
            self.close()
            raise
        if "error" in result:
            raise ValueError("Guest could not complete operation. Inspect the desktop before retrying.")
        return result

    def _screen(self, data):
        png = checked_frame(data.get("png"))
        revision = hashlib.sha256(self.epoch.encode()+png).hexdigest()
        return {"png":data["png"],"revision":revision,"seconds":self.remaining(),"actions":self.actions}

    def perform(self, cmd, revision=None):
        validate_input(cmd,files=True)
        if cmd["action"]=="view":
            return self._screen(self._rpc(cmd))
        if self.actions>=MAX_ACTIONS:
            raise ValueError("Computer action limit reached")
        current=self._screen(self._rpc({"action":"view"}))
        if not isinstance(revision,str) or revision!=current["revision"]:
            raise ValueError("Desktop changed. Review the latest frame before acting.")
        # Consume before dispatch, including ambiguous failures and identical pixels.
        self.epoch=uuid.uuid4().hex
        self.actions+=1
        reply=self._rpc(cmd)
        if cmd["action"]=="read":
            data=base64.b64decode(reply["file"],validate=True)
            if not data or len(data)>500_000:
                raise ValueError("Expected 1–500000 bytes")
            return data
        if cmd["action"]=="put":
            readback=base64.b64decode(self._rpc({"action":"read","name":cmd["name"]})["file"],validate=True)
            if readback!=base64.b64decode(cmd["file"],validate=True):
                raise ValueError("Guest file verification failed")
            return self._screen(self._rpc({"action":"view"}))
        return self._screen(reply)
