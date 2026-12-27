"""A local-only simulator control center using the standard library."""
from __future__ import annotations
import io
import json
import secrets
import threading
import time
import ssl
from http.cookies import SimpleCookie
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit, unquote, parse_qs
import re
from .work_store import WorkStore, TERMINAL
from .identity import COOKIE, SESSION_SECONDS
from .personal import PersonalStore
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


class BoundedServer(ThreadingHTTPServer):
    """Bound connection concurrency, request lifetime and TLS handshakes."""
    daemon_threads=True
    def __init__(self,address,handler,tls_context=None):
        self.slots=threading.BoundedSemaphore(48)
        self.tls=tls_context
        super().__init__(address,handler)
    def get_request(self):
        request,address=super().get_request();request.settimeout(15);return request,address
    def process_request(self,request,client_address):
        if not self.slots.acquire(blocking=False):
            request.close();return
        try:super().process_request(request,client_address)
        except BaseException:
            self.slots.release();raise
    def process_request_thread(self,request,client_address):
        try:
            if self.tls:
                request=self.tls.wrap_socket(request,server_side=True)
            super().process_request_thread(request,client_address)
        except (OSError,ssl.SSLError):
            request.close()
        finally:self.slots.release()

def make_server(port: int, memory_path: str, work_dir: str | None = None, repo_path: str | None = None, *, identity=None, host="127.0.0.1",tls_context=None,oauth_config=None,vault_key=None,private_sites=()):
    if not 0 <= port <= 65535:
        raise ValueError("Invalid port")
    if identity and (tls_context is None or work_dir is not None or repo_path is not None):
        raise ValueError("Hosted mode requires direct TLS and isolated per-account workspaces")
    if bool(oauth_config)!=bool(vault_key) or (oauth_config and (not identity or oauth_config.origin!=identity.origin)):
        raise ValueError("OAuth config and vault key require matching hosted HTTPS origin")
    if not identity and (host!="127.0.0.1" or tls_context):
        raise ValueError("Unauthenticated dashboard must remain loopback-only")
    if private_sites and (identity or not work_dir or len(private_sites)>4):
        raise ValueError("Private profiles require the local dashboard and at most four sites")
    controller = Controller(memory_path) if not identity else None
    local_token = secrets.token_urlsafe(32)
    local_work = WorkStore(work_dir) if work_dir is not None else None
    local_personal = PersonalStore(local_work) if local_work else None
    profiles={}
    if private_sites:
        from .private_browser import PrivateBrowser,site_origin
        origins=list(dict.fromkeys(site_origin(s) for s in private_sites))
        profiles={origin:PrivateBrowser(local_work.root,origin) for origin in origins}
    stream_slots=threading.BoundedSemaphore(8)
    repository = Path(repo_path).expanduser().resolve(strict=True) if repo_path else None
    snapshot_lock = threading.Lock()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass  # Do not log requests or query parameters.

        def send(self, data: bytes, status=200, content_type="application/json; charset=utf-8", filename=None,headers=None):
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
            if identity:self.send_header("Strict-Transport-Security","max-age=31536000")
            for key,value in (headers or {}).items():self.send_header(key,value)
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def json_response(self,data,status=200,headers=None):
            self.send(json.dumps(data).encode(),status,headers=headers)

        def check_host(self):
            return self.headers.get("Host") == (identity.host if identity else f"127.0.0.1:{self.server.server_port}")

        def origin_ok(self):
            return self.headers.get("Origin")== (identity.origin if identity else f"http://127.0.0.1:{self.server.server_port}")

        def cookie(self):
            jar=SimpleCookie()
            try:jar.load(self.headers.get("Cookie",""))
            except Exception:return None
            return jar[COOKIE].value if COOKIE in jar else None

        def scope(self):
            if not identity:return local_work,local_personal,local_token
            self.principal=identity.resolve(self.cookie())
            if not self.principal:return None,None,None
            work,personal=identity.workspace(self.principal.id)
            return work,personal,self.principal.csrf


        def oauth(self,work):
            if not oauth_config or not work:return None
            from .oauth import OAuthService
            from .vault import Vault
            return OAuthService(oauth_config,Vault(work.root,vault_key))

        def do_GET(self):
            if not self.check_host():
                return self.json_response({"error": "Invalid host"}, 403)
            path = urlsplit(self.path).path
            if path in ("/style.css","/app.js","/components.js","/computer.js","/work.js","/work.css","/personal.js","/login.js","/account.js","/experience.js"):
                content_type="text/css" if path.endswith(".css") else "text/javascript"
                return self.send((WEB / path[1:]).read_bytes(),content_type=content_type)
            work,personal,token=self.scope()
            if path=="/":
                if identity and not token:
                    return self.send((WEB/"login.html").read_bytes(),content_type="text/html; charset=utf-8")
                data=(WEB/"index.html").read_text().replace("__SESSION_TOKEN__",token)
                if identity:
                    data=data.replace('<script src="/app.js" defer></script>','<script src="/account.js" defer></script>').replace('<button id="lab-tab" aria-pressed="false">Desktop lab</button>','<button id="lab-tab" hidden>Desktop lab</button>').replace('<span class="version">v1.0</span>','<button id="logout" type="button">Sign out</button>')
                return self.send(data.encode(),content_type="text/html; charset=utf-8")
            if identity and not token:
                return self.json_response({"error":"Sign in required"},401)
            if identity and not identity.allow_request(self.principal.id):
                return self.json_response({"error":"Rate limit reached"},429)
            if identity and path=="/api/admin/health":
                if self.principal.role!="admin":return self.json_response({"error":"Forbidden"},403)
                return self.json_response(identity.diagnostics())
            if identity and path=="/api/oauth/callback":
                service=self.oauth(work)
                if not service:return self.json_response({"error":"OAuth not configured"},503)
                query=parse_qs(urlsplit(self.path).query)
                try:
                    if "error" in query:raise ValueError("Authorization cancelled")
                    service.finish(query.get("state",[""])[0],query.get("code",[""])[0],token)
                except Exception:
                    return self.send(b"Connection failed. Return to Floki and reconnect.",400,content_type="text/plain; charset=utf-8")
                return self.send(b"",303,headers={"Location":"/"})
            if identity and path=="/api/account":
                return self.json_response({"username":self.principal.username,"role":self.principal.role})
            if path.startswith("/api/work/"):
                if not secrets.compare_digest(self.headers.get("X-NeuroOS-Token", ""), token):
                    return self.json_response({"error": "Unauthorized local request"}, 403)
                if work is None:
                    return self.json_response({"error": "Work service not configured"}, 503)
                try:
                    if path=="/api/work/metrics":return self.json_response(work.metrics())
                    if path=="/api/work/notifications":return self.json_response(work.notifications())
                    if path=="/api/work/connectors":
                        service=self.oauth(work)
                        return self.json_response({"providers":service.status() if service else []})
                    if path == "/api/work/personal":
                        return self.json_response({**personal.list(),"hosted":bool(identity)})
                    stream=re.fullmatch(r"/api/work/jobs/([0-9a-f]{32})/events",path)
                    if stream:
                        job_id=stream[1]
                        direct = work.get(job_id,events=False)["direct_chat"]
                        since=int(parse_qs(urlsplit(self.path).query).get("since",["0"])[0])
                        if not 0 <= since < 2**63:
                            raise ValueError("Invalid event cursor")
                        if not stream_slots.acquire(blocking=False):
                            return self.json_response({"error":"Stream limit reached"},429)
                        try:
                            self.send_response(200)
                            self.send_header("Content-Type","text/event-stream")
                            self.send_header("Cache-Control","no-store")
                            self.send_header("X-Content-Type-Options","nosniff")
                            self.send_header("Connection","close")
                            self.end_headers()
                            self.close_connection=True
                            self.connection.settimeout(5)
                            until=time.monotonic()+20
                            with work.connect() as db:
                                delay = .015
                                while time.monotonic() < until:
                                    status, events = work.event_page(db, job_id, since)
                                    if events:
                                        if identity and not identity.resolve(self.cookie()):
                                            break
                                        for ev in events:
                                            data = json.dumps(ev, ensure_ascii=True)
                                            self.wfile.write(f"id: {ev['seq']}\ndata: {data}\n\n".encode())
                                            since = ev["seq"]
                                        self.wfile.flush()
                                        delay = .015
                                        if len(events) == 64:
                                            continue
                                    if status in TERMINAL:
                                        break
                                    time.sleep(delay)
                                    delay = min(.04 if direct and status == "running" else .2, delay * 1.5)
                        except OSError:
                            pass
                        finally:
                            stream_slots.release()
                        return
                    native = re.fullmatch(r"/api/work/jobs/([0-9a-f]{32})/native", path)
                    if native and not identity:
                        from .native_voice import voice_state
                        return self.json_response(voice_state(work, native[1]))
                    if path == "/api/work/jobs":
                        from .operations import worker_status
                        worker=worker_status(work.root)
                        jobs = work.summaries() if urlsplit(self.path).query == "summary=1" else work.list()
                        return self.json_response({"private_sites":list(profiles),"jobs":jobs,"notifications":work.notifications(),"worker_online":worker["state"]=="online",
                                                   "worker_state":worker["state"],"capabilities":worker["capabilities"],"repository_available":repository is not None,
                                                   "repository_name":repository.name if repository else None})
                    report=re.fullmatch(r"/api/work/jobs/([0-9a-f]{32})/report",path)
                    if report:
                        from .workflow import research_report
                        return self.send(research_report(work.get(report[1])), content_type="text/plain; charset=utf-8", filename="floki-research.txt")
                    export=re.fullmatch(r"/api/work/jobs/([0-9a-f]{32})/export",path)
                    if export:return self.send(work.export_job(export[1]),content_type="application/zip",filename="floki-"+export[1]+".zip")
                    editor=re.fullmatch(r"/api/work/jobs/([0-9a-f]{32})/files/([^/]+)/editor",path)
                    if editor:return self.json_response(work.office_fields(editor[1],unquote(editor[2])))
                    preview=re.fullmatch(r"/api/work/jobs/([0-9a-f]{32})/files/([^/]+)/preview",path)
                    if preview:
                        job_id,filename=preview.groups();filename=unquote(filename)
                        from .document_read import FORMATS,extract_document
                        ws=Workspace(work.artifact_dir(job_id));suffix=Path(filename).suffix.lower()
                        if suffix==".html":
                            from .dashboards import dashboard_preview
                            return self.json_response(dashboard_preview(ws.read(filename),receipts=work.get(job_id)["events"]))
                        if suffix not in FORMATS:raise ValueError("Unsupported document preview")
                        parsed=extract_document(ws.read(filename),suffix)
                        return self.json_response({"text":parsed["text"],"kind":"extracted_text"})
                    match = re.fullmatch(r"/api/work/jobs/([0-9a-f]{32})(?:/files/([^/]+))?", path)
                    if match:
                        job_id, filename = match.groups()
                        job = work.get(job_id)
                        ws = Workspace(work.artifact_dir(job_id))
                        if filename is not None:
                            filename = unquote(filename)
                            return self.send(ws.read(filename), content_type="application/octet-stream", filename=filename)
                        job["artifacts"] = ws.list()
                        job["conversation"] = work.conversation(job_id)
                        job["inputs"]=[{"name":x["name"],"kind":x["kind"],"sha256":x["sha256"],"bytes":len(x["content"])} for x in work.inputs(job_id)]
                        repo_dir = work.repository_dir(job_id)
                        job["repository"] = Repository(repo_dir).summary() if repo_dir else None
                        return self.json_response(job)
                    return self.json_response({"error": "Not found"}, 404)
                except FileNotFoundError:
                    return self.json_response({"error": "Artifact not found"}, 404)
                except (ValueError, OSError):
                    return self.json_response({"error": "Invalid job or artifact"}, 400)
            if identity:return self.json_response({"error":"Not found"},404)
            if path == "/api/state":
                return self.json_response(controller.state())
            if path == "/api/screen":
                return self.send(controller.screen(), content_type="image/png")
            self.json_response({"error": "Not found"}, 404)

        def do_POST(self):
            path=urlsplit(self.path).path
            hook=re.fullmatch(r"/api/hooks/([0-9a-f]{32})/([0-9a-f]{32})",path)
            if hook and identity:
                if not self.check_host() or not identity.enabled_id(hook[1]):return self.json_response({"error":"Unauthorized trigger"},403)
                if not identity.allow_request(hook[1]):return self.json_response({"error":"Rate limit reached"},429)
                try:
                    size=int(self.headers.get("Content-Length","0"))
                    if not 2<=size<=4096 or self.headers.get("Content-Type","").split(";")[0]!="application/json":raise ValueError("Invalid event body")
                    body=json.loads(self.rfile.read(size))
                    if not isinstance(body,dict) or set(body)!={"event_id"}:raise ValueError("Expected event_id")
                    auth=self.headers.get("Authorization","")
                    if not auth.startswith("Bearer "):raise PermissionError("Unauthorized trigger")
                    _,personal=identity.workspace(hook[1])
                    return self.json_response(personal.fire_trigger(hook[2],auth[7:],body["event_id"]),202)
                except PermissionError:return self.json_response({"error":"Unauthorized trigger"},403)
                except ValueError:return self.json_response({"error":"Invalid event"},400)
                except RuntimeError:return self.json_response({"error":"Trigger quota or active job limit"},409)
            if not self.check_host() or not self.origin_ok():
                return self.json_response({"error":"Unauthorized request"},403)
            path=urlsplit(self.path).path
            if not (identity and path=="/api/login"):
                work,personal,token=self.scope()
                if not token or not secrets.compare_digest(self.headers.get("X-NeuroOS-Token",""),token):
                    return self.json_response({"error":"Unauthorized request"},403)
                if identity and not identity.allow_request(self.principal.id):return self.json_response({"error":"Rate limit reached"},429)
            try:
                if self.headers.get("Content-Type","").split(";")[0]!="application/json":
                    raise ValueError("JSON required")
                size=int(self.headers.get("Content-Length","0"))
                if not 2<=size<=(1_100_000 if path=="/api/work/jobs" else 1_000_000 if path=="/api/work/mac-plan" else 720_000 if path.endswith("/computer") else 650_000 if path.endswith(("/revise","/revise-office","/writing")) else 65_536):
                    raise ValueError("Request body size invalid")
                data=json.loads(self.rfile.read(size))
                if not isinstance(data,dict):raise ValueError("Expected a JSON object")
                if identity and path=="/api/login":
                    if set(data)!={"username","password"}:raise ValueError("Username and password required")
                    try:raw=identity.login(data["username"],data["password"],self.client_address[0])
                    except RuntimeError:return self.json_response({"error":"Login temporarily rate limited"},429)
                    if raw is None:return self.json_response({"error":"Invalid username or password"},401)
                    return self.json_response({"ok":True},headers={"Set-Cookie":f"{COOKIE}={raw}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age={SESSION_SECONDS}"})
                if identity and path=="/api/logout" and not data:
                    identity.logout(self.cookie())
                    return self.json_response({"ok":True},headers={"Set-Cookie":f"{COOKIE}=; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age=0"})
                if path.startswith("/api/work/"):
                    if work is None:
                        return self.json_response({"error": "Work service not configured"}, 503)
                    if path=="/api/work/private-browser":
                        origin=data.pop("origin",None)
                        if identity or not isinstance(origin,str) or origin not in profiles:
                            raise ValueError("This site is not configured for local browsing")
                        return self.json_response(profiles[origin].request(data))
                    if path=="/api/work/history" and set(data)=={"query","project_id"}:
                        return self.json_response({"jobs":work.history(**data)})
                    if path == "/api/work/connectors/begin" and set(data)=={"provider"}:
                        service=self.oauth(work)
                        if not service:return self.json_response({"error":"OAuth not configured"},503)
                        return self.json_response({"url":service.begin(data["provider"],token)})
                    if path in ("/api/work/connectors/disconnect","/api/work/connectors/revoke"):
                        service=self.oauth(work)
                        if not service:return self.json_response({"error":"OAuth not configured"},503)
                        if set(data)!={"provider","connection_id"} or not isinstance(data["connection_id"], str):
                            raise ValueError("Refresh the connector panel before disconnecting")
                        return self.json_response(service.disconnect(data["provider"],
                            expected_id=data["connection_id"],revoke=path.endswith("/revoke")))
                    if path=="/api/work/projects" and set(data)=={"name"}:return self.json_response(personal.create_project(data["name"]),201)
                    if identity and path=="/api/work/triggers" and set(data)<={"agent_id","goal","effort","network_allowed","memory_enabled"} and {"agent_id","goal","effort"}<=set(data):
                        trigger=personal.create_trigger(**data)
                        return self.json_response({**trigger,"url":identity.origin+"/api/hooks/"+self.principal.id+"/"+trigger["id"]},201)
                    if path == "/api/work/agents" and set(data)<= {"name","instructions","agent_id"} and {"name","instructions"}<=set(data):
                        return self.json_response(personal.save_agent(**data))
                    if path == "/api/work/skills" and set(data)<={"name","instructions","skill_id"} and {"name","instructions"}<=set(data):
                        return self.json_response(personal.save_skill(**data))
                    if path == "/api/work/memory" and set(data)<= {"scope","content","memory_id"} and {"scope","content"}<=set(data):
                        return self.json_response(personal.save_memory(**data))
                    if path == "/api/work/schedules" and set(data)<= {"agent_id","goal","effort","interval_seconds","network_allowed","memory_enabled","calendar","deep_research"} and {"agent_id","goal","effort","interval_seconds"}<=set(data):
                        return self.json_response(personal.create_schedule(**data),201)
                    personal_action=re.fullmatch(r"/api/work/(agents|memory|schedules|skills|projects|triggers)/([0-9a-f]{32})/(disable|delete|toggle)",path)
                    if personal_action:
                        category,record,command=personal_action.groups()
                        if (category,command)==("agents","disable") and not data:
                            personal.disable_agent(record)
                        elif (category,command)==("projects","delete") and not data:personal.delete_project(record)
                        elif (category,command)==("triggers","delete") and not data and identity:personal.delete_trigger(record)
                        elif (category,command)==("skills","delete") and not data:
                            personal.delete_skill(record)
                        elif (category,command)==("memory","delete") and not data:
                            personal.delete_memory(record)
                        elif (category,command)==("schedules","delete") and not data:
                            personal.delete_schedule(record)
                        elif (category,command)==("schedules","toggle") and set(data)=={"enabled"}:
                            personal.set_schedule(record,data["enabled"])
                        else:
                            raise ValueError("Invalid personal action")
                        return self.json_response({"ok":True})
                    if path=="/api/work/notifications/read" and set(data)=={"seq","through"}:
                        return self.json_response(work.read_notifications(data["seq"],through=data["through"]))
                    if path == "/api/work/mac-plan" and not identity:
                        from .mac_control import plan_mac
                        return self.json_response(plan_mac(work.root, data))
                    if path == "/api/work/voice/stop" and not identity and set(data) == {"request_id"}:
                        return self.json_response(work.cancel_voice_request(data["request_id"]))
                    if path == "/api/work/mac-plan/stop" and not identity and set(data) == {"request_id"}:
                        from .mac_control import cancel_mac_plan
                        return self.json_response(cancel_mac_plan(work.root,data["request_id"]))
                    if path == "/api/work/voice" and not identity and set(data) in ({"goal","mode","parent_id"}, {"goal","mode","parent_id","request_id"}):
                        from .native_voice import create_voice_job
                        job = create_voice_job(work, **data)
                        return self.json_response({"id":job["id"]}, 201)
                    if path == "/api/work/jobs":
                        connection_id = data.pop("connection_id", None)
                        include_repo = data.pop("include_repository", False)
                        new_project = data.pop("new_project", False)
                        network_allowed = data.pop("network_allowed", False)
                        extras={key:data.pop(key) for key in ("parent_id","agent_id","requested_model","memory_enabled","connector_allowed","attachments","skill_id","connected_provider","direct_chat","project_id","external_model_allowed","mcp_allowed","connected_write_allowed","deep_research","continue_source","reuse_files","output_check","computer_mode") if key in data}
                        if set(data) != {"goal", "effort", "approve_writes"} or type(include_repo) is not bool or type(new_project) is not bool or (include_repo and new_project) or type(network_allowed) is not bool:
                            raise ValueError("Goal, effort and approval preference required")
                        if extras.get("computer_mode"):
                            from .operations import worker_status
                            caps=worker_status(work.root)["capabilities"]
                            if not caps.get("computer") or (extras["computer_mode"]=="agent" and not caps.get("vision")):
                                raise ValueError("Desktop worker unavailable or missing local vision model")
                        if extras.get("connected_provider"):
                            service=self.oauth(work)
                            if not service or not any(x["provider"]==extras["connected_provider"] and x["connected"] for x in service.status()):raise ValueError("Connect provider first")
                            if connection_id != service.connection_id(extras["connected_provider"]):
                                raise ValueError("Account connection changed. Refresh the workspace.")
                            extras["connection_id"] = connection_id
                            if extras.get("connected_write_allowed") and not service.write_allowed(extras["connected_provider"]):raise ValueError("Provider write scope not granted; reconnect first")
                        if include_repo and repository is None:
                            raise ValueError("No repository was authorized at dashboard startup")
                        if include_repo:
                            if not snapshot_lock.acquire(blocking=False):
                                raise RuntimeError("A repository snapshot is already being imported")
                            try:
                                job = work.create(**data, repo_path=repository, network_allowed=network_allowed,**extras)
                            finally:
                                snapshot_lock.release()
                        else:
                            job = work.create(**data, new_project=new_project, network_allowed=network_allowed,**extras)
                        return self.json_response(job, 201)
                    match = re.fullmatch(r"/api/work/jobs/([0-9a-f]{32})/(cancel|approve|resume|pause|computer|browser-action|revise|revise-office|writing|delete)", path)
                    if not match:
                        return self.json_response({"error": "Not found"}, 404)
                    job_id, command = match.groups()
                    if command == "approve" and set(data) == {"allowed", "approval_id"}:
                        return self.json_response(work.decide(job_id, data["allowed"], data["approval_id"]))
                    if command == "cancel" and not data:
                        return self.json_response(work.cancel(job_id))
                    if command=="writing" and set(data)=={"title","content","format"}:
                        return self.json_response(work.save_writing(job_id,**data),201)
                    if command=="revise" and set(data)=={"name","expected_sha","content"}:return self.json_response(work.revise_artifact(job_id,**data),201)
                    if command=="revise-office" and set(data)=={"name","expected_sha","changes"}:return self.json_response(work.revise_office(job_id,**data),201)
                    if command=="delete" and data=={"confirm":True}:work.delete_job(job_id);return self.json_response({"ok":True})
                    if command=="pause" and not data:return self.json_response(work.pause(job_id))
                    if command=="computer":
                        from .computer_service import computer_request
                        return self.json_response(computer_request(work,job_id,data))
                    if command=="browser-action":return self.json_response(work.manual_browser(job_id,data))
                    if command == "resume" and not data:
                        if work.get(job_id,events=False).get("computer_mode"):
                            from .operations import worker_status
                            caps=worker_status(work.root)["capabilities"]
                            if not caps.get("computer") or not caps.get("vision"):
                                raise ValueError("Resuming Floki requires a desktop worker with local vision")
                        return self.json_response(work.resume(job_id))
                    raise ValueError("Invalid work command")
                if identity:return self.json_response({"error":"Not found"},404)
                return self.json_response(controller.command(path, data))
            except (ValueError, RuntimeError, KeyError) as exc:
                return self.json_response({"error": str(exc)}, 400)
            except OSError:
                return self.json_response({"error": "Local filesystem operation failed"}, 400)

    class DashboardServer(BoundedServer):
        def server_close(self):
            super().server_close()
            for profile in profiles.values():
                profile.shutdown()
            profiles.clear()

    server = DashboardServer((host, port), Handler,tls_context)
    return server, controller


def serve(port: int, memory_path: str, *, open_browser: bool = True, work_dir: str = "memory/work", repo_path: str | None = None, private_sites=()):
    server, controller = make_server(port, memory_path, work_dir, repo_path,private_sites=private_sites)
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
