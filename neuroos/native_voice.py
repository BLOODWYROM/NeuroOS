"""Admission and bounded public job state for the native local Floki window."""
import re

from .work_store import TERMINAL
from .work_tools import Workspace

WEB = re.compile(r"https?://|\b(?:browse|website|web search|search (?:the web|the internet|google)|google for|look up|research|wiki(?:pedia)?|open (?:google|youtube|a site|a page)|cite sources|citations|(?:latest|current|today's) (?:news|weather|prices?|events?)|weather forecast)\b", re.I)
CODE = re.compile(r"\b(?:write|build|create|make|generate|run|execute|test|debug|fix|edit)\b.{0,100}\b(?:python|javascript|script|program|code|repository|app(?:lication)?|website|tests?|terminal|shell|source project)\b", re.I)
CODE_FOLLOWUP = re.compile(r"\b(?:run|execute|test|debug|fix|edit|modify|change|continue|improve)\b", re.I)


def create_voice_job(store, goal, mode, parent_id, request_id=None):
    if not isinstance(goal, str) or not goal.strip() or len(goal) > 6000:
        raise ValueError("Speak or type a task of up to 6000 characters")
    if mode not in ("auto", "web", "code"):
        raise ValueError("Invalid voice mode")
    goal = goal.strip()
    code = mode == "code" or (mode == "auto" and bool(CODE.search(goal)))
    web = mode == "web" or (mode == "auto" and not code and bool(WEB.search(goal)))
    parent = store.get(parent_id, events=False) if parent_id is not None else None
    continuing = False
    if parent:
        if parent["status"] not in TERMINAL:
            raise ValueError("Finish or stop the current task first")
        # Native voice context is intentionally local and limited to ordinary jobs.
        if any(parent.get(k) for k in ("agent_id", "project_id", "connected_provider",
                                      "computer_mode", "connector_allowed", "mcp_allowed",
                                      "memory_enabled", "external_model_allowed")):
            raise ValueError("Start a new voice conversation")
        source = store.repository_dir(parent_id)
        if web and not parent["network_allowed"]:
            # Never bring previous local task context into a newly authorized web job.
            parent_id = None
        elif not web and source and (code or CODE_FOLLOWUP.search(goal)):
            continuing = parent["status"] != "interrupted"
            code = True
            if not continuing:
                parent_id = None
    return store.create(goal, "auto", False, parent_id=parent_id,
                        network_allowed=web, deep_research=web and "deep research" in goal.casefold(),
                        new_project=code and not continuing, continue_source=continuing,
                        output_check="auto", voice_request_id=request_id)


def voice_state(store, job_id):
    job = store.get(job_id)
    events = job["events"]
    activity = []
    draft = []
    sources = []
    image = None
    for event in events:
        kind = event["kind"]
        if kind == "answer_delta":
            draft.append(event.get("delta", ""))
        if kind == "receipt":
            tool = event.get("tool", "Tool")
            activity.append(("Completed " if event.get("ok") else "Failed ") + tool)
            if event.get("ok"):
                artifact = event.get("result", {}).get("artifact")
                if isinstance(artifact, dict) and isinstance(artifact.get("name"), str) and artifact["name"].lower().endswith(".png") and isinstance(artifact.get("sha256"), str):
                    image = {k:artifact[k] for k in ("name","sha256")}
        elif kind in ("queued", "running", "dispatch", "verification", "awaiting_approval",
                      "paused", "cancel_requested", "cancelled", "failed", "blocked",
                      "interrupted", "delivered", "answered", "reported_done") and isinstance(event.get("message"), str):
            activity.append(event["message"][:250])
        if kind == "citations":
            sources = [{k: source[k] for k in ("title", "url", "claim", "quote") if k in source}
                       for source in event.get("sources", [])][:15]
    pending = job["pending"] if job["status"] == "awaiting_approval" else None
    terminal = job["status"] in TERMINAL
    files = Workspace(store.artifact_dir(job_id)).list() if terminal or pending else []
    if not image:
        image = next((f for f in files if f["name"].lower().endswith(".png")), None)
    return {"id": job_id, "goal": job["goal"], "status": job["status"],
            "answer": job["output"] if job["output"] is not None else "".join(draft)[:30000],
            "activity": activity[-8:], "pending": pending,
            "sources": sources, "artifacts": files, "image": image,
            "terminal": terminal}
