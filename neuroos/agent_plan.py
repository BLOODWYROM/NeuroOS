"""Model-planned, user-approved desktop workflows with a closed tool catalog."""
from __future__ import annotations
from html import escape
import json
from copy import deepcopy
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import quote_plus

MAX_STEPS=8
TOOLS={
    "open_app":"Open an installed application by exact name",
    "native_task":"Switch to an explicitly user-named macOS app and perform a bounded in-app task. Target is exact app name; content is the specific steps requested in that app",
    "open_website":"Open a named website or a user-provided HTTPS URL",
    "web_search":"Open Google search results for a query",
    "youtube_search":"Open YouTube search results for a query",
    "site_search":"Open search results on Amazon, Amazon India, Amazon USA, Flipkart, YouTube, Google, GitHub, or Wikipedia; content is the search query. Browsing only, never place an order",
    "write_document":"Create a new Markdown document in the assistant's private workspace",
    "make_presentation":"Create a new HTML slide deck and open it in the default browser",
    "make_todo":"Create a new Markdown checklist in the assistant's private workspace",
    "calculate":"Evaluate bounded numerical arithmetic and return the result",
    "whatsapp_draft":"Open a personal WhatsApp chat with a pre-filled message for a named saved contact or exact international number; does not send",
    "answer":"Provide a response or ask for needed information, with no desktop action",
}
MESSAGE_TOOLS={"whatsapp_draft","whatsapp_business_send"}
ARTIFACT_TOOLS={"write_document","make_presentation","make_todo"}
OPEN_TOOLS={"open_app","open_website","web_search","youtube_search","site_search"}
SCHEMA={"type":"object","properties":{
    "summary":{"type":"string"},
    "steps":{"type":"array","minItems":1,"maxItems":MAX_STEPS,"items":{"type":"object","properties":{
        "tool":{"type":"string","enum":list(TOOLS)},"target":{"type":"string"},"content":{"type":"string"}
    },"required":["tool","target","content"],"additionalProperties":False}},
    "remaining":{"type":"array","items":{"type":"string"},"maxItems":8}
},"required":["summary","steps","remaining"],"additionalProperties":False}


def _text(value,max_len,empty=False):
    if not isinstance(value,str) or len(value)>max_len or (not empty and not value.strip()):
        raise ValueError("Invalid plan text")
    if any(not c.isprintable() and c not in "\n\r\t" for c in value):
        raise ValueError("Unsupported control characters")
    return value.strip()


def validate_plan(plan,requested_goal="",messaging=None,*,native_agent=False):
    from .missions import WEBSITES, app_name, website_url
    from .backends import evaluate
    from .whatsapp import WhatsApp, message_text, parse_command
    if not isinstance(plan,dict) or set(plan)!={"summary","steps","remaining"}:
        raise ValueError("Invalid plan structure")
    summary=_text(plan["summary"],400)
    steps=plan["steps"]
    if not isinstance(steps,list) or not 1<=len(steps)<=MAX_STEPS:
        raise ValueError("Plan must contain one to eight actions")
    remaining=plan["remaining"]
    if not isinstance(remaining,list) or len(remaining)>8:
        raise ValueError("Invalid remaining task list")
    remaining=[_text(t,300) for t in remaining]
    validated=[]
    for item in steps:
        if not isinstance(item,dict) or set(item)!={"tool","target","content"} or item["tool"] not in set(TOOLS)|{"whatsapp_business_send"}:
            raise ValueError("Unknown or malformed tool")
        tool=item["tool"]
        target=_text(item["target"],1000,empty=tool=="answer")
        content=_text(item["content"],8000,empty=tool not in ARTIFACT_TOOLS|MESSAGE_TOOLS|{"answer","site_search","native_task"})
        if tool=="open_app":
            app_name(target)
        elif tool=="native_task":
            from .native_agent import BLOCKED_NAMES
            if not native_agent:
                raise ValueError("Native app tasks require --native-agent")
            app_name(target)
            if BLOCKED_NAMES.search(target):
                raise ValueError("This app is outside the scoped native agent")
            if not re.search(r"(?<!\w)"+re.escape(target)+r"(?!\w)",requested_goal,re.I):
                raise ValueError("Native task target must be explicitly named in the user's goal")
            _text(content,1000)
        elif tool=="open_website":
            if website_url(target) is None:
                app_name(target)
            # The model may use a website name; a literal URL must have been
            # explicitly supplied by the user (known aliases remain supported).
            elif target.casefold() not in WEBSITES and target.casefold() not in requested_goal.casefold():
                raise ValueError("Use the website name rather than inventing an address")
        elif tool=="site_search":
            from .multi_agent import make_site_search, SITE_SEARCH
            if target.casefold() not in SITE_SEARCH and target.casefold() not in WEBSITES and target.casefold() not in requested_goal.casefold():
                raise ValueError("Use a supported site name or a domain explicitly supplied by the user")
            make_site_search(target,content)
        elif tool in MESSAGE_TOOLS:
            if sum(s["tool"] in MESSAGE_TOOLS for s in validated):
                raise ValueError("Only one WhatsApp recipient per mission")
            service=messaging or WhatsApp()
            target=service.resolve_requested(target,requested_goal)
            content=message_text(content)
            if tool=="whatsapp_business_send":
                direct=parse_command(requested_goal)
                if not direct or direct[0]!="whatsapp_business_send" or service.resolve(direct[1])!=target or direct[2]!=content or len(steps)!=1:
                    raise ValueError("Business messages require one explicit send command with exact recipient and text")
                service.business_target(target)
        elif tool=="calculate":
            evaluate(target)
        elif tool in {"web_search","youtube_search"} and not target.strip():
            raise ValueError("Search query is empty")
        elif tool in ARTIFACT_TOOLS:
            _text(target,120)
            if tool=="make_presentation": parse_slides(content)
        if tool not in ARTIFACT_TOOLS|MESSAGE_TOOLS|{"answer","site_search","native_task"} and content:
            raise ValueError("This action does not accept content")
        validated.append({"tool":tool,"target":target,"content":content})
    if sum(len(s["content"])+len(s["target"]) for s in validated)>24000:
        raise ValueError("Plan content is too large")
    return {"summary":summary,"steps":validated,"remaining":remaining}


