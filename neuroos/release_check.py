"""Non-mutating deployment preflight for a single-host Floki staging instance.

A green report means prerequisite checks succeeded, not production certification.
No cloud APIs, inference, Docker container creation or account changes.
"""
from __future__ import annotations

import datetime
import importlib.util
import ipaddress
from pathlib import Path
import re
import shutil
import sqlite3
import ssl
import stat
import time
from urllib.parse import urlsplit

from cryptography import x509

from .doctor import ollama_status
from .operations import worker_status
from .sandbox import DockerConfig, DockerSandbox

MANUAL_GATES = (
    "Public TLS chain, DNS, network and certificate renewal validation",
    "Live provider accounts, authorization and provider-side billing controls",
    "Reviewed browser image, VM/OS tenant isolation and security assessment",
    "Sustained realistic load, monitoring, alerts and restore drill",
    "Encrypted live storage, retention and deployment authorization",
)


def _regular(path, *, private=False, directory=False):
    path = Path(path).expanduser().absolute()
    info = path.lstat()
    if not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)):
        raise ValueError("Expected a regular file or directory, not a link")
    if private and info.st_mode & 0o077:
        raise ValueError("Private paths must deny group and other access")
    return path


def _tls(origin, cert, key, min_days):
    parsed = urlsplit(origin)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.path or parsed.query
            or parsed.fragment or parsed.username or parsed.password):
        raise ValueError("Expected exact HTTPS origin")
    # Validate port as well; it is not used for a network connection.
    if parsed.port == 0:
        raise ValueError("Invalid HTTPS port")
    cert = _regular(cert)
    key = _regular(key, private=True)
    if cert.stat().st_size > 1_000_000 or key.stat().st_size > 100_000:
        raise ValueError("TLS files exceed size limit")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(str(cert), str(key), password=lambda: "")
    leaf = x509.load_pem_x509_certificate(cert.read_bytes())
    now = datetime.datetime.now(datetime.timezone.utc)
    remaining = (leaf.not_valid_after_utc - now).total_seconds()
    if leaf.not_valid_before_utc > now or remaining <= min_days * 86400:
        raise ValueError("TLS certificate is not yet valid or expires too soon")
    san = leaf.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    host = parsed.hostname
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        host = host.encode("idna").decode("ascii").lower()
        names = [n.lower() for n in san.get_values_for_type(x509.DNSName)]
        matched = any(n == host or (n.startswith("*.") and "*" not in n[2:]
                      and host.count(".") == n.count(".") and host.endswith(n[1:])) for n in names)
    else:
        matched = ip in san.get_values_for_type(x509.IPAddress)
    if not matched:
        raise ValueError("TLS certificate subject alternative name does not match origin")
    return {"days_remaining": int(remaining // 86400), "trust_chain_checked": False}


def _accounts(root, require_workers, *, computer_image=None, computer_runtime="default", vision_model=None,
              model=None, port=11434, sandbox_image=None, browser_image=None, browser_seccomp=None):
    # Read-only SQLite connections; never provision or migrate live work data.
    identity = _regular(root / "identity.sqlite3", private=True)
    conn = sqlite3.connect(identity.as_uri() + "?mode=ro", uri=True, timeout=1)
    try:
        conn.execute("PRAGMA query_only=ON")
        rows = conn.execute("SELECT id,role FROM users WHERE enabled=1 LIMIT 101").fetchall()
    finally:
        conn.close()
    if not rows or len(rows) > 100 or not any(role == "admin" for _, role in rows):
        raise ValueError("Provision an enabled admin and at most 100 enabled accounts")
    policy = None
    if require_workers and browser_seccomp:
        from .repository import digest
        path = _regular(browser_seccomp)
        if path.stat().st_size > 200000:
            raise ValueError("Oversized browser policy")
        policy = digest(path.read_bytes())
    online = 0
    for uid, _ in rows:
        if not isinstance(uid, str) or not re.fullmatch(r"[0-9a-f]{32}", uid):
            raise ValueError("Invalid tenant identifier")
        tenant = root / "tenants" / uid / "work"
        # Existing hosted stores may share the service UID. The root is private.
        for d in (root / "tenants", tenant.parent, tenant):
            _regular(d, directory=True)
        database = _regular(tenant / "work.sqlite3", private=True)
        conn = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=1)
        try:
            deadline = time.monotonic() + 2
            conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
            conn.execute("PRAGMA query_only=ON")
            if conn.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
                raise ValueError("Tenant database quick check failed")
            conn.execute("SELECT id,status FROM jobs LIMIT 1").fetchall()
            if conn.execute("SELECT enabled FROM workspace_gate WHERE id=1").fetchone() != (1,):
                raise ValueError("Enabled identity has a closed execution gate")
        finally:
            conn.close()
        status = worker_status(tenant,operator=True)
        online += status["state"] == "online"
        caps = status["capabilities"]
        if require_workers:
            if model and (caps.get("default_model") != model or caps.get("model_port") != port
                          or not caps.get("direct_stream")):
                raise ValueError("Worker model configuration mismatch")
            if vision_model and caps.get("vision_model") != vision_model:
                raise ValueError("Worker vision model mismatch")
            if sandbox_image and (not caps.get("sandbox") or caps.get("sandbox_image") != sandbox_image):
                raise ValueError("Code worker configuration mismatch")
            if browser_image and (not caps.get("browser") or not caps.get("research")
                                  or caps.get("browser_image") != browser_image
                                  or caps.get("browser_policy") != policy):
                raise ValueError("Browser worker configuration mismatch")
        if require_workers and computer_image:
            endpoint = _regular_socket(tenant/"computer.sock")
            if (not endpoint or not caps.get("computer") or caps.get("computer_image")!=computer_image
                    or caps.get("computer_runtime")!=computer_runtime
                    or (vision_model and caps.get("vision_model")!=vision_model)):
                raise ValueError("Desktop worker configuration mismatch")
    if require_workers and online != len(rows):
        raise ValueError("One or more enabled accounts lack a responsive worker")
    return {"enabled_accounts": len(rows), "online_workers": online}


def _regular_socket(path):
    info=path.lstat()
    return stat.S_ISSOCK(info.st_mode) and not info.st_mode & 0o077


def preflight(*, root, origin, cert, key, model, port=11434,
              computer_image=None, computer_runtime="default", vision_model=None, vm_bundle=None,
              sandbox_image=None, browser_image=None, docker_socket="/var/run/docker.sock",
              browser_seccomp=None, oauth_config=None, vault_key=None,
              min_free_gib=2, min_cert_days=7, require_workers=False):
    checks = {}
    def check(name, fn, *, failure):
        try:
            details = fn() or {}
            checks[name] = {"status": "pass", **details}
        except (OSError, ValueError, TypeError, RuntimeError, sqlite3.Error,
                x509.ExtensionNotFound, ssl.SSLError):
            # Don't log provider secrets, account names, paths or raw exceptions.
            checks[name] = {"status": "blocked", "reason": failure}

    if not 0 <= min_cert_days <= 365 or not 1 <= min_free_gib <= 10000:
        raise ValueError("Invalid preflight thresholds")
    root = Path(root).expanduser().absolute()
    def storage():
        _regular(root, private=True, directory=True)
        free = shutil.disk_usage(root).free
        if free < min_free_gib * 1024**3:
            raise ValueError("Insufficient space")
        return {"free_bytes": free}
    check("private_storage", storage, failure="Create a private existing data root with sufficient disk space.")
    check("tls", lambda: _tls(origin, cert, key, min_cert_days),
          failure="Check TLS certificate/key match, private key mode, SAN and validity window.")
    check("accounts", lambda: _accounts(_regular(root, private=True, directory=True), require_workers,
                                    computer_image=computer_image,computer_runtime=computer_runtime,vision_model=vision_model,
                                    model=model,port=port,sandbox_image=sandbox_image,browser_image=browser_image,
                                    browser_seccomp=browser_seccomp),
          failure="Check enabled admin, tenant databases and required worker model, images, policy and heartbeat.")
    def documents():
        names = ("PIL", "cryptography", "pypdf", "docx", "openpyxl", "pptx", "reportlab", "jsonschema")
        if not all(importlib.util.find_spec(n) is not None for n in names):
            raise ValueError("Missing libraries")
        return {"libraries": len(names)}
    check("document_dependencies", documents, failure="Install the Floki documents dependency extra.")
    def local_model():
        result = ollama_status(port)
        if not result["available"] or model not in result["installed_models"] or (vision_model and vision_model not in result["installed_models"]):
            raise ValueError("Model unavailable")
        return {"installed_model": True}
    check("local_model", local_model, failure="Start loopback Ollama and install the selected model.")
    def image(ref, profile=None):
        if not ref: raise ValueError("Missing image")
        DockerSandbox(DockerConfig(ref, docker_socket, seccomp_profile=profile)).preflight()
        return {"image_identity_verified": True, "container_execution_tested": False}
    check("code_sandbox", lambda: image(sandbox_image), failure="Configure a locally installed immutable code OCI image and Docker socket.")
    check("browser_sandbox", lambda: image(browser_image, browser_seccomp), failure="Configure a locally installed immutable browser OCI image and reviewed seccomp policy.")
    def computer():
        from .computer import RUNTIMES
        from .virtual_machine import VM_RUNTIMES,configured_computer
        if computer_runtime in VM_RUNTIMES or vm_bundle:
            configured_computer(computer_image,computer_runtime,vm_bundle,docker_socket)
            return {"image_identity_verified":True,"requested_runtime":computer_runtime,
                    "vm_isolation_certified":False,"guest_boot_checked":False}
        if not computer_image and computer_runtime=="default" and not vision_model:
            return {"status":"not_configured"}
        if computer_runtime not in RUNTIMES:
            raise ValueError("Unsupported runtime")
        return {**image(computer_image),"requested_runtime":computer_runtime,"vm_isolation_certified":False}
    check("optional_computer",computer,failure="Check immutable desktop image, runtime and Docker socket.")
    def oauth():
        if not oauth_config and not vault_key:
            return {"status": "not_configured"}
        if not oauth_config or not vault_key: raise ValueError("Both files required")
        from .oauth import OAuthConfig
        cfg = OAuthConfig.load(_regular(oauth_config, private=True))
        if cfg.origin != origin or not cfg.apps: raise ValueError("Invalid OAuth origin or apps")
        if _regular(vault_key, private=True).stat().st_size != 32: raise ValueError("Invalid key")
        return {"registered_configs": len(cfg.apps), "live_consent_tested": False}
    check("optional_oauth_configuration", oauth, failure="Check private OAuth config, exact origin and 32-byte vault key.")
    return {
        "staging_prerequisites_passed": not any(c["status"] == "blocked" for c in checks.values()),
        "production_certified": False, "checks": checks, "manual_release_gates": list(MANUAL_GATES),
    }
