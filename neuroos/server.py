"""A loopback-only simulator and opt-in real desktop control center."""
from __future__ import annotations
import io
import json
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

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

    def close(self):
        with self.lock:
            self.agent.stop()
            self.memory.close()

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


def make_server(port: int, memory_path: str, *, controller=None, launcher_id: str | None = None):
    if not 0 <= port <= 65535:
        raise ValueError("Invalid port")
    controller = controller or Controller(memory_path)
    token = secrets.token_urlsafe(32)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass  # Do not log requests or query parameters.

        def send(self, data: bytes, status=200, content_type="application/json; charset=utf-8", attachment=None):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            if attachment:
                self.send_header("Content-Disposition",'attachment; filename="'+attachment+'"')
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Permissions-Policy", "microphone=(self), camera=()")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'; form-action 'none'")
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
            if path in ("/style.css", "/app.js", "/voice.js"):
                types = {"/style.css": "text/css", "/app.js": "text/javascript", "/voice.js": "text/javascript"}
                return self.send((WEB / path[1:]).read_bytes(), content_type=types[path])
            if path == "/api/artifact" and hasattr(controller,"artifact"):
                try:
                    query=parse_qs(urlsplit(self.path).query)
                    name,content=controller.artifact(query["id"][0],int(query["index"][0]))
                    return self.send(content,content_type="application/octet-stream",attachment=name)
                except (ValueError,KeyError,IndexError,OSError):
                    return self.json_response({"error":"Generated file unavailable"},404)
            if path == "/api/launcher" and launcher_id is not None:
                return self.json_response({"product": "NeuroOS", "workspace": launcher_id})
            if path == "/api/briefing" and launcher_id is not None and hasattr(controller,"briefing"):
                if not secrets.compare_digest(self.headers.get("X-NeuroOS-Workspace",""), launcher_id):
                    return self.json_response({"error": "Wrong local installation"},403)
                return self.json_response(controller.briefing())
            if path == "/api/accessibility" and launcher_id is not None:
                if not secrets.compare_digest(self.headers.get("X-NeuroOS-Workspace",""), launcher_id):
                    return self.json_response({"error": "Wrong local installation"},403)
                from .diagnostics import accessibility_report
                return self.json_response({**accessibility_report(),
                    "native_control_enabled": bool(getattr(controller, "native_agent", False))})
            if path == "/api/native-session" and launcher_id is not None:
                if not secrets.compare_digest(self.headers.get("X-NeuroOS-Workspace",""), launcher_id):
                    return self.json_response({"error": "Wrong local installation"},403)
                return self.json_response({"product":"NeuroOS","workspace":launcher_id,"token":token})
            if path == "/api/state":
                return self.json_response(controller.state())
            if path == "/api/screen":
                image = controller.screen()
                if not image:
                    return self.json_response({"error": "No captured preview"}, 404)
                return self.send(image, content_type="image/png")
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
                if not 2 <= size <= 8192:
                    raise ValueError("Request body size invalid")
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("Expected a JSON object")
                path = urlsplit(self.path).path
                return self.json_response(controller.command(path, data))
            except (ValueError, RuntimeError, KeyError) as exc:
                return self.json_response({"error": str(exc)}, 400)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    return server, controller


def serve(port: int, memory_path: str, *, open_browser: bool = True,
          mode: str = "demo", model: str | None = None, vision: bool = False,
          max_steps: int = 15, delay: float = 5.0, supervised: bool = False, auto_plan: bool = False,
          native_agent: bool = False, personal_whatsapp: bool = False, allow_preview: bool = True,
          launcher_id: str | None = None, on_ready=None):
    controller = None
    if mode == "desktop":
        from .backends import AutomaticBackend, NativeBackend
        from .live import LiveController
        from .planners import LocalModelPlanner, CommandPlanner
        planner = LocalModelPlanner(model, vision=vision) if model else CommandPlanner()
        if model:
            planner.check_installed()
        import sys
        if native_agent and (sys.platform!="darwin" or not model or supervised):
            raise ValueError("Native autonomous app control requires automatic macOS desktop mode and a local model")
        if supervised:
            backend=NativeBackend()
        elif sys.platform=="darwin":
            backend=AutomaticBackend()
        else:
            from .portable import PortableBackend
            backend=PortableBackend()
        if supervised:
            controller = LiveController(memory_path, backend, planner, delay=delay, max_steps=max_steps)
        else:
            from .automatic import AutomaticController
            controller = AutomaticController(memory_path, backend, planner if model else None, auto_plan=auto_plan,
                                             native_agent=native_agent, personal_whatsapp=personal_whatsapp, allow_preview=allow_preview)
    server, controller = make_server(port, memory_path, controller=controller, launcher_id=launcher_id)
    url = f"http://127.0.0.1:{server.server_port}"
    print(f"NeuroOS control center: {url}")
    if mode == "desktop":
        print("SUPERVISED DESKTOP: per-action approval." if supervised else
              "AUTOMATIC DESKTOP: Start authorizes one supported local mission. No per-action prompts.")
        if not supervised:
            print("Native companion:",getattr(backend,"platform_label","macOS"))
            print("Screen previews require platform support and permission.")
            if native_agent:
                from .diagnostics import accessibility_report
                access = accessibility_report()["accessibility"]
                print("Native in-app Accessibility: " + ("GRANTED" if access is True else "NOT GRANTED" if access is False else "UNKNOWN"))
                if access is not True:
                    print("Check the menu bar access report or run python -m neuroos access-check --request in Terminal.")
            if native_agent: print("Native Accessibility missions enabled; Start authorizes one app-scoped task.")
            if personal_whatsapp: print("Personal WhatsApp exact sends enabled for the local linked Chrome profile.")
            print("Routine AI plans:", "auto-run" if auto_plan else "review once", "· generated messaging drafts require review.")
            print("Accessibility is needed only for synthetic input. Answers and app launches still work.")
        print("Close sensitive windows. Press Stop or Ctrl+C to prevent new actions.")
    else:
        print("Simulator only.")
    print("Press Ctrl+C to stop.")
    try:
        if on_ready is not None:
            on_ready()
        if open_browser:
            webbrowser.open(url)
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        controller.close()
