"""Opt-in public HTTPS research, pinned DNS transport and durable source evidence.

No cookies, redirects to private addresses, proxy environment, credentials from
model arguments, arbitrary protocols, audio or binary document parsing.
"""
from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import re
import socket
import ssl
import threading
import time
import os
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlencode, urljoin, urlsplit, urlunsplit
from .memory import now

MAX_RESPONSE = 1_000_000
MAX_SOURCE = 48_000
MAX_SOURCES = 24
MAX_REQUESTS = 200
MAX_BYTES = 25_000_000
REDIRECTS = {301, 302, 303, 307, 308}
TEXT_TYPES = {"text/html", "text/plain", "application/xhtml+xml"}
BROWSER_TYPES = TEXT_TYPES | {"text/css", "text/javascript", "application/javascript",
    "application/json", "application/xml", "text/xml", "image/png", "image/jpeg",
    "image/webp", "image/gif", "image/svg+xml", "image/x-icon", "font/woff", "font/woff2",
    "application/font-woff", "application/wasm"}


def public_url(value: str) -> str:
    """Canonical HTTPS URL without userinfo, fragments or nonstandard ports."""
    if not isinstance(value, str) or len(value) > 3000 or any(ord(c) <= 32 or ord(c) == 127 for c in value) or "\\" in value:
        raise ValueError("Malformed URL")
    parsed = urlsplit(value)
    if parsed.scheme.lower() != "https" or not parsed.hostname or parsed.username is not None or parsed.password is not None:
        raise ValueError("Only credential-free public HTTPS URLs are permitted")
    if parsed.port not in (None, 443):
        raise ValueError("Only HTTPS port 443 is permitted")
    host = parsed.hostname.rstrip(".").encode("idna").decode("ascii").lower()
    # Reject IP literals and unusual host encodings; DNS is checked below.
    if not re.fullmatch(r"(?=.{1,253}$)(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", host):
        raise ValueError("URL must use a public domain name")
    if host.rsplit(".", 1)[-1].isdigit() or host.endswith((".local", ".localhost", ".internal", ".test", ".invalid", ".onion", ".home", ".arpa")):
        raise ValueError("Nonpublic domain is not permitted")
    # urllib/http.client requires ASCII request target. Require encoded URLs,
    # preventing ambiguous normalization and header injection.
    target = (parsed.path or "/") + ("?" + parsed.query if parsed.query else "")
    if not target.isascii() or target.startswith("//"):
        raise ValueError("URL path must be normally percent-encoded")
    return urlunsplit(("https", host, parsed.path or "/", parsed.query, ""))


