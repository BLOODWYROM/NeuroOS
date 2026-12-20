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

from .whatsapp import phone_number, message_text, contact_name, message_request
from .missions import Cancelled

WEB="https://web.whatsapp.com/"
PROFILE=Path("memory/whatsapp_browser")


def explicit_send(goal):
    direct=message_request(goal)
    return bool(direct and direct[0] in {"send","message","text","tell"})


def _phone_lines(text):
    numbers=set()
    for line in text.splitlines():
        line=line.strip()
        if re.fullmatch(r"\+[0-9 ()-]+",line):
            try:
                numbers.add(phone_number("+"+re.sub(r"[^0-9]","",line)))
            except ValueError:
                pass
    return numbers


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
def browser_session(*,visible=False,profile=PROFILE):
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("Install the chat dependency: python -m pip install playwright") from exc
    if profile.is_symlink():
        raise ValueError("WhatsApp profile must not be a symbolic link")
    profile.mkdir(parents=True,exist_ok=True,mode=0o700)
    profile.chmod(0o700)
    with sync_playwright() as playwright:
        try:
            context=playwright.chromium.launch_persistent_context(
                str(profile.resolve()),channel="chrome",headless=not visible,
                accept_downloads=False,chromium_sandbox=True,viewport={"width":1440,"height":960})
        except Exception as exc:
            error=BeforeSendError if profile==PROFILE else RuntimeError
            raise error("Could not open the dedicated Chrome profile. Install Google Chrome and close any other NeuroOS session for this app.") from exc
        try:
            restored=[p for p in context.pages if _on_whatsapp(p.url)] if profile==PROFILE else []
            if len(restored)>1:
                raise BeforeSendError("Multiple WhatsApp tabs in the dedicated profile. Close extra tabs before retrying.")
            page=restored[0] if restored else context.new_page()
            if visible and restored:
                page.bring_to_front()
            page.set_default_timeout(3500)
            yield page
        finally:
            context.close()


class BeforeSendError(RuntimeError):
    """An issue detected before a WhatsApp Send click was attempted."""


CHAT_LIST = '#side, #pane-side, [aria-label="Chat list" i], [data-testid="chat-list"]'
LOGIN_CODE = ('[data-testid="qrcode"], [data-testid="qr-code"], '
              'canvas[aria-label*="scan" i], canvas[aria-label*="qr code" i], [data-ref] canvas')
SEARCH_FIELDS = ':is(input[type="text"], input:not([type]), input[type="search"], [contenteditable="true"], [contenteditable="plaintext-only"])'
SEARCH_LABELS = (':is([aria-label*="search" i], [aria-placeholder*="search" i], '
                 '[placeholder*="search" i], [title*="search" i], [role="searchbox"], [type="search"])')
# Pin the actual visible field. A changing layout must never redirect fill()
# to a composer, contact editor, or search inside an open conversation.
SEARCH_AREA = ':is(#side, [data-testid="chat-list-search"], [aria-label="Chats" i], [data-testid="chat-list-header"])'
EXCLUDED = ':not(#main *, main *, footer *, [role="dialog"] *, #pane-side *, [role="row"] *)'
CHAT_SPECIFIC = ':is([aria-label*="search chats" i], [placeholder*="search chats" i], [aria-label*="search or start" i], [placeholder*="search or start" i], [aria-label*="search input textbox" i])'
SEARCH_CONTROL = (f'{SEARCH_AREA} {SEARCH_FIELDS}{EXCLUDED}, '
                  f'{SEARCH_FIELDS}{CHAT_SPECIFIC}{EXCLUDED}, '
                  f':is(div,section):has(> #pane-side) {SEARCH_FIELDS}{SEARCH_LABELS}{EXCLUDED}')
SEARCH_BUTTON = (f'{SEARCH_AREA} :is(button,[role="button"])'
                 ':is([aria-label="Search" i],[aria-label="Search chats" i],[title="Search" i])' + EXCLUDED)


def _visible(page, selector):
    return page.locator(f":is({selector}):visible").count() > 0


def _check_session(page):
    if not _on_whatsapp(page.url):
        raise BeforeSendError("WhatsApp navigation left the expected website.")
    if not _visible(page, CHAT_LIST) and _visible(page, LOGIN_CODE):
        raise BeforeSendError("WhatsApp Web shows a login code. Run ./venv/bin/python -m neuroos link-chat whatsapp and finish linking.")


def _search_fields(page):
    labelled, legacy = [], []
    for field in page.locator(SEARCH_CONTROL).element_handles():
        if not field.is_visible() or not field.is_editable():
            continue
        kind = field.evaluate("""(el, labels) => {
            const label = ['aria-label','title','placeholder','aria-placeholder']
                .map(k => el.getAttribute(k) || '').join(' ').trim().toLowerCase();
            if (/search (messages|in (this )?chat)|message composer|type a message/.test(label)) return '';
            if (el.matches(labels)) return 'labelled';
            if (!label && el.closest('#side') && el.isContentEditable
                && el.matches('[role="textbox"], [data-tab="3"]')) return 'legacy';
            return '';
        }""", SEARCH_LABELS)
        if kind == "labelled":
            labelled.append(field)
        elif kind == "legacy":
            legacy.append(field)
    return labelled or legacy


