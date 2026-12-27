"""Fixed-origin OAuth authorizations and read-only provider adapters.

Authorization is interactive; no credentials come from a model/tool argument.
Only configured apps and exact operation names are exposed. Provider responses
remain untrusted data. Optional separately consented draft and personal-calendar
creation are exact-approval operations. No arbitrary HTTP, sends or deletions.
"""
from __future__ import annotations
import base64
import hashlib
import http.client
import json
import os
import re
import secrets
import time
import threading
from dataclasses import dataclass
from datetime import datetime,timezone
from pathlib import Path
from urllib.parse import urlencode,urlsplit,quote
from .research import PinnedHTTPS,resolve_public
from .vault import Vault

@dataclass(frozen=True)
class Provider:
    authorize:str
    token:str
    scopes:tuple[str,...]
    family:str
    pkce:bool=True

GOOGLE_AUTH="https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN="https://oauth2.googleapis.com/token"
PROVIDERS={
    "gmail":Provider(GOOGLE_AUTH,GOOGLE_TOKEN,("https://www.googleapis.com/auth/gmail.readonly",),"google"),
    "drive":Provider(GOOGLE_AUTH,GOOGLE_TOKEN,("https://www.googleapis.com/auth/drive.readonly",),"google"),
    "calendar":Provider(GOOGLE_AUTH,GOOGLE_TOKEN,("https://www.googleapis.com/auth/calendar.readonly",),"google"),
    "microsoft":Provider("https://login.microsoftonline.com/common/oauth2/v2.0/authorize","https://login.microsoftonline.com/common/oauth2/v2.0/token",("Mail.Read","Files.Read","Calendars.Read","offline_access"),"microsoft"),
    "slack":Provider("https://slack.com/oauth/v2/authorize","https://slack.com/api/oauth.v2.access",("channels:read","channels:history","groups:read","groups:history"),"slack",False),
    "notion":Provider("https://api.notion.com/v1/oauth/authorize","https://api.notion.com/v1/oauth/token",(),"notion",False),
}
OPERATIONS={
    "gmail":{"list_messages","read_message"},
    "drive":{"list_files","read_file"},
    "calendar":{"list_events"},
    "microsoft":{"list_messages","list_events","list_files","read_message"},
    "slack":{"list_channels","read_channel"},
    "notion":{"search_pages","read_page"},
}

WRITE_SCOPES={"gmail":"https://www.googleapis.com/auth/gmail.compose",
              "drive":"https://www.googleapis.com/auth/drive.file",
              "calendar":"https://www.googleapis.com/auth/calendar.events.owned"}
WRITE_OPERATIONS={"gmail":{"create_draft"},"calendar":{"create_personal_event"},"drive":{"upload_artifact"}}

class OAuthConfig:
    def __init__(self,origin,apps,write_providers=()):
        parsed=urlsplit(origin)
        if parsed.scheme!="https" or not parsed.hostname or parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password:
            raise ValueError("OAuth requires exact HTTPS origin")
        if not isinstance(apps,dict) or not set(apps)<=set(PROVIDERS):raise ValueError("Unknown OAuth provider")
        for name,value in apps.items():
            if not isinstance(value,dict) or set(value)!={"client_id","client_secret"} or any(not isinstance(x,str) or not 1<=len(x)<=1024 or any(ord(c)<33 for c in x) for x in value.values()):
                raise ValueError("Invalid OAuth app configuration")
        if not isinstance(write_providers,(tuple,list)) or any(not isinstance(x,str) or x not in WRITE_SCOPES or x not in apps for x in write_providers):
            raise ValueError("Invalid explicitly enabled write providers")
        self.origin=origin;self.apps=apps;self.write_providers=set(write_providers)
    @classmethod
    def load(cls,path):
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
        with os.fdopen(fd,"rb") as f:
            if os.fstat(f.fileno()).st_mode&0o077:raise ValueError("OAuth config must be private (chmod 600)")
            raw=f.read(64_001)
        if len(raw)>64_000:raise ValueError("OAuth config too large")
        data=json.loads(raw)
        if not isinstance(data,dict) or not {"origin","apps"}<=set(data) or not set(data)<={"origin","apps","write_providers"}:raise ValueError("OAuth config needs origin and apps")
        return cls(data["origin"],data["apps"],data.get("write_providers",[]))
    @property
    def callback(self):return self.origin+"/api/oauth/callback"

