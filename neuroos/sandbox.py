"""Opt-in OCI execution boundary. Never execute model commands on the host.

Only a locally available, operator-selected immutable image is allowed. The
container receives a tar snapshot over stdin, no bind mounts or credentials.
"""
from __future__ import annotations

import base64
import io
import json
import os
import re
import selectors
import shutil
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

IMAGE_ID = r"sha256:[0-9a-f]{64}"
IMAGE_DIGEST = r"[a-z0-9][a-z0-9._-]*(?::[0-9]{1,5})?(?:/[a-z0-9][a-z0-9._-]*)*@"+IMAGE_ID

CREATE_TIMEOUT = 45
MAX_OUTPUT = 48_000
MAX_PREVIEW_OUTPUT = 2_800_000
RUNNER = 'set -eu; limit=$1; shift; tar -xf - -C /workspace; cd /workspace; exec timeout -k 2s "$limit" "$@"'
PREVIEW = """import base64, pathlib, sys
from playwright.sync_api import sync_playwright
path=pathlib.Path('/workspace',sys.argv[1]).resolve()
if not path.is_relative_to('/workspace') or not path.is_file():
    raise ValueError('Invalid preview path')
with sync_playwright() as p:
    browser=p.chromium.launch(headless=True, chromium_sandbox=True)
    page=browser.new_page(viewport={'width':1280,'height':800})
    page.goto(path.as_uri(), wait_until='domcontentloaded', timeout=15000)
    image=page.screenshot(timeout=10000)
    browser.close()
print('NEUROOS_PNG:'+base64.b64encode(image).decode('ascii'))
"""


@dataclass(frozen=True)
class DockerConfig:
    image: str
    socket: str = "/var/run/docker.sock"
    preview: bool = False
    seccomp_profile: str | None = None

    def __post_init__(self):
        if not isinstance(self.image, str) or len(self.image)>340 or not (re.fullmatch(IMAGE_ID, self.image) or re.fullmatch(IMAGE_DIGEST, self.image)):
            raise ValueError("Sandbox image must be a local immutable image ID or repository@sha256 digest")
        if not isinstance(self.socket, str) or not Path(self.socket).is_absolute() or "\0" in self.socket:
            raise ValueError("Docker socket must be an absolute local Unix socket path")

        if self.seccomp_profile is not None:
            profile=Path(self.seccomp_profile)
            if not profile.is_absolute() or profile.is_symlink() or not profile.is_file() or profile.stat().st_size>200000:
                raise ValueError("Browser seccomp profile must be an operator-reviewed bounded absolute JSON file")
            data=json.loads(profile.read_text())
            if not isinstance(data,dict) or data.get("defaultAction") not in ("SCMP_ACT_ERRNO","SCMP_ACT_KILL","SCMP_ACT_KILL_PROCESS") or not isinstance(data.get("syscalls"),list):
                raise ValueError("Refusing non-deny-default seccomp profile")
    def cli(self):
        return ["docker", "--host", "unix://" + self.socket]