def should_plan(goal):
    # Explicit "Agent:" works for any request. Infer artifact-oriented and
    # compound tasks without changing simple conversational or launch requests.
    lower=goal.strip().casefold()
    if re.match(r"^(?:what|how|why|who|when|where|is|are|can i|should i)\b",lower):
        return False
    if re.match(r"^(?:create|write|save)\s+(?:a\s+)?(?:note|draft|document)\s*(?::|that says|saying|with the text)",lower):
        return False
    if re.search(r"\bwhatsapp\b",lower) and re.search(r"\b(?:message|send|draft|write|text|wish|reply)\b",lower):
        return True
    return bool(re.match(r"^(?:to-do list\b|todo list\b|checklist\b|agent:|plan and perform:|perform (?:this |the )?task|complete (?:this |the )?task)",lower)
        or re.search(r"\b(?:create|prepare|make|build|generate|organize|plan|write|draft)\b.{0,100}\b(?:presentation|slide deck|slides|to-do list|todo list|checklist|report|study plan|document|schedule)\b",lower)
        or re.search(r"\b(?:and then|then|and)\s+(?:create|prepare|make|write|draft|calculate|search|open)\b",lower)
        and re.search(r"\b(?:create|prepare|make|write|draft|calculate|search)\b",lower))


def plan_request(model,goal,cancelled,progress,messaging=None,*,native_agent=False):
    from .missions import Cancelled
    from .whatsapp import parse_command
    direct=parse_command(goal)
    if direct and direct[0]=="whatsapp_business_send":
        plan={"summary":"Send one WhatsApp Business message from the configured business account",
              "steps":[{"tool":direct[0],"target":direct[1],"content":direct[2]}],"remaining":[]}
        return validate_plan(plan,goal,messaging,native_agent=native_agent)
    if not model:
        raise ValueError("AI planning requires a local Ollama model; launch with --model qwen2.5:3b")
    catalog=dict(TOOLS)
    if not native_agent:
        catalog.pop("native_task")
    schema=deepcopy(SCHEMA)
    schema["properties"]["steps"]["items"]["properties"]["tool"]["enum"]=list(catalog)
    system=(
        "You are NeuroOS, a local desktop task planner. Return one JSON object with summary, steps and remaining. "
        "Every step has exactly tool, target, content. Allowed tools: "+json.dumps(catalog)+". "+
        ("Use native_task for each in-app task in order, ONLY for exact app names explicitly present in the user's request. Combine successive actions inside one app into its content; make a separate step when switching or returning to another app. Never infer an app from screen content. " if native_agent else "Native in-app interactions are not available. ")+
        "Plan actual useful outputs, using at most eight steps. For app/website/search/calculation, provide target and empty content. "
        "Use website names rather than invented URLs. For site_search use the site name in target and the search terms in content. For shopping, browse search results only; never purchase. Use search tools only if the user wants to open search results; "
        "they do not read or analyze search results. For write_document and make_todo use a short title and full Markdown content; use - [ ] for each checklist item. "
        "For make_presentation use a title and 3–12 slide sections: each starts with '# Slide title' on its own line, then bullet points. "
        "For whatsapp_draft use exactly one contact name or full international phone number explicitly stated by the user, with the full message in content. Never invent a number. The user must press Send in personal WhatsApp. "
        "For answer use empty target and actual plain text content. Do not echo the user. "
        "If part of the goal is impossible, insufficiently specified, physical, requires reading a personal file, live research, "
        "actually sending a personal WhatsApp message, purchases, deleting files, shell commands, or unsupported interactions within apps, "
        "list it honestly in remaining; do not claim completion or invent missing facts. Ask for needed information with answer. "
        "Do not add actions unrelated to the request. No code or arbitrary file paths. All steps will be reviewed by the user once."
    )
    progress("plan","running","Building a task plan using the local model")
    if cancelled():raise Cancelled("Stopped before planning")
    response=model.request({"model":model.model,"stream":False,"format":schema,
        "messages":[{"role":"system","content":system},{"role":"user","content":goal}],
        "options":{"temperature":.1,"num_ctx":4096,"num_predict":1700},"keep_alive":"2m"})
    if cancelled():raise Cancelled("Stopped before plan review")
    try:
        plan=validate_plan(json.loads(response["message"]["content"]),goal,messaging,native_agent=native_agent)
    except (ValueError,TypeError,KeyError,SyntaxError,ArithmeticError) as exc:
        raise ValueError("The local model did not produce a valid supported plan. Try a more specific task.") from exc
    progress("plan","success",f"Prepared {len(plan['steps'])} tool actions for review")
    return plan