class ProviderTransport:
    """Fixed provider HTTPS origins, pinned DNS and capped responses. No redirects."""
    HOSTS={"accounts.google.com","oauth2.googleapis.com","gmail.googleapis.com","www.googleapis.com","login.microsoftonline.com","graph.microsoft.com","slack.com","api.notion.com"}
    def request(self,method,url,headers=None,body=None,*,text=False,binary=False,revocation=False):
        parts=urlsplit(url)
        if (method not in ("GET","POST") or parts.scheme!="https" or parts.hostname not in self.HOSTS or
            parts.netloc!=parts.hostname or parts.fragment or not parts.path.startswith("/") or not url.isascii()):
            raise ValueError("Disallowed provider endpoint")
        conn=PinnedHTTPS(parts.hostname,resolve_public(parts.hostname)[0],timeout=12)
        try:
            headers={"Accept":"application/json","Accept-Encoding":"identity",**(headers or {})}
            conn.request(method,parts.path+("?"+parts.query if parts.query else ""),body=body,headers=headers)
            response=conn.getresponse()
            if not 200<=response.status<300:raise RuntimeError(f"Provider request failed (HTTP {response.status})")
            if response.getheader("Content-Encoding","identity").lower() not in ("identity",""):raise RuntimeError("Provider encoding rejected")
            limit=2_000_000 if binary else 1_000_000
            raw=response.read(limit+1)
            if len(raw)>limit:raise RuntimeError("Provider response exceeds limit")
            if revocation:
                if response.status != 200:
                    raise RuntimeError("Revocation unconfirmed")
                return {"confirmed":True}
            if binary:return raw
            media=response.getheader("Content-Type","").split(";")[0].strip().lower()
            if text:
                if media not in ("text/plain","text/markdown","text/csv"):raise RuntimeError("Provider returned unsupported file type")
                return raw.decode("utf-8")[:18000]
            if media!="application/json" and not media.endswith("+json"):raise RuntimeError("Invalid provider media type")
            data=json.loads(raw)
            if not isinstance(data,dict):raise RuntimeError("Malformed provider response")
            return data
        finally:conn.close()

