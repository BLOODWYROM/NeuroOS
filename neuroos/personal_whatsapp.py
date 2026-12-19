"""One exact personal WhatsApp send via the official linked-device web UI.

No private API, session extraction, bulk messaging, or guessed recipients.
The web UI can change; ambiguity always stops before Send.
"""
from __future__ import annotations
from contextlib import contextmanager
from pathlib import Path
import re
import time
from urllib.parse import urlsplit, urlencode

from .whatsapp import phone_number, message_text
from .missions import Cancelled

WEB="https://web.whatsapp.com/"
PROFILE=Path("memory/whatsapp_browser")


def explicit_send(goal):
    # An exact drafted message only becomes a send on an actual send command.
    return bool(re.match(r"^(?:(?:please|can you|could you|would you|i want you to)\s+)*(?:open whatsapp and\s+)?send\b",goal.strip(),re.I))


def _same_phone(text,number):
    # Exact number, not substring of a name, historical message or another number.
    for line in text.splitlines():
        line=line.strip()
        if re.fullmatch(r"\+[0-9 ()-]+",line) and re.sub(r"[^0-9]","",line)==number[1:]:
            return True
    return False


def _check(cancelled):
    if cancelled(): raise Cancelled("Stopped before the next WhatsApp action")


def _on_whatsapp(url):
    parts=urlsplit(url)
    return parts.scheme=="https" and parts.hostname=="web.whatsapp.com" and parts.port in (None,443) and parts.username is None and parts.password is None


@contextmanager
def browser_session(*,visible=False):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("Install the personal WhatsApp dependency: python -m pip install playwright") from exc
    if PROFILE.is_symlink():
        raise ValueError("WhatsApp profile must not be a symbolic link")
    PROFILE.mkdir(parents=True,exist_ok=True,mode=0o700)
    PROFILE.chmod(0o700)
    with sync_playwright() as playwright:
        try:
            context=playwright.chromium.launch_persistent_context(
                str(PROFILE.resolve()),channel="chrome",headless=not visible,
                accept_downloads=False,chromium_sandbox=True,viewport={"width":1440,"height":960})
        except Exception as exc:
            raise RuntimeError("Could not open the dedicated Chrome profile. Install Google Chrome and close any other NeuroOS WhatsApp session.") from exc
        try:
            page=context.new_page()
            page.set_default_timeout(3500)
            yield page
        finally:
            context.close()


def login():
    with browser_session(visible=True) as page:
        page.goto(WEB,wait_until="domcontentloaded",timeout=45_000)
        print("Link your own WhatsApp account using the QR code in this dedicated Chrome window.")
        print("Wait until your chats appear, then return to this Terminal.")
        input("Press Enter to save the local linked-device session and close the window: ")
        if not _on_whatsapp(page.url):
            raise RuntimeError("The linked page is no longer WhatsApp Web")
        print("Session closed. Start NeuroOS with --personal-whatsapp to use it.")
    return 0


def _one(locator,description):
    visible=[e for e in locator.all() if e.is_visible()]
    if len(visible)!=1:
        raise RuntimeError("Could not identify one visible "+description+"; no automatic send")
    return visible[0]