def _wait_for_search(page, cancelled, timeout=40):
    deadline = time.monotonic() + timeout
    expanded = False
    while True:
        _check(cancelled)
        _check_session(page)
        boxes = _search_fields(page)
        if len(boxes) == 1:
            return boxes[0]
        if not boxes and not expanded:
            buttons = [e for e in page.locator(SEARCH_BUTTON).element_handles()
                       if e.is_visible() and e.is_enabled()]
            if len(buttons) == 1:
                _check(cancelled)
                _check_session(page)
                buttons[0].click(timeout=2000)
                expanded = True
                continue
        if time.monotonic() >= deadline:
            break
        time.sleep(.35)
    if len(boxes) > 1:
        raise BeforeSendError("Multiple chat search controls were visible. Close extra search panels and run ./venv/bin/python -m neuroos whatsapp-check.")
    if _visible(page, CHAT_LIST):
        raise BeforeSendError("The WhatsApp chat list loaded, but its search field was unavailable. "
                              "In NeuroOS, use Save WhatsApp contact Name: +CountryCodeNumber to skip name search.")
    raise BeforeSendError("WhatsApp Web did not finish loading its chat list. Run ./venv/bin/python -m neuroos whatsapp-check and inspect the dedicated Chrome window.")


def check_connection(target=None):
    """Inspect the dedicated profile and optionally one chat. Never touch its composer."""
    from .whatsapp import WhatsApp
    resolved = WhatsApp().resolve_personal(target) if target else None
    try:
        with browser_session(visible=True) as page:
            if resolved:
                chat = WebChat(page)
                chat.open(resolved, lambda: False)
                chat.verify_recipient()
                print("One-to-one chat verified. Number ends in " + chat.number[-4:] + ". No message sent.")
            else:
                page.goto(WEB, wait_until="domcontentloaded", timeout=45_000)
                _wait_for_search(page, lambda: False)
                print("WhatsApp Web chat search is available. No message sent.")
    except (ValueError, RuntimeError):
        raise
    except Exception:
        raise RuntimeError("WhatsApp Web did not complete the connection check. No message sent.") from None
    return 0