def public_ip(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
        if isinstance(ip, ipaddress.IPv6Address) and (ip.ipv4_mapped or ip.sixtofour or ip.teredo):
            return False
        return ip.is_global and not (ip.is_multicast or ip.is_reserved or ip.is_unspecified or ip.is_loopback or ip.is_link_local)
    except ValueError:
        return False


def resolve_public(host: str) -> list[str]:
    infos = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    addresses = list(dict.fromkeys(x[4][0] for x in infos))
    if not addresses or any(not public_ip(ip) for ip in addresses):
        raise ValueError("DNS resolves to a private, reserved or nonpublic address")
    return addresses


class PinnedHTTPS(http.client.HTTPSConnection):
    """The checked numeric address is used for the socket; TLS still uses hostname."""
    def __init__(self, host, ip, timeout=10):
        super().__init__(host, port=443, timeout=timeout, context=ssl.create_default_context())
        self.ip = ip

    def connect(self):
        raw = socket.create_connection((self.ip, 443), self.timeout)
        try:
            self.sock = self._context.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


@dataclass(frozen=True)
class Response:
    url: str
    status: int
    content_type: str
    body: bytes
    location: str | None = None


class PublicHTTP:
    """Request/byte quotas per job, shared between browser and text research."""
    def __init__(self, *, cancelled=None, quota_path: Path | None = None):
        self.quota_path = quota_path
        self.lock = threading.Lock()
        self.requests = 0
        self.bytes = 0
        self.cancelled = cancelled or (lambda: False)
        if quota_path is not None and quota_path.exists():
            prior = json.loads(quota_path.read_text())
            self.requests, self.bytes = int(prior["requests"]), int(prior["bytes"])

    def _persist(self):
        if self.quota_path is not None:
            path = self.quota_path
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps({"requests":self.requests,"bytes":self.bytes}))
            os.replace(temp,path)

    def request(self, url: str, *, headers: dict | None = None,
                types: set[str] | None = None, redirects: int = 4) -> Response:
        url = public_url(url)
        types = types or TEXT_TYPES
        # Headers are operator-owned (search key only); never accepted from model or browser.
        initial_host = urlsplit(url).hostname
        hop = 0
        retried = False
        while hop <= redirects:
            if self.cancelled():
                raise RuntimeError("Research cancelled")
            with self.lock:
                if self.requests >= MAX_REQUESTS or self.bytes >= MAX_BYTES:
                    raise RuntimeError("Research request/byte quota exhausted")
                self.requests += 1
                self._persist()
            host = urlsplit(url).hostname
            addresses = resolve_public(host)
            connection = PinnedHTTPS(host, addresses[0])
            try:
                parts = urlsplit(url)
                path = parts.path + ("?" + parts.query if parts.query else "")
                safe_headers = {"User-Agent": "Floki-NeuroOS/1.0 (public research)",
                                "Accept-Encoding": "identity", "Accept": "*/*"}
                if host == initial_host and headers:
                    safe_headers.update(headers)
                connection.request("GET", path, headers=safe_headers)
                response = connection.getresponse()
                status = response.status
                content_type = response.getheader("Content-Type", "").split(";")[0].strip().lower()
                if status in REDIRECTS:
                    location = response.getheader("Location")
                    if not location:
                        raise RuntimeError("Redirect missing location")
                    target = public_url(urljoin(url, location))
                    # Validate redirect destination before even forwarding to Chromium.
                    resolve_public(urlsplit(target).hostname)
                    if redirects == 0:
                        return Response(url, status, content_type, b"", target)
                    if hop == redirects:
                        raise RuntimeError("Redirect limit exceeded")
                    url = target
                    hop += 1
                    continue
                # Only one retry per public GET chain, never a billed search,
                # a rate limit, a browser action or a provider write.
                if (status in (502, 503, 504) and not headers and not retried
                        and response.getheader("Retry-After") is None):
                    retried = True
                    time.sleep(.35)
                    # Re-enter quota, cancellation, DNS and address checks.
                    continue
                if not 200 <= status < 300:
                    raise RuntimeError(f"Public endpoint returned HTTP {status}")
                if content_type not in types:
                    raise ValueError("Unsupported response media type")
                if response.getheader("Content-Encoding", "identity").lower() not in ("identity", ""):
                    raise ValueError("Compressed response not accepted")
                length = response.getheader("Content-Length")
                if length and (not length.isdigit() or int(length) > MAX_RESPONSE):
                    raise ValueError("Response exceeds size limit")
                chunks = bytearray()
                deadline = time.monotonic()+15
                while len(chunks) <= MAX_RESPONSE:
                    if self.cancelled() or time.monotonic() >= deadline:
                        raise RuntimeError("Research response deadline exceeded")
                    if connection.sock is not None:
                        connection.sock.settimeout(max(.1,min(5,deadline-time.monotonic())))
                    chunk = response.read1(min(65536,MAX_RESPONSE+1-len(chunks)))
                    if not chunk:
                        break
                    chunks.extend(chunk)
                data = bytes(chunks)
                with self.lock:
                    self.bytes += len(data)
                    self._persist()
                    if self.bytes > MAX_BYTES:
                        raise RuntimeError("Research byte quota exhausted")
                if len(data) > MAX_RESPONSE:
                    raise ValueError("Response exceeds size limit")
                return Response(url, status, content_type, data)
            finally:
                connection.close()
        raise RuntimeError("Unresolved redirect")


class PageText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.hidden = 0
        self.title_depth = 0
        self.title = []
        self.text = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "noscript", "template", "svg", "head"):
            self.hidden += 1
        if tag == "title":
            self.title_depth += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "noscript", "template", "svg", "head"):
            self.hidden = max(0, self.hidden - 1)
        if tag == "title":
            self.title_depth = max(0, self.title_depth - 1)

    def handle_data(self, data):
        if self.title_depth:
            self.title.append(data)
        elif not self.hidden:
            self.text.append(data)


def clean_text(value: str) -> str:
    return " ".join(value.split())[:MAX_SOURCE]


