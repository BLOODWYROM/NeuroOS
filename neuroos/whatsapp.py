"""Explicit local WhatsApp contacts, personal drafts, and optional Business sends."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import tempfile
import urllib.error
import urllib.request
from urllib.parse import quote


def phone_number(value):
    # No country inference and no group/contact search based on arbitrary names.
    if not isinstance(value, str) or not re.fullmatch(r"\+[1-9][0-9]{7,14}", value.strip()):
        raise ValueError("Use a full international phone number, starting with + and country code (digits only)")
    return value.strip()


def contact_name(value):
    if not isinstance(value, str) or not re.fullmatch(r"[\w][\w .'-]{0,59}", value.strip()) or value.startswith("_"):
        raise ValueError("Use a single contact name")
    return value.strip()


def message_text(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 1000 or any(
            not c.isprintable() and c not in "\n\r\t" for c in value):
        raise ValueError("Enter one message of 1–1000 characters")
    return value.strip()


def _mentioned(value, goal):
    return bool(re.search(r"(?<!\w)"+re.escape(value)+r"(?!\w)",goal,re.I))


WA=r"(?:whats\s*app|what[’']s app)"
COURTESY=r"^(?:(?:hey neuro\s*os|hey neuro|neuro\s*os)[, ]+)?(?:(?:please|can you|could you|would you|i want you to|i would like you to|i[’']d like you to)\s+)*"
OPEN_WA=rf"(?:(?:open(?: up)?|launch|go to|switch to)\s+{WA}\s*(?:,\s*|\s+)(?:(?:and then|and|then)\s+)?|(?:in|on)\s+{WA}\s*[, :]+)"
DELIMITER=r'\s*(?::\s*|,\s*|\b(?:saying that|saying|that says|that|with the (?:message|text)|with the words)(?:\s+|\s*[:,]\s*)|(?<=\s)(?=[“"]))'


def _strip_courtesy(goal):
    return re.sub(COURTESY,"",goal.strip(),flags=re.I)


def _body(text):
    text=text.strip()
    if len(text)>=2 and (text[0],text[-1]) in {('"','"'),('“','”')}:
        text=text[1:-1]
    return message_text(text)


def _recipient(target):
    target=target.strip()
    if len(target)>=2 and (target[0],target[-1]) in {('"','"'),('“','”')}:
        target=target[1:-1].strip()
    # Accept spacing/hyphens from speech transcription only for an explicitly
    # international number. Never guess a country or complete a partial number.
    if target.startswith("+") and re.fullmatch(r"\+[0-9 ()-]+",target):
        return phone_number("+"+re.sub(r"[^0-9]","",target))
    return contact_name(target)


# A spoken greeting is literal text. Longer message-first requests use quotes
# so a second "to" or an app name in the text cannot change the recipient.
GREETING = (
    r"(?:hi(?: there)?|hello(?: there)?|hey(?: there)?|good (?:morning|afternoon|evening|night)"
    r"|thanks|thank you|congrats|congratulations|happy birthday|happy new year|bye|goodbye)"
    r"(?:[!,.])?"
)
SPOKEN_BODY = rf'(?:{GREETING}|"[^"]+"|“[^”]+”)'


def spoken_message(goal, platform):
    """Parse a direct, app-addressed greeting or quoted message before chat."""
    goal = _strip_courtesy(goal)
    prefix = re.match(
        rf"^(?:open(?: up)?|launch|go to|switch to|in|on|use)\s+"
        rf"(?P<app>{platform})\b[\s,:.]+(?:(?:and then|then|and|to)\s+)?", goal, re.I)
    if prefix:
        app, rest = prefix["app"], goal[prefix.end():]
    else:
        suffix = re.search(
            rf"\s+(?:on|via|using|through|over|in)\s+(?P<app>{platform})(?:,?\s+please)?[.!?]*$",
            goal, re.I)
        if not suffix:
            return None
        app, rest = suffix["app"], goal[:suffix.start()]
    rest = rest.strip().rstrip(".!?")
    match = re.fullmatch(rf"(?:say|send)\s+(?P<body>{SPOKEN_BODY})\s+to\s+(?P<target>.+)",rest,re.I)
    if not match:
        # A pre-existing "saying" or "that" delimiter takes priority over
        # a trailing greeting, e.g. "tell Pat that I said hi".
        if re.search(r'\b(?:saying|that|says)\b|[:,]',rest,re.I):
            return None
        match = re.fullmatch(rf"(?:message|text|tell|dm|send)\s+(?P<target>.+?)\s+(?P<body>{GREETING})",rest,re.I)
    if not match:
        return None
    target = match["target"].strip()
    if re.search(r"\b(?:and|or|then|to|via|using|through|saying|that|except|without|instead|but|don't|not)\b",target,re.I):
        raise ValueError("Specify one exact chat name and one message per command.")
    return app, target, _body(match["body"])


def message_request(goal):
    """Return (verb, exact target, exact body), only for explicit WhatsApp commands.

    The model is never responsible for choosing a recipient or for deciding if
    ordinary dictation is a send. Accept explicit greetings, quoted text
    and clearly delimited dictation.
    """
    goal=_strip_courtesy(goal)
    if spoken := spoken_message(goal, WA):
        _, target, body = spoken
        return "send", _recipient(target), body
    app_prefix=re.match(OPEN_WA,goal,re.I)
    rest=goal[app_prefix.end():].strip() if app_prefix else goal
    # A request must name WhatsApp outside its message body.
    # Prefix form: 'Open WhatsApp, send a message to Riya saying ...'
    patterns=[]
    # Explicit quotation avoids guessing where a message-first command ends.
    first=r'(?P<verb>send)\s+(?P<body>["“][^"”]+["”])\s+to\s+(?P<target>.+?)'
    message_first=first+(rf"(?:\s+(?:on|via)\s+{WA})?" if app_prefix else rf"\s+(?:on|via)\s+{WA}")
    if match:=re.fullmatch(message_first,rest,re.I|re.S):
        return match["verb"].casefold(),_recipient(match["target"]),_body(match["body"])
    if app_prefix:
        patterns.extend((
            rf"(?P<verb>send|write|draft|type)\s+(?:a\s+)?(?:(?:{WA}\s+)?(?:message|text)\s+)?to\s+(?P<target>.+?)(?:\s+(?:on|via|using)\s+{WA})?{DELIMITER}(?P<body>.+)",
            rf"(?P<verb>send|write|draft|type)\s+(?P<target>.+?)\s+(?:a\s+)?(?:message|text){DELIMITER}(?P<body>.+)",
            rf"(?P<verb>message|text|tell)\s+(?P<target>.+?){DELIMITER}(?P<body>.+)",
        ))
    patterns.extend((
        rf"(?P<verb>send|write|draft|type)\s+(?:a\s+)?{WA}\s+(?:(?:message|text)\s+)?to\s+(?P<target>.+?){DELIMITER}(?P<body>.+)",
        rf"(?P<verb>send|write|draft|type)\s+(?:a\s+)?(?:message|text)\s+(?:on|via)\s+{WA}\s+to\s+(?P<target>.+?){DELIMITER}(?P<body>.+)",
        rf"(?P<verb>send|write|draft|type)\s+(?:a\s+)?(?:message|text)\s+to\s+(?P<target>.+?)\s+(?:on|via|using)\s+{WA}{DELIMITER}(?P<body>.+)",
        rf"(?P<verb>send|write|draft|type)\s+(?P<target>.+?)\s+(?:a\s+)?(?:message|text)\s+(?:on|via)\s+{WA}{DELIMITER}(?P<body>.+)",
        rf"(?P<verb>message|text|tell)\s+(?P<target>.+?)\s+(?:on|via)\s+{WA}{DELIMITER}(?P<body>.+)",
    ))
    for pattern in patterns:
        if match:=re.fullmatch(pattern,rest,re.I|re.S):
            return match["verb"].casefold(),_recipient(match["target"]),_body(match["body"])
    if match:=re.fullmatch(rf"{WA}\s+(?:message\s+)?(?P<target>.+?){DELIMITER}(?P<body>.+)",rest,re.I|re.S):
        return "draft",_recipient(match["target"]),_body(match["body"])
    return None


def generated_send_request(goal):
    """Only explicit requests to compose and send a described message."""
    goal=_strip_courtesy(goal)
    prefix=re.match(OPEN_WA,goal,re.I)
    rest=goal[prefix.end():].strip() if prefix else goal
    # A trailing platform qualifier is removed only from the instruction,
    # never from an exact dictated body (handled by message_request first).
    suffix=re.search(rf"\s+(?:on|via|using)\s+{WA}[.!?]?$",rest,re.I)
    if suffix:
        rest=rest[:suffix.start()]
    if not prefix and not suffix:
        return None
    for pattern in (
        r"send\s+(?:a\s+)?(?P<description>(?:happy birthday|birthday|good morning|good night|congratulations|thank you|thank-you|welcome|greeting|apology|best wishes|wishes|anniversary|get well|holiday|new year|farewell)[\w -]{0,30})\s+(?:message|wish|greeting)?\s*to\s+(?P<target>.+)",
        r"send\s+(?:a\s+)?(?:message|text)\s+to\s+(?P<target>.+?)\s+about\s+(?P<description>.+)",
    ):
        if match:=re.fullmatch(pattern,rest,re.I):
            target=_recipient(match["target"].rstrip(".!?"))
            description=match["description"].strip()
            return target,description
    return None


def message_task_hint(goal):
    """Recognize incomplete app-message intents without turning questions into actions."""
    goal=_strip_courtesy(goal)
    if re.match(r"^(?:what|how|why|who|when|where|is|are|can i|should i|do i)\b",goal,re.I) or re.match(r"^(?:write|create|save)\s+(?:a\s+)?(?:note|document)\s*(?::|that says|saying|with the text)",goal,re.I):
        return False
    return bool(re.search(rf"\b{WA}\b",goal,re.I)
                and re.search(r"\b(?:send|say|dm|message|text|tell|draft|write|reply|wish)\b",goal,re.I)
                and re.match(r"^(?:open|launch|go to|switch to|in|on|use|send|say|dm|message|text|tell|draft|write|reply|wish|whats\s*app)",goal,re.I))


def parse_command(goal):
    """Return (kind, target, content) for explicit message/contact commands."""
    goal=_strip_courtesy(goal)
    match=re.fullmatch(rf"(?:save|remember|add) (?:a )?{WA} contact\s+(.+?)\s*:\s*(.+)",goal,re.I|re.S)
    if match:
        return "contact_save",contact_name(match[1]),phone_number(match[2])
    if re.fullmatch(rf"(?:list|show)(?: my)? {WA} contacts[.!?]?",goal,re.I):
        return "contact_list","",""
    match=re.fullmatch(rf"(?:forget|remove) {WA} contact\s+(.+)",goal,re.I)
    if match:
        return "contact_forget",contact_name(match[1]),""
    match=re.fullmatch(rf"send (?:a )?(?:business {WA}|{WA} business)(?: message)? to\s+(.+?)\s*(?::|\bsaying\b|\bthat says\b)\s*(.+)",goal,re.I|re.S)
    if match:
        return "whatsapp_business_send",match[1].strip(),message_text(match[2])
    direct=message_request(goal)
    if direct:
        return "whatsapp_draft",direct[1],direct[2]
    return None


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None


class WhatsApp:
    def __init__(self, contacts_path="memory/whatsapp_contacts.json", *, environment=None, opener=None):
        self.path=Path(contacts_path)
        self.env=os.environ if environment is None else environment
        self.opener=opener or urllib.request.build_opener(NoRedirect())
        self._last_attempt=0.0

    def contacts(self):
        if not self.path.exists():
            return {}
        if self.path.stat().st_size>100_000:
            raise ValueError("WhatsApp contact book is too large")
        data=json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data,dict) or len(data)>300:
            raise ValueError("Invalid WhatsApp contact book")
        return {contact_name(k):phone_number(v) for k,v in data.items()}

    def _store(self, data):
        self.path.parent.mkdir(parents=True,exist_ok=True)
        fd,name=tempfile.mkstemp(prefix=".contacts-",dir=self.path.parent)
        try:
            with os.fdopen(fd,"w",encoding="utf-8") as file:
                json.dump(data,file,ensure_ascii=False,indent=2)
            os.replace(name,self.path)
        finally:
            if os.path.exists(name): os.unlink(name)

    def save(self,name,number):
        name,number=contact_name(name),phone_number(number)
        data=self.contacts()
        same=next((k for k in data if k.casefold()==name.casefold()),None)
        if same is not None and data[same]!=number:
            raise ValueError("Contact already exists with a different number; forget it explicitly before changing the number")
        if same is None and len(data)>=300:
            raise ValueError("Contact book is full")
        data[same or name]=number
        self._store(data)
        return f"Saved WhatsApp contact {name} ({number}) locally"

    def forget(self,name):
        data=self.contacts()
        matches=[k for k in data if k.casefold()==contact_name(name).casefold()]
        if len(matches)!=1:
            raise ValueError("No unique saved WhatsApp contact with that name")
        del data[matches[0]]
        self._store(data)
        return "Forgot the local WhatsApp contact"

    def resolve(self,target):
        target=target.strip()
        if target.startswith("+"):
            return phone_number(target)
        matches=[number for name,number in self.contacts().items() if name.casefold()==target.casefold()]
        if len(matches)!=1:
            raise ValueError("Unknown or ambiguous WhatsApp contact. Save its full international number first, or enter the number directly.")
        return matches[0]

    def resolve_personal(self,target):
        """Use a verified local alias first, otherwise an exact linked-chat name."""
        target=_recipient(target)
        if target.startswith("+"):
            return phone_number(target)
        matches=[number for name,number in self.contacts().items() if name.casefold()==target.casefold()]
        if len(matches)>1:
            raise ValueError("Ambiguous WhatsApp alias. Use the full international number.")
        if matches:
            return matches[0]
        if re.fullmatch(r"(?:someone|somebody|him|her|them|a person|anyone|everybody|everyone|all contacts)",target,re.I) or re.fullmatch(r"[0-9 ()-]+",target):
            raise ValueError("Specify the exact WhatsApp contact name or full international number")
        return target

    def resolve_requested(self,target,goal):
        # The AI may select only a contact explicitly named by the user, not an
        # invented number. A resolved number is frozen into the reviewed plan;
        # changes to an alias later cause validation failure, not rerouting.
        if not re.search(r"\bwhatsapp\b",goal,re.I):
            raise ValueError("WhatsApp was not requested")
        number=self.resolve(target)
        direct=parse_command(goal)
        if direct and direct[0] in {"whatsapp_draft","whatsapp_business_send"}:
            if self.resolve(direct[1])!=number:
                raise ValueError("Message recipient differs from the explicit request")
            return number
        if _mentioned(number,goal):
            return number
        if any(_mentioned(name,goal) and value==number for name,value in self.contacts().items()):
            return number
        raise ValueError("The message recipient must be explicitly named in the request")

    def draft(self,tools,target,body,cancelled):
        from .missions import Cancelled
        number=self.resolve(target)
        body=message_text(body)
        if cancelled(): raise Cancelled("Stopped before opening WhatsApp")
        url="https://wa.me/"+number[1:]+"?text="+quote(body,safe="")
        if len(url)>1000:
            raise ValueError("This message is too long for a WhatsApp chat link; use a shorter message")
        tools.open_website(url,cancelled)
        return {"summary":"WhatsApp chat and pre-filled message requested","status":"reported_done",
            "app":None,"text":f"To: {number}\n\n{body}","detail":"Personal WhatsApp: verify the recipient and press Send in WhatsApp. No message has been sent by NeuroOS."}

    def _business_config(self):
        if self.env.get("NEUROOS_WHATSAPP_BUSINESS_SEND")!="1":
            raise ValueError("Business sending is disabled; configure the official WhatsApp Business integration first")
        phone_id=self.env.get("NEUROOS_WHATSAPP_PHONE_ID","")
        version=self.env.get("NEUROOS_WHATSAPP_API_VERSION","")
        token=self.env.get("NEUROOS_WHATSAPP_TOKEN","")
        if not re.fullmatch(r"[0-9]{5,30}",phone_id) or not re.fullmatch(r"v[0-9]{1,3}\.[0-9]{1,2}",version) or not token or any(c.isspace() for c in token):
            raise ValueError("Business API credentials or version are missing/invalid")
        allowed={phone_number(n.strip()) for n in self.env.get("NEUROOS_WHATSAPP_ALLOWED_NUMBERS","").split(",") if n.strip()}
        if not allowed or len(allowed)>30:
            raise ValueError("Configure 1–30 authorized, opted-in business recipients")
        return phone_id,version,token,allowed

    @property
    def auto_send_enabled(self):
        return self.env.get("NEUROOS_WHATSAPP_BUSINESS_SEND")=="1" and self.env.get("NEUROOS_WHATSAPP_AUTO_SEND")=="1"

    def business_target(self,target):
        number=self.resolve(target)
        if number not in self._business_config()[3]:
            raise ValueError("This recipient is not on the configured Business send allowlist")
        return number

    def send_business(self,target,body,cancelled):
        from .missions import Cancelled
        import time
        number=self.business_target(target)
        body=message_text(body)
        phone_id,version,token,_=self._business_config()
        # No batch, model-generated recipient, automated retries, or template
        # initiation. Meta enforces eligibility for the free-form reply.
        if cancelled(): raise Cancelled("Stopped before sending")
        now=time.monotonic()
        if self._last_attempt and now-self._last_attempt<10:
            raise ValueError("Wait ten seconds between Business send attempts")
        request=urllib.request.Request(
            f"https://graph.facebook.com/{version}/{phone_id}/messages",
            data=json.dumps({"messaging_product":"whatsapp","recipient_type":"individual","to":number[1:],
                "type":"text","text":{"preview_url":False,"body":body}},ensure_ascii=False).encode("utf-8"),
            headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"},method="POST")
        self._last_attempt=now
        try:
            with self.opener.open(request,timeout=20) as response:
                raw=response.read(100_001)
                if len(raw)>100_000: raise ValueError("Oversized response")
                data=json.loads(raw)
            if data["contacts"][0]["wa_id"]!=number[1:]:
                raise ValueError("Recipient was not confirmed in the response")
            message_id=data["messages"][0]["id"]
            if not isinstance(message_id,str) or not re.fullmatch(r"wamid\.[A-Za-z0-9_+=/.-]{1,506}",message_id):
                raise ValueError("Unexpected message response")
        except urllib.error.HTTPError as exc:
            if 400<=exc.code<500:
                raise RuntimeError(f"Business API rejected the request (HTTP {exc.code}); check recipient eligibility, credentials, and the 24-hour reply window. Not retried.") from None
            raise RuntimeError("Business send outcome unknown. Check WhatsApp before attempting again; not retried.") from None
        except (OSError,ValueError,KeyError,IndexError,TypeError):
            raise RuntimeError("Business send outcome unknown. Check WhatsApp before attempting again; not retried.") from None
        return {"summary":"WhatsApp Business API accepted the message","status":"reported_done","app":None,
                "text":f"To: {number}\n\n{body}","detail":"Accepted by Meta, not confirmed delivered or read. Message ID: "+message_id}
