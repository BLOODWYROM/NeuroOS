"""Bounded automatic missions: user-authorized, native macOS actions.

These workflows avoid unconstrained model-directed clicks and never overwrite a
user document, execute arbitrary code, or submit anything to an external service.
"""
from __future__ import annotations
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from typing import Callable

from .backends import evaluate
from .planners import LocalModelPlanner


# Only fixed app identifiers are passed to macOS's open command.
APPS = {
    "textedit": ("TextEdit", "com.apple.TextEdit"),
    "calculator": ("Calculator", "com.apple.calculator"),
    "finder": ("Finder", "com.apple.finder"),
    "calendar": ("Calendar", "com.apple.iCal"),
    "notes": ("Notes", "com.apple.Notes"),
    "safari": ("Safari", "com.apple.Safari"),
    "chrome": ("Google Chrome", "com.google.Chrome"),
    "google chrome": ("Google Chrome", "com.google.Chrome"),
    "visual studio code": ("Visual Studio Code", "com.microsoft.VSCode"),
    "vs code": ("Visual Studio Code", "com.microsoft.VSCode"),
    "vscode": ("Visual Studio Code", "com.microsoft.VSCode"),
}


class NotForeground(RuntimeError):
    pass


class Cancelled(RuntimeError):
    pass


@dataclass(frozen=True)
class Mission:
    kind: str
    content: str = ""
    app: str = ""


def parse_mission(goal: str) -> Mission:
    """Route only explicit, supported task families; never infer a risky operation."""
    goal = goal.strip()
    if not 1 <= len(goal) <= 1100:
        raise ValueError("Enter a goal of 1–1100 characters")
    open_app = re.fullmatch(r"(?:open|launch|start)\s+(.+?)[.!]?", goal, re.I)
    if open_app:
        app = open_app.group(1).strip().casefold()
        if app in APPS:
            return Mission("open", app=app)
    calc = re.fullmatch(r"(?:open calculator and (?:calculate|compute)|calculate|compute|solve)\s*[: ]\s*(.+)", goal, re.I)
    if calc:
        expression = calc.group(1).strip()
        # The arithmetic evaluator is AST-based and bounded. Only basic numeric symbols
        # are sent to Calculator, never arbitrary model-generated key sequences.
        if not re.fullmatch(r"[0-9+*/().\-\s]+", expression):
            raise ValueError("Calculation supports numbers, +, -, *, / and parentheses only")
        try:
            evaluate(expression)
        except (SyntaxError, ArithmeticError, OverflowError) as exc:
            raise ValueError("Enter a valid, bounded arithmetic expression") from exc
        return Mission("calculate", "".join(expression.split()), "calculator")
    quoted = re.fullmatch(r'(?:type|write|enter)\s+["“](.+?)["”](?:\s+(?:into|in|to)\s+(?:the\s+)?(?:open\s+|new\s+)?(?:document|textedit|text editor))?[.!]?', goal, re.I | re.S)
    if quoted:
        return Mission("draft", quoted.group(1), "textedit")
    literal = re.fullmatch(r"(?:create|write|save)\s+(?:a\s+)?(?:note|draft|document)\s*:\s*(.+)", goal, re.I | re.S)
    if literal:
        return Mission("draft", literal.group(1), "textedit")
    typed = re.fullmatch(r"(?:type|enter)\s+(.+)", goal, re.I | re.S)
    if typed:
        # A plain explicit type request creates a fresh draft instead of risking
        # typing into an existing unsaved document or login field.
        return Mission("draft", typed.group(1), "textedit")
    if re.match(r"^(?:draft|write|compose|create a note about)\s+", goal, re.I):
        # The local model is used as a text generator, not as a source of executable actions.
        return Mission("generate_draft", goal, "textedit")
    raise ValueError("Automatic mode supports opening approved apps, calculating arithmetic, and creating TextEdit drafts. Use supervised mode for other desktop interactions.")


def clean_text(text: str) -> str:
    if not isinstance(text, str) or not text.strip() or len(text) > 6000:
        raise ValueError("Draft must contain 1–6000 characters")
    if any(not c.isprintable() and c not in "\n\r\t" for c in text):
        raise ValueError("Draft contains unsupported control characters")
    return text