class OAuthService:
    def __init__(self,config,vault,transport=None):
        self.config=config;self.vault=vault;self.transport=transport or ProviderTransport()
    def _state_key(self,state):
        if not isinstance(state,str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}",state):raise ValueError("Invalid OAuth state")
        return "state-"+hashlib.sha256(state.encode()).hexdigest()[:48]
    def scopes(self,name):
        return (*PROVIDERS[name].scopes,*([WRITE_SCOPES[name]] if name in self.config.write_providers else []))
    def write_allowed(self,name):
        if name not in self.config.write_providers:return False
        record=self.vault.read("provider-"+name)
        return bool(record and record.get("write_granted") is True)
    def _record(self, name):
        if not isinstance(name, str) or name not in self.config.apps:
            raise ValueError("Provider not configured")
        key = "provider-" + name
        record = self.vault.read(key)
        if record and not record.get("connection_id"):
            # Assign a non-secret identifier to pre-migration grants once.
            upgraded = dict(record, connection_id=secrets.token_hex(16))
            if not self.vault.replace_if_current(key, record, upgraded):
                raise ValueError("Connection changed. Refresh and try again.")
            record = upgraded
        return record

    def connection_id(self, name):
        record = self._record(name)
        if not record:
            raise ValueError("Connect the account first")
        return record["connection_id"]

    def status(self):
        result = []
        for name in self.config.apps:
            record = self._record(name)
            write = name in self.config.write_providers and record and record.get("write_granted")
            result.append({"provider":name, "connected":bool(record),
                "connection_id":record["connection_id"] if record else None,
                "revocable":PROVIDERS[name].family in ("google","notion","slack"),
                "operations":sorted(OPERATIONS[name]),
                "write_operations":sorted(WRITE_OPERATIONS[name]) if write else [],
                "write_configured":name in self.config.write_providers})
        return result
    def begin(self,name,session):
        if not isinstance(name,str) or name not in self.config.apps:raise ValueError("Provider not configured")
        # Keep incomplete authorizations bounded; clear expired state.
        states=[x for x in self.vault.names() if x.startswith("state-")]
        for key in states:
            item=self.vault.read(key)
            if item and item["expires"]<time.time():self.vault.delete(key)
        if len([x for x in self.vault.names() if x.startswith("state-")])>=12:raise ValueError("Too many pending connections")
        p=PROVIDERS[name];app=self.config.apps[name]
        state=secrets.token_urlsafe(32);verifier=secrets.token_urlsafe(48)
        self.vault.save(self._state_key(state),{"provider":name,"epoch":self.vault.consent_epoch("provider-"+name),"session":hashlib.sha256(session.encode()).hexdigest(),"verifier":verifier,"expires":time.time()+600})
        args={"client_id":app["client_id"],"redirect_uri":self.config.callback,"response_type":"code","state":state}
        if p.family=="slack":
            args["user_scope"]=",".join(p.scopes)
        elif p.family=="notion":
            args["owner"]="user"
        else:
            args["scope"]=" ".join(self.scopes(name))
        if p.pkce:
            args["code_challenge"]=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            args["code_challenge_method"]="S256"
        if p.family=="google":args.update(access_type="offline",prompt="consent")
        return p.authorize+"?"+urlencode(args)
    def _exchange(self,name,params,previous_write=False):
        p=PROVIDERS[name];app=self.config.apps[name]
        headers={"Content-Type":"application/x-www-form-urlencoded"}
        if p.family=="notion":
            headers={"Content-Type":"application/json","Authorization":"Basic "+base64.b64encode((app["client_id"]+":"+app["client_secret"]).encode()).decode(),"Notion-Version":"2022-06-28"}
            body=json.dumps(params).encode()
        else:
            body=urlencode({**params,**app}).encode()
        data=self.transport.request("POST",p.token,headers,body)
        if p.family=="slack":
            if not data.get("ok"):raise RuntimeError("Slack authorization denied")
            data=data.get("authed_user",data)
        token=data.get("access_token")
        if not isinstance(token,str) or not 1<=len(token)<=16000 or any(ord(c)<33 for c in token):
            raise RuntimeError("Provider did not return a usable access token")
        scope=data.get("scope")
        write_granted=False
        if isinstance(scope,str) and p.scopes:
            granted=set(re.split(r"[,\s]+",scope.casefold()))
            required={s.casefold() for s in p.scopes if s!="offline_access"}
            # Microsoft may return fully qualified scope names.
            granted|={s.split("/")[-1] for s in granted}
            if not required<=granted:raise RuntimeError("Required read permissions were not granted")
            write_granted=name in self.config.write_providers and WRITE_SCOPES[name].casefold() in granted
        elif params.get("grant_type")=="refresh_token":
            # OAuth may omit an unchanged scope on refresh. Never infer a
            # new write grant from a missing scope or an operator config change.
            write_granted=name in self.config.write_providers and previous_write is True
        duration=data.get("expires_in",0)
        if type(duration) not in (int,float) or not 0<=duration<=10*365*86400:raise RuntimeError("Invalid token lifetime")
        refresh=data.get("refresh_token")
        if refresh is not None and (not isinstance(refresh,str) or not 1<=len(refresh)<=16000 or any(ord(c)<33 for c in refresh)):
            raise RuntimeError("Invalid refresh credential")
        return {"access_token":token,"refresh_token":refresh,"expires":time.time()+duration if duration else None,"write_granted":write_granted}
    def finish(self,state,code,session):
        if not isinstance(code,str) or not 1<=len(code)<=4096 or any(ord(c)<33 for c in code):raise ValueError("Invalid authorization code")
        pending=self.vault.pop(self._state_key(state))
        if not pending or pending["expires"]<time.time() or pending["session"]!=hashlib.sha256(session.encode()).hexdigest():
            raise ValueError("Authorization expired or does not match your session")
        name=pending["provider"];p=PROVIDERS[name]
        params={"grant_type":"authorization_code","code":code,"redirect_uri":self.config.callback}
        if p.pkce:params["code_verifier"]=pending["verifier"]
        if pending.get("epoch") != self.vault.consent_epoch("provider-"+name):
            raise ValueError("Authorization expired after a connection change")
        value=self._exchange(name,params)
        value["connection_id"] = secrets.token_hex(16)
        self.vault.change_consent("provider-"+name, expected_epoch=pending["epoch"], value=value)
        return name
    def disconnect(self, name, *, expected_id=None, revoke=False):
        if not isinstance(name,str) or name not in self.config.apps:
            raise ValueError("Provider not configured")
        family = PROVIDERS[name].family
        if revoke and family not in ("google","slack","notion"):
            raise ValueError("Remove consent through this provider's settings")
        # Remove local access even if the provider is offline. Never retry an
        # ambiguous revocation against a subsequently reconnected account.
        record = self.vault.change_consent("provider-"+name, expected_id=expected_id)
        outcome = {"disconnected":True, "revocation":"not_requested"}
        if not revoke or not record:
            return outcome
        outcome["revocation"] = "unconfirmed"
        try:
            token = record["access_token"]
            if family == "slack":
                result = self.transport.request("GET","https://slack.com/api/auth.revoke",
                    {"Authorization":"Bearer "+token})
                confirmed = result.get("ok") is True and result.get("revoked") is True
            else:
                if family == "google":
                    url = "https://oauth2.googleapis.com/revoke"
                    body = urlencode({"token":record.get("refresh_token") or token}).encode()
                    headers = {"Content-Type":"application/x-www-form-urlencoded"}
                else:
                    app = self.config.apps[name]
                    url = "https://api.notion.com/v1/oauth/revoke"
                    body = json.dumps({"token":token}).encode()
                    basic = base64.b64encode((app["client_id"]+":"+app["client_secret"]).encode()).decode()
                    headers = {"Authorization":"Basic "+basic, "Content-Type":"application/json",
                               "Notion-Version":"2022-06-28"}
                result = self.transport.request("POST",url,headers,body,revocation=True)
                confirmed = result.get("confirmed") is True
            if confirmed:
                outcome["revocation"] = "accepted"
        except (ValueError, RuntimeError, OSError, KeyError, TypeError, AttributeError, http.client.HTTPException):
            pass
        return outcome

    def token(self,name,connection_id=None):
        record = self._record(name)
        key="provider-"+name
        if not record:raise RuntimeError("Connect this provider in the workspace first")
        if connection_id is not None and record["connection_id"] != connection_id:
            raise ValueError("Account connection changed. Start a new objective.")
        if record["expires"] and record["expires"]<time.time()+60:
            if not record.get("refresh_token") or PROVIDERS[name].family not in ("google","microsoft","notion"):
                raise RuntimeError("Connection expired; reconnect provider")
            new=self._exchange(name,{"grant_type":"refresh_token","refresh_token":record["refresh_token"]},record.get("write_granted",False))
            new["connection_id"] = record["connection_id"]
            if not new["refresh_token"]:new["refresh_token"]=record["refresh_token"]
            if not self.vault.replace_if_current(key,record,new):raise RuntimeError("Connection changed during refresh")
            record=new
        return record["access_token"]
    def reader(self,name,cancelled=None):
        if name not in self.config.apps:raise ValueError("Provider not configured")
        return ConnectedReader(self,name,cancelled)
    def writer(self,name,job_id,cancelled=None):
        if not self.write_allowed(name):raise ValueError("Reconnect with the provider's explicitly configured write permission")
        return ConnectedWriter(self,name,job_id,cancelled)

