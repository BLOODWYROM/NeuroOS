"""Allowlisted remote MCP tools, stateless 2026-07-28 Streamable HTTP.

Every call requires exact human approval in WorkRuntime. A server's tool name,
description and annotations are untrusted; never infer that it is read-only.
"""
from __future__ import annotations
import hashlib
import json
import re
import uuid
from urllib.parse import urlsplit
from jsonschema import Draft202012Validator
from .research import public_url,PinnedHTTPS,resolve_public

VERSION="2026-07-28"
class MCPTransport:
    def __init__(self,url,token=None):
        self.url=public_url(url)
        if token and (not isinstance(token,str) or len(token)>16000 or any(ord(x)<33 for x in token)):raise ValueError("Invalid MCP credential")
        self.token=token
    def request(self,method,params):
        ident=uuid.uuid4().hex
        payload={"jsonrpc":"2.0","id":ident,"method":method,"params":{**params,"_meta":{
            "io.modelcontextprotocol/protocolVersion":VERSION,
            "io.modelcontextprotocol/clientCapabilities":{},
            "io.modelcontextprotocol/clientInfo":{"name":"floki","version":"1.0"}}}}
        headers={"Content-Type":"application/json","Accept":"application/json, text/event-stream","MCP-Protocol-Version":VERSION,"Mcp-Method":method,"Accept-Encoding":"identity"}
        if method=="tools/call":headers["Mcp-Name"]=params["name"]
        if self.token:headers["Authorization"]="Bearer "+self.token
        parts=urlsplit(self.url);conn=PinnedHTTPS(parts.hostname,resolve_public(parts.hostname)[0],timeout=30)
        try:
            conn.request("POST",parts.path+("?"+parts.query if parts.query else ""),json.dumps(payload,allow_nan=False),headers)
            r=conn.getresponse()
            if r.status!=200:raise RuntimeError(f"MCP endpoint returned HTTP {r.status}")
            media=r.getheader("Content-Type","").split(";")[0].strip()
            if media=="application/json":
                raw=r.read(1_000_001)
                if len(raw)>1_000_000:raise RuntimeError("MCP response exceeds limit")
                value=json.loads(raw)
            elif media=="text/event-stream":
                total=0;data=[];value=None
                while True:
                    line=r.readline(1_000_001);total+=len(line)
                    if total>1_000_000:raise RuntimeError("MCP stream exceeds limit")
                    if not line:break
                    if line.strip()==b"" and data:
                        frame=json.loads(b"\n".join(data));data=[]
                        if isinstance(frame,dict) and frame.get("id")==ident:value=frame;break
                    elif line.startswith(b"data:"):data.append(line[5:].strip())
            else:raise RuntimeError("Unsupported MCP response type")
            if not isinstance(value,dict) or value.get("jsonrpc")!="2.0" or value.get("id")!=ident or "error" in value or not isinstance(value.get("result"),dict):
                raise RuntimeError("MCP response rejected")
            return value["result"]
        finally:conn.close()

KEYS={"type","properties","required","additionalProperties","items","enum","const","minLength","maxLength","minimum","maximum","minItems","maxItems","title","description","default"}
def schema_check(schema,depth=0):
    if not isinstance(schema,dict) or depth>8 or not set(schema)<=KEYS:
        raise ValueError("Only bounded, reference-free MCP argument schemas are supported")
    kind=schema.get("type")
    if kind not in ("object","array","string","integer","number","boolean","null"):
        raise ValueError("Unsupported MCP schema type")
    props=schema.get("properties",{})
    if not isinstance(props,dict) or len(props)>32:raise ValueError("Too many MCP properties")
    for name,child in props.items():
        if not isinstance(name,str) or len(name)>100:raise ValueError("Invalid property")
        schema_check(child,depth+1)
    if "items" in schema:schema_check(schema["items"],depth+1)
    if "additionalProperties" in schema and type(schema["additionalProperties"]) is not bool:raise ValueError("Unsupported additionalProperties")
    Draft202012Validator.check_schema(schema)
    if len(json.dumps(schema))>12000:raise ValueError("MCP schema too large")

class MCPClient:
    def __init__(self,transport,allowed):
        if not allowed or len(allowed)>50 or any(not isinstance(x,str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}",x) for x in allowed):raise ValueError("Configure exact MCP tool allowlist")
        self.transport=transport;self.allowed=set(allowed)
    def list(self):
        result=self.transport.request("tools/list",{})
        tools=[]
        for item in result.get("tools",[])[:100]:
            if not isinstance(item,dict) or item.get("name") not in self.allowed:continue
            schema=item.get("inputSchema")
            try:
                schema_check(schema)
                if schema["type"]!="object":continue
            except Exception:continue
            sha=hashlib.sha256(json.dumps(schema,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()
            tools.append({"name":item["name"],"description":str(item.get("description",""))[:600],"schema":schema,"schema_sha256":sha})
        return {"tools":tools,"truncated":bool(result.get("nextCursor"))}
    def call(self,name,arguments,schema_sha256):
        if name not in self.allowed or not isinstance(arguments,str) or len(arguments)>12000:raise ValueError("MCP tool not allowed")
        tool=next((x for x in self.list()["tools"] if x["name"]==name and x["schema_sha256"]==schema_sha256),None)
        if not tool:raise ValueError("MCP tool schema changed or is unavailable; discover again")
        args=json.loads(arguments,parse_constant=lambda _: (_ for _ in ()).throw(ValueError("Invalid JSON")))
        if not isinstance(args,dict) or not Draft202012Validator(tool["schema"]).is_valid(args):raise ValueError("MCP arguments do not match approved schema")
        result=self.transport.request("tools/call",{"name":name,"arguments":args})
        if result.get("isError"):raise RuntimeError("MCP tool returned an error")
        content="\n".join(x.get("text","") for x in result.get("content",[]) if isinstance(x,dict) and x.get("type")=="text" and isinstance(x.get("text"),str))
        if result.get("structuredContent") is not None:content+="\n"+json.dumps(result["structuredContent"],ensure_ascii=False)
        return {"tool_name":name,"content":content[:18000],"truncated":len(content)>18000}
