"""Coordinate explicit, bounded tasks across browser, native app and AI workers.

One desktop has one foreground app; execute in order, not competing GUI threads.
Only direct user commands become native tasks. Model plans retain their tool policy.
"""
from __future__ import annotations

import re
from urllib.parse import quote_plus

from .missions import APPS, BROWSERS, MAX_LAUNCHES, Cancelled, Mission, WEBSITES, parse_mission, website_url
from .agent_plan import MESSAGE_TOOLS, should_plan, plan_request, execute_plan
from .native_agent import parse_native
from .music import parse_music
from .web_media import parse_media
from .whatsapp import parse_command

SITE_SEARCH = {
    "amazon": ("https://www.amazon.in/s?k=", "Amazon India"),
    "amazon india": ("https://www.amazon.in/s?k=", "Amazon India"),
    "amazon usa": ("https://www.amazon.com/s?k=", "Amazon USA"),
    "flipkart": ("https://www.flipkart.com/search?q=", "Flipkart"),
    "youtube": ("https://www.youtube.com/results?search_query=", "YouTube"),
    "prime video": ("https://www.primevideo.com/search/?phrase=", "Prime Video"),
    "amazon prime": ("https://www.primevideo.com/search/?phrase=", "Prime Video"),
    "netflix": ("https://www.netflix.com/search?q=", "Netflix"),
    "you tube": ("https://www.youtube.com/results?search_query=", "YouTube"),
    "google": ("https://www.google.com/search?q=", "Google"),
    "github": ("https://github.com/search?q=", "GitHub"),
    "wikipedia": ("https://en.wikipedia.org/w/index.php?search=", "Wikipedia"),
}
SITES = "|".join(re.escape(s) for s in sorted(set(SITE_SEARCH)|set(WEBSITES), key=len, reverse=True)) + r"|(?:https://)?[a-z0-9-]+(?:\.[a-z0-9-]+)+"
COURTESY = r"^(?:(?:hey neuro\s*os|hey neuro|neuro\s*os)[, ]+)?(?:(?:please|can you|could you|would you|i want you to|i would like you to|i[’']d like you to)\s+)*"
SEARCH_VERBS = r"(?:search(?: for)?|look for|find(?: me)?|show(?: me)?|browse(?: for)?|shop(?: for)?|buy)"
LAUNCH_KINDS = {"website","open","open_named","resolve_target","resolve_website"}


def make_site_search(site: str, query: str, browser: str = "") -> Mission:
    site, query = site.casefold().strip(), query.strip()
    if not 1 <= len(query) <= 400 or any(not c.isprintable() for c in query):
        raise ValueError("Specify a query of 1–400 characters")
    domain_url = website_url(site) if re.fullmatch(rf"(?:{SITES})",site,re.I) else None
    if site not in SITE_SEARCH and not domain_url:
        raise ValueError("Use a supported site name or explicit website domain")
    if browser and browser not in BROWSERS.values():
        raise ValueError("Unknown browser")
    if site in SITE_SEARCH:
        base, label = SITE_SEARCH[site]
        address = website_url(base + quote_plus(query))
    else:
        from urllib.parse import urlsplit
        domain = urlsplit(domain_url).hostname
        label = f"Web search limited to {domain}"
        address = website_url("https://www.google.com/search?q="+quote_plus(f"site:{domain} {query}"))
    if not address:
        raise ValueError("Invalid site search")
    return Mission("website", address, browser, source="site_search", label=f"{label}: {query}")