class DockerSandbox:
    def __init__(self, config: DockerConfig, cancelled: Callable[[], bool] | None = None,
                 recovery_dir: Path | None = None):
        self.config = config
        self.cancelled = cancelled or (lambda: False)
        self.recovery_dir = recovery_dir

    def command(self, name: str, argv: list[str], timeout: int = 120):
        return self.config.cli() + [
            "create", "--pull", "never", "--interactive", "--name", name,
            "--no-healthcheck", "--restart", "no", "--stop-timeout", "3",
            "--network", "none", "--ipc", "none", "--read-only",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges=true",
            *(["--security-opt","seccomp="+self.config.seccomp_profile] if self.config.seccomp_profile else []),
            "--pids-limit", "128", "--memory", "768m", "--memory-swap", "768m",
            "--cpus", "1.0", "--ulimit", "nofile=256:256", "--ulimit", "fsize=33554432:33554432",
            "--user", "65532:65532", "--log-driver", "none",
            "--tmpfs", "/workspace:rw,exec,nosuid,nodev,size=64m,uid=65532,gid=65532,mode=0700",
            "--tmpfs", "/tmp:rw,exec,nosuid,nodev,size=64m,uid=65532,gid=65532,mode=0700",
            "--env", "HOME=/tmp", "--env", "PYTHONDONTWRITEBYTECODE=1",
            "--workdir", "/workspace", "--entrypoint", "/bin/sh", self.config.image,
            "-c", RUNNER, "neuroos-sandbox", str(timeout) + "s", *argv,
        ]

    @staticmethod
    def _env():
        # No forwarded credentials, Docker context, proxies or user variables.
        return {"PATH": os.environ.get("PATH", os.defpath), "HOME": "/nonexistent"}

    def preflight(self):
        if not shutil.which("docker") or not Path(self.config.socket).is_socket():
            raise RuntimeError("Docker sandbox unavailable; install Docker and configure its local Unix socket")
        try:
            check = subprocess.run(self.config.cli() + ["image", "inspect", "--format", "{{json .}}", self.config.image],
                                   capture_output=True, check=True, timeout=10, env=self._env())
            data = json.loads(check.stdout)
            if not isinstance(data, dict) or not isinstance(data.get("Config"), dict):
                raise ValueError("Missing image configuration")
            image = data.get("Id")
            digests = data.get("RepoDigests") or []
            volumes = data["Config"].get("Volumes")
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            raise RuntimeError("Configured Docker image is unavailable; no host fallback") from exc
        if (not isinstance(image, str) or not re.fullmatch(IMAGE_ID, image)
                or not (image == self.config.image if "@" not in self.config.image
                        else isinstance(digests, list) and self.config.image in digests)
                or volumes not in (None, {})):
            raise RuntimeError("Image identity mismatch or image declares writable volumes")

    def create_stopped(self, command):
        """Bound cold image preparation independently of the approved run time."""
        if command[:len(self.config.cli())+1] != [*self.config.cli(), "create"]:
            raise ValueError("Expected an isolated container creation command")
        if self.cancelled():
            raise RuntimeError("Operation cancelled before container creation")
        deadline = time.monotonic() + CREATE_TIMEOUT
        try:
            # No model process runs during create. Never start or retry a container
            # on ambiguous completion. Both callers own a named cleanup marker.
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.DEVNULL, env=self._env())
            try:
                while True:
                    if self.cancelled():
                        raise RuntimeError("Operation cancelled during container creation")
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise RuntimeError("Docker container creation timed out before dispatch")
                    try:
                        code = process.wait(timeout=min(0.25, remaining))
                    except subprocess.TimeoutExpired:
                        continue
                    if code:
                        raise RuntimeError("Docker container creation failed before dispatch")
                    if self.cancelled():
                        raise RuntimeError("Operation cancelled before container dispatch")
                    return
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=3)
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError("Docker container creation failed before dispatch") from exc

    def _remove(self, name: str):
        if not re.fullmatch(r"neuroos-[0-9a-f]{32}", name):
            raise ValueError("Invalid sandbox recovery name")
        try:
            cleanup = subprocess.run(self.config.cli() + ["rm", "-f", name], capture_output=True,
                                     timeout=10, env=self._env())
        except (OSError, subprocess.SubprocessError) as exc:
            raise RuntimeError("Sandbox cleanup could not be confirmed; inspect the Docker daemon") from exc
        if cleanup.returncode and b"No such container" not in cleanup.stderr:
            raise RuntimeError("Sandbox cleanup could not be confirmed; inspect the Docker daemon")

    def _record(self, name: str):
        if self.recovery_dir is None:
            return None
        self.recovery_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        if any(self.recovery_dir.glob("neuroos-*.json")):
            raise RuntimeError("Prior sandbox cleanup is unconfirmed; restart worker to recover")
        marker = self.recovery_dir / (name + ".json")
        fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump({"name": name, "socket": self.config.socket}, f)
            f.flush()
            os.fsync(f.fileno())
        return marker

    def recover(self):
        if self.recovery_dir is None or not self.recovery_dir.exists():
            return
        for marker in self.recovery_dir.glob("neuroos-*.json"):
            info = json.loads(marker.read_text())
            if info.get("socket") != self.config.socket or marker.name != info.get("name", "") + ".json":
                raise RuntimeError("Sandbox recovery needs the original Docker socket; inspect markers")
            self._remove(info["name"])
            marker.unlink()

    def run(self, archive: bytes, argv: list[str], timeout: int, *, output_limit: int = MAX_OUTPUT):
        if not isinstance(argv, list) or not 1 <= len(argv) <= 32 or any(
            not isinstance(v, str) or not v or len(v) > 4000 or "\0" in v for v in argv
        ):
            raise ValueError("Provide a bounded executable argument vector")
        if type(timeout) is not int or not 1 <= timeout <= 120:
            raise ValueError("Sandbox timeout must be 1–120 seconds")
        if len(archive) > 20_000_000:
            raise ValueError("Sandbox snapshot archive too large")
        if self.cancelled():
            raise RuntimeError("Operation cancelled before sandbox startup")
        self.preflight()
        name = "neuroos-" + uuid.uuid4().hex
        marker = self._record(name)
        import tempfile
        process = None
        creation_attempted = False
        buffer = bytearray()
        truncated = False
        timed_out = cancelled = False
        start = time.monotonic()
        try:
            # Create a named stopped container before dispatch. Even an uncertain
            # create cannot execute code; cleanup can address the known name.
            creation_attempted = True
            self.create_stopped(self.command(name, argv, timeout))
            if self.cancelled():
                raise RuntimeError("Operation cancelled before sandbox dispatch")
            # A temporary bounded input file avoids deadlocking on stdin vs stdout pipes.
            with tempfile.TemporaryFile() as input_file:
                input_file.write(archive)
                input_file.seek(0)
                dispatched = time.monotonic()
                process = subprocess.Popen(self.config.cli() + ["start", "--attach", "--interactive", name], stdin=input_file,
                                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                           env=self._env())
                assert process.stdout is not None
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    while True:
                        if self.cancelled():
                            cancelled = True
                            break
                        if time.monotonic() - dispatched >= timeout:
                            timed_out = True
                            break
                        ready = selector.select(timeout=.2)
                        if not ready:
                            continue
                        chunk = os.read(process.stdout.fileno(), 65536)
                        if not chunk:
                            break
                        room = max(0, output_limit - len(buffer))
                        buffer.extend(chunk[:room])
                        if len(chunk) > room:
                            truncated = True
                if not timed_out and not cancelled:
                    try:
                        process.wait(timeout=max(.1, timeout - (time.monotonic() - dispatched)))
                    except subprocess.TimeoutExpired:
                        timed_out = True
                exit_code = None
                if not timed_out and not cancelled:
                    try:
                        status = subprocess.run(self.config.cli() + ["inspect", "--format", "{{.State.Status}} {{.State.ExitCode}}", name],
                                                capture_output=True, check=True, timeout=5, env=self._env())
                        state, code = status.stdout.decode().strip().split()
                        if state != "exited":
                            raise RuntimeError("Container exit state could not be verified")
                        exit_code = int(code)
                        if exit_code == 0 and process.returncode != 0:
                            raise RuntimeError("Attached process and container exit codes disagree")
                    except (OSError, subprocess.SubprocessError, ValueError) as exc:
                        raise RuntimeError("Container exit state could not be verified") from exc
                return {"exit_code": exit_code, "output": buffer.decode("utf-8", errors="replace"),
                        "truncated": truncated, "timed_out": timed_out, "cancelled": cancelled,
                        "duration_ms": round((time.monotonic() - start)*1000)}
        except OSError as exc:
            raise RuntimeError("Docker sandbox could not start; no host fallback") from exc
        finally:
            if process is not None:
                # Kill the named container, not just the attached CLI; cleanup is attempted
                # even after timeout or cancellation. Never run an unbounded rm command.
                if process.poll() is None:
                    process.kill()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
                if process.stdout:
                    process.stdout.close()
            if creation_attempted:
                # Unconfirmed cleanup leaves its durable marker for worker restart.
                self._remove(name)
                if marker:
                    marker.unlink()

    def screenshot(self, archive: bytes, html_path: str) -> bytes:
        if not self.config.preview:
            raise RuntimeError("Static browser preview is not enabled by the operator")
        result = self.run(archive, ["python", "-c", PREVIEW, html_path], 50,
                          output_limit=MAX_PREVIEW_OUTPUT)
        if result["exit_code"] != 0 or result["truncated"] or result["timed_out"] or result["cancelled"]:
            raise RuntimeError("Isolated browser preview failed; check browser image and sandbox support")
        lines = [line for line in result["output"].splitlines() if line.startswith("NEUROOS_PNG:")]
        if len(lines) != 1:
            raise RuntimeError("Browser did not return a screenshot")
        data = base64.b64decode(lines[0].split(":", 1)[1], validate=True)
        if len(data) > 2_000_000:
            raise ValueError("Screenshot exceeds artifact limit")
        from PIL import Image
        with Image.open(io.BytesIO(data)) as image:
            if image.format != "PNG" or image.size != (1280, 800):
                raise ValueError("Unexpected screenshot format or dimensions")
            image.verify()
        return data
