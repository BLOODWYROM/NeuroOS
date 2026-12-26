"""A fresh kernel and ephemeral root per Floki desktop on a Linux worker."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
import uuid

from .computer import Computer, LIFETIME

VM_RUNTIMES = ("qemu-kvm", "qemu-tcg")


def _digest(path, limit):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022 or not 0 < info.st_size <= limit:
        raise ValueError("Expected bounded, protected VM image files")
    h = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024*1024), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass(frozen=True)
class VMConfig:
    image: str
    directory: Path
    runtime: str

    def verify(self):
        if self.runtime not in VM_RUNTIMES or not isinstance(self.image,str) or not re.fullmatch("sha256:[0-9a-f]{64}",self.image):
            raise ValueError("Select an explicit VM runtime and pin the bundle digest")
        root = self.directory
        if not root.is_absolute() or root.is_symlink() or not root.is_dir() or root.stat().st_mode & 0o022:
            raise ValueError("Use an absolute, protected VM bundle directory")
        manifest = root/"SHA256SUMS"
        if "sha256:"+_digest(manifest,512) != self.image:
            raise ValueError("Unexpected VM manifest identity")
        actual = "".join(_digest(root/name, limit)+"  "+name+"\n"
                         for name,limit in (("kernel",64<<20),("initrd.gz",768<<20)))
        if actual.encode()!=manifest.read_bytes():
            raise ValueError("VM bundle checksum mismatch")

    def command(self):
        self.verify()
        binary = shutil.which("qemu-system-x86_64")
        if sys.platform!="linux" or not binary or os.geteuid()==0:
            raise RuntimeError("Use a non-root Linux QEMU worker")
        kvm = self.runtime=="qemu-kvm"
        if kvm and not os.access("/dev/kvm",os.R_OK|os.W_OK):
            raise RuntimeError("KVM unavailable. Software fallback is disabled.")
        return [binary,"-no-user-config","-nodefaults","-no-reboot","-display","none",
                "-machine","q35","-accel","kvm" if kvm else "tcg","-cpu","host" if kvm else "max",
                "-m","2048M","-smp","1","-nic","none","-monitor","none","-serial","none",
                "-sandbox","on,obsolete=deny,elevateprivileges=deny,spawn=deny,resourcecontrol=deny",
                "-kernel",str(self.directory/"kernel"),"-initrd",str(self.directory/"initrd.gz"),
                "-append","quiet panic=1 rdinit=/init random.trust_cpu=on",
                "-chardev","stdio,id=agent,signal=off","-device","virtio-serial-pci",
                "-device","virtserialport,nr=1,chardev=agent,name=org.floki.control"]


class VirtualComputer(Computer):
    """Shares the same framed input, revision checks and screenshot verification as OCI."""
    def __init__(self,config,cancelled,*,diagnostics=subprocess.DEVNULL):
        command = config.command()
        self.process = self.marker = self.timer = None
        self.cancelled = cancelled
        self.buffer = bytearray()
        self.epoch = uuid.uuid4().hex
        self.actions = 0
        if cancelled():
            raise RuntimeError("Cancelled before VM launch")
        self.started = time.monotonic()
        try:
            self.process = subprocess.Popen([sys.executable,"-I",str(Path(__file__).with_name("vm_exec.py")),
                                             str(os.getpid()),*command],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=diagnostics,cwd="/",
                env={"PATH":os.defpath,"HOME":"/nonexistent","LC_ALL":"C"})
            self.timer = threading.Timer(LIFETIME,self.process.kill)
            self.timer.daemon = True
            self.timer.start()
            for f in (self.process.stdin,self.process.stdout):
                os.set_blocking(f.fileno(),False)
            ready = self._read(self.started+70)
            if ready.get("kind")!="ready" or not ready.get("boot"):
                if diagnostics is None:
                    print("Guest startup:",str(ready.get("kind"))[:40],str(ready.get("error"))[:160],file=sys.stderr)
                raise RuntimeError("Desktop VM did not finish startup")
            self.boot = uuid.UUID(ready["boot"])
        except BaseException:
            self.close()
            raise

    def close(self):
        process = self.process
        if self.timer:
            self.timer.cancel()
        super().close()
        if process is not None and process.poll() is None:
            raise RuntimeError("VM shutdown unconfirmed")


def configured_computer(image,runtime,bundle,docker_socket):
    if runtime in VM_RUNTIMES:
        if not bundle or not image:
            raise ValueError("A VM requires --vm-bundle and pinned --computer-image")
        config = VMConfig(image,Path(bundle),runtime)
        config.command()
        return config
    if bundle or (runtime!="default" and not image):
        raise ValueError("Check --computer-runtime, --vm-bundle and --computer-image")
    if image:
        from .sandbox import DockerConfig,DockerSandbox
        config = DockerConfig(image,docker_socket)
        DockerSandbox(config).preflight()
        return config


def verify_host(config):
    """Run a two-guest isolation smoke test on the actual deployment host."""
    from contextlib import ExitStack
    from .computer import checked_frame
    import base64

    with ExitStack() as stack:
        guests=[]
        for _ in range(2):
            guest=VirtualComputer(config,lambda:False)
            stack.callback(guest.close)
            guests.append(guest)
        first,second=guests
        if first.boot==second.boot:
            raise RuntimeError("VM boot identities must differ")
        frames=[guest.perform({"action":"view"}) for guest in guests]
        for frame in frames:
            checked_frame(frame["png"])
        # Both guests must be able to create the same filename exclusively
        # and read their own bytes after the other write.
        payloads=[os.urandom(32) for _ in guests]
        for guest,frame,data in zip(guests,frames,payloads):
            guest.perform({"action":"put","name":"isolation.bin",
                           "file":base64.b64encode(data).decode("ascii")},frame["revision"])
        for guest,data in zip(guests,payloads):
            revision=guest.perform({"action":"view"})["revision"]
            if guest.perform({"action":"read","name":"isolation.bin"},revision)!=data:
                raise RuntimeError("VM workspace readback mismatch")
    return {"runtime":config.runtime,"bundle":config.image,"distinct_boots":2,
            "verified_screens":2,"separate_workspaces":True,"guests_stopped":True}
