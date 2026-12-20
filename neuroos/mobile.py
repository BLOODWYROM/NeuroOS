"""Read-only personal briefing export and optional TLS companion server."""
from __future__ import annotations
import argparse
import hmac
import html
import ipaddress
import json
import secrets
import ssl
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import os
from urllib.parse import urlsplit

STYLE = """body{background:#101923;color:#e7f6ff;font:16px system-ui;margin:0;padding:24px}
main{max-width:640px;margin:auto}h1{font-size:27px;color:#8cece1}h2{font-size:18px;margin-top:28px}p,li{line-height:1.55}li{margin:10px 0;padding:13px;background:#192a38;border-radius:12px;white-space:pre-wrap}ul{padding:0;list-style:none}small{color:#b9cbd7}"""


def render(snapshot):
    esc=lambda x:html.escape(str(x))
    def rows(data,key):
        if not data:return "<p>No items.</p>"
        values=[]
        for row in data:
            value=row[key]
            if "due" in row:
                value=datetime.fromtimestamp(row["due"]).astimezone().strftime("%d %b %H:%M")+" — "+value
            values.append("<li>"+esc(value)+"</li>")
        return "<ul>"+"".join(values)+"</ul>"
    return ('<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            '<meta name="referrer" content="no-referrer"><title>NeuroOS Briefing</title><style>'+STYLE+'</style>'
            '<main><small>PRIVATE · READ ONLY</small><h1>NeuroOS Briefing</h1><p>'+esc(snapshot["time"])+'</p>'
            '<h2>Upcoming reminders</h2>'+rows(snapshot["reminders"],"text")+'<h2>Recent alerts</h2>'+rows(snapshot["alerts"],"text")+
            '<h2>Saved routines</h2>'+rows([{"name":r} for r in snapshot["routines"]],"name")+
            '<small>Desktop actions and accounts remain on your Mac.</small></main></html>')


def export_briefing(snapshot):
    root=Path("memory/artifacts")
    root.mkdir(parents=True,exist_ok=True)
    fd,path=tempfile.mkstemp(prefix="NeuroOS-briefing-",suffix=".html",dir=root)
    with os.fdopen(fd,"w",encoding="utf-8") as f:
        f.write(render(snapshot))
    return Path(path).resolve()


def make_mobile_server(bind,port,token,store):
    """Only briefing GET, authenticated. No desktop API or cookies exposed."""
    address=ipaddress.ip_address(bind)
    if address.version!=4 or not (address.is_private or address.is_loopback) or address.is_unspecified:
        raise ValueError("Choose your Mac's specific private IPv4 address (or 127.0.0.1).")
    import base64
    expected="Basic "+base64.b64encode(("neuroos:"+token).encode()).decode()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_GET(self):
            if not hmac.compare_digest(self.headers.get("Authorization",""),expected):
                self.send_response(401)
                self.send_header("WWW-Authenticate",'Basic realm="NeuroOS private briefing", charset="UTF-8"')
                self.send_header("Cache-Control","no-store")
                self.end_headers()
                return
            if urlsplit(self.path).path not in {"/","/briefing.json"}:
                self.send_error(404)
                return
            snapshot=store.snapshot()
            as_json=urlsplit(self.path).path=="/briefing.json"
            body=(json.dumps(snapshot) if as_json else render(snapshot)).encode()
            self.send_response(200)
            self.send_header("Content-Type","application/json" if as_json else "text/html; charset=utf-8")
            self.send_header("Content-Length",str(len(body)))
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'")
            self.end_headers()
            self.wfile.write(body)
    return ThreadingHTTPServer((bind,port),Handler)


def serve_mobile(bind,port,cert,key):
    from .companion import CompanionStore
    token=secrets.token_urlsafe(24)
    context=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version=ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert,key)
    store=CompanionStore("memory/neuroos.sqlite3")
    server=None
    try:
        server=make_mobile_server(bind,port,token,store)
        server.socket=context.wrap_socket(server.socket,server_side=True)
        print(f"Private briefing at https://{bind}:{port} (use the hostname covered by your trusted certificate)")
        print("Username: neuroos\nSession password:",token)
        print("Only while this Terminal is running. Ctrl+C revokes the session.",flush=True)
        server.serve_forever()
    finally:
        if server is not None:
            server.server_close()
        store.close()