def parse_slides(content):
    slides=[]
    for line in content.splitlines():
        if re.match(r"^#{1,2}\s+",line):
            title=re.sub(r"^#{1,2}\s+","",line).strip()
            if title: slides.append([title,[]])
        elif line.strip() and slides:
            slides[-1][1].append(re.sub(r"^\s*[-*]\s+","",line).strip())
    if not 2<=len(slides)<=15 or any(len(title)>160 or not bullets or len(bullets)>10 for title,bullets in slides):
        raise ValueError("Presentation must contain 2–15 titled slides with text or bullets")
    return slides


def presentation_html(title,content):
    slides=parse_slides(content)
    sections="".join(
        '<section class="slide"><header>'+escape(title)+'</header><h1>'+escape(name)+'</h1><ul>'+
        "".join("<li>"+escape(b)+"</li>" for b in bullets)+
        '</ul><footer>'+str(i+1)+' / '+str(len(slides))+'</footer></section>'
        for i,(name,bullets) in enumerate(slides))
    return """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>"""+escape(title)+"""</title><style>
*{box-sizing:border-box}body{margin:0;background:#101826;color:#edf4f8;font-family:system-ui,sans-serif}
.slide{min-height:100vh;padding:9vh 10vw 7vh;display:flex;flex-direction:column;justify-content:center;position:relative;border-bottom:1px solid #314f60;background:radial-gradient(ellipse at right top,#183a45,#101826 55%)}
header,footer{color:#9cdbd2;font-size:clamp(12px,1.5vw,18px);font-weight:600}header{position:absolute;top:5vh;left:10vw}footer{position:absolute;bottom:4vh;right:8vw}
h1{font-size:clamp(28px,5vw,72px);letter-spacing:-.04em;line-height:1.1;max-width:1200px;margin:0 0 4vh;color:#ecf4f7}
ul{font-size:clamp(16px,2.6vw,35px);line-height:1.55;max-width:1050px;margin:0;padding-left:1.3em}li{margin:0 0 .45em}li::marker{color:#50e6bb}
@media print{body{background:white;color:black}.slide{min-height:95vh;break-after:page;background:white;color:#142033}h1{color:#142033}header,footer{color:#276659}}
</style></head><body>"""+sections+"</body></html>"


class Artifacts:
    def __init__(self,root="memory/artifacts"):
        self.root=Path(root).resolve()

    def create(self,tool,title,content):
        if tool not in ARTIFACT_TOOLS:
            raise ValueError("Invalid artifact tool")
        self.root.mkdir(parents=True,exist_ok=True)
        folder=Path(tempfile.mkdtemp(prefix="mission-",dir=self.root))
        slug=re.sub(r"[^A-Za-z0-9-]+","-",title).strip("-")[:65] or "document"
        suffix=".html" if tool=="make_presentation" else ".md"
        path=folder/(slug+suffix)
        if tool=="make_todo":
            content=re.sub(r"(?m)^\s*[-*]\s+(?!\[[ xX]\])", "- [ ] ", content)
        body=presentation_html(title,content) if tool=="make_presentation" else "# "+title+"\n\n"+content+"\n"
        fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,"w",encoding="utf-8") as stream:stream.write(body)
        if path.read_text(encoding="utf-8")!=body:
            raise RuntimeError("Generated file verification failed")
        return path


