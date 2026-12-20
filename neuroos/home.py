"""Explicitly linked Home Assistant lights. No general service or URL execution."""
from __future__ import annotations
import getpass
import http.client
import json
import os
from pathlib import Path
import re
import tempfile
import time
from urllib.parse import urlsplit

from .missions import Cancelled, Mission
from .music import COURTESY

PATH = Path("memory/home-assistant.json")
KINDS = {"home_light", "home_list"}


def parse_home(goal):
    goal=re.sub(COURTESY,"",goal.strip(),flags=re.I).rstrip(".!?")
    if re.fullmatch(r"(?:list|show) (?:my )?(?:smart home devices|linked lights)",goal,re.I):
        return Mission("home_list")
    if m:=re.fullmatch(r"turn (on|off) (?:my |the )?([\w -]{1,60}?) lights?",goal,re.I):
        return Mission("home_light",app=m[2].strip().lower(),source=m[1].lower())
    return None


def _origin(value):
    if any(ord(c)<33 or ord(c)==127 for c in value):
        raise ValueError("Invalid HTTPS origin.")
    p=urlsplit(value)
    if p.scheme!="https" or not p.hostname or p.username or p.password or p.path not in {"","/"} or p.query or p.fragment:
        raise ValueError("Use your trusted Home Assistant HTTPS origin, e.g. https://home.example:8123")
    return p.hostname,p.port or 443


def load(path=PATH):
    if not path.exists():
        return None
    if path.is_symlink() or not path.is_file() or path.stat().st_mode&0o077:
        raise ValueError("Home Assistant config must be a private regular file (mode 600).")
    data=json.loads(path.read_text())
    _origin(data["origin"])
    if not isinstance(data["token"],str) or not data["token"] or not isinstance(data["lights"],dict):
        raise ValueError("Invalid Home Assistant configuration.")
    for name,entity in data["lights"].items():
        if not re.fullmatch(r"[\w -]{1,60}",name) or not re.fullmatch(r"light\.[a-z0-9_]+",entity):
            raise ValueError("Only linked light entities are supported.")
    return data


def _request(data, method, path, body=None):
    host,port=_origin(data["origin"])
    conn=http.client.HTTPSConnection(host,port,timeout=8)
    try:
        conn.request(method,path,json.dumps(body) if body is not None else None,
                     {"Authorization":"Bearer "+data["token"],"Content-Type":"application/json"})
        r=conn.getresponse()
        raw=r.read(1_000_001)
        if r.status!=200 or len(raw)>1_000_000:
            raise RuntimeError(f"Home Assistant returned HTTP {r.status}. Check configuration and device state.")
        return json.loads(raw)
    finally:
        conn.close()


def link(origin, alias, entity, path=PATH):
    _origin(origin)
    alias=alias.strip().casefold()
    if not re.fullmatch(r"[\w -]{1,60}",alias) or not re.fullmatch(r"light\.[a-z0-9_]+",entity):
        raise ValueError("Provide a spoken alias and light.entity_id.")
    existing=load(path)
    token=existing["token"] if existing and existing["origin"]==origin else getpass.getpass("Home Assistant long-lived access token (hidden): ").strip()
    if not token or any(c.isspace() for c in token) or len(token)>4096:
        raise ValueError("Invalid access token.")
    data=existing if existing and existing["origin"]==origin else {"origin":origin,"token":token,"lights":{}}
    state=_request(data,"GET","/api/states/"+entity)
    if state.get("entity_id")!=entity:
        raise ValueError("Home Assistant did not confirm the light entity.")
    data["lights"][alias]=entity
    path.parent.mkdir(parents=True,exist_ok=True)
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix=".home-")
    try:
        with os.fdopen(fd,"w") as f:
            json.dump(data,f)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)
    print("Linked light:",alias)


def unlink(path=PATH):
    if path.is_symlink():
        raise ValueError("Refusing a symlinked Home Assistant config.")
    path.unlink(missing_ok=True)
    print("Local Home Assistant link removed. Revoke its access token in Home Assistant too.")


def execute_home(mission,cancelled,progress,*,path=PATH,request=_request):
    data=load(path)
    if not data:
        raise ValueError("Link a light first using neuroos home-link. See the 3.0 guide.")
    if mission.kind=="home_list":
        return {"summary":"Linked lights","text":"\n".join(data["lights"]) or "No linked lights.","status":"completed","app":None}
    entity=data["lights"].get(mission.app)
    if not entity or mission.source not in {"on","off"}:
        raise ValueError("Use an exact linked light alias. Say List linked lights.")
    if cancelled():
        raise Cancelled("Stopped before smart home action")
    progress("home","running","Sending the requested light command")
    request(data,"POST","/api/services/light/turn_"+mission.source,{"entity_id":entity})
    deadline=time.monotonic()+5
    while time.monotonic()<deadline:
        if cancelled():
            raise Cancelled("Stopped after light command; inspect the light.")
        state=request(data,"GET","/api/states/"+entity)
        if state.get("entity_id")==entity and state.get("state")==mission.source:
            return {"summary":f"{mission.app.title()} light is {mission.source}","status":"completed","app":None}
        time.sleep(.4)
    raise RuntimeError("Light command sent but state was not confirmed. Check the device before retrying.")