def parse_site_search(goal: str) -> Mission | None:
    goal = re.sub(COURTESY, "", goal.strip(), flags=re.I).rstrip(".!?")
    browser = ""
    suffix = re.search(r"\s+(?:in|using|on)\s+("+"|".join(map(re.escape,BROWSERS))+r")(?:\s+tabs?)?$", goal, re.I)
    if suffix:
        browser = BROWSERS[suffix[1].casefold()]
        goal = goal[:suffix.start()]
    patterns = (
        rf"(?:open(?: up)?|go to|take me to|launch)\s+({SITES})\s*,?\s+(?:and\s+)?(?:(?:i want|i would like|i[’']d like)\s+to\s+)?{SEARCH_VERBS}\s+(.+)",
        rf"(?:search(?: on)?|browse|shop on)\s+({SITES})\s+for\s+(.+)",
        rf"({SITES})\s+search\s+for\s+(.+)",
    )
    for pattern in patterns:
        if match := re.fullmatch(pattern, goal, re.I):
            return make_site_search(match[1], match[2], browser)
    match = re.fullmatch(rf"{SEARCH_VERBS}\s+(.+?)\s+(?:on|at|in)\s+({SITES})", goal, re.I)
    if match:
        return make_site_search(match[2], match[1], browser)
    return None


# Only split explicit task boundaries, never a list of product keywords or a
# quoted message. Unquoted literal notes and message commands are opaque.
BOUNDARY = re.compile(
    r"\s*;\s*|\n+|(?:\s*,\s*(?:(?:and then|then|and)\s+)?|\s+(?:and then|then|and)\s+)(?=(?:in\s+[^,;:\n]{1,80}(?=:)|open(?: up)?|go to|go back to|return to|switch to|take me to|launch|start|control|use|search|find|show|browse|shop|buy|calculate|compute|create|write|type|prepare|make|draft|send|delete|run|execute|install|purchase|close|add|set|select|edit|view|scroll|navigate|expand|sort|filter|play|pause|resume|watch|stream)\b)",
    re.I,
)
LITERAL = re.compile(r"^(?:(?:create|write|save)\s+(?:a\s+)?(?:note|draft|document)\s*(?::|that says\b|saying\b|with the text\b)|(?:type|enter)\b)", re.I)
def opaque_literal(goal):
    match=LITERAL.match(goal)
    if not match:
        return False
    return not re.match(r'\s*["“][^"”]+["”]',goal[match.end():])


APP_ACTION = re.compile(r"^(?:create|write|type|make|find|search|select|show|view|click|play|pause|set|calculate|edit|change|add|sort|filter|navigate|scroll|expand|organize|review|read|look|start|stop|skip|browse)\b", re.I)


def split_tasks(goal: str) -> list[str]:
    """Split user clauses while keeping a single app's navigation instruction together."""
    goal = re.sub(COURTESY, "", goal.strip(), flags=re.I)
    if re.match(r"^(?:what|how|why|who|when|where|is|are|should i|can i|do i)\b",goal,re.I) or opaque_literal(goal) or parse_command(goal):
        return [goal]
    # Mask full double-quoted strings before discovering boundaries.
    masked = re.sub(r'"[^"]*"|“[^”]*”', lambda m: "x" * len(m[0]), goal)
    parts, start = [], 0
    for match in BOUNDARY.finditer(masked):
        prefix = goal[start:match.start()].strip()
        tail = goal[match.end():].lstrip()
        if not prefix:
            continue
        if opaque_literal(prefix) or parse_command(prefix):
            break
        if ";" in match[0] or "\n" in match[0]:
            parts.append(prefix.rstrip(","))
            start = match.end()
            continue
        if (re.match(r"^(?:open(?: up)?|go to|switch to|launch|take me to|use)\b",prefix,re.I)
                and re.match(r"^(?:play|watch|stream|start playing)\b",tail,re.I)
                and not re.search(r"\b(?:and|then|play|watch|stream)\b",prefix,re.I)
                and parse_media(prefix+" and "+tail)):
            continue
        if re.fullmatch("go", prefix, re.I) and re.match(r"^play\b",tail,re.I):
            continue
        if parse_media(tail) and not parse_media(prefix):
            parts.append(prefix.rstrip(","))
            start = match.end()
            continue
        # Keep successive in-app instructions together until an explicit
        # destination changes. "Create, then type" isn't a new worker.
        handoff = re.match(r"^(?:in\s+[^,;:\n]{1,80}(?=:)|open(?: up)?|switch to|go back to|return to|go to|take me to|launch|start|control|use)\b",tail,re.I)
        if not handoff and not parse_site_search(tail) and not parse_native(tail) and not (parse_music(prefix) and parse_music(tail)) and parse_native(prefix) and not re.match(r"^\s*;",match[0]):
            continue
        # Keep "open App, then <action>" bound to App. Handoffs still
        # change the destination. Preserve separate calculations and sites.
        if (not handoff and re.fullmatch(r"(?:open(?: up)?|launch|switch to|go to|use)\s+[^,;\n]+",prefix,re.I)
                and not re.search(r"\b(?:and|then)\b",prefix,re.I)
                and not re.match(r"^(?:calculate|compute)\b",tail,re.I)
                and not parse_site_search(tail) and not parse_native(tail)
                and parse_native(prefix+" and "+tail)):
            continue
        is_and = bool(re.search(r"\band\s*$", match[0], re.I))
        if is_and and not (parse_music(prefix) and parse_music(tail)) and (APP_ACTION.match(tail) or re.match(SEARCH_VERBS + r"\b", tail,re.I)):
            # "Open Notes and create..." / "Open Amazon and search..." are one
            # scoped action; don't detach what to do from its destination.
            if re.fullmatch(r"(?:open(?: up)?|switch to|go back to|return to|go to|go into|launch|use|access|bring up)\s+[^,;\n]+", prefix, re.I) and not re.search(r"\band\b", prefix, re.I):
                continue
            if re.match(r"^(?:control|use|in)\s+.+?:", prefix, re.I):
                continue
        parts.append(prefix.rstrip(","))
        start = match.end()
    parts.append(goal[start:].strip())
    return [part for part in parts if part]


