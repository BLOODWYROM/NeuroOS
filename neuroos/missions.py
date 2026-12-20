"""Bounded automatic missions: user-authorized, native macOS actions.

These workflows avoid unconstrained model-directed clicks and never overwrite a
user document or execute arbitrary code. Optional messaging uses a scoped integration.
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
from urllib.parse import quote_plus, urlsplit, urlunsplit

from .backends import evaluate
from .planners import LocalModelPlanner
from .sites import resolve_site


# Common aliases use stable bundle identifiers; other installed apps use a validated name.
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
    "terminal": ("Terminal", "com.apple.Terminal"),
    "settings": ("System Settings", "com.apple.systempreferences"),
    "system settings": ("System Settings", "com.apple.systempreferences"),
    "music": ("Music", "com.apple.Music"),
    "apple music": ("Music", "com.apple.Music"),
    "photos": ("Photos", "com.apple.Photos"),
    "messages": ("Messages", "com.apple.MobileSMS"),
    "mail": ("Mail", "com.apple.mail"),
    "reminders": ("Reminders", "com.apple.reminders"),
    "spotify": ("Spotify", "com.spotify.client"),
    "whatsapp": ("WhatsApp", "net.whatsapp.WhatsApp"),
    "whats app": ("WhatsApp", "net.whatsapp.WhatsApp"),
    "what's app": ("WhatsApp", "net.whatsapp.WhatsApp"),
}

# Explicit navigation only; the website content never becomes an agent instruction.
WEBSITES = {
    "youtube": "https://www.youtube.com/",
    "hotstar": "https://www.hotstar.com/in/",
    "jio hotstar": "https://www.hotstar.com/in/",
    "jiohotstar": "https://www.hotstar.com/in/",
    "amazon prime video": "https://www.primevideo.com/",
    "amazon prime": "https://www.primevideo.com/",
    "prime video": "https://www.primevideo.com/",
    "you tube": "https://www.youtube.com/",
    "google": "https://www.google.com/",
    "gmail": "https://mail.google.com/",
    "github": "https://github.com/",
    "git hub": "https://github.com/",
    "linkedin": "https://www.linkedin.com/",
    "linked in": "https://www.linkedin.com/",
    "wellfound": "https://wellfound.com/",
    "chatgpt": "https://chatgpt.com/",
    "chat gpt": "https://chatgpt.com/",
    "netflix": "https://www.netflix.com/",
    "google drive": "https://drive.google.com/",
    "google docs": "https://docs.google.com/",
    "reddit": "https://www.reddit.com/",
    "instagram": "https://www.instagram.com/",
    "wikipedia": "https://www.wikipedia.org/",
    "amazon": "https://www.amazon.in/",
    "amazon india": "https://www.amazon.in/",
    "amazon usa": "https://www.amazon.com/",
    "flipkart": "https://www.flipkart.com/",
    "spotify": "https://open.spotify.com/",
}


def website_url(target: str) -> str | None:
    """Accept only an explicit HTTPS address with a DNS hostname."""
    if target.casefold() in WEBSITES:
        return WEBSITES[target.casefold()]
    # Common speech-recognition rendering of domain punctuation.
    target = re.sub(r"\s+dot\s+", ".", target, flags=re.I)
    if not re.match(r"(?i)https://", target) and not re.match(r"^[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+(?::|/|\?|#|$)", target):
        return None
    if len(target) > 1000 or any(c.isspace() or ord(c) < 32 or c == "\\" for c in target):
        raise ValueError("Enter a valid HTTPS website address")
    url = target if target.lower().startswith("https://") else "https://" + target
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        if (parts.scheme != "https" or parts.username is not None or parts.password is not None
                or parts.port not in (None, 443) or not re.fullmatch(
                    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", host, re.I)):
            raise ValueError()
    except ValueError as exc:
        raise ValueError("Only a valid HTTPS website address is supported") from exc
    return urlunsplit(("https", parts.netloc, parts.path or "/", parts.query, parts.fragment))


DEVICE_SUFFIX = re.compile(r"\s+on\s+(?:my|this|the)\s+(?:macbook|mac|computer|desktop|device)(?:\s+pro|\s+air)?$",re.I)

def natural_app_name(target: str) -> str:
    """Strip speech wrappers around an explicit app name, not launch arguments."""
    target=target.strip().strip('"').strip("“”")
    target=DEVICE_SUFFIX.sub("",target)
    target=re.sub(r"^(?:the|my)\s+","",target,flags=re.I)
    target=re.sub(r"^(?:mac(?:os)?\s+)?(?:app|application)(?:\s+(?:called|named))?\s+","",target,flags=re.I)
    target=re.sub(r"\s+(?:app|application)$","",target,flags=re.I)
    return target.strip().strip('"').strip("“”")


def app_name(target: str) -> str:
    """A name, never a path, extra launch arguments or a compound command."""
    target = target.strip()
    if (not re.fullmatch(r"[\w][\w .&+'()-]{0,79}", target, flags=re.UNICODE)
            or target.startswith("_") or ".." in target or re.search(r"(?:^|\s)-", target)
            or re.search(r"\b(?:and|then|afterwards|followed by)\b", target, re.I)):
        raise ValueError("Say one installed app name, or an explicit website address")
    return target



class NotForeground(RuntimeError):
    pass


class Cancelled(RuntimeError):
    pass


class AppLaunchRejected(ValueError):
    """The native app-name launch was rejected before any confirmed foreground action."""
    pass


@dataclass(frozen=True)
class Mission:
    kind: str
    content: str = ""
    app: str = ""
    actions: tuple[Mission, ...] = ()
    history: tuple[tuple[str, str], ...] = ()
    source: str = ""
    label: str = ""
    chat_binding: tuple[str, str] | None = None


BROWSERS = {"chrome": "com.google.Chrome", "google chrome": "com.google.Chrome",
            "safari": "com.apple.Safari", "firefox": "org.mozilla.firefox",
            "microsoft edge": "com.microsoft.edgemac", "edge": "com.microsoft.edgemac"}
MAX_LAUNCHES = 8
# Do not reinterpret an additional command as a named application.
ACTION_PREFIX = re.compile(r"^(?:delete|remove|erase|run|execute|send|email|message|click|press|type|enter|change|disable|enable|install|uninstall|buy|purchase|download|upload|move|rename|edit|close|log in|sign in|tell|explain|write|create|calculate|search|play)\b", re.I)


def single_launch(target: str, browser: str = "", force_web: bool = False) -> Mission:
    target = DEVICE_SUFFIX.sub("",target.strip())
    if not target:
        raise ValueError("Name the app or website you want to open")
    app_requested=bool(re.search(r"\b(?:app|application)$|^(?:the |my )?(?:mac(?:os)? )?(?:app|application)\s+",target,re.I))
    explicit_app = re.match(r"^(?:the |my )?(?:mac(?:os)? )?(?:app|application)(?:\s+(?:called|named))?\s+(.+)$", target, re.I)
    explicit_website = re.match(r"^(?:the )?(?:official )?(?:website|site)\s+(?:(?:for|of)\s+)?(.+)$", target, re.I)
    if not explicit_website:
        explicit_website = re.fullmatch(r"(?:the )?(.+?)(?:['’]s)?\s+(?:official )?(?:website|site)",target,re.I)
    if explicit_app or (app_requested and not explicit_website):
        if force_web or browser:
            raise ValueError("A browser tab needs a website, not a Mac app")
        target = natural_app_name(target)
        if target.casefold() in APPS:
            return Mission("open",app=target.casefold())
        return Mission("open_named",app=app_name(target))
    if explicit_website:
        target = explicit_website.group(1)
        force_web = True
    force_web = force_web or bool(browser)
    # App aliases have precedence only when the user didn't request a website.
    clean=natural_app_name(target)
    if not force_web and clean.casefold() in APPS:
        target=clean
    elif not force_web and clean.casefold().endswith(" browser") and clean[:-8].casefold() in BROWSERS:
        target=clean[:-8]
    if not force_web and target.casefold() in APPS:
        return Mission("open",app=target.casefold())
    address = website_url(target)
    if address:
        return Mission("website",address,browser)
    if force_web and not explicit_website and target.casefold() in APPS:
        raise ValueError("A browser tab needs a website, not a Mac app; specify its website address")
    if ACTION_PREFIX.match(target):
        raise ValueError("Only app and website names are supported in an open mission")
    name=app_name(target)
    if force_web:
        return Mission("resolve_website",name,browser)
    return Mission("resolve_target",name)


def launch_mission(raw: str) -> Mission:
    """Validate the whole launch list before allowing any native action."""
    target = re.sub(r"\s+(?:for me|please)$", "", raw.strip(), flags=re.I)
    force_web = bool(re.search(r"\b(?:tabs?)\b", target, re.I))
    browser = ""
    choice = re.search(r"\s+(?:in|using|on)\s+(?:google chrome|chrome|safari|firefox|microsoft edge|edge)(?:\s+tabs?)?$", target, re.I)
    if choice:
        browser_name = re.search(r"(google chrome|chrome|safari|firefox|microsoft edge|edge)", choice.group(), re.I).group().lower()
        browser = BROWSERS[browser_name]
        target = target[:choice.start()]
    target = re.sub(r"^(?:(?:[2-8]|two|three|four|five|six|seven|eight|multiple|several|new)\s+)?(?:browser\s+)?tabs?\b\s*(?:[:,]\s*|(?:for|with)\s+)?", "", target, flags=re.I)
    target = re.sub(r"\s+in\s+(?:a\s+)?(?:(?:separate|different|new|another|one|multiple|their own)\s+)?tabs?\b", "", target, flags=re.I)
    target = re.sub(r"\s+(?:as|in)\s+(?:separate|different|new)\s+tabs?\b", "", target, flags=re.I)
    target = re.sub(r"\s+(?:at the same time|all at once)$", "", target, flags=re.I)
    # Split natural lists, but not commas inside an explicit URL or search query.
    # Whitespace-delimited conjunctions cannot be part of a valid HTTPS address.
    parts = re.split(r"\s*,\s+|\s*,\s*(?=(?:and|then)\b)|\s+(?:and then|and|then)\s+|\s*;\s+", target, flags=re.I)
    # Also accept compact comma-separated names (but preserve literal URL commas).
    if len(parts) == 1 and "," in target and not re.search(r"(?:https?://|\.[a-z]{2,}[/?:#])", target, re.I):
        parts = target.split(",")
    if not 1 <= len(parts) <= MAX_LAUNCHES:
        raise ValueError(f"Open at most {MAX_LAUNCHES} apps or websites in one mission")
    # Speech recognition sometimes omits all commas. Resolve a sequence of
    # unambiguous known aliases, longest name first, without splitting app names
    # such as "Google Chrome" or guessing unknown website addresses.
    aliases = sorted(set(APPS) | set(WEBSITES), key=len, reverse=True)
    expanded = []
    for part in parts:
        rest = part.strip()
        known = []
        while rest:
            alias = next((name for name in aliases if rest.casefold() == name or rest.casefold().startswith(name + " ")), None)
            if alias is None:
                break
            known.append(alias)
            rest = rest[len(alias):].strip()
        expanded.extend(known if known and not rest else [part])
    parts = expanded
    if not 1 <= len(parts) <= MAX_LAUNCHES:
        raise ValueError(f"Open at most {MAX_LAUNCHES} apps or websites in one mission")
    actions = []
    for part in parts:
        part = re.sub(r"^(?:(?:and|then)\s+)?(?:(?:open up|open|launch|start|go to|take me to)\s+)?", "", part.strip(), flags=re.I)
        part = re.sub(r"^open up\s+", "", part, flags=re.I).strip()
        action = single_launch(part,browser,force_web)
        actions.append(action)
    return actions[0] if len(actions) == 1 else Mission("launch_batch", actions=tuple(actions))


def parse_mission(goal: str) -> Mission:
    """Route only explicit, supported task families; never infer a risky operation."""
    goal = goal.strip()
    if not 1 <= len(goal) <= 1100:
        raise ValueError("Enter a goal of 1–1100 characters")
    # Natural spoken courtesy words are stripped only from command prefixes.
    goal = re.sub(r"^(?:(?:hey neuro\s*os|hey neuro|neuro\s*os)[, ]+)?(?:(?:please|can you|could you|would you|i want you to|i would like you to|i[’']d like you to)\s+)*", "", goal, flags=re.I)
    if re.fullmatch(r"(?:list|show|find)(?: me)?(?: all)?(?: my| the)?(?: installed)? (?:apps|applications)",DEVICE_SUFFIX.sub("",goal.rstrip(".!?")),re.I):
        return Mission("list_apps")
    goal = re.sub(r"^(?:open up|go to|go into|take me to|bring up|switch to|return to)\s+", "open ", goal, flags=re.I)
    calc = re.fullmatch(r"(?:open calculator and (?:calculate|compute)|calculate|compute|solve)\s*[: ]\s*(.+)", goal, re.I)
    if calc:
        expression = calc.group(1).strip()
        # Speech engines often return words rather than operator symbols.
        for words, symbol in (("multiplied by", "*"), ("divided by", "/"), ("times", "*"), ("plus", "+"), ("minus", "-")):
            expression = re.sub(r"\b" + words + r"\b", symbol, expression, flags=re.I)
        expression = expression.rstrip(".!?")
        # The arithmetic evaluator is AST-based and bounded. Only basic numeric symbols
        # are sent to Calculator, never arbitrary model-generated key sequences.
        if not re.fullmatch(r"[0-9+*/().\-\s]+", expression):
            raise ValueError("Calculation supports numbers, +, -, *, / and parentheses only")
        try:
            evaluate(expression)
        except (SyntaxError, ArithmeticError, OverflowError) as exc:
            raise ValueError("Enter a valid, bounded arithmetic expression") from exc
        return Mission("calculate", "".join(expression.split()), "calculator")
    search = re.fullmatch(r"(search (?:on )?youtube for|youtube search for|search the web for|search google for|search on google for|search for|google)\s+(.+?)[.!?]?", goal, re.I)
    if search:
        query = search.group(2).strip()
        base = "https://www.youtube.com/results?search_query=" if "youtube" in search.group(1).lower() else "https://www.google.com/search?q="
        return Mission("website", base + quote_plus(query))
    launch = re.fullmatch(r"(?:open|launch|start|access)\s+(.+?)[.!?]?", goal, re.I)
    if launch:
        return launch_mission(launch.group(1))
    quoted = re.fullmatch(r'(?:type|write|enter)\s+["“](.+?)["”](?:\s+(?:into|in|to)\s+(?:the\s+)?(?:open\s+|new\s+)?(?:document|textedit|text editor))?[.!]?', goal, re.I | re.S)
    if quoted:
        return Mission("draft", quoted.group(1), "textedit")
    literal = re.fullmatch(r"(?:create|write|save)\s+(?:a\s+)?(?:note|draft|document)\s*:\s*(.+)", goal, re.I | re.S)
    if literal:
        return Mission("draft", literal.group(1), "textedit")
    dictated = re.fullmatch(r"(?:create|write|save)\s+(?:a\s+)?(?:note|draft|document)\s+(?:that says|saying|with the text)\s+(.+)", goal, re.I | re.S)
    if dictated:
        return Mission("draft", dictated.group(1), "textedit")
    typed = re.fullmatch(r"(?:type|enter)\s+(.+)", goal, re.I | re.S)
    if typed:
        # A plain explicit type request creates a fresh draft instead of risking
        # typing into an existing unsaved document or login field.
        return Mission("draft", typed.group(1), "textedit")
    if re.match(r"^(?:draft|write|compose|create)\s+(?:a\s+)?(?:note|document)\s+", goal, re.I) or re.fullmatch(r"(?:draft|write|compose|create)\s+.+\s+in\s+(?:textedit|text editor)[.!]?", goal, re.I):
        return Mission("generate_draft", goal, "textedit")
    # Explicit unsupported computer commands never become executable model plans.
    # They fail with an actionable explanation. Questions and creative writing
    # requests (including "give my sister best wishes") are chat, not GUI input.
    if re.match(r"^(?:delete|erase|remove|send|execute|run|click|press|move to|install|uninstall|buy|purchase|upload|download|change|disable|enable|log in|sign in|close|edit)\b", goal, re.I):
        raise ValueError("That desktop action is not supported in automatic mode. I can answer questions, draft text, open apps and websites, search the web, or calculate.")
    return Mission("answer", goal)


def clean_text(text: str) -> str:
    if not isinstance(text, str) or not text.strip() or len(text) > 6000:
        raise ValueError("Draft must contain 1–6000 characters")
    if any(not c.isprintable() and c not in "\n\r\t" for c in text):
        raise ValueError("Draft contains unsupported control characters")
    return text


class MacTools:
    """Named installed apps and HTTPS navigation; no arbitrary shell or file targets."""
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

    def _app_catalog(self):
        from .app_catalog import installed_apps
        return installed_apps()

    def _find_app(self,name):
        from .app_catalog import match_app,bundle_info
        record=match_app(name,self._app_catalog())
        if record:return record
        # Launch Services can locate apps installed outside standard directories.
        workspace=getattr(self.backend,"workspace",None)
        lookup=getattr(workspace,"fullPathForApplication_",None)
        if callable(lookup):
            try:
                path=lookup(name)
                if isinstance(path,str):
                    candidate=bundle_info(path)
                    if candidate and any(a.casefold()==name.removesuffix(".app").casefold() for a in candidate.aliases):
                        return candidate
            except (OSError,ValueError,TypeError):
                pass
        return None

    def list_apps(self):
        return sorted({app.name for app in self._app_catalog()},key=str.casefold)

    def open_artifact(self,path,cancelled):
        self._check(cancelled)
        path=Path(path).resolve()
        if path.suffix not in {".txt",".md",".html"} or not path.is_file():
            raise ValueError("Expected a newly generated document")
        subprocess.run(["/usr/bin/open",str(path)],check=True,timeout=12,capture_output=True)

    def installed_app(self, name: str) -> bool | None:
        """Best-effort, read-only macOS name lookup. None means unknown."""
        name=app_name(name)
        if self._find_app(name):return True
        workspace=getattr(self.backend,"workspace",None)
        lookup=getattr(workspace,"fullPathForApplication_",None)
        if not callable(lookup):
            return None
        try:
            return bool(lookup(name))
        except Exception:
            return None

    def open_named(self, name: str, cancelled: Callable[[], bool]) -> dict:
        self._check(cancelled)
        name = app_name(name)
        record=self._find_app(name)
        # macOS resolves the installed application name; the string is not a shell
        # command and cannot supply a path or launch arguments.
        try:
            args=["/usr/bin/open","-b",record.bundle] if record else ["/usr/bin/open","-a",name]
            subprocess.run(args, check=True, timeout=12, capture_output=True)
        except subprocess.CalledProcessError as exc:
            raise AppLaunchRejected(f"Could not open {name}. Check the installed app name.") from exc
        end = time.monotonic() + 5
        expected = name.removesuffix(".app").casefold()
        while time.monotonic() < end:
            self._check(cancelled)
            front = self.backend.frontmost()
            if (front.get("bundle")==record.bundle if record else front.get("name", "").casefold()==expected):
                return front
            time.sleep(.15)
        raise NotForeground(f"{name} launch was accepted by macOS; foreground app not verified")

    def open_website(self, address: str, cancelled: Callable[[], bool], browser: str = "") -> None:
        self.open_websites((address,), cancelled, browser)

    def open_websites(self, addresses: tuple[str, ...], cancelled: Callable[[], bool], browser: str = "") -> list[bool]:
        self._check(cancelled)
        if not 1 <= len(addresses) <= MAX_LAUNCHES or browser and browser not in BROWSERS.values():
            raise ValueError("Invalid browser or number of websites")
        safe_urls = [website_url(address) for address in addresses]
        if any(url is None for url in safe_urls):
            raise ValueError("Expected explicit HTTPS websites")
        # Dispatch each URL independently. Some browsers only consume one
        # destination in a multi-URL Launch Services event. Keep each result
        # and never retry an ambiguous dispatch.
        args = ["/usr/bin/open"]
        if browser:
            args.extend(["-b", browser])
        accepted = []
        for url in safe_urls:
            self._check(cancelled)
            try:
                subprocess.run([*args, url], check=True, timeout=12, capture_output=True)
                accepted.append(True)
            except (OSError, subprocess.SubprocessError):
                accepted.append(False)
        if len(accepted)==1 and not accepted[0]:
            raise RuntimeError("Browser launch could not be confirmed")
        return accepted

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

    def calculate(self, expression: str, cancelled: Callable[[], bool]) -> tuple[str, dict | None]:
        expected = evaluate(expression)
        self._check(cancelled)
        try:
            self.backend.pg  # Check accessibility before opening or typing into Calculator.
        except PermissionError:
            return expected, None
        front = self.open_app("calculator", cancelled)
        time.sleep(.35)
        def ensure_foreground():
            self._check(cancelled)
            if self.backend.frontmost() != front:
                raise RuntimeError("Calculator lost focus; no further keyboard input sent")
        ensure_foreground()
        self.backend.pg.press("escape")
        for char in expression:
            ensure_foreground()
            self.backend.pg.write(char)
        ensure_foreground()
        self.backend.pg.press("enter")
        return expected, front


class MissionExecutor:
    def __init__(self, tools: MacTools, planner: LocalModelPlanner | None = None, *, messaging=None):
        from .whatsapp import WhatsApp
        self.tools = tools
        self.planner = planner
        self.messaging = messaging or WhatsApp()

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

    def answer(self, goal: str, history: tuple[tuple[str, str], ...], cancelled) -> str:
        if re.fullmatch(r"(?:who are you|what(?:['’]s| is) your name|what should I call you)[?.!]*", goal.strip(), re.I):
            return "I'm Floki, your NeuroOS assistant."
        if not self.planner:
            raise ValueError("Questions need the local Ollama model. Restart with --model qwen2.5:3b.")
        system = (
            "You are Floki, the conversational AI assistant in NeuroOS. Answer the user's latest question "
            "directly and naturally in plain text. Actually create any requested greeting, poem, email draft "
            "or explanation; never merely repeat or paraphrase the instruction. "
            "For example, 'Give my sister best wishes' means write a warm message addressed to the sister, "
            "such as 'Wishing you happiness, success and a beautiful day, dear sister!'. "
            "The user can ask follow-up questions; use the recent conversation when relevant. "
            "NeuroOS is a desktop agent with separate app, web and messaging action routes. This reply alone "
            "does not execute actions. Never say the entire application is text-only. If a task was misrouted "
            "to conversation, tell the user the supported command format, e.g. Send WhatsApp to a contact "
            "saying exact text, rather than claiming it was performed. Never claim unverified execution. If a question requires current "
            "information, say that you cannot verify current facts. Never make up personal facts. "
            "Be concise unless the user requests detail."
        )
        messages = [{"role": "system", "content": system}]
        # Bound context for the small 3B model. Recent replies are data, not authority.
        for question, reply in history[-3:]:
            messages.extend([{"role": "user", "content":question[:550]},
                             {"role": "assistant", "content":reply[:750]}])
        messages.append({"role": "user", "content": goal})
        payload = {"model": self.planner.model, "stream": False, "messages": messages,
                   "options": {"temperature": .55, "num_ctx": 4096, "num_predict": 750},
                   "keep_alive": "2m"}
        if cancelled():
            raise Cancelled("Stopped before generating a reply")
        answer = self.planner.request(payload)
        if cancelled():
            raise Cancelled("Stopped; the reply was discarded")
        try:
            reply = clean_text(answer["message"]["content"].strip())
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise RuntimeError("The local model did not return a usable answer. Try asking again.") from exc
        def normalized(text):
            return re.sub(r"[\W_]+", "", text.casefold())
        def is_echo(text):
            if normalized(text) == normalized(goal):
                return True
            # A wish request needs the actual message, not a rephrased directive
            # such as "Give her my best wishes."
            return bool(re.search(r"\b(?:wishes|wish|greetings)\b", goal, re.I)
                        and re.match(r"^(?:please\s+)?(?:give|send|convey|pass(?: on| along)?)\b", text, re.I)
                        and re.search(r"\b(?:wishes|greetings)\b", text, re.I))
        if is_echo(reply):
            # One retry on an echo, never reinterpret the reply as a command.
            payload = {**payload, "messages": [*messages, {"role":"assistant","content":reply},
                {"role":"user","content":"Please answer the original request with the actual requested content, not the instruction itself."}]}
            if cancelled():
                raise Cancelled("Stopped before retrying the answer")
            answer = self.planner.request(payload)
            if cancelled():
                raise Cancelled("Stopped; the reply was discarded")
            try:
                reply = clean_text(answer["message"]["content"].strip())
            except (KeyError, TypeError, ValueError, AttributeError) as exc:
                raise RuntimeError("The local model did not return a usable answer. Try again.") from exc
            if is_echo(reply):
                raise RuntimeError("The model repeated the request instead of answering. Try rephrasing.")
        return reply

    def discover_website(self, name: str, browser: str, cancelled, progress) -> Mission:
        if cancelled():
            raise Cancelled("Stopped before website lookup")
        progress("resolve","running",f"Looking up website: {name}")
        resolution=resolve_site(name,website_url,cancelled)
        if cancelled():
            raise Cancelled("Stopped before opening lookup result")
        if resolution.source=="wikidata":
            progress("resolve","success",f"Directory-listed website: {resolution.url}")
        else:
            progress("resolve","reported_done",f"No unique directory match; opening search results for {name}")
        return Mission("website",resolution.url,browser,source=resolution.source,label=resolution.label)

    def resolve_launch(self, mission: Mission, cancelled, progress) -> Mission:
        if mission.kind not in {"resolve_target","resolve_website"}:
            return mission
        name=app_name(mission.content)
        if mission.kind=="resolve_target":
            installed=self.tools.installed_app(name)
            if installed is True:
                return Mission("open_named",app=name)
            if installed is None:
                # Older macOS/PyObjC bridges may not expose the lookup method.
                # Try a named native launch, but allow browser fallback if rejected.
                return Mission("open_named",app=name,source="fallback")
        return self.discover_website(name,mission.app,cancelled,progress)

    def launch_batch(self, mission: Mission, cancelled, progress) -> dict:
        actions = mission.actions
        if not 2 <= len(actions) <= MAX_LAUNCHES or any(a.kind not in {"website", "open", "open_named", "resolve_target","resolve_website"} for a in actions):
            raise ValueError("Invalid batch of app and website launches")
        # Revalidate every entry before making any changes.
        for action in actions:
            if action.kind == "website" and (website_url(action.content) is None or action.app and action.app not in BROWSERS.values()):
                raise ValueError("Invalid website or browser in batch")
            if action.kind == "open" and action.app not in APPS:
                raise ValueError("Invalid app alias in batch")
            if action.kind == "open_named":
                app_name(action.app)
            if action.kind in {"resolve_target","resolve_website"}:
                app_name(action.content)
                if action.app and action.app not in BROWSERS.values():
                    raise ValueError("Invalid browser")
        # Resolve names before dispatch, so newly discovered sites can share a browser call.
        actions=tuple(self.resolve_launch(a,cancelled,progress) for a in actions)
        outcomes = []
        i = 0
        while i < len(actions):
            if cancelled():
                break
            action = actions[i]
            if action.kind == "website":
                group = [action]
                i += 1
                while i < len(actions) and actions[i].kind == "website" and actions[i].app == action.app:
                    group.append(actions[i])
                    i += 1
                try:
                    accepted=self.tools.open_websites(tuple(x.content for x in group), cancelled, action.app)
                    # Portable tools and older adapters may return None.
                    for j,entry in enumerate(group):
                        ok = not isinstance(accepted,list) or accepted[j]
                        outcomes.append({"target":entry.content,"status":("search results" if entry.source in {"search","site_search"} else "dispatched") if ok else "unconfirmed"})
                        progress("open","success" if ok else "failed",f"Browser launch {'requested' if ok else 'could not be confirmed'}: {entry.content}")
                except Cancelled:
                    break
                except (OSError, subprocess.SubprocessError, ValueError, RuntimeError) as exc:
                    for entry in group:
                        outcomes.append({"target":entry.content,"status":"unconfirmed"})
                        progress("open","failed",f"Browser launch could not be confirmed: {entry.content}")
                continue
            i += 1
            name = APPS[action.app][0] if action.kind == "open" else action.app
            try:
                if action.kind == "open":
                    front=self.tools.open_app(action.app, cancelled)
                else:
                    front=self.tools.open_named(action.app, cancelled)
                dispatched=bool(front.get("dispatched"))
                outcomes.append({"target":name,"status":"dispatched" if dispatched else "opened"})
                progress("open","success",f"Launch requested: {name}" if dispatched else f"Opened {name}")
            except AppLaunchRejected:
                if action.source == "fallback":
                    try:
                        resolved=self.discover_website(name,"",cancelled,progress)
                        self.tools.open_website(resolved.content,cancelled)
                        outcomes.append({"target":resolved.content,"status":"search results" if resolved.source=="search" else "dispatched"})
                        progress("open","success",f"Browser launch requested: {resolved.content}")
                    except Cancelled:
                        break
                    except (OSError,subprocess.SubprocessError,ValueError,RuntimeError):
                        outcomes.append({"target":name,"status":"unconfirmed"})
                        progress("open","failed",f"Launch could not be confirmed: {name}")
                else:
                    outcomes.append({"target":name,"status":"unconfirmed"})
                    progress("open","failed",f"Launch could not be confirmed: {name}")
            except NotForeground:
                outcomes.append({"target":name,"status":"dispatched"})
                progress("open","success",f"Launch accepted: {name}; foreground not verified")
            except Cancelled:
                break
            except (OSError, subprocess.SubprocessError, ValueError, RuntimeError):
                outcomes.append({"target":name,"status":"unconfirmed"})
                progress("open","failed",f"Launch could not be confirmed: {name}")
        success = sum(x["status"] in {"opened","dispatched","search results"} for x in outcomes)
        stopped = cancelled()
        status = "stopped" if stopped else ("reported_done" if success else "failed")
        return {"summary":f"{'Stopped: ' if stopped else ''}{success} of {len(actions)} launches accepted",
                "app":None, "status":status, "outcomes":outcomes,
                "detail":"Each destination was requested from the browser; tab/window placement and page load are controlled by the browser. Unconfirmed launches are not retried."}

    def execute(self, mission: Mission, cancelled, progress) -> dict:
        if cancelled():
            raise Cancelled("Mission cancelled")
        if mission.kind == "answer":
            progress("plan", "success", "Intent: conversation / question")
            progress("model", "running", "Preparing a local AI response")
            reply = self.answer(mission.content, mission.history, cancelled)
            progress("model", "success", "Generated a conversational reply")
            return {"summary":"Floki replied", "intent":"answer", "app":None,
                    "text":reply,"status":"completed"}
        progress("plan", "success", f"Intent: desktop task · {mission.kind}")
        if mission.kind == "web_media":
            from .web_media import MediaBrowser
            if getattr(self, "media_browser", None) is None:
                self.media_browser = MediaBrowser()
            return self.media_browser.execute(mission, cancelled, progress)
        if mission.kind == "music_control":
            from .music import execute_music
            return execute_music(self,mission,cancelled,progress)
        if mission.kind == "contact_save":
            return {"summary":self.messaging.save(mission.app,mission.content),"status":"completed","app":None}
        if mission.kind == "contact_forget":
            return {"summary":self.messaging.forget(mission.app),"status":"completed","app":None}
        if mission.kind == "contact_list":
            contacts=self.messaging.contacts()
            return {"summary":f"{len(contacts)} saved WhatsApp contacts","status":"completed","app":None,
                    "text":"\n".join(f"{name}: {number}" for name,number in contacts.items()) or "Save a WhatsApp contact with its international phone number first."}
        if mission.kind == "whatsapp_draft":
            return self.messaging.draft(self.tools,mission.app,mission.content,cancelled)
        if mission.kind == "list_apps":
            apps=self.tools.list_apps()
            return {"summary":f"{len(apps)} discoverable installed applications","text":"\n".join(apps[:300]),
                    "status":"completed","app":None,
                    "detail":"The app catalog lists discoverable installed applications, not private files. Some apps may not be registered with the OS."}
        if mission.kind == "launch_batch":
            return self.launch_batch(mission, cancelled, progress)
        mission=self.resolve_launch(mission,cancelled,progress)
        if mission.kind == "open":
            try:
                front = self.tools.open_app(mission.app, cancelled)
            except NotForeground as exc:
                progress("open", "reported_done", str(exc))
                return {"summary":str(exc),"app":None,"status":"reported_done"}
            dispatched=bool(front.get("dispatched"))
            label=front["name"]
            summary=f"Launch requested: {label}" if dispatched else f"Opened {label}"
            progress("open","success",summary)
            return {"summary":summary,"app":label,"bundle":front["bundle"],"pid":front.get("pid"),
                    "status":"reported_done" if dispatched else "completed"}
        if mission.kind == "open_named":
            try:
                front = self.tools.open_named(mission.app, cancelled)
            except AppLaunchRejected:
                if mission.source != "fallback":
                    raise
                resolved=self.discover_website(mission.app,"",cancelled,progress)
                return self.execute(resolved,cancelled,progress)
            except NotForeground as exc:
                progress("open", "reported_done", str(exc))
                return {"summary":str(exc),"app":None,"status":"reported_done"}
            dispatched=bool(front.get("dispatched"))
            summary=f"Launch requested: {front['name']}" if dispatched else f"Opened {front['name']}"
            progress("open","success",summary)
            return {"summary":summary,"app":front["name"],"bundle":front["bundle"],"pid":front.get("pid"),
                    "status":"reported_done" if dispatched else "completed"}
        if mission.kind == "website":
            self.tools.open_website(mission.content, cancelled, mission.app)
            progress("open", "reported_done", "Handed the website to the browser")
            source=mission.source
            summary=("Requested search results for "+mission.label if source=="site_search"
                     else "Opened search results for "+mission.label if source=="search"
                     else "Opened directory-listed website for "+mission.label if source=="wikidata"
                     else "Website handed to the browser")
            detail=("Search results requested only; no item purchased and page load is not verified." if source=="site_search"
                    else "No unique directory website was found. Choose the correct result rather than trusting a guessed address." if source=="search"
                    else "Public directory link; confirm the domain before signing in or entering payment details." if source=="wikidata"
                    else "The OS accepted the launch request; page load is not verified.")
            return {"summary":summary,"app":None,"url":mission.content,"status":"reported_done",
                    "detail":f"{detail} · Requested: {mission.content}"}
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
            dispatched=bool(front.get("dispatched"))
            progress("open","success","Requested opening the new draft" if dispatched else "Opened the new file in TextEdit")
            return {"summary":"Created a new draft (existing documents unchanged)",
                    "app":front["name"],"bundle":front["bundle"],"path":str(path),"text":text,
                    "status":"reported_done" if dispatched else "completed"}
        if mission.kind == "calculate":
            answer, front = self.tools.calculate(mission.content, cancelled)
            if front is None:
                progress("calculate", "success", f"Computed {answer} locally without keyboard input")
                return {"summary":f"Calculated result: {answer}", "text":answer,"app":None,
                        "status":"completed","detail":"Accessibility/keyboard access is unavailable. Calculated in NeuroOS without opening or typing into Calculator."}
            progress("calculate", "success", f"Computed {answer} and sent the expression to Calculator")
            return {"summary":f"Calculated result: {answer}", "app":front["name"], "bundle":front["bundle"], "text":answer,
                    "status":"reported_done", "detail":"Arithmetic checked independently; inspect Calculator's display."}
        raise ValueError("Unsupported mission")
