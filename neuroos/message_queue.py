"""Route user-authored sends before the generic app launcher or language model."""

from __future__ import annotations

import re

from .missions import MAX_LAUNCHES, Mission
from .multi_agent import BOUNDARY, COURTESY, opaque_literal, route_request
from .native_agent import parse_native
from .whatsapp import DELIMITER, WA, message_request, message_text, parse_command, spoken_message

APP = rf"(?:{WA}|insta(?:\s*gram)?|snap\s*chat)"
OPEN = r"(?:open(?: up)?|go to|launch|switch to|in|on|use|control)"
VERB = r"(?:send|say|dm|message|text|tell)"
PREFIX = rf"{OPEN}\s+(?P<app>{APP})\s*[,.:]?\s+(?:(?:and then|and|then)\s+)?"
REQUEST = (
    r"(?:send\s+(?:a\s+)?(?:(?:direct\s+)?(?:message|dm|text)\s+)?to|(?:dm|message|text|tell)(?:\s+to)?)"
)
TARGET = r"(?P<target>@?[\w][\w. '\-]{0,59}?)"
SOCIAL = r"(?:insta(?:\s*gram)?|snap\s*chat)"
SEND = re.compile(rf"\b{VERB}\b", re.I)
PLATFORM = re.compile(rf"\b{APP}\b", re.I)
# Keep quotation marks masked with their exact offsets, including embedded commands.
QUOTES = re.compile(r'"[^"]*"|“[^”]*”')
HELP = (
    "Give the app, one exact contact and text for each send. Example: "
    'Open Instagram and message Riya saying "Hello" then open Snapchat and message Dev saying "Hi".'
)


def _parts(goal):
    masked = QUOTES.sub(lambda m: "x" * len(m[0]), goal)
    if re.search('["“”]', masked):
        raise ValueError("Close the quotation marks around each message before sending.")
    # Also handle speech engines inserting periods between commands.
    boundary = re.compile(
        BOUNDARY.pattern.replace("send|", "send|say|dm|message|text|tell|")
        + r"|(?<=[.!?])\s+(?=(?:open|launch|switch to|send|say|dm|message|text|tell)\b)",
        re.I,
    )
    start = 0
    for match in boundary.finditer(masked):
        prefix = goal[start : match.start()].strip()
        tail = masked[match.end() :].strip()
        if not prefix:
            continue
        app_prefix = re.fullmatch(rf"{OPEN}\s+[^,;\n]+", prefix, re.I) and not re.search(
            r"\b(?:then|and)\b", prefix, re.I
        )
        if app_prefix and SEND.match(tail):
            # A fully addressed second command starts its own task.
            address = re.split(r"\s+(?:saying|that|then|and)\s+|[:,;]", tail, maxsplit=1, flags=re.I)[0]
            if not PLATFORM.search(address):
                continue
        if opaque_literal(prefix):
            break
        if (
            not SEND.search(prefix)
            and not re.search(r"[;\n]", match[0])
            and re.match(r"(?:type|write|set|select|edit|view|scroll|navigate|expand|add)\b", tail, re.I)
            and parse_native(prefix)
            and not parse_native(tail)
        ):
            continue
        # Keep navigation and its action together, e.g. Amazon and search for shirts.
        if (
            app_prefix
            and not SEND.search(prefix)
            and re.match(
                r"(?:search|find|show|buy|shop|play|create|write|type|select|view|set|add)\b", tail, re.I
            )
            and not re.search(r"[;\n]", match[0])
        ):
            continue
        # Unquoted dictation can contain "and open the door". Require a
        # clear transition, or a second independently addressed send.
        if spoken_message(prefix, APP):
            yield prefix
            start = match.end()
            continue
        if SEND.search(prefix) and not prefix.endswith(('"', "”")):
            explicit = re.match(rf"{OPEN}\s+[^,;\n]+?\s+(?:and |then )+{VERB}\b", tail, re.I) or (
                SEND.match(tail) and PLATFORM.search(tail)
            )
            if not explicit and not re.search(r"\bthen\b|[;\n]", match[0], re.I):
                if SEND.match(tail) or re.match(rf"{OPEN}\s+{APP}\b", tail, re.I):
                    raise ValueError(HELP)
                continue
        yield prefix
        start = match.end()
    yield goal[start:].strip()


def _social(part):
    """Parse the command envelope only. Never rewrite the contents of a DM."""
    if spoken := spoken_message(part, SOCIAL):
        name, target, body = spoken
        app = "instagram" if name.lower().startswith("insta") else "snapchat"
        return app, target.lstrip("@"), body
    forms = (
        rf"{PREFIX}{REQUEST}\s+{TARGET}{DELIMITER}(?P<body>.+)",
        rf"{PREFIX}send\s+{TARGET}\s+(?:a\s+)?(?:message|dm|text){DELIMITER}(?P<body>.+)",
        rf'{PREFIX}send\s+(?P<body>["“][^"”]+["”])\s+to\s+{TARGET}',
        rf"{REQUEST}\s+{TARGET}\s+(?:on|via|using)\s+(?P<app>{SOCIAL}){DELIMITER}(?P<body>.+)",
        rf"send\s+(?:a\s+)?(?P<app>{SOCIAL})\s+(?:(?:message|dm|text)\s+)?to\s+{TARGET}{DELIMITER}(?P<body>.+)",
        rf'send\s+(?P<body>["“][^"”]+["”])\s+to\s+{TARGET}\s+(?:on|via)\s+(?P<app>{SOCIAL})',
    )
    for pattern in forms:
        m = re.fullmatch(pattern, part, re.I | re.S)
        if not m or not re.fullmatch(SOCIAL, m["app"], re.I):
            continue
        app = "instagram" if m["app"].lower().startswith("insta") else "snapchat"
        return app, m["target"].lstrip("@").strip(), _body(m["body"])
    return None