def route_single(goal: str, *, native_agent: bool) -> Mission:
    goal=re.sub(r"^(?:switch to|return to|go back to)\s+","open ",goal.strip(),flags=re.I)
    from .companion import parse_companion
    from .home import parse_home
    from .workspace_tasks import parse_workspace
    if personal := (parse_companion(goal) or parse_home(goal) or parse_workspace(goal)):
        return personal
    if media := parse_media(goal):
        return media
    if music := parse_music(goal):
        return music
    if re.fullmatch(r"(?:play|watch|stream|start playing)\s+.+?\s+(?:on|using|via)\s+[\w -]{1,60}[.!?]?",
                    re.sub(COURTESY, "", goal.strip(), flags=re.I), re.I):
        raise ValueError("For a different site, say its web address, like Play Demo on example dot com.")
    if site := parse_site_search(goal):
        # Known native apps such as Spotify also have a website alias.
        if not (native_agent and any(re.match(r"^(?:open|launch)\s+"+re.escape(name)+r"\s+and\b",goal,re.I) for name in APPS)):
            return site
    # Reject missing bindings before a launcher can reinterpret a send.
    if re.match(r"^(?:open|launch|switch to|go to)\s+[^,;]+?\s+(?:and |then )+(?:send|message|dm|tell|text)\b",goal,re.I):
        raise ValueError("Link a recipient-specific macOS Shortcut with python -m neuroos link-action, or use a linked web chat.")
    # A named app's in-app instruction has priority over treating words
    # like "zoom" as another app to open.
    native=parse_native(goal)
    if native and not re.match(r"^open calculator and (?:calculate|compute)\b",goal,re.I):
        if not native_agent:
            raise ValueError("Enable in-app control in NeuroOS setup or use --native-agent")
        return Mission("native_gui",native[1],app=native[0])
    # Keep app lists and calculations on their deterministic route.
    candidate = None
    try:
        candidate = parse_mission(goal)
    except ValueError:
        pass
    if candidate and candidate.kind in LAUNCH_KINDS | {"launch_batch","calculate"}:
        return candidate
    if candidate and candidate.kind=="draft" and re.fullmatch(r'["“].+["”]',candidate.content,re.S):
        return Mission("draft",candidate.content[1:-1],candidate.app)
    if should_plan(goal):
        return Mission("agent_plan", goal)
    return candidate if candidate is not None else parse_mission(goal)


