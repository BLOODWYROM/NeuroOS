"""A local-only simulator control center using the standard library."""
from __future__ import annotations
import io
import json
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, unquote
import re
from .work_store import WorkStore
from .repository import Repository
from .work_tools import Workspace

from .backends import DemoBackend
from .memory import Memory
from .planners import DemoPlanner
from .runtime import Agent

WEB = Path(__file__).with_name("web")


class Controller:
    def __init__(self, memory_path: str):
        self.lock = threading.RLock()
        self.memory = Memory(memory_path)
        self.agent = Agent(DemoBackend(), DemoPlanner(), self.memory)
        self.agent.observation = self.agent.backend.observe()

    def state(self):
        with self.lock:
            return self.agent.state()

    def screen(self):
        with self.lock:
            buffer = io.BytesIO()
            self.agent.observation.image.save(buffer, format="PNG")
            return buffer.getvalue()

    def command(self, path: str, data: dict):
        with self.lock:
            if path == "/api/start":
                if set(data) != {"goal"} or not isinstance(data["goal"], str):
                    raise ValueError("A text goal is required")
                self.agent.start(data["goal"])
            elif path == "/api/step":
                if data:
                    raise ValueError("No arguments expected")
                self.agent.step()
            elif path == "/api/stop":
                if data:
                    raise ValueError("No arguments expected")
                self.agent.stop()
            elif path == "/api/reset":
                if data:
                    raise ValueError("No arguments expected")
                self.agent.stop()
                self.agent = Agent(DemoBackend(), DemoPlanner(), self.memory)
                self.agent.observation = self.agent.backend.observe()
            else:
                raise ValueError("Unknown command")
            return self.state()