def _body(body):
    body = body.strip()
    if body.startswith(('"', "“")):
        if not re.fullmatch(r'(?:"[^"]+"|“[^”]+”)[.!?]?', body, re.S):
            raise ValueError(HELP)
        body = body[1 : body.rindex('"' if body[0] == '"' else "”")]
    return message_text(body)


def route_messages(goal, messaging, social, app_actions, *, whatsapp_enabled, native_agent, auto_plan):
    """Preflight every send. Return None to retain legacy draft and compose routes."""
    goal = re.sub(COURTESY, "", goal.strip(), flags=re.I)
    masked = QUOTES.sub("", goal)
    if re.fullmatch(r"(?:list|show)(?: my)?(?: linked)? app actions[.!?]?", goal, re.I):
        return Mission("list_actions")
    records = app_actions.load()
    linked = any(
        re.search(r"(?<!\w)" + re.escape(row["app"]) + r"(?!\w)", masked, re.I)
        for row in records.values()
    )
    custom_send = re.search(rf"\b{OPEN}\s+[^,;\n]+?\s+(?:and |then )+{VERB}\b", masked, re.I)
    if (
        (not linked and not custom_send and not (PLATFORM.search(masked) and SEND.search(masked)))
        or opaque_literal(goal)
        or not re.match(
            rf"^(?:{OPEN}|{VERB}|calculate|compute|play|pause|search|find|control|use|write|create)\b",
            goal,
            re.I,
        )
    ):
        return None
    parts = list(_parts(goal))
    if (
        len(parts) == 1
        and not app_actions.resolve(parts[0], records)
        and re.search(rf"\b{WA}\b", masked, re.I)
        and not re.search(rf"\b{SOCIAL}\b", masked, re.I)
    ):
        return None
    if (
        linked
        and not custom_send
        and not (PLATFORM.search(masked) and SEND.search(masked))
        and not any(app_actions.resolve(p, records) for p in parts)
    ):
        return None
    if len(parts) > MAX_LAUNCHES:
        raise ValueError(f"Use at most {MAX_LAUNCHES} tasks in a mission")
    actions = []
    seen = set()
    linked_action = False
    for part in parts:
        if not part:
            raise ValueError(HELP)
        if shortcut := app_actions.resolve(part, records):
            if shortcut in actions:
                raise ValueError("Remove the duplicate shortcut invocation")
            actions.append(shortcut)
            linked_action = True
            continue
        if parsed := _social(part):
            app, target, body = parsed
            alias, url, title = social.resolve(app, target)
            key = (app, url, body)
            action = Mission(
                "social_send",
                body,
                app=alias,
                source=app,
                label=app.title() + " · " + alias,
                chat_binding=(url, title),
            )
        elif (direct := message_request(part)) and direct[0] in {"message", "send", "tell", "text"}:
            if not whatsapp_enabled:
                raise ValueError(
                    "Run ./venv/bin/python -m neuroos link-chat whatsapp, then restart NeuroOS. For a manual dashboard use --personal-whatsapp."
                )
            target = messaging.resolve_personal(direct[1])
            body = direct[2]
            key = ("whatsapp", target.casefold(), body)
            action = Mission(
                "personal_send", body, app=target, source="whatsapp", label="WhatsApp · " + target
            )
        else:
            if not PLATFORM.search(part) and SEND.search(QUOTES.sub("", part)):
                raise ValueError(
                    'No matching app action. Link a trusted Shortcut for that recipient with python -m neuroos link-action "App" "message Riya" "Shortcut name".'
                )
            if len(parts) == 1 and not re.match(rf"^(?:{OPEN}\s+{SOCIAL}\b|{VERB}\b)", goal, re.I):
                return None
            if SEND.search(QUOTES.sub("", part)) or parse_command(part):
                raise ValueError(HELP)
            ordinary = route_request(part, native_agent=native_agent, auto_plan=auto_plan)
            if ordinary.kind in {"answer", "agent_plan", "generate_draft"}:
                raise ValueError(
                    "Use explicit tasks alongside messages. Run open-ended AI plans separately."
                )
            actions.extend(ordinary.actions or (ordinary,))
            continue
        if key in seen:
            raise ValueError("Duplicate message to the same chat. Remove the duplicate before starting.")
        seen.add(key)
        actions.append(action)
    if not seen and not linked_action:
        return None
    if len(actions) > MAX_LAUNCHES:
        raise ValueError(f"Use at most {MAX_LAUNCHES} tasks in a mission")
    return Mission("multi_task", actions=tuple(actions))