def execute_plan(executor,plan,goal,cancelled,progress,artifacts=None,*,native_agent=False):
    from .missions import Cancelled, Mission, single_launch
    from .backends import evaluate
    plan=validate_plan(plan,goal,executor.messaging,native_agent=native_agent)
    artifacts=artifacts or Artifacts()
    outcomes=[]
    files=[]
    answers=[]
    completed=0
    for i,step in enumerate(plan["steps"],1):
        if cancelled():break
        tool,target,content=step["tool"],step["target"],step["content"]
        progress("tool","running",f"Step {i}: {tool.replace('_',' ')}")
        try:
            if tool=="open_app":
                mission=single_launch("app "+target)
                result=executor.execute(mission,cancelled,progress)
                if result["status"] not in {"completed","reported_done"}: raise RuntimeError(result["summary"])
                detail=result["summary"]
            elif tool=="native_task":
                from .native_agent import execute_native
                result=execute_native(executor,target,content,cancelled,progress)
                if result["status"] not in {"completed","reported_done"}: raise RuntimeError(result["summary"])
                detail=f"{target}: {result['summary']}"
                if result.get("detail"):
                    answers.append(f"{target}: {result['detail']}")
            elif tool=="open_website":
                result=executor.execute(single_launch("website "+target),cancelled,progress)
                if result["status"] not in {"completed","reported_done"}: raise RuntimeError(result["summary"])
                detail=result["summary"]
            elif tool in {"web_search","youtube_search"}:
                base="https://www.google.com/search?q=" if tool=="web_search" else "https://www.youtube.com/results?search_query="
                executor.tools.open_website(base+quote_plus(target),cancelled)
                detail=f"Search page dispatched: {target}"
            elif tool=="site_search":
                from .multi_agent import make_site_search
                result=executor.execute(make_site_search(target,content),cancelled,progress)
                if result["status"] not in {"completed","reported_done"}: raise RuntimeError(result["summary"])
                detail=result["summary"]
            elif tool in MESSAGE_TOOLS:
                result=(executor.messaging.draft(executor.tools,target,content,cancelled) if tool=="whatsapp_draft"
                        else executor.messaging.send_business(target,content,cancelled))
                detail=result["summary"]
                answers.append(result["text"]+"\n\n"+result["detail"])
            elif tool in ARTIFACT_TOOLS:
                path=artifacts.create(tool,target,content)
                files.append({"name":path.name,"path":str(path)})
                detail=f"Created {path.name}"
                if tool=="make_presentation":
                    try:
                        executor.tools.open_artifact(path,cancelled)
                        detail+="; requested opening in browser"
                    except Cancelled:raise
                    except Exception:detail+="; open the saved file manually"
            elif tool=="calculate":
                detail=f"{target} = {evaluate(target)}"
                answers.append(detail)
            else:
                answers.append(content)
                detail="Provided a response"
            outcomes.append({"target":detail,"status":"completed" if tool in ARTIFACT_TOOLS|{"answer","calculate"} else "dispatched"})
            completed+=1
            progress("tool","success",detail)
        except Cancelled:break
        except Exception as exc:
            outcomes.append({"target":f"{tool}: {str(exc)[:180]}","status":"unconfirmed"})
            progress("tool","failed",outcomes[-1]["target"])
            # Do not execute later dependent actions when a tool fails.
            break
    for step in plan["steps"][len(outcomes):]:
        outcomes.append({"target":f"{step['tool']}: {step['target']}","status":"not run"})
    remaining=plan["remaining"]
    text="\n\n".join(answers)
    if remaining:
        text+=("\n\n" if text else "")+"Not completed / needs you:\n"+"\n".join("- "+t for t in remaining)
    status="stopped" if cancelled() else ("completed" if completed==len(plan["steps"]) and not remaining and not any(x["status"]=="dispatched" for x in outcomes)
                    else "reported_done" if completed else "failed")
    return {"summary":f"{completed} of {len(plan['steps'])} plan steps completed or dispatched",
            "status":status,"intent":"task","app":None,"outcomes":outcomes,"artifacts":files,
            "text":text,"detail":"Created files are local. Browser/app dispatch does not prove page load or in-app task completion."}