def make_server(port: int, memory_path: str, work_dir: str | None = None, repo_path: str | None = None):
    if not 0 <= port <= 65535:
        raise ValueError("Invalid port")
    controller = Controller(memory_path)
    token = secrets.token_urlsafe(32)
    work = WorkStore(work_dir) if work_dir is not None else None
    repository = Path(repo_path).expanduser().resolve(strict=True) if repo_path else None
    snapshot_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass  # Do not log requests or query parameters.

        def send(self, data: bytes, status=200, content_type="application/json; charset=utf-8", filename=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            if filename:
                self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob:; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def json_response(self, data, status=200):
            self.send(json.dumps(data).encode(), status)

        def check_host(self):
            return self.headers.get("Host") == f"127.0.0.1:{self.server.server_port}"

        def do_GET(self):
            if not self.check_host():
                return self.json_response({"error": "Invalid host"}, 403)
            path = urlsplit(self.path).path
            if path == "/":
                data = (WEB / "index.html").read_text().replace("__SESSION_TOKEN__", token)
                return self.send(data.encode(), content_type="text/html; charset=utf-8")
            if path in ("/style.css", "/app.js", "/work.js", "/work.css"):
                types = {"/style.css": "text/css", "/app.js": "text/javascript", "/work.js": "text/javascript", "/work.css": "text/css"}
                return self.send((WEB / path[1:]).read_bytes(), content_type=types[path])
            if path.startswith("/api/work/"):
                if not secrets.compare_digest(self.headers.get("X-NeuroOS-Token", ""), token):
                    return self.json_response({"error": "Unauthorized local request"}, 403)
                if work is None:
                    return self.json_response({"error": "Work service not configured"}, 503)
                try:
                    if path == "/api/work/jobs":
                        online = False
                        try:
                            import fcntl
                            with (work.root / "worker.lock").open("r") as lock:
                                try:
                                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                                except BlockingIOError:
                                    online = True
                        except (ImportError, OSError):
                            pass
                        return self.json_response({"jobs": work.list(), "worker_online": online, "repository_available": repository is not None,
                                                   "repository_name": repository.name if repository else None})
                    match = re.fullmatch(r"/api/work/jobs/([0-9a-f]{32})(?:/files/([^/]+))?", path)
                    if match:
                        job_id, filename = match.groups()
                        job = work.get(job_id)
                        ws = Workspace(work.artifact_dir(job_id))
                        if filename is not None:
                            filename = unquote(filename)
                            return self.send(ws.read(filename), content_type="application/octet-stream", filename=filename)
                        job["artifacts"] = ws.list()
                        repo_dir = work.repository_dir(job_id)
                        job["repository"] = Repository(repo_dir).summary() if repo_dir else None
                        return self.json_response(job)
                    return self.json_response({"error": "Not found"}, 404)
                except FileNotFoundError:
                    return self.json_response({"error": "Artifact not found"}, 404)
                except (ValueError, OSError):
                    return self.json_response({"error": "Invalid job or artifact"}, 400)
            if path == "/api/state":
                return self.json_response(controller.state())
            if path == "/api/screen":
                return self.send(controller.screen(), content_type="image/png")
            self.json_response({"error": "Not found"}, 404)

        def do_POST(self):
            if (not self.check_host() or
                self.headers.get("Origin") != f"http://127.0.0.1:{self.server.server_port}" or
                not secrets.compare_digest(self.headers.get("X-NeuroOS-Token", ""), token)):
                return self.json_response({"error": "Unauthorized local request"}, 403)
            try:
                if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                    raise ValueError("JSON required")
                size = int(self.headers.get("Content-Length", "0"))
                if not 2 <= size <= 65_536:
                    raise ValueError("Request body size invalid")
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Expected a JSON object")
                path = urlsplit(self.path).path
                if path.startswith("/api/work/"):
                    if work is None:
                        return self.json_response({"error": "Work service not configured"}, 503)
                    if path == "/api/work/jobs":
                        include_repo = data.pop("include_repository", False)
                        new_project = data.pop("new_project", False)
                        network_allowed = data.pop("network_allowed", False)
                        if set(data) != {"goal", "effort", "approve_writes"} or type(include_repo) is not bool or type(new_project) is not bool or (include_repo and new_project) or type(network_allowed) is not bool:
                            raise ValueError("Goal, effort and approval preference required")
                        if include_repo and repository is None:
                            raise ValueError("No repository was authorized at dashboard startup")
                        if include_repo:
                            if not snapshot_lock.acquire(blocking=False):
                                raise RuntimeError("A repository snapshot is already being imported")
                            try:
                                job = work.create(**data, repo_path=repository, network_allowed=network_allowed)
                            finally:
                                snapshot_lock.release()
                        else:
                            job = work.create(**data, new_project=new_project, network_allowed=network_allowed)
                        return self.json_response(job, 201)
                    match = re.fullmatch(r"/api/work/jobs/([0-9a-f]{32})/(cancel|approve|resume)", path)
                    if not match:
                        return self.json_response({"error": "Not found"}, 404)
                    job_id, command = match.groups()
                    if command == "approve" and set(data) == {"allowed", "approval_id"}:
                        return self.json_response(work.decide(job_id, data["allowed"], data["approval_id"]))
                    if command == "cancel" and not data:
                        return self.json_response(work.cancel(job_id))
                    if command == "resume" and not data:
                        return self.json_response(work.resume(job_id))
                    raise ValueError("Invalid work command")
                return self.json_response(controller.command(path, data))
            except (ValueError, RuntimeError, KeyError) as exc:
                return self.json_response({"error": str(exc)}, 400)
            except OSError:
                return self.json_response({"error": "Local filesystem operation failed"}, 400)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    return server, controller


def serve(port: int, memory_path: str, *, open_browser: bool = True, work_dir: str = "memory/work", repo_path: str | None = None):
    server, controller = make_server(port, memory_path, work_dir, repo_path)
    url = f"http://127.0.0.1:{server.server_port}"
    print(f"NeuroOS control center: {url}\nDesktop lab is simulated. Work jobs require the separately running worker. Press Ctrl+C to stop.")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        controller.agent.stop()
        server.server_close()
        controller.memory.close()
