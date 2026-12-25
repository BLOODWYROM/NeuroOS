"""Fixed-origin OAuth authorizations and read-only provider adapters.

Authorization is interactive; no credentials come from a model/tool argument.
Only configured apps and exact operation names are exposed. Provider responses
remain untrusted data. No arbitrary HTTP, sends, updates, or file downloads.
"""
from __future__ import annotations
import base64
import hashlib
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

class OAuthConfig:
    def __init__(self,origin,apps):
        parsed=urlsplit(origin)
        if parsed.scheme!="https" or not parsed.hostname or parsed.path or parsed.query or parsed.fragment or parsed.username or parsed.password:
            raise ValueError("OAuth requires exact HTTPS origin")
        if not isinstance(apps,dict) or not set(apps)<=set(PROVIDERS):raise ValueError("Unknown OAuth provider")
        for name,value in apps.items():
            if not isinstance(value,dict) or set(value)!={"client_id","client_secret"} or any(not isinstance(x,str) or not 1<=len(x)<=1024 or any(ord(c)<33 for c in x) for x in value.values()):
                raise ValueError("Invalid OAuth app configuration")
        self.origin=origin;self.apps=apps
    @classmethod
    def load(cls,path):
        fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
        with os.fdopen(fd,"rb") as f:
            if os.fstat(f.fileno()).st_mode&0o077:raise ValueError("OAuth config must be private (chmod 600)")
            raw=f.read(64_001)
        if len(raw)>64_000:raise ValueError("OAuth config too large")
        data=json.loads(raw)
        if set(data)!={"origin","apps"}:raise ValueError("OAuth config needs origin and apps")
        return cls(data["origin"],data["apps"])
    @property
    def callback(self):return self.origin+"/api/oauth/callback"

class ProviderTransport:
    """Fixed provider HTTPS origins, pinned DNS and capped responses. No redirects."""
    HOSTS={"accounts.google.com","oauth2.googleapis.com","gmail.googleapis.com","www.googleapis.com","login.microsoftonline.com","graph.microsoft.com","slack.com","api.notion.com"}
    def request(self,method,url,headers=None,body=None,*,text=False):
        parts=urlsplit(url)
        if (method not in ("GET","POST") or parts.scheme!="https" or parts.hostname not in self.HOSTS or
            parts.netloc!=parts.hostname or parts.fragment or not parts.path.startswith("/") or not url.isascii()):
            raise ValueError("Disallowed provider endpoint")
        conn=PinnedHTTPS(parts.hostname,resolve_public(parts.hostname)[0],timeout=12)
        try:
            headers={"Accept":"application/json","Accept-Encoding":"identity",**(headers or {})}
            conn.request(method,parts.path+("?"+parts.query if parts.query else ""),body=body,headers=headers)
            response=conn.getresponse()
            if response.status!=200:raise RuntimeError(f"Provider request failed (HTTP {response.status})")
            if response.getheader("Content-Encoding","identity").lower() not in ("identity",""):raise RuntimeError("Provider encoding rejected")
            raw=response.read(1_000_001)
            if len(raw)>1_000_000:raise RuntimeError("Provider response exceeds limit")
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
    def status(self):
        return [{"provider":name,"connected":self.vault.read("provider-"+name) is not None,
                 "operations":sorted(OPERATIONS[name])} for name in self.config.apps]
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
        self.vault.save(self._state_key(state),{"provider":name,"session":hashlib.sha256(session.encode()).hexdigest(),"verifier":verifier,"expires":time.time()+600})
        args={"client_id":app["client_id"],"redirect_uri":self.config.callback,"response_type":"code","state":state}
        if p.family=="slack":
            args["user_scope"]=",".join(p.scopes)
        elif p.family=="notion":
            args["owner"]="user"
        else:
            args["scope"]=" ".join(p.scopes)
        if p.pkce:
            args["code_challenge"]=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            args["code_challenge_method"]="S256"
        if p.family=="google":args.update(access_type="offline",prompt="consent")
        return p.authorize+"?"+urlencode(args)
    def _exchange(self,name,params):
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
        if isinstance(scope,str) and p.scopes:
            granted=set(re.split(r"[,\s]+",scope.casefold()))
            required={s.casefold() for s in p.scopes if s!="offline_access"}
            # Microsoft may return fully qualified scope names.
            granted|={s.split("/")[-1] for s in granted}
            if not required<=granted:raise RuntimeError("Required read permissions were not granted")
        duration=data.get("expires_in",0)
        if type(duration) not in (int,float) or not 0<=duration<=10*365*86400:raise RuntimeError("Invalid token lifetime")
        refresh=data.get("refresh_token")
        if refresh is not None and (not isinstance(refresh,str) or not 1<=len(refresh)<=16000 or any(ord(c)<33 for c in refresh)):
            raise RuntimeError("Invalid refresh credential")
        return {"access_token":token,"refresh_token":refresh,"expires":time.time()+duration if duration else None}
    def finish(self,state,code,session):
        if not isinstance(code,str) or not 1<=len(code)<=4096 or any(ord(c)<33 for c in code):raise ValueError("Invalid authorization code")
        pending=self.vault.pop(self._state_key(state))
        if not pending or pending["expires"]<time.time() or pending["session"]!=hashlib.sha256(session.encode()).hexdigest():
            raise ValueError("Authorization expired or does not match your session")
        name=pending["provider"];p=PROVIDERS[name]
        params={"grant_type":"authorization_code","code":code,"redirect_uri":self.config.callback}
        if p.pkce:params["code_verifier"]=pending["verifier"]
        value=self._exchange(name,params)
        self.vault.save("provider-"+name,value)
        return name
    def disconnect(self,name):
        if not isinstance(name,str) or name not in self.config.apps:raise ValueError("Provider not configured")
        self.vault.delete("provider-"+name)
    def token(self,name):
        if not isinstance(name,str) or name not in self.config.apps:raise ValueError("Provider not configured")
        key="provider-"+name;record=self.vault.read(key)
        if not record:raise RuntimeError("Connect this provider in the workspace first")
        if record["expires"] and record["expires"]<time.time()+60:
            if not record.get("refresh_token") or PROVIDERS[name].family not in ("google","microsoft","notion"):
                raise RuntimeError("Connection expired; reconnect provider")
            new=self._exchange(name,{"grant_type":"refresh_token","refresh_token":record["refresh_token"]})
            if not new["refresh_token"]:new["refresh_token"]=record["refresh_token"]
            if not self.vault.replace_if_current(key,record,new):raise RuntimeError("Connection changed during refresh")
            record=new
        return record["access_token"]
    def reader(self,name,cancelled=None):
        if name not in self.config.apps:raise ValueError("Provider not configured")
        return ConnectedReader(self,name,cancelled)

class ConnectedReader:
    """One provider per objective. Operation input is never a URL or token."""
    def __init__(self,service,name,cancelled=None):
        self.service=service;self.name=name;self.cancelled=cancelled or (lambda:False);self.remaining=40;self.lock=threading.Lock()
    def read(self,operation,resource):
        if operation not in OPERATIONS[self.name] or not isinstance(resource,str) or len(resource)>200:raise ValueError("Unsupported connector operation")
        with self.lock:
            if self.cancelled() or self.remaining<=0:raise RuntimeError("Connector budget exhausted or cancelled")
            self.remaining-=1
            token=self.service.token(self.name)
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
