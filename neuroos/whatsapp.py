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


def parse_command(goal):
    """Return (kind, target, content) for explicit message/contact commands."""
    goal=goal.strip()
    goal=re.sub(r"^(?:(?:please|can you|could you|would you|i want you to)\s+)*","",goal,flags=re.I)
    match=re.fullmatch(r"(?:save|remember|add) (?:a )?whatsapp contact\s+(.+?)\s*:\s*(.+)",goal,re.I|re.S)
    if match:
        return "contact_save",contact_name(match[1]),phone_number(match[2])
    if re.fullmatch(r"(?:list|show)(?: my)? whatsapp contacts[.!?]?",goal,re.I):
        return "contact_list","",""
    match=re.fullmatch(r"(?:forget|remove) whatsapp contact\s+(.+)",goal,re.I)
    if match:
        return "contact_forget",contact_name(match[1]),""
    match=re.fullmatch(r"send (?:a )?(?:business whatsapp|whatsapp business)(?: message)? to\s+(.+?)\s*(?::|\bsaying\b|\bthat says\b)\s*(.+)",goal,re.I|re.S)
    if match:
        return "whatsapp_business_send",match[1].strip(),message_text(match[2])
    patterns=(
        r"(?:open whatsapp and\s+)?(?:send|write|draft|type)\s+(?:a\s+)?(?:whatsapp\s+(?:message\s+)?|message\s+(?:(?:on|via)\s+whatsapp\s+)?)(?:to\s+)(.+?)\s*(?::|\bsaying\b|\bthat says\b)\s*(.+)",
        r"send\s+(?:a\s+)?message\s+to\s+(.+?)\s+(?:on|via) whatsapp\s*(?::|\bsaying\b|\bthat says\b)\s*(.+)",
        r"(?:message|text)\s+(.+?)\s+(?:on|via) whatsapp\s*(?::|\bsaying\b|\bthat says\b)\s*(.+)",
        r"whatsapp\s+(?:message\s+)?(.+?)\s*(?::|\bsaying\b|\bthat says\b)\s*(.+)",
    )
    for pattern in patterns:
        match=re.fullmatch(pattern,goal,re.I|re.S)
        if match and "whatsapp" in goal[:match.start(2)].casefold():
            return "whatsapp_draft",match[1].strip(),message_text(match[2])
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