class ConnectedReader:
    """One provider per objective. Operation input is never a URL or token."""
    def __init__(self,service,name,cancelled=None):
        self.connection_id = service.connection_id(name)
        self.service=service;self.name=name;self.cancelled=cancelled or (lambda:False);self.remaining=40;self.lock=threading.Lock()
    def read(self,operation,resource):
        if operation not in OPERATIONS[self.name] or not isinstance(resource,str) or len(resource)>200:raise ValueError("Unsupported connector operation")
        with self.lock:
            if self.cancelled() or self.remaining<=0:raise RuntimeError("Connector budget exhausted or cancelled")
            self.remaining-=1
            token=self.service.token(self.name, self.connection_id)
        if resource and not re.fullmatch(r"[A-Za-z0-9_.@ +=-]{1,200}",resource):raise ValueError("Invalid resource identifier")
        if operation.startswith("read_") and not resource:raise ValueError("Observed resource ID required")
        headers={"Authorization":"Bearer "+token}
        method="GET";body=None;as_text=False
        ident=quote(resource,safe="")
        def url(base,path,params=None):return base+path+("?"+urlencode(params) if params else "")
        name=self.name
        if name=="gmail":
            endpoint=url("https://gmail.googleapis.com","/gmail/v1/users/me/messages"+("/"+ident if operation=="read_message" else ""),
                         {"format":"metadata","metadataHeaders":"Subject"} if operation=="read_message" else {"maxResults":15})
        elif name=="drive":
            if operation=="list_files":
                endpoint=url("https://www.googleapis.com","/drive/v3/files",{"pageSize":20,"fields":"nextPageToken,files(id,name,mimeType,modifiedTime,description)","q":"trashed=false"})
            else:
                # Only textual files or exported Google Docs, after metadata check.
                meta=self.service.transport.request("GET",url("https://www.googleapis.com","/drive/v3/files/"+ident,{"fields":"id,name,mimeType,size"}),headers)
                mime=meta.get("mimeType")
                if mime=="application/vnd.google-apps.document":endpoint=url("https://www.googleapis.com","/drive/v3/files/"+ident+"/export",{"mimeType":"text/plain"})
                elif mime in ("text/plain","text/markdown","text/csv"):endpoint=url("https://www.googleapis.com","/drive/v3/files/"+ident,{"alt":"media"})
                else:raise ValueError("Only text files and Google Docs are supported")
                as_text=True
        elif name=="calendar":
            endpoint=url("https://www.googleapis.com","/calendar/v3/calendars/primary/events",{"maxResults":20,"singleEvents":"true","orderBy":"startTime","timeMin":datetime.now(timezone.utc).isoformat()})
        elif name=="microsoft":
            paths={"list_messages":"/v1.0/me/messages","read_message":"/v1.0/me/messages/"+ident,"list_events":"/v1.0/me/events","list_files":"/v1.0/me/drive/root/children"}
            endpoint=url("https://graph.microsoft.com",paths[operation],{"$top":15} if operation!="read_message" else None)
        elif name=="slack":
            endpoint=url("https://slack.com","/api/conversations.list" if operation=="list_channels" else "/api/conversations.history",{"limit":15,"types":"public_channel,private_channel"} if operation=="list_channels" else {"channel":resource,"limit":15})
        else:
            headers["Notion-Version"]="2022-06-28"
            if operation=="search_pages":
                endpoint="https://api.notion.com/v1/search";method="POST";headers["Content-Type"]="application/json";body=json.dumps({"query":resource,"page_size":15}).encode()
            else:endpoint=url("https://api.notion.com","/v1/blocks/"+ident+"/children",{"page_size":25})
        value=self.service.transport.request(method,endpoint,headers,body,text=as_text)
        if name=="slack" and not value.get("ok"):raise RuntimeError("Slack read rejected")
        content=value if isinstance(value,str) else json.dumps(value,ensure_ascii=False,allow_nan=False)
        return {"provider":name,"operation":operation,"content":content[:18000],"truncated":len(content)>18000}