class MacTools:
    """Known app actions only; no arbitrary shell, coordinates, or file targets."""
    def __init__(self, backend, draft_dir: str | Path | None = None):
        self.backend = backend
        self.draft_dir = Path(draft_dir or "memory/drafts").expanduser().resolve()

    def _check(self, cancelled: Callable[[], bool]):
        if cancelled():
            raise Cancelled("Mission cancelled before new action")

    def open_app(self, app: str, cancelled: Callable[[], bool], path: Path | None = None) -> dict:
        self._check(cancelled)
        name, bundle = APPS[app]
        arguments = ["/usr/bin/open", "-b", bundle]
        if path is not None:
            # Only freshly created NeuroOS scratch docs can be passed from draft().
            if app != "textedit" or path.parent != self.draft_dir or path.suffix != ".txt":
                raise ValueError("Only NeuroOS scratch documents may be opened")
            arguments.append(str(path))
        subprocess.run(arguments, check=True, timeout=12, capture_output=True)
        # Verify the actual foreground app, not merely the process exit code.
        end = time.monotonic() + 8
        while time.monotonic() < end:
            self._check(cancelled)
            front = self.backend.frontmost()
            if front.get("bundle") == bundle:
                return front
            time.sleep(.15)
        raise NotForeground(f"{name} was launched but did not become foreground; inspect your Mac")

    def draft(self, text: str, cancelled: Callable[[], bool]) -> tuple[Path, dict | None]:
        self._check(cancelled)
        text = clean_text(text)
        self.draft_dir.mkdir(parents=True, exist_ok=True)
        # Exclusively create a unique, private draft; no existing files are edited.
        fd, filename = tempfile.mkstemp(prefix="NeuroOS-", suffix=".txt", dir=self.draft_dir, text=True)
        path = Path(filename)
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(text)
        if path.read_text(encoding="utf-8") != text:
            raise RuntimeError("Draft verification failed")
        try:
            return path, self.open_app("textedit", cancelled, path)
        except Cancelled:
            raise
        except (OSError, subprocess.SubprocessError, RuntimeError):
            # Preserve the verified draft and report that opening could not be confirmed.
            # Never rewrite or duplicate the draft as a recovery attempt.
            return path, None

    def calculate(self, expression: str, cancelled: Callable[[], bool]) -> tuple[str, dict]:
        expected = evaluate(expression)
        front = self.open_app("calculator", cancelled)
        time.sleep(.35)
        pg = self.backend.pg
        def ensure_foreground():
            self._check(cancelled)
            if self.backend.frontmost() != front:
                raise RuntimeError("Calculator lost focus; no further keyboard input sent")
        ensure_foreground()
        pg.press("escape")
        for char in expression:
            ensure_foreground()
            pg.write(char)
        ensure_foreground()
        pg.press("enter")
        return expected, front


class MissionExecutor:
    def __init__(self, tools: MacTools, planner: LocalModelPlanner | None = None):
        self.tools = tools
        self.planner = planner

    def generate(self, goal: str) -> str:
        if not self.planner:
            raise ValueError("Generated writing requires --model; use 'write a note: exact text' without a model")
        payload = {
            "model": self.planner.model, "stream": False,
            "format": {"type":"object","properties":{"text":{"type":"string"}},"required":["text"],"additionalProperties":False},
            "messages": [
                {"role":"system", "content":"Write the requested draft as plain text for a new local TextEdit document. Do not execute, send, or publish anything. Do not invent personal qualifications or facts. Output a JSON object with only a text field. Keep the draft concise."},
                {"role":"user", "content":goal},
            ],
            "options":{"temperature":.3,"num_ctx":4096,"num_predict":1200},
            "keep_alive":"2m",
        }
        answer = self.planner.request(payload)
        try:
            data = json.loads(answer["message"]["content"])
            if not isinstance(data, dict) or set(data) != {"text"}:
                raise ValueError("Expected exact text object")
            return clean_text(data["text"])
        except (KeyError, TypeError, ValueError) as exc:
            raise RuntimeError("Local model did not return a valid draft; try 'write a note: exact text'") from exc

    def execute(self, mission: Mission, cancelled, progress) -> dict:
        if cancelled():
            raise Cancelled("Mission cancelled")
        progress("plan", "success", f"Selected bounded native workflow: {mission.kind}")
        if mission.kind == "open":
            try:
                front = self.tools.open_app(mission.app, cancelled)
            except NotForeground as exc:
                progress("open", "reported_done", str(exc))
                return {"summary":str(exc),"app":None,"status":"reported_done"}
            progress("open", "success", f"Opened {APPS[mission.app][0]}")
            return {"summary": f"Opened {APPS[mission.app][0]}", "app": front["name"],
                    "bundle":front["bundle"],"status":"completed"}
        if mission.kind in ("draft", "generate_draft"):
            text = mission.content
            if mission.kind == "generate_draft":
                progress("model", "running", "Generating a local draft")
                text = self.generate(mission.content)
                progress("model", "success", "Draft generated")
            if cancelled():
                raise Cancelled("Mission cancelled before draft creation")
            path, front = self.tools.draft(text, cancelled)
            progress("draft", "success", f"Created and verified new draft: {path.name}")
            if not front:
                progress("open", "reported_done", "Draft saved; TextEdit opening could not be confirmed")
                return {"summary":"Draft created and verified; open the file manually if needed",
                        "app":None,"path":str(path),"text":text,"status":"reported_done",
                        "detail":"No duplicate draft was created. The existing file is unchanged."}
            progress("open", "success", "Opened the new file in TextEdit")
            return {"summary":"Created a new TextEdit draft (existing documents unchanged)",
                    "app":front["name"], "bundle":front["bundle"],"path":str(path), "text":text, "status":"completed"}
        if mission.kind == "calculate":
            answer, front = self.tools.calculate(mission.content, cancelled)
            progress("calculate", "success", f"Computed {answer} and sent the expression to Calculator")
            return {"summary":f"Calculated result: {answer}", "app":front["name"], "bundle":front["bundle"], "text":answer,
                    "status":"reported_done", "detail":"Arithmetic checked independently; inspect Calculator's display."}
        raise ValueError("Unsupported mission")