def login():
    with browser_session(visible=True) as page:
        page.goto(WEB,wait_until="domcontentloaded",timeout=45_000)
        print("Link your own WhatsApp account using the QR code in this dedicated Chrome window.")
        print("Wait until your chats appear, then return to this Terminal.")
        input("Press Enter to save the local linked-device session and close the window: ")
        if not _on_whatsapp(page.url) or not _visible(page, CHAT_LIST):
            raise RuntimeError("WhatsApp chat list was not detected. Complete the QR link and wait for chats before pressing Enter.")
        print('Chat list detected. Check a contact without sending with ./venv/bin/python -m neuroos whatsapp-check "Contact Name".')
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
        self.header_handle=None
        self.number=None

    def _wait_chat(self,cancelled):
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            _check(cancelled)
            _check_session(self.page)
            if self.page.locator("#main header").count() and self.page.locator("#main footer").count():
                self.header=_one(self.page.locator("#main header"),"chat header")
                self.header_text=self.header.inner_text().strip()
                if self.header_text:
                    self.header_handle=self.header.element_handle(timeout=1500)
                    if self.header_handle is not None:
                        return
            time.sleep(.35)
        raise RuntimeError("No active chat opened. Verify the number and run ./venv/bin/python -m neuroos whatsapp-check.")

    def _search_name(self,name,cancelled):
        self.page.goto(WEB,wait_until="domcontentloaded",timeout=45_000)
        search=_wait_for_search(self.page,cancelled)
        _check(cancelled)
        _check_session(self.page)
        search.fill(name,timeout=3500)
        # Official visible chat/contact search. Match a displayed contact-title
        # attribute exactly, not text from a message preview or partial name.
        # Never select a matching group: Contact info must prove a one-to-one
        # identity and one unique phone number before dispatch.
        deadline=time.monotonic()+10
        prior=None
        stable_since=None
        while time.monotonic()<deadline:
            _check(cancelled)
            if not _on_whatsapp(self.page.url):
                raise RuntimeError("WhatsApp navigation left the expected website")
            titles=self.page.locator(f':is({CHAT_LIST}) [title]')
            matches=[e for e in titles.all() if e.is_visible() and (e.get_attribute("title") or "").strip().casefold()==name.casefold() and e.inner_text().strip().casefold()==name.casefold()]
            if len(matches)>1:
                raise RuntimeError("More than one exact WhatsApp name matches. Supply the full international phone number.")
            if len(matches)==1:
                match=matches[0]
                handle=match.element_handle(timeout=1500)
                if handle is None:
                    prior=None
                    continue
                # Re-observe across the search update/debounce. Pin the
                # actual visible element and recheck its text before clicking.
                if prior is None:
                    prior=handle
                    stable_since=time.monotonic()
                elif time.monotonic()-stable_since>=1.0:
                    if handle.evaluate("(el, prior) => el === prior",prior) and prior.evaluate("(el) => el.isConnected") and (prior.get_attribute("title") or "").strip().casefold()==name.casefold() and prior.inner_text().strip().casefold()==name.casefold():
                        _check(cancelled)
                        prior.click(timeout=2500)
                        return
                    prior=None
            else:
                prior=None
            time.sleep(.25)
        raise RuntimeError("No unique exact WhatsApp contact name found. Use the full international phone number or save a NeuroOS contact alias.")

    def open(self,target,cancelled):
        _check(cancelled)
        self.number=None
        self.drawer=None
        if target.startswith("+"):
            self.number=phone_number(target)
            self.page.goto(WEB+"send?"+urlencode({"phone":self.number[1:]}),wait_until="domcontentloaded",timeout=45_000)
            expected_name=None
        else:
            expected_name=contact_name(target)
            self._search_name(expected_name,cancelled)
        self._wait_chat(cancelled)
        identity_line=self.header_text.splitlines()[0].strip()
        if expected_name and identity_line.casefold()!=expected_name.casefold():
            raise RuntimeError("The opened chat name differs from the requested contact. No message sent.")
        _check(cancelled)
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
                    if self.number is None:
                        numbers=_phone_lines(self.drawer.inner_text())
                        if len(numbers)!=1:
                            raise RuntimeError("Contact info did not expose exactly one phone number. No message sent.")
                        self.number=next(iter(numbers))
                    break
            time.sleep(.2)
        if self.drawer is None:
            raise RuntimeError("The exact phone number is not verified in the one-to-one Contact info panel. No message sent. Try a full international number.")
        # The contact drawer may legitimately cause the header to re-render.
        # Re-pin only here, after the number and same identity are established.
        header=_one(self.page.locator("#main header"),"chat header")
        lines=header.inner_text().strip().splitlines()
        if not lines or lines[0].strip()!=identity_line:
            raise RuntimeError("The chat changed while opening Contact info")
        self.header_handle=header.element_handle(timeout=1500)
        self.verify_recipient()

    def _contact_panels(self):
        regions=self.page.locator('[data-testid="contact-info-drawer"], [data-testid="contact-info"], [aria-label="Contact info"], [role="dialog"]')
        semantic=self.page.get_by_text("Contact info",exact=True).locator("xpath=ancestor::header[1]/..")
        candidates=regions.or_(semantic)
        panels=[]
        for element in candidates.all():
            if not element.is_visible():
                continue
            details=element.inner_text()
            headings=[line.strip().casefold() for line in details.splitlines()]
            if ("contact info" not in headings or "group info" in headings
                    or (not _same_phone(details,self.number) if self.number else len(_phone_lines(details))!=1)
                    or element.locator("#main, footer, [contenteditable=true]").count()):
                continue
            panels.append(element)
        return panels

    def verify_recipient(self):
        if not _on_whatsapp(self.page.url):
            raise RuntimeError("The WhatsApp page changed")
        header=_one(self.page.locator("#main header"),"chat header")
        current=header.element_handle(timeout=1500)
        if (current is None or self.header_handle is None
                or not current.evaluate("(el, prior) => el === prior",self.header_handle)
                or not header.inner_text().strip()
                or header.inner_text().strip().splitlines()[0].strip()!=self.header_text.splitlines()[0].strip()):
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
    try:
        _check(cancelled)
        chat.open(number,cancelled)
        number=phone_number(chat.number)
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
    except (Cancelled, BeforeSendError):
        raise
    except (RuntimeError, ValueError) as exc:
        raise BeforeSendError(str(exc)) from exc
    except Exception:
        raise BeforeSendError("WhatsApp Web did not finish preparing the chat. Run ./venv/bin/python -m neuroos whatsapp-check.") from None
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
    def __init__(self,session_factory=None):
        self.session_factory=session_factory or (lambda: browser_session(visible=True))
        self.last_attempt=0.0

    def send(self,number,body,cancelled,progress):
        number=phone_number(number) if number.startswith("+") else contact_name(number)
        body=message_text(body)
        _check(cancelled)
        if self.last_attempt and time.monotonic()-self.last_attempt<15:
            progress("message","running","Waiting for the 15-second WhatsApp send interval")
            while time.monotonic()-self.last_attempt<15:
                _check(cancelled)
                time.sleep(.2)
        self.last_attempt=time.monotonic()
        try:
            with self.session_factory() as page:
                return dispatch_chat(WebChat(page),number,body,cancelled,progress)
        except (Cancelled,RuntimeError,ValueError):
            raise
        except Exception as exc:
            # Do not leak page text or private session details into logs.
            raise RuntimeError("WhatsApp Web controls could not be verified; inspect the chat before repeating.") from None