class ConnectedWriter:
    """Fixed create-only operations, no send, sharing, invitation, delete or update."""
    def __init__(self,service,name,job_id,cancelled=None):
        self.connection_id = service.connection_id(name)
        self.service=service;self.name=name;self.job_id=job_id;self.cancelled=cancelled or (lambda:False)
    def create(self,operation,arguments_json):
        if self.name not in ("gmail","calendar") or operation not in WRITE_OPERATIONS.get(self.name,()) or not isinstance(arguments_json,str) or len(arguments_json)>16000:
            raise ValueError("Unsupported connector write operation")
        args=json.loads(arguments_json)
        if not isinstance(args,dict) or not self.service.write_allowed(self.name):
            raise ValueError("Write access unavailable; reconnect and explicitly authorize")
        if self.cancelled():raise RuntimeError("Operation cancelled before provider dispatch")
        token=self.service.token(self.name, self.connection_id)
        if not self.service.write_allowed(self.name):raise RuntimeError("Provider write permission changed")
        headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"}
        if operation=="create_draft":
            from email.message import EmailMessage
            if set(args)!={"to","subject","body"} or not all(isinstance(v,str) for v in args.values()) or not re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}",args["to"]) or not 1<=len(args["subject"])<=200 or not 1<=len(args["body"])<=10000 or any(ord(x)<32 for x in args["subject"]):
                raise ValueError("Expected one email recipient, short subject and plain text body")
            msg=EmailMessage();msg["To"]=args["to"];msg["Subject"]=args["subject"];msg.set_content(args["body"])
            endpoint="https://gmail.googleapis.com/gmail/v1/users/me/drafts"
            payload={"message":{"raw":base64.urlsafe_b64encode(msg.as_bytes()).decode()}}
        else:
            if set(args)!={"title","start","end","description"} or not all(isinstance(v,str) for v in args.values()) or not 1<=len(args["title"])<=180 or len(args["description"])>4000:
                raise ValueError("Expected title, timezone-aware start/end and description")
            def parse(value):
                if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:Z|[+-]\d{2}:\d{2})",value):
                    raise ValueError("Use ISO 8601 date-time with explicit offset")
                result=datetime.fromisoformat(value.replace("Z","+00:00"))
                if result.tzinfo is None:raise ValueError("Timezone required")
                return result
            start,end=parse(args["start"]),parse(args["end"])
            if not 0<(end-start).total_seconds()<=7*86400:raise ValueError("Event duration must be positive and at most seven days")
            event_id=hashlib.sha256((self.job_id+json.dumps(args,sort_keys=True)).encode()).hexdigest()[:32]
            endpoint="https://www.googleapis.com/calendar/v3/calendars/primary/events"
            payload={"id":event_id,"summary":args["title"],"description":args["description"],"start":{"dateTime":start.isoformat()},"end":{"dateTime":end.isoformat()}}
        if self.cancelled():raise RuntimeError("Operation cancelled before provider dispatch")
        if self.service.connection_id(self.name) != self.connection_id:
            raise RuntimeError("Connection changed before dispatch")
        result=self.service.transport.request("POST",endpoint+("?sendUpdates=none" if operation=="create_personal_event" else ""),headers,json.dumps(payload).encode())
        identifier=result.get("id")
        if not isinstance(identifier,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}",identifier):
            raise RuntimeError("Provider did not confirm an ID; inspect the provider before retrying")
        if operation=="create_personal_event" and identifier!=event_id:
            raise RuntimeError("Unexpected provider event identifier; inspect before retrying")
        readback=self.service.transport.request("GET",endpoint+"/"+quote(identifier,safe="")+("?format=raw" if operation=="create_draft" else ""),headers)
        if readback.get("id")!=identifier:
            raise RuntimeError("Provider write not independently confirmed; inspect before retrying")
        if operation=="create_draft":
            message=readback.get("message")
            if not isinstance(message,dict) or "DRAFT" not in message.get("labelIds",[]) or not isinstance(message.get("raw"),str):
                raise RuntimeError("Draft existence/label not confirmed; inspect Gmail before retrying")
            from email.parser import BytesParser
            from email.policy import default
            try:
                encoded=message["raw"]
                parsed=BytesParser(policy=default).parsebytes(base64.b64decode(encoded+"="*(-len(encoded)%4),altchars=b"-_",validate=True))
                body=parsed.get_body(preferencelist=("plain",))
                normalize=lambda x:x.replace("\r\n","\n").rstrip("\n")
                if str(parsed["To"]).casefold()!=args["to"].casefold() or str(parsed["Subject"])!=args["subject"] or body is None or normalize(body.get_content())!=normalize(args["body"]):
                    raise ValueError("Draft contents differ")
            except (ValueError,TypeError,AttributeError) as exc:
                raise RuntimeError("Draft content not independently confirmed; inspect Gmail before retrying") from exc
        else:
            if readback.get("summary")!=args["title"] or readback.get("description","")!=args["description"] or readback.get("attendees"):
                raise RuntimeError("Calendar event readback did not match personal event")
            def equivalent(field,expected):
                value=readback.get(field,{}).get("dateTime","")
                try:return datetime.fromisoformat(value.replace("Z","+00:00"))==expected
                except (ValueError,TypeError,AttributeError):return False
            if not equivalent("start",start) or not equivalent("end",end):
                raise RuntimeError("Calendar event times not confirmed")
        return {"provider":self.name,"operation":operation,"resource_id":identifier,"confirmed":True,
                "note":"Draft saved, not sent" if operation=="create_draft" else "Personal event created, no attendees supplied"}


    def upload_artifact(self,name,data,expected_sha):
        """Create a new root-owned Drive file and verify exact bytes via GET.

        Caller supplies an immutable job-local artifact, not a path or URL.
        No update, shared-folder targeting, permissions mutation or automatic retry.
        """
        from .work_tools import name_check
        name_check(name)
        types={".txt":"text/plain",".md":"text/markdown",".csv":"text/csv",".json":"application/json",
               ".pdf":"application/pdf",".png":"image/png",".docx":"application/vnd.openxmlformats-officedocument.wordprocessingml.document",
               ".pptx":"application/vnd.openxmlformats-officedocument.presentationml.presentation",
               ".xlsx":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
        mime=types.get(Path(name).suffix.lower())
        if (self.name!="drive" or not mime or not isinstance(data,bytes) or not 1<=len(data)<=2_000_000
                or not isinstance(expected_sha,str) or not re.fullmatch(r"[0-9a-f]{64}",expected_sha)
                or hashlib.sha256(data).hexdigest()!=expected_sha):
            raise ValueError("Only bounded approved document/data artifacts with exact SHA-256 are uploadable")
        if self.cancelled() or not self.service.write_allowed("drive"):raise ValueError("Drive upload permission unavailable")
        token=self.service.token("drive", self.connection_id)
        if not self.service.write_allowed("drive"):raise RuntimeError("Drive permission changed")
        headers={"Authorization":"Bearer "+token}
        endpoint="https://www.googleapis.com/drive/v3/files"
        ids=self.service.transport.request("GET",endpoint+"/generateIds?count=1&space=drive&type=files",headers)
        found=ids.get("ids")
        if (not isinstance(found,list) or len(found)!=1 or not isinstance(found[0],str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}",found[0])):
            raise RuntimeError("Drive did not supply a file identifier")
        identifier=found[0]
        boundary="floki-"+secrets.token_hex(24)
        while boundary.encode() in data:boundary="floki-"+secrets.token_hex(24)
        delim=boundary.encode()
        metadata=json.dumps({"id":identifier,"name":name,"mimeType":mime},ensure_ascii=True).encode()
        body=b"--"+delim+b"\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"+metadata+b"\r\n--"+delim+b"\r\nContent-Type: "+mime.encode()+b"\r\n\r\n"+data+b"\r\n--"+delim+b"--\r\n"
        if self.cancelled() or not self.service.write_allowed("drive"):raise RuntimeError("Drive upload cancelled or permission changed")
        if self.service.connection_id(self.name) != self.connection_id:
            raise RuntimeError("Connection changed before upload")
        # After dispatch an uncertain response is NOT automatically retried.
        fields="id,name,mimeType,size,trashed,ownedByMe"
        try:
            result=self.service.transport.request("POST","https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&ignoreDefaultVisibility=true&fields="+fields,
                         {**headers,"Content-Type":"multipart/related; boundary="+boundary},body)
            if result.get("id")!=identifier:raise RuntimeError("Unexpected upload ID")
            url=endpoint+"/"+quote(identifier,safe="")
            readback=self.service.transport.request("GET",url+"?fields="+fields,headers)
            if (readback.get("id")!=identifier or readback.get("name")!=name or readback.get("mimeType")!=mime
                    or readback.get("size")!=str(len(data)) or readback.get("trashed") is not False or readback.get("ownedByMe") is not True):
                raise RuntimeError("Drive metadata verification failed")
            content=self.service.transport.request("GET",url+"?alt=media",headers,binary=True)
            if not isinstance(content,bytes) or hashlib.sha256(content).hexdigest()!=expected_sha:
                raise RuntimeError("Drive byte verification failed")
        except (OSError,ValueError,RuntimeError,TypeError,AttributeError) as exc:
            raise RuntimeError("Drive upload not independently confirmed; inspect Drive file ID "+identifier+" before retrying") from exc
        return {"provider":"drive","operation":"upload_artifact","resource_id":identifier,"confirmed":True,
                "name":name,"bytes":len(data),"sha256":expected_sha,"note":"New Drive file; no sharing changes requested"}
