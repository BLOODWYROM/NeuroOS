"""User-linked macOS Shortcuts, reachable only from an explicit app command."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

from .missions import Cancelled, Mission, app_name, natural_app_name
from .whatsapp import message_text

CLI = "/usr/bin/shortcuts"
UUID = r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}"
COMMAND = re.compile(
    r"^(?:open(?: up)?|launch|go to|switch to|use|in|control)\s+(.+?)(?:\s*[:,]\s*|\s+(?:and then|then|and|to)\s+)(.+)$",
    re.I | re.S,
)


def _installed():
    if sys.platform != "darwin":
        raise ValueError("App shortcuts require a Mac")
    result = subprocess.run(
        [CLI, "list", "--show-identifiers"], capture_output=True, text=True, timeout=15
    )
    if result.returncode:
        raise RuntimeError("Cannot list macOS Shortcuts. Open Shortcuts and check access.")
    pairs = []
    for line in result.stdout.splitlines():
        match = re.fullmatch(rf"(.+?)\s+\(({UUID})\)", line.strip())
        if match:
            pairs.append(match.groups())
    return pairs


def _key(app, phrase):
    return app.casefold() + " / " + phrase.casefold()


class AppActions:
    def __init__(self, path=Path("memory/app_actions.json")):
        self.path = path

    def load(self):
        if self.path.is_symlink():
            raise ValueError("App actions cannot be a symbolic link")
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def link(self, app, phrase, shortcut=None):
        app = app_name(natural_app_name(app))
        phrase = phrase.strip()
        if not re.fullmatch(r"[\w][\w .@'-]{0,80}", phrase) or re.search(
            r"\b(?:and|then|saying)\b", phrase, re.I
        ):
            raise ValueError("Choose one action phrase, for example: message Riya")
        records = self.load()
        key = _key(app, phrase)
        if shortcut is None:
            if not records.pop(key, None):
                raise ValueError("No such linked action")
        else:
            if key in records:
                raise ValueError("Unlink the existing action first")
            matches = [uid for name, uid in _installed() if name == shortcut]
            if len(matches) != 1:
                raise ValueError("Use the exact name of one existing macOS Shortcut")
            records[key] = dict(app=app, phrase=phrase, shortcut=shortcut, uid=matches[0])
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".actions-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(records, stream, ensure_ascii=False)
            os.replace(tmp, self.path)
        finally:
            Path(tmp).unlink(missing_ok=True)

    def resolve(self, part, records):
        m = COMMAND.fullmatch(part)
        if not m or not records:
            return None
        app = natural_app_name(m[1])
        phrase, sep, text = re.fullmatch(
            r"^(.+?)(?:(\s+saying\s+|:\s*)(.*))?$", m[2], re.I | re.S
        ).groups()
        # Normalize only the action. A shortcut for messaging has its recipient
        # fixed by the user in Shortcuts, never provided by the model.
        phrase = re.sub(r"^send (?:a )?(?:message|text) to ", "message ", phrase, flags=re.I)
        record = records.get(_key(app, phrase.strip()))
        if not record:
            return None
        if not re.fullmatch(UUID, record["uid"]):
            raise ValueError("Invalid linked shortcut identifier")
        if sep:
            text = message_text(text)
            if text.startswith(('"', "“")):
                if not re.fullmatch(r'(?:"[^"]+"|“[^”]+”)', text, re.S):
                    raise ValueError("Quote just the input to the shortcut")
                text = message_text(text[1:-1])
        elif re.match(r"^(?:send|message|text|tell|dm)\b", phrase, re.I):
            raise ValueError('Specify the exact message after "saying"')
        return Mission(
            "app_shortcut", text or "", app=record["app"], source=record["uid"], label=record["phrase"]
        )

    def run(self, mission, cancelled, progress):
        key = _key(mission.app, mission.label)
        record = self.load().get(key)
        if (
            not re.fullmatch(UUID, mission.source)
            or not record
            or record["uid"] != mission.source
            or (record["shortcut"], mission.source) not in _installed()
        ):
            raise ValueError("The linked shortcut changed. Check your app actions.")
        if cancelled():
            raise Cancelled("Stopped before running the shortcut")
        argv = [CLI, "run", mission.source]
        if mission.content:
            argv += ["--input-path", "-"]
        progress("tool", "running", f"{mission.app} · {mission.label}")
        # No shell, interpolation or commands from the model. Input is UTF-8
        # data. Discard output, which may contain private app information.
        try:
            result = subprocess.run(
                argv,
                input=mission.content.encode(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=90,
            )
        except subprocess.TimeoutExpired:
            raise RuntimeError("Shortcut timed out. Check the app before retrying.") from None
        if result.returncode:
            raise RuntimeError("Shortcut returned an error. Check the app before repeating.")
        return {
            "app": mission.app,
            "summary": f"{mission.app} · {mission.label} shortcut ran",
            "status": "reported_done",
            "detail": "Shortcuts exited successfully. Inspect the app to verify the result.",
        }
