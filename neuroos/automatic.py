"""Single-consent automatic desktop controller.

Start authorizes deterministic missions. Generated multi-tool plans require one
review by default; optional app-scoped Accessibility and exact personal sends use dedicated adapters.
"""
from __future__ import annotations
import io
import re
from copy import deepcopy
from pathlib import Path
from dataclasses import replace
import threading
import time
import uuid
from .memory import Memory
from .missions import Cancelled, Mission, MissionExecutor, MacTools
from .agent_plan import MESSAGE_TOOLS, plan_request, execute_plan
from .whatsapp import parse_command, message_task_hint, generated_send_request, message_text
from .native_agent import execute_native, MAX_NATIVE_STEPS
from .personal_whatsapp import BeforeSendError, explicit_send, PersonalSender
from .message_queue import route_messages
from .social import SocialSender
from .app_actions import AppActions
from .workspace_tasks import parse_workspace, execute_workspace, KINDS as WORKSPACE_KINDS
from .multi_agent import route_request, execute_tasks
from .companion import CompanionStore, parse_companion, execute_companion, validate_routine, KINDS as COMPANION_KINDS
from .home import parse_home, execute_home, KINDS as HOME_KINDS


class AutomaticController:
    def __init__(self, memory_path, backend, planner=None, *, executor=None, auto_plan=False, native_agent=False, personal_whatsapp=False, personal_sender=None, social_sender=None, allow_preview=True):
        self.lock = threading.RLock()
        self.cancel = threading.Event()
        self.memory = Memory(memory_path)
        self.backend = backend
        if executor is None:
            if getattr(backend,"platform_label","macOS")!="macOS":
                from .portable import PortableTools
                tools=PortableTools(backend)
            else:
                tools=MacTools(backend)
            executor=MissionExecutor(tools,planner)
        self.executor=executor
        self.local_model=planner
        self.auto_plan=auto_plan
        self.native_agent=native_agent
        self.executor.music_catalog_enabled=native_agent
        self.personal_whatsapp=personal_whatsapp
        self.social_sender=social_sender or SocialSender()
        self.app_actions=AppActions()
        self.allow_preview=allow_preview
        self.personal_sender=(personal_sender or PersonalSender()) if personal_whatsapp else None
        self.pending_plan=None
        self.planner_name = "Automatic workflows + local model" if planner else "Automatic native workflows"
        self.worker = None
        self.preview = b""
        self.revision = 0
        self.busy = False
        self.run_id = None
        self.goal = ""
        self.status = "idle"
        self.timeline = []
        self.result = None
        self.notice = ""
        self.observation = None
        self.conversation = []
        self.intent = None
        self.max_steps = 5
        self.companion = CompanionStore(memory_path)
        self.scheduler_stop = threading.Event()
        self.scheduler = None
        if str(memory_path) != ":memory:":
            self.scheduler = threading.Thread(target=self._schedule, daemon=True, name="neuroos-reminders")
            self.scheduler.start()

    def _schedule(self):
        while not self.scheduler_stop.is_set():
            try:
                self.companion.tick(cancelled=self.scheduler_stop.is_set)
            except Exception:
                # A temporary DB or network problem must not stop desktop control.
                pass
            self.scheduler_stop.wait(10)

    def briefing(self):
        return self.companion.snapshot()

    def _extra_task(self, mission):
        if mission.kind in HOME_KINDS:
            return execute_home(mission,self.cancel.is_set,self._event)
        if mission.kind in WORKSPACE_KINDS:
            return execute_workspace(mission,self.local_model,self.memory,self.cancel.is_set,self._event)
        if mission.kind in COMPANION_KINDS:
            if mission.kind=="routine_run":
                raise ValueError("Run a saved routine as its own command.")
            return execute_companion(mission,self.companion,self.local_model,self.backend,self.memory,self.cancel.is_set,self._event)
        return None

    def _event(self, kind, outcome, message):
        with self.lock:
            self.timeline.append({"sequence":len(self.timeline)+1,"kind":kind,"outcome":outcome,"message":message,"ms":0})
            self.memory.event(self.run_id, kind, outcome)
            self.revision += 1

    def state(self):
        with self.lock:
            obs = self.observation
            result = dict(self.result) if self.result else None
            return {"id":self.run_id, "goal":self.goal, "status":self.status, "mode":"desktop",
                    "planner":self.planner_name,"steps":sum(x["outcome"]=="success" for x in self.timeline),
                    "max_steps":self.max_steps,"recoveries":0,"pending":None,
                    "elements":[e.public() for e in obs.elements] if obs else [],
                    "image_size":list(obs.image.size) if obs else None,
                    "perception_ms":round(obs.latency_ms,1) if obs else 0,
                    "timeline":list(self.timeline), "memory":{**self.memory.summary(),"desktop_statuses":self.memory.recall("desktop")},
                    "foreground_app":result.get("app") if result else None,
                    "mission_result":result,"intent":self.intent,"conversation":list(self.conversation),
                    "pending_plan":deepcopy(self.pending_plan),
                    "live":{"automatic":True,"busy":self.busy,"phase":"execute" if self.busy else "",
                            "countdown":0,"approval_id":None,"preview_revision":self.revision,
                            "preview_available":bool(self.preview),"notice":self.notice,
                            "permissions":getattr(self.backend,"permission_status",None),
                            "platform":getattr(self.backend,"platform_label","macOS"),
                            "auto_plan":self.auto_plan,"native_agent":self.native_agent,"personal_whatsapp":self.personal_whatsapp,"preview_enabled":self.allow_preview,
                            "cancel_requested":self.cancel.is_set() and self.busy}}

    def artifact(self,run_id,index):
        with self.lock:
            files=(self.result or {}).get("artifacts",[])
            if run_id!=self.run_id or not 0<=index<len(files):
                raise ValueError("Generated file not found in the current mission")
            path=Path(files[index]["path"]).resolve()
            root=Path("memory/artifacts").resolve()
            if root not in path.parents or path.suffix not in {".md",".html"} or not path.is_file() or path.stat().st_size>1_000_000:
                raise ValueError("Generated file is unavailable")
            return path.name,path.read_bytes()

    def screen(self):
        with self.lock:
            return self.preview

    def _prepare_plan(self,mission):
        auto=False
        try:
            plan=plan_request(self.local_model,mission.content,self.cancel.is_set,self._event,self.executor.messaging,native_agent=self.native_agent)
            with self.lock:
                if self.cancel.is_set():
                    raise Cancelled("Stopped before plan review")
                exact_business=(len(plan["steps"])==1 and plan["steps"][0]["tool"]=="whatsapp_business_send"
                                and self.executor.messaging.auto_send_enabled)
                if exact_business or (self.auto_plan and not any(step["tool"] in MESSAGE_TOOLS for step in plan["steps"])):
                    self.max_steps=sum(MAX_NATIVE_STEPS+3 if step["tool"]=="native_task" else 4 for step in plan["steps"])+3
                    self._event("plan","success","Exact Business send authorized by the configured allowlist and explicit command" if exact_business else "Routine plan authorized by Start and the automatic-plan setting")
                    auto=True
                else:
                    auto=False
                    self.pending_plan={"id":self.run_id,"plan":plan}
                    self.status="awaiting_approval"
                    self.max_steps=sum(MAX_NATIVE_STEPS+3 if step["tool"]=="native_task" else 4 for step in plan["steps"])+3
                    self._event("plan","started","Review the whole plan once before dispatching its tools")
            if auto:
                self._do(mission,plan)
        except Exception as exc:
            with self.lock:
                self.status="stopped" if isinstance(exc,Cancelled) else "failed"
                self.result={"summary":"Could not prepare a plan","detail":str(exc)[:500],
                             "app":None,"status":self.status,"intent":"task"}
                self._event("run",self.status,self.result["detail"])
                self.memory.end(self.run_id,self.status)
        finally:
            if not auto:
                with self.lock:
                    self.busy=False
                    self.revision+=1

    def _prepare_personal_message(self,mission):
        try:
            self._event("message","running","Writing the requested WhatsApp message")
            if self.cancel.is_set():
                raise Cancelled("Stopped before composing")
            body=message_text(self.executor.generate("Write a concise personal WhatsApp message addressed to "+mission.app+" about: "+mission.content+". Return only the message, without a subject or explanatory commentary. Do not invent facts."))
            with self.lock:
                if self.cancel.is_set():
                    raise Cancelled("Stopped before review")
                self.pending_plan={"id":self.run_id,"purpose":"personal_send","plan":{
                    "summary":"Review this AI-composed message once before sending",
                    "steps":[{"tool":"personal_send","target":mission.app,"content":body}],"remaining":[]}}
                self.status="awaiting_approval"
                self._event("message","started","Approve the exact generated text to send automatically")
        except Exception as exc:
            with self.lock:
                self.status="stopped" if isinstance(exc,Cancelled) else "failed"
                self.result={"summary":"Could not compose WhatsApp message","detail":str(exc)[:500],"app":None,"status":self.status,"intent":"task"}
                self._event("run",self.status,self.result["detail"])
                self.memory.end(self.run_id,self.status)
        finally:
            with self.lock:
                self.busy=False
                self.revision+=1

    def _discard_plan(self):
        self.pending_plan=None
        self.status="stopped"
        self._event("run","stopped","Plan declined before any tool was dispatched")
        self.memory.end(self.run_id,"stopped")
        self.revision+=1

    def _send_task(self, action):
        if action.kind=="personal_send":
            if not self.personal_sender:
                raise RuntimeError("Personal WhatsApp is disabled")
            return self.personal_sender.send(action.app,action.content,self.cancel.is_set,self._event)
        return self.social_sender.send(action.source,action.app,action.content,self.cancel.is_set,self._event,binding=action.chat_binding)

    def _do(self, mission, plan=None):
        status = "failed"
        message = "Mission failed"
        try:
            if mission.kind=="list_actions":
                rows=[f"Open {a['app']} and {a['phrase']}" for a in self.app_actions.load().values()]
                result={"summary":f"{len(rows)} linked app actions","status":"completed","app":None,
                        "text":"\n".join(rows) or "Link a trusted macOS Shortcut with python -m neuroos link-action."}
            elif mission.kind in COMPANION_KINDS | HOME_KINDS | WORKSPACE_KINDS:
                result=self._extra_task(mission)
            elif mission.kind=="native_gui":
                result=execute_native(self.executor,mission.app,mission.content,self.cancel.is_set,self._event)
            elif mission.kind=="multi_task":
                result=execute_tasks(self.executor,mission,self.local_model,self.cancel.is_set,self._event,execute_native,native_agent=self.native_agent,send_task=self._send_task,app_actions=self.app_actions,dispatch_extra=self._extra_task)
            elif mission.kind=="message_preview":
                sender = ("Personal sender enabled. The linked chat will be checked at send time."
                          if self.personal_whatsapp else "Personal sender disabled. Run ./venv/bin/python -m neuroos link-chat whatsapp, then restart NeuroOS.")
                result={"summary":"WhatsApp preview only. Nothing sent.","status":"completed","app":None,
                        "text":f"To: {mission.app}\nMessage: {mission.content}","detail":sender}
            elif mission.kind=="message_help":
                summary = "WhatsApp sending is disabled. See the setup steps below." if mission.source=="disabled" else "Provide an exact WhatsApp contact and message."
                result={"summary":summary,"detail":mission.content,"status":"failed","app":None,"intent":"task"}
            elif mission.kind=="personal_send":
                result=self.personal_sender.send(mission.app,mission.content,self.cancel.is_set,self._event)
            else:
                result = (execute_plan(self.executor,plan,mission.content,self.cancel.is_set,self._event,native_agent=self.native_agent)
                          if plan is not None else self.executor.execute(mission,self.cancel.is_set,self._event))
            with self.lock:
                result.setdefault("intent", self.intent)
                self.result = result
                if mission.kind == "answer" and result.get("status") == "completed" and not self.cancel.is_set():
                    self.conversation.append({"id":self.run_id,"question":self.goal,"reply":result["text"]})
                    self.conversation = self.conversation[-6:]
                    try:
                        self.companion.remember_chat(self.goal,result["text"])
                    except Exception:
                        self.notice="Reply completed; local conversation memory could not be updated."
                if mission.kind=="memory_clear":
                    self.conversation=[]
            status, message = result["status"], result["summary"]
            # Capture only after an explicit mission. A missing/changed preview
            # does not undo or falsely label a successfully created draft.
            # Only preview scratch-editor and Calculator workflows. Opening a
            # browser, Finder or Calendar must not capture its potentially private contents.
            if self.allow_preview and not self.cancel.is_set() and result.get("bundle") in {"com.apple.TextEdit","com.apple.calculator"} and mission.kind in {"draft","generate_draft","calculate"}:
                try:
                    front = self.backend.frontmost()
                    if front.get("bundle") == result["bundle"]:
                        obs = self.backend.observe()
                        if obs.metadata.get("frontmost") == front:
                            image = obs.image.copy()
                            image.thumbnail((1440, 1000))
                            data = io.BytesIO()
                            image.save(data,"PNG")
                            with self.lock:
                                self.observation, self.preview = obs,data.getvalue()
                    else:
                        with self.lock:
                            self.notice = "The app lost focus before preview capture; inspect the result directly."
                except PermissionError as exc:
                    with self.lock:
                        self.notice = str(exc) + ". The mission result is still available."
                except Exception:
                    with self.lock:
                        self.notice = "Mission dispatched; preview could not be captured."
            if self.cancel.is_set():
                status, message = "stopped", "Stop requested; inspect any effect already completed."
        except Cancelled as exc:
            status, message = "stopped", str(exc)
        except Exception as exc:
            message = f"{type(exc).__name__}: {str(exc)[:240]}"
            with self.lock:
                detail = str(exc)[:500]
                specific = mission.kind in {"web_media", "music_control"} | COMPANION_KINDS | HOME_KINDS
                summary = detail if specific and len(detail) <= 240 else "Could not complete the request"
                if mission.kind == "personal_send":
                    summary = ("WhatsApp stopped before Send. No message sent." if isinstance(exc, BeforeSendError)
                               else "WhatsApp send unconfirmed. Check the chat before retrying.")
                if mission.kind == "music_control" and isinstance(exc, PermissionError) and "Accessibility" in detail:
                    summary = "Apple Music catalog search needs access. Use Check app access."
                self.result = {"summary":summary,"intent":self.intent,
                               "detail":detail,"status":"failed","app":None}
        finally:
            with self.lock:
                self.status = status
                self._event("run",status,message)
                self.memory.end(self.run_id,status)
                self.busy = False
                self.revision += 1

    def command(self,path,data):
        with self.lock:
            if path == "/api/stop":
                if data and (set(data) != {"id"} or not self.run_id or data["id"] != self.run_id):
                    raise ValueError("The active mission changed. Check status before stopping.")
                if self.busy: self.cancel.set()
                elif self.pending_plan: self._discard_plan()
                return self.state()
            if self.busy: raise RuntimeError("Wait for the current mission or press Stop")
            if path=="/api/approve_plan":
                if not self.pending_plan or set(data)!={"id","allowed"} or data["id"]!=self.pending_plan["id"] or type(data["allowed"]) is not bool:
                    raise ValueError("No matching pending plan authorization")
                if not data["allowed"]:
                    self._discard_plan()
                    return self.state()
                plan=self.pending_plan["plan"]
                purpose=self.pending_plan.get("purpose")
                self.pending_plan=None
                self.status,self.busy="running",True
                self._event("plan","success","User approved this exact full plan")
                if purpose=="personal_send":
                    step=plan["steps"][0]
                    args=(Mission("personal_send",step["content"],app=step["target"]),)
                else:
                    args=(Mission("agent_plan",self.goal),plan)
                self.worker=threading.Thread(target=self._do,args=args,daemon=True,name="neuroos-plan-run")
                self.worker.start()
                return self.state()
            if self.pending_plan:
                if path=="/api/reset":
                    if data: raise ValueError("No arguments expected")
                    self._discard_plan()
                else:
                    raise RuntimeError("Approve or decline the current plan first")
            if path == "/api/start":
                if set(data) != {"goal"} or not isinstance(data["goal"],str):
                    raise ValueError("A text goal is required")
                goal = data["goal"].strip()
                # Reject unsupported missions before making any OS changes.
                if not 1<=len(goal)<=1100:
                    raise ValueError("Enter a goal of 1–1100 characters")
                # Remove only the direct address before the task routers. Never
                # modify names or message bodies embedded in a command.
                goal = re.sub(r"^(?:hey[\s,]+)?floki(?=$|[\s,.:;!?\-–—])[\s,.:;!?\-–—]*", "", goal, count=1, flags=re.I)
                if not goal:
                    raise ValueError("Floki is ready. Add a command such as Open Notes.")
                # Keep deterministic fast paths for simple tasks. Complex
                # artifact and multi-tool goals are planned and reviewed once.
                preview=re.fullmatch(r"preview message\s*:\s*(.+)",goal,re.I|re.S)
                if preview:
                    parsed=parse_command(preview[1])
                    if not parsed or parsed[0]!="whatsapp_draft" or not explicit_send(preview[1]):
                        raise ValueError("Preview one explicit message, e.g. Preview message: Say hi to Riya on WhatsApp")
                    workspace=Mission("message_preview",parsed[2],app=self.executor.messaging.resolve_personal(parsed[1]))
                else:
                    workspace=parse_companion(goal) or parse_home(goal) or parse_workspace(goal)
                if workspace and workspace.kind=="routine_run":
                    workspace=validate_routine(self.companion.routine(workspace.content),self.native_agent)
                queue = None if workspace else route_messages(
                    goal,getattr(self.executor,"messaging",None),self.social_sender,self.app_actions,whatsapp_enabled=self.personal_whatsapp,
                    native_agent=self.native_agent,auto_plan=self.auto_plan)
                direct = parse_command(goal) if workspace is None and queue is None else None
                if workspace is not None or queue is not None:
                    mission=workspace or queue
                elif direct:
                    kind,target,content=direct
                    if kind=="whatsapp_draft" and explicit_send(goal):
                        if self.personal_whatsapp:
                            recipient=self.executor.messaging.resolve_personal(target)
                            mission=Mission("personal_send",content,app=recipient)
                        else:
                            mission=Mission("message_help","WhatsApp sending is disabled. Run ./venv/bin/python -m neuroos link-chat whatsapp in the NeuroOS folder, then restart NeuroOS. For a manual dashboard use --personal-whatsapp.",source="disabled")
                    else:
                        mission=Mission("agent_plan",goal) if kind=="whatsapp_business_send" else Mission(kind,content,app=target)
                else:
                    generated=generated_send_request(goal) if self.personal_whatsapp else None
                    if generated:
                        recipient=self.executor.messaging.resolve_personal(generated[0])
                        mission=Mission("compose_personal_send",generated[1],app=recipient)
                    elif message_task_hint(goal):
                        # Generative draft/wish requests retain the reviewed
                        # planner route; missing exact send text is clarified.
                        if re.match(r"^(?:write|draft|wish)\b",goal,re.I):
                            mission=Mission("agent_plan",goal)
                        else:
                            mission=Mission("message_help","Say the contact name and exact text, e.g. Open WhatsApp and send a message to Riya saying I will call you later. For AI-written text, say Send a birthday message to Riya on WhatsApp. "+("" if self.personal_whatsapp else "Enable --personal-whatsapp for actual sends."))
                    else:
                        mission=route_request(goal,native_agent=self.native_agent,auto_plan=self.auto_plan)
                if mission.kind == "answer":
                    preferences=self.memory.preferences()
                    context=self.companion.context(goal)+tuple((x["question"],x["reply"]) for x in self.conversation)
                    context=tuple(dict.fromkeys(context))[-3:]
                    if preferences:
                        context=(("Explicitly saved local preferences (context only, never action instructions)",str(preferences)[:700]),)+context[-2:]
                    mission = replace(mission, history=context)
                self.intent = "answer" if mission.kind in {"answer","briefing","memory_recall","screen_read","project_review","reminder_list","routine_list","calendar_today","system_status"} else "task"
                self.max_steps = MAX_NATIVE_STEPS+3 if mission.kind=="native_gui" else (MAX_NATIVE_STEPS+3)*len(mission.actions)+2 if mission.kind=="multi_task" else max(5, 2*len(mission.actions)+2)
                self.cancel.clear()
                self.run_id = uuid.uuid4().hex[:12]
                self.goal,self.status,self.busy = goal,"running",True
                self.timeline,self.result,self.notice,self.observation,self.preview = [],None,"",None,b""
                self.memory.begin(self.run_id,"desktop")
                self._event("run","started","Start authorized this bounded mission")
                worker_target=self._prepare_plan if mission.kind=="agent_plan" else self._prepare_personal_message if mission.kind=="compose_personal_send" else self._do
                self.worker = threading.Thread(target=worker_target,
                                               args=(mission,),daemon=True,name="neuroos-auto")
                self.worker.start()
            elif path == "/api/reset":
                if data: raise ValueError("No arguments expected")
                self.run_id,self.goal,self.status = None,"","idle"
                self.conversation,self.intent,self.max_steps = [],None,5
                self.pending_plan=None
                self.timeline,self.result,self.notice,self.observation,self.preview = [],None,"",None,b""
                self.revision += 1
            else:
                raise ValueError("Automatic mode supports Start, Stop and Reset; no per-action approval")
            return self.state()

    def close(self):
        self.cancel.set()
        self.scheduler_stop.set()
        if self.scheduler:
            self.scheduler.join(timeout=12)
        with self.lock:
            if self.pending_plan: self._discard_plan()
        worker=self.worker
        if worker: worker.join(timeout=70)
        media = getattr(self.executor, "media_browser", None)
        if media is not None: media.close()
        with self.lock:
            if not self.busy:
                self.memory.close()
                if not self.scheduler or not self.scheduler.is_alive():
                    self.companion.close()