class WebChat:
    """Small adapter for public visible WhatsApp Web controls; no internal APIs."""
    def __init__(self,page):
        self.page=page
        self.header=None
        self.drawer=None
        self.header_text=""
        self.number=None

    def open(self,number,cancelled):
        _check(cancelled)
        # Open the public web client's chat UI, without putting message text in
        # the URL. Link route alone is NOT evidence of recipient identity.
        self.page.goto(WEB+"send?"+urlencode({"phone":number[1:]}),wait_until="domcontentloaded",timeout=45_000)
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            _check(cancelled)
            if not _on_whatsapp(self.page.url):
                raise RuntimeError("WhatsApp navigation left the expected website")
            if self.page.locator("#main header").count() and self.page.locator("#main footer").count():
                self.header=_one(self.page.locator("#main header"),"chat header")
                self.header_text=self.header.inner_text().strip()
                if self.header_text:
                    break
            time.sleep(.35)
        else:
            raise RuntimeError("No active chat. Run python -m neuroos whatsapp-login to link your account, then try again.")
        self.number=number
        # A numeric group title or stale header is not proof of a one-to-one
        # chat. Open Contact info and require the full number in that panel.
        _check(cancelled)
        identity_line=self.header_text.splitlines()[0].strip()
        identity_controls=[e for e in self.header.get_by_text(identity_line,exact=True).all() if e.is_visible()]
        if len(identity_controls)==1:
            identity_controls[0].click(timeout=3500)
        else:
            self.header.click(timeout=3500)
        deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            _check(cancelled)
            panels=self._contact_panels()
            if len(panels)==1:
                self.drawer=panels[0].element_handle(timeout=1500)
                if self.drawer is not None:
                    break
            time.sleep(.2)
        if self.drawer is None:
            raise RuntimeError("The exact phone number is not verified in the one-to-one Contact info panel. No message sent.")
        self.verify_recipient()

    def _contact_panels(self):
        regions=self.page.locator('[data-testid="contact-info-drawer"], [data-testid="contact-info"], [aria-label="Contact info"], [role="dialog"]')
        # The header's parent is a fallback for versions without these test
        # IDs. Never accept a region containing the chat/composer itself.
        semantic=self.page.get_by_text("Contact info",exact=True).locator("xpath=ancestor::header[1]/..")
        candidates=regions.or_(semantic)
        panels=[]
        for element in candidates.all():
            if not element.is_visible():
                continue
            details=element.inner_text()
            if ("contact info" not in [line.strip().casefold() for line in details.splitlines()]
                    or "group info" in [line.strip().casefold() for line in details.splitlines()]
                    or not _same_phone(details,self.number)
                    or element.locator("#main, footer, [contenteditable=true]").count()):
                continue
            panels.append(element)
        return panels

    def verify_recipient(self):
        if not _on_whatsapp(self.page.url):
            raise RuntimeError("The WhatsApp page changed")
        header=_one(self.page.locator("#main header"),"chat header")
        if header.inner_text().strip()!=self.header_text:
            raise RuntimeError("The active chat changed; no further input")
        if self.drawer is not None and self.drawer.is_visible():
            text=self.drawer.inner_text()
            headings=[line.strip().casefold() for line in text.splitlines()]
            if "contact info" in headings and "group info" not in headings and _same_phone(text,self.number):
                return
        raise RuntimeError("Recipient could no longer be verified")

    def composer(self):
        return _one(self.page.locator('#main footer [contenteditable="true"][role="textbox"], #main footer [contenteditable="true"][data-tab]'),"message composer")

    def body(self):
        value=self.composer().inner_text().replace("\r\n","\n")
        return "" if not value.strip() else value

    def fill(self,body):
        self.composer().fill(body,timeout=3500)

    def outgoing_count(self,body):
        # Count exact visible outgoing message text, never the incoming chat
        # history, and compare before vs after the click.
        return self.page.locator("#main .message-out").get_by_text(body,exact=True).count()

    def send_once(self,body,cancelled):
        button=_one(self.page.locator('#main footer button[aria-label="Send"], #main footer button:has([data-icon="send"]), #main footer [role="button"][aria-label="Send"]'),"Send button")
        # Resolve the exact DOM node, not a locator that could retarget after
        # the check. No Enter fallback and never repeat a send click.
        handle=button.element_handle(timeout=2000)
        if handle is None: raise RuntimeError("Send control disappeared")
        self.verify_recipient()
        if self.body()!=body:
            raise RuntimeError("The composer no longer matches the exact message")
        _check(cancelled)
        handle.click(timeout=2500)


def dispatch_chat(chat,number,body,cancelled,progress):
    _check(cancelled)
    chat.open(number,cancelled)
    chat.verify_recipient()
    original=chat.body()
    if original and original!=body:
        raise RuntimeError("An existing WhatsApp draft is present; not overwriting it")
    if not original:
        _check(cancelled)
        chat.fill(body)
    if chat.body()!=body:
        raise RuntimeError("The entered message does not exactly match the request")
    progress("message","success","Recipient and exact message verified in the linked chat")
    before=chat.outgoing_count(body)
    _check(cancelled)
    chat.verify_recipient()
    if chat.body()!=body:
        raise RuntimeError("The composer changed; no message sent")
    try:
        chat.send_once(body,cancelled)
    except Cancelled:
        raise
    except Exception as exc:
        # A click timeout can occur after physical dispatch. Never retry.
        return {"summary":"WhatsApp send outcome unknown","status":"reported_done","app":"WhatsApp Web",
                "text":f"To: {number}\n\n{body}","detail":"Inspect WhatsApp before repeating the request. No automatic retry."}
    progress("message","success","One Send click dispatched; checking the outgoing message")
    deadline=time.monotonic()+5
    while time.monotonic()<deadline and not cancelled():
        try:
            chat.verify_recipient()
            if not chat.body() and chat.outgoing_count(body)>before:
                return {"summary":"Personal WhatsApp outgoing message observed","status":"completed","app":"WhatsApp Web",
                        "text":f"To: {number}\n\n{body}","detail":"An outgoing message matching the exact text appeared in the verified chat. Delivery/read status is not checked."}
        except Exception:
            break
        time.sleep(.2)
    return {"summary":"WhatsApp Send clicked; outgoing message not confirmed","status":"reported_done","app":"WhatsApp Web",
            "text":f"To: {number}\n\n{body}","detail":"Check the chat before attempting again. No automatic retry; delivery is not confirmed."}


class PersonalSender:
    def __init__(self,session_factory=browser_session):
        self.session_factory=session_factory
        self.last_attempt=0.0

    def send(self,number,body,cancelled,progress):
        number=phone_number(number)
        body=message_text(body)
        _check(cancelled)
        if self.last_attempt and time.monotonic()-self.last_attempt<15:
            raise RuntimeError("Wait at least 15 seconds between personal WhatsApp send attempts")
        self.last_attempt=time.monotonic()
        try:
            with self.session_factory() as page:
                return dispatch_chat(WebChat(page),number,body,cancelled,progress)
        except (Cancelled,RuntimeError,ValueError):
            raise
        except Exception as exc:
            # Do not leak page text or private session details into logs.
            raise RuntimeError("WhatsApp Web controls could not be verified; inspect the chat before repeating.") from None