def route_request(goal: str, *, native_agent: bool, auto_plan: bool) -> Mission:
    # Preserve simple launch list parsing, including a shared browser suffix.
    # More complicated lists are split before site-search parsing, so a second
    # command is not accidentally included in product search keywords.
    if re.match(r"^(?:agent:|plan and perform:)",goal.strip(),re.I):
        return Mission("agent_plan",goal)
    from .companion import parse_companion
    if re.match(r"^(?:please )?(?:save|create) routine ",goal.strip(),re.I):
        if special := parse_companion(goal):
            return special
    parts = split_tasks(goal)
    if len(parts) > MAX_LAUNCHES:
        raise ValueError(f"Use at most {MAX_LAUNCHES} tasks in a mission")
    if len(parts) == 1:
        return route_single(goal, native_agent=native_agent)
    from .companion import parse_companion
    from .home import parse_home
    from .workspace_tasks import parse_workspace
    try:
        launch = parse_mission(goal)
        if launch.kind == "launch_batch" and all(p.kind in LAUNCH_KINDS for p in launch.actions) and not any(parse_companion(p) or parse_home(p) or parse_workspace(p) or parse_media(p) or parse_native(p) or parse_site_search(p) for p in parts):
            return launch
    except ValueError:
        pass
    actions = []
    for part in parts:
        if parse_command(part):
            raise ValueError("Keep WhatsApp send, contact and draft commands in a separate mission")
        action = route_single(part, native_agent=native_agent)
        if action.kind == "answer" and not re.match(r"^(?:what|how|why|who|when|where|explain|tell|give|summarize|list)\b",part,re.I):
            # Unknown task clauses must not silently become helpful-sounding chat.
            action = Mission("agent_plan", part)
        actions.extend(action.actions if action.kind == "launch_batch" else (action,))
    if len(actions)>MAX_LAUNCHES:
        raise ValueError(f"Use at most {MAX_LAUNCHES} tasks in a mission")
    if any(a.kind == "agent_plan" for a in actions) and not auto_plan:
        if any(a.kind=="native_gui" for a in actions):
            raise ValueError("Enable --auto-plan for mixed AI and native app tasks, or run the clauses separately")
        return Mission("agent_plan",goal)
    if all(a.kind in LAUNCH_KINDS for a in actions):
        return Mission("launch_batch", actions=tuple(actions))
    return Mission("multi_task", actions=tuple(actions))


