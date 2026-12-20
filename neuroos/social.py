"""Opt-in local shortcuts to existing Instagram and Snapchat Web chats.

Enrollment pins a conversation route and its visible title. Never search a
contact list, guess a recipient, read credentials or retry a send.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.parse import urlsplit

from .missions import Cancelled
from .personal_whatsapp import browser_session
from .whatsapp import contact_name, message_text

HOME = {"instagram": "https://www.instagram.com/direct/inbox/", "snapchat": "https://web.snapchat.com/"}
EDITOR = (
    '[contenteditable="true"][role="textbox"], [contenteditable="true"][data-lexical-editor], '
    '[contenteditable="true"][aria-label*="chat" i], [contenteditable="true"][aria-label*="message" i], '
    'textarea[placeholder*="message" i], textarea[placeholder*="chat" i], '
    '[contenteditable="true"][data-placeholder*="chat" i]'
)


def thread_url(app, url):
    parts = urlsplit(url)
    if parts.scheme == "https" and not parts.query and not parts.fragment:
        if (
            app == "instagram"
            and parts.netloc == "www.instagram.com"
            and re.fullmatch(r"/direct/t/[0-9]+/?", parts.path)
        ):
            return url
        if app == "snapchat" and parts.netloc in {
            "web.snapchat.com",
            "www.snapchat.com",
            "snapchat.com",
        }:
            root = r"/(?:web/)?" if parts.netloc == "web.snapchat.com" else r"/web/"
            if re.fullmatch(root + r"(?:(?:chat|conversation)/)?[a-zA-Z0-9_-]{12,128}/?", parts.path):
                return url
    raise ValueError(
        "Open a single existing DM with its own stable conversation URL. Inbox and profile links cannot be used."
    )


def _check(cancelled):
    if cancelled():
        raise Cancelled("Stopped before the next chat action")


def _editor(page, url, title, cancelled, timeout=20):
    deadline = time.monotonic() + timeout
    while True:
        _check(cancelled)
        if page.url.rstrip("/") == url.rstrip("/"):
            matches = [e for e in page.locator(EDITOR).all() if e.is_visible() and e.is_editable()]
            if len(matches) == 1:
                handle = matches[0].element_handle(timeout=1200)
                if handle and _verified(page, handle, url, title):
                    return handle
        if time.monotonic() >= deadline:
            raise RuntimeError(
                "Chat URL, title or single message box could not be verified. Check login, close overlays and link this chat again."
            )
        time.sleep(0.2)


def _verified(page, editor, url, title):
    if page.url.rstrip("/") != url.rstrip("/") or not editor.is_visible() or not editor.is_editable():
        return False
    # Require the exact visible title above this editor in the conversation
    # column. A matching friend in the sidebar or in history isn't evidence.
    return editor.evaluate(
        """(box, title) => {
      const b = box.getBoundingClientRect();
      if (!box.isConnected || box.closest('[role=dialog]') ||
          /search|comment/i.test([box.ariaLabel, box.placeholder, box.dataset.placeholder].join(' '))) return false;
      const labels = document.querySelectorAll('header *, header, h1,h2,h3,[role=heading], [role=banner] *, a[href], [role=button] span, [role=button], [data-testid*=title i]');
      return Array.from(labels).some(el => {
        const r=el.getBoundingClientRect();
        if (!r.width || !r.height || r.top < 0 || r.bottom > Math.min(180,b.top)
            || r.right < b.left-40 || r.left > b.right || el.closest('aside,nav,[role=navigation],[role=log],[role=listitem],[role=row]')) return false;
        if (el.innerText?.trim() !== title || getComputedStyle(el).visibility!=='visible') return false;
        const top=document.elementFromPoint(r.left+r.width/2,r.top+r.height/2);
        return top && (el.contains(top) || top.contains(el));
      });
    }""",
        title,
    )


def _value(editor):
    return editor.evaluate("el => el.value ?? el.innerText").replace("\r\n", "\n")


def _evidence(page, body):
    # Only explicit sender markers count. Some UIs expose no such marker.
    return page.locator(
        '[data-is-outgoing="true"], [data-message-direction="outgoing"], '
        '[aria-label^="You sent" i], [aria-label^="Sent by you" i]'
    ).evaluate_all(
        """(nodes, body) => nodes.filter(el => el.getClientRects().length &&
          [el,...el.querySelectorAll('span,div,p')].some(n => n.innerText?.trim() === body)).length""",
        body,
    )


def dispatch(page, app, url, title, body, cancelled, progress):
    thread_url(app, url)
    body = message_text(body)
    name = app.title()
    _check(cancelled)
    page.goto(url, wait_until="domcontentloaded", timeout=35000)
    editor = _editor(page, url, title, cancelled)
    if _value(editor) not in ("", "\n"):
        raise RuntimeError("Existing draft in this chat. Clear it first.")
    before = _evidence(page, body)
    _check(cancelled)
    if not _verified(page, editor, url, title):
        raise RuntimeError("Chat changed before typing.")
    editor.fill(body, timeout=3000)
    progress("message", "running", f"{name} · checking the recipient and exact text")
    # Use a single pinned element, never a global key event or a second click.
    if not _verified(page, editor, url, title) or _value(editor) != body:
        raise RuntimeError("Chat or message changed. Inspect the draft before trying again.")
    _check(cancelled)
    unknown = {
        "app": name,
        "status": "reported_done",
        "summary": name + " send unconfirmed",
        "detail": "Check this chat before repeating. No automatic retry. Delivery is unknown.",
    }
    try:
        editor.press("Enter", timeout=2500)
        deadline = time.monotonic() + 4
        while not cancelled() and time.monotonic() < deadline:
            if not _verified(page, editor, url, title):
                break
            if _value(editor) in ("", "\n") and _evidence(page, body) > before:
                return {
                    "app": name,
                    "status": "completed",
                    "summary": name + " outgoing message observed",
                    "detail": "Outgoing text appeared in the linked chat. Delivery and read status are unknown.",
                }
            time.sleep(0.2)
    except Exception:
        return unknown
    return unknown


class SocialSender:
    def __init__(self, root=Path("memory"), session=browser_session):
        self.root = Path(root)
        self.session = session
        self.path = self.root / "linked_chats.json"

    def _load(self):
        if self.path.is_symlink():
            raise ValueError("Chat settings cannot be a symbolic link")
        return json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {}

    def _save(self, data):
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.root, prefix=".chats-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(data, stream, ensure_ascii=False)
            os.replace(tmp, self.path)
        finally:
            Path(tmp).unlink(missing_ok=True)

    def _browser(self, app):
        if app not in HOME:
            raise ValueError("Use instagram or snapchat")
        return self.session(visible=True, profile=self.root / (app + "_browser"))

    def resolve(self, app, alias):
        key = contact_name(alias).casefold()
        record = self._load().get(app, {}).get(key)
        if not record:
            raise ValueError(
                f'No linked {app.title()} chat for {alias}. Run python -m neuroos link-chat {app} "{alias}"'
            )
        thread_url(app, record["url"])
        return record["alias"], record["url"], record["title"]

    def link(self, app, alias, *, remove=False):
        alias = contact_name(alias)
        if alias.casefold() in {
            "someone",
            "everyone",
            "anyone",
            "him",
            "her",
            "them",
            "all",
            "somebody",
        }:
            raise ValueError("Choose a specific name for this chat")
        data = self._load()
        chats = data.setdefault(app, {})
        if remove:
            if not chats.pop(alias.casefold(), None):
                raise ValueError("No matching linked chat")
            self._save(data)
            print("Removed this shortcut. The Chrome account stays signed in.")
            return
        if alias.casefold() in chats:
            raise ValueError("Alias already linked. Use unlink-chat first to change it.")
        with self._browser(app) as page:
            page.goto(HOME[app], wait_until="domcontentloaded", timeout=45000)
            print(
                "Sign into your own account in the dedicated Chrome window. Open the intended one-to-one chat in that same tab."
            )
            print(
                "Check the account and recipient. Linking enables automatic sends to this chat when you use this alias."
            )
            title = input(f"Type the exact visible chat heading (Enter for {alias}): ").strip() or alias
            url = thread_url(app, page.url)
            if any(c["url"].rstrip("/") == url.rstrip("/") for c in chats.values()):
                raise ValueError("This chat already has a shortcut")
            _editor(page, url, title, lambda: False, timeout=3)
            # A chat that only works via ephemeral UI state is not linkable.
            page.goto(url, wait_until="domcontentloaded", timeout=35000)
            _editor(page, url, title, lambda: False)
            if (
                input(
                    f"After reload, confirm {app.title()} shows the right chat for {alias}. Type yes to link: "
                )
                .strip()
                .lower()
                != "yes"
            ):
                raise ValueError("Link cancelled")
            _editor(page, url, title, lambda: False, timeout=1)
        chats[alias.casefold()] = dict(alias=alias, title=title, url=url)
        self._save(data)
        print(f"Linked {app.title()} chat for {alias}. No message sent.")

    def send(self, app, alias, body, cancelled, progress, *, binding):
        record = self._load().get(app, {}).get(alias.casefold())
        if not record or (record["url"], record["title"]) != binding:
            raise ValueError("Chat binding changed. No send attempted.")
        _check(cancelled)
        try:
            with self._browser(app) as page:
                return dispatch(page, app, record["url"], record["title"], body, cancelled, progress)
        except (RuntimeError, ValueError, Cancelled):
            raise
        except Exception:
            raise RuntimeError(
                f"Check the {app.title()} chat and login before repeating. No automatic retry."
            ) from None