class Research:
    def __init__(self, directory: Path, transport: PublicHTTP, search_key: str | None = None):
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.transport = transport
        self.search_key = search_key
        self.lock = threading.Lock()

    def search(self, query: str, count: int) -> dict:
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 250 or type(count) is not int or not 1 <= count <= 10:
            raise ValueError("Search query or count is invalid")
        if not self.search_key:
            raise RuntimeError("No Brave Search API credential configured")
        url = "https://api.search.brave.com/res/v1/web/search?" + urlencode({"q": query, "count": count})
        response = self.transport.request(url, types={"application/json"}, redirects=0,
                                          headers={"X-Subscription-Token": self.search_key, "Accept": "application/json"})
        if response.status != 200:
            raise RuntimeError("Search provider did not return a successful response")
        parsed = json.loads(response.body)
        results = []
        for item in parsed.get("web", {}).get("results", [])[:count]:
            try:
                link = public_url(item["url"])
            except (ValueError, KeyError, TypeError):
                continue
            results.append({"title": str(item.get("title", ""))[:300], "url": link,
                            "snippet": str(item.get("description", ""))[:700]})
        return {"query": query, "results": results, "provider": "Brave Search", "citation_ready": False}

    def wiki_search(self, query: str, count: int) -> dict:
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 250 or type(count) is not int or not 1 <= count <= 10:
            raise ValueError("Search query or count is invalid")
        url = "https://en.wikipedia.org/w/api.php?" + urlencode({"action":"query","list":"search",
              "srsearch":query,"srlimit":count,"format":"json","utf8":1})
        response = self.transport.request(url, types={"application/json"}, redirects=0)
        if response.status != 200:
            raise RuntimeError("Wikipedia search failed")
        data = json.loads(response.body)
        results = []
        for item in data.get("query",{}).get("search",[])[:count]:
            pageid = item.get("pageid")
            if type(pageid) is int and pageid > 0:
                results.append({"title":str(item.get("title",""))[:300],
                                "url":"https://en.wikipedia.org/?curid="+str(pageid),
                                "snippet":str(item.get("snippet",""))[:700]})
        return {"query":query,"results":results,"provider":"Wikipedia (encyclopedia only)","citation_ready":False}

    def register(self, url: str, title: str, content: str, method: str) -> dict:
        url = public_url(url)
        text = clean_text(content)
        if not text:
            raise ValueError("No readable source text")
        if method not in ("https_text", "browser_dom","pdf_text"):
            raise ValueError("Invalid source method")
        sha = hashlib.sha256(text.encode()).hexdigest()
        source_id = "s_" + hashlib.sha256((url+"\0"+sha+"\0"+method).encode()).hexdigest()[:20]
        record = {"id": source_id, "url": url, "title": clean_text(title)[:300] or urlsplit(url).hostname,
                  "retrieved_at": now(), "sha256": sha, "method": method, "text": text}
        with self.lock:
            path = self.directory / (source_id + ".json")
            if not path.exists():
                if len(list(self.directory.glob("s_*.json"))) >= MAX_SOURCES:
                    raise RuntimeError("Research source quota reached")
                with path.open("x", encoding="utf-8") as f:
                    json.dump(record, f, ensure_ascii=False)
            else:
                record = self.get(source_id)
        return self.public(record)

    def open(self, url: str) -> dict:
        response = self.transport.request(url,types=TEXT_TYPES|{"application/pdf"})
        if response.content_type=="application/pdf":
            from .document_read import extract_document
            parsed=extract_document(response.body,".pdf")
            source=self.register(response.url,parsed["title"] or urlsplit(response.url).hostname,parsed["text"],"pdf_text")
            return self.read(source["id"],0,5500)
        raw = response.body.decode("utf-8", errors="replace")
        if response.content_type in ("text/html", "application/xhtml+xml"):
            parser = PageText()
            parser.feed(raw)
            title, text = " ".join(parser.title), " ".join(parser.text)
        else:
            title, text = urlsplit(response.url).hostname, raw
        source = self.register(response.url, title, text, "https_text")
        return self.read(source["id"], 0, 5500)

    def get(self, source_id: str) -> dict:
        if not isinstance(source_id, str) or not re.fullmatch(r"s_[0-9a-f]{20}", source_id):
            raise ValueError("Unknown source identifier")
        path = self.directory / (source_id + ".json")
        if not path.is_file() or path.is_symlink():
            raise ValueError("Unknown source identifier")
        record = json.loads(path.read_text(encoding="utf-8"))
        if record.get("id") != source_id or hashlib.sha256(record["text"].encode()).hexdigest() != record["sha256"]:
            raise ValueError("Source integrity check failed")
        # Authenticate the ID against both source location and preserved bytes.
        url = public_url(record["url"])
        expected = "s_" + hashlib.sha256((url+"\0"+record["sha256"]+"\0"+record["method"]).encode()).hexdigest()[:20]
        if expected != source_id:
            raise ValueError("Source identity check failed")
        return record

    @staticmethod
    def public(record):
        return {k: v for k, v in record.items() if k != "text"}

    def read(self, source_id, offset, length):
        if type(offset) is not int or type(length) is not int or not 0 <= offset < MAX_SOURCE or not 1 <= length <= 5500:
            raise ValueError("Invalid source text range")
        record = self.get(source_id)
        return {"web_source": self.public(record), "content": record["text"][offset:offset+length],
                "offset": offset, "total_chars": len(record["text"])}

    def inventory(self):
        result = []
        for path in sorted(self.directory.glob("s_*.json"))[:MAX_SOURCES]:
            try:
                result.append(self.public(self.get(path.stem)))
            except (OSError, ValueError, KeyError):
                continue
        return result

    def verify_citations(self, citations: list[dict], allowed: set[str]):
        verified = []
        for citation in citations:
            if not isinstance(citation, dict) or set(citation) != {"source_id", "claim", "quote"}:
                raise ValueError("Invalid citation schema")
            source_id, claim, quote = citation["source_id"], citation["claim"], citation["quote"]
            if (not isinstance(source_id, str) or source_id not in allowed or
                not isinstance(claim, str) or not 1 <= len(claim.strip()) <= 500 or
                not isinstance(quote, str) or not 6 <= len(quote.strip()) <= 200 or len(quote.split()) > 25):
                raise ValueError("Citation must reference observed source evidence")
            record = self.get(source_id)
            if clean_text(quote) not in record["text"]:
                raise ValueError("Citation quotation not present in preserved source")
            verified.append({**self.public(record), "claim": claim, "quote": quote})
        return verified