def execute_tasks(executor, mission, model, cancelled, progress, run_native, *, native_agent=False, send_task=None, app_actions=None, dispatch_extra=None):
    """Run independently routed clauses in request order with one Start/Stop."""
    outcomes, artifacts, texts = [], [], []
    count = len(mission.actions)
    accepted = 0
    problem = False
    attempted = 0
    for idx, action in enumerate(mission.actions, 1):
        if cancelled():
            break
        attempted=idx
        is_send = action.kind in {"personal_send","social_send"}
        worker = {"project_review":"Coding agent","screen_read":"Vision agent","briefing":"Personal assistant","reminder_add":"Personal assistant","research":"Research agent","resume_research":"Research agent","research_url":"Research agent","home_light":"Smart home","web_media":"Media player", "app_shortcut":"Mac Shortcut", "social_send":action.label, "personal_send":action.label, "native_gui":"App controller", "agent_plan":"AI task planner", "answer":"Conversation",
                  "website":"Web navigator", "resolve_website":"Web navigator"}.get(action.kind, "Desktop worker")
        label = action.label or action.app or action.content or action.kind
        progress("task","running",f"Task {idx}/{count} · {worker}")
        try:
            if is_send:
                if send_task is None:
                    raise ValueError("No linked chat sender configured")
                result=send_task(action)
                if result["status"] not in {"completed","reported_done"}:
                    raise RuntimeError(result["summary"])
                verified=result["status"]=="completed"
                accepted+=int(verified)
                problem |= not verified
                outcomes.append({"target":f"{idx}. {worker}: {result['summary']}",
                                 "status":"completed" if verified else "unconfirmed"})
                progress("task","success" if verified else "unconfirmed",f"Task {idx}: {result['summary']}")
                if not verified:
                    texts.append(f"Task {idx}: {result.get('detail','Check the chat before repeating.')}")
                # Other explicitly addressed tasks are independent. Never retry
                # an uncertain send or turn it into model input.
                continue
            extra=dispatch_extra(action) if dispatch_extra else None
            if extra is not None:
                result=extra
            elif action.kind=="app_shortcut":
                result=app_actions.run(action,cancelled,progress)
            elif action.kind == "native_gui":
                result=run_native(executor,action.app,action.content,cancelled,progress)
            elif action.kind == "agent_plan":
                plan=plan_request(model,action.content,cancelled,progress,executor.messaging,native_agent=native_agent)
                if any(step["tool"] in MESSAGE_TOOLS for step in plan["steps"]):
                    raise ValueError("Messaging requires a separate explicit request or reviewed plan")
                result=execute_plan(executor,plan,action.content,cancelled,progress,native_agent=native_agent)
                if plan["remaining"]:
                    result = {**result, "incomplete":True}
            else:
                result=executor.execute(action,cancelled,progress)
            if result["status"] not in {"completed","reported_done"}:
                raise RuntimeError(result.get("detail") or result["summary"])
            # An accepted launch is not proof of a loaded page or finished task.
            accepted += 1
            outcomes.append({"target":f"{idx}. {worker}{' · '+action.app if action.kind=='native_gui' else ''}: {result['summary']}","status":"completed" if result["status"]=="completed" else "dispatched"})
            if result.get("action_count") is not None or action.kind=="app_shortcut":
                texts.append(f"Task {idx} ({action.app}): {result.get('detail','')}")
            artifacts.extend(result.get("artifacts", []))
            if result.get("text"):
                texts.append(f"Task {idx}: {result['text']}")
            if result.get("path"):
                texts.append(f"Task {idx} file: {result['path']}")
            outcomes.extend(result.get("outcomes", []))
            progress("task","success",f"Task {idx}: {result['summary']}")
            if result.get("incomplete") or any(x["status"]=="unconfirmed" for x in result.get("outcomes", [])):
                problem=True
                break
        except Cancelled:
            outcomes.append({"target":f"{idx}. {worker}: stopped during task","status":"unconfirmed"})
            break
        except Exception as exc:
            problem=True
            outcomes.append({"target":f"{idx}. {worker}: {label[:120]} — {str(exc)[:180]}","status":"unconfirmed"})
            if is_send:
                progress("task","failed",f"Task {idx}: {worker} could not confirm a send. No retry.")
                continue
            progress("task","failed",f"Task {idx} could not complete; later tasks not dispatched")
            break
    stopped=cancelled()
    for idx in range(attempted+1,count+1):
        outcomes.append({"target":f"{idx}. Not run","status":"not run"})
    status=("stopped" if stopped else "failed" if not accepted else "reported_done" if problem or accepted<count or any(o["status"]!="completed" for o in outcomes) else "completed")
    summary=f"{accepted} of {count} tasks completed or dispatched"
    if any(a.kind in {"personal_send","social_send"} for a in mission.actions):
        if accepted<count:
            summary+=f". Check {count-accepted} unconfirmed or skipped task(s) before repeating."
        elif all(a.kind in {"personal_send","social_send"} for a in mission.actions):
            summary=f"{accepted} outgoing message(s) observed. Delivery unknown."
    return {"summary":summary,"status":status,"app":None,
            "outcomes":outcomes,"artifacts":artifacts,"text":"\n\n".join(texts),
            "detail":"Workers run in order to avoid competing for the foreground app. Unconfirmed actions are not retried. Navigation does not purchase items or verify page load."}
