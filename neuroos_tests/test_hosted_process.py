"""Launch real installed server/worker processes in disposable TLS workspaces.

The offline arithmetic path requires no model. Set NEUROOS_TEST_LIVE_OLLAMA_MODEL
to additionally require actual inference, not a simulated model.
"""
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import re
import secrets
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.parse import quote

from neuroos.identity import IdentityStore
from neuroos.operations import worker_status
from neuroos_tests.test_identity import certificate


class HostedProcessTests(unittest.TestCase):
    def test_installed_hosted_server_and_worker(self):
        with tempfile.TemporaryDirectory(prefix="floki-hosted-smoke-") as scratch:
            root = Path(scratch)
            with socket.socket() as reserve:
                reserve.bind(("127.0.0.1", 0))
                port = reserve.getsockname()[1]
            origin = f"https://127.0.0.1:{port}"
            identity = IdentityStore(root, origin)
            password = secrets.token_urlsafe(24)
            admin = identity.provision("smokeadmin", password, "admin")
            identity.provision("smokemember", password, "member")
            work = identity.workspace_path(admin)
            cert, key = certificate(root)
            context = ssl.create_default_context(cafile=str(cert))
            model = os.environ.get("NEUROOS_TEST_LIVE_OLLAMA_MODEL")
            children = []
            logs = []

            def start(label, *args):
                log = root / (label + ".log")
                logs.append(log)
                env = dict(os.environ)
                if env.get("NEUROOS_TEST_INSTALLED_PACKAGE") == "1":
                    # Strict wheel acceptance: the child can only import the
                    # installed distribution, not a checkout on PYTHONPATH.
                    env.pop("PYTHONPATH", None)
                else:
                    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
                with log.open("wb") as stream:
                    child = subprocess.Popen([sys.executable, "-m", "neuroos", *map(str, args)],
                                             cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=stream,
                                             stderr=subprocess.STDOUT)
                children.append(child)
                return child

            def request(method, path, data=None, session=None, token_override=None):
                conn = http.client.HTTPSConnection("127.0.0.1", port, context=context, timeout=8)
                headers = {"Origin": origin, "Content-Type": "application/json"}
                if session:
                    headers.update(Cookie=session[0],
                                   **{"X-NeuroOS-Token": token_override or session[1]})
                try:
                    conn.request(method, path, json.dumps(data) if data is not None else None, headers)
                    response = conn.getresponse()
                    return response.status, response.read(), dict(response.getheaders())
                finally:
                    conn.close()

            def wait_for(predicate, seconds=25):
                deadline = time.monotonic() + seconds
                while time.monotonic() < deadline:
                    self.assertTrue(all(p.poll() is None for p in children), "Hosted service exited")
                    try:
                        result = predicate()
                        if result:
                            return result
                    except OSError:
                        pass
                    time.sleep(.12)
                self.fail("Timed out waiting for hosted service or delivery")

            def login(username):
                status, _, headers = request("POST", "/api/login",
                                             {"username": username, "password": password})
                self.assertEqual(status, 200)
                cookie = headers["Set-Cookie"]
                self.assertIn("Secure", cookie)
                self.assertIn("HttpOnly", cookie)
                pair = cookie.split(";")[0]
                status, html, _ = request("GET", "/", session=(pair, "unused"))
                self.assertEqual(status, 200)
                token = re.search(rb'name="neuroos-token" content="([^"]+)"', html).group(1).decode()
                return pair, token

            def submit(session, goal, **extra):
                status, data, _ = request("POST", "/api/work/jobs",
                    dict(goal=goal, effort="auto", approve_writes=False, output_check="auto", **extra), session)
                self.assertEqual(status, 201, data)
                return json.loads(data)["id"]

            def finish(session, id_, timeout=25):
                def poll():
                    status, data, _ = request("GET", "/api/work/jobs/" + id_, session=session)
                    self.assertEqual(status, 200)
                    job = json.loads(data)
                    return job if job["status"] in {"answered", "delivered", "reported_done",
                                                   "blocked", "failed", "cancelled", "interrupted"} else None
                return wait_for(poll, timeout)

            try:
                start("hosted", "hosted", "--root", root, "--origin", origin,
                      "--port", port, "--cert", cert, "--key", key)
                wait_for(lambda: request("GET", "/")[0] == 200)
                self.assertEqual(request("GET", "/api/work/jobs")[0], 401)
                first, second = login("smokeadmin"), login("smokemember")
                self.assertEqual(request("GET", "/api/admin/health", session=first)[0], 200)
                self.assertEqual(request("GET", "/api/admin/health", session=second)[0], 403)
                bad = {"goal":"Should not run", "effort":"auto", "approve_writes":False}
                self.assertEqual(request("POST", "/api/work/jobs", bad, first, second[1])[0], 403)
                start("worker", "worker", "--work-dir", work, "--model", model or "offline-calculation-only",
                      "--research")
                wait_for(lambda: worker_status(work)["state"] == "online")
                job_id = submit(first, "Calculate 6 * 7")
                result = finish(first, job_id)
                self.assertEqual(result["status"], "delivered", result)
                self.assertIn("42", result["output"])
                self.assertEqual(request("GET", "/api/work/jobs/" + job_id, session=second)[0], 400)
                self.assertEqual(json.loads(request("GET", "/api/work/jobs", session=second)[1])["jobs"], [])

                status, data, _ = request("POST", "/api/work/jobs/" + job_id + "/writing",
                    {"title":"Verified calculation", "content":"Result: 42", "format":"docx"}, first)
                self.assertEqual(status, 201)
                artifact = json.loads(data)
                status, downloaded, _ = request("GET", "/api/work/jobs/" + job_id + "/files/" +
                                                quote(artifact["name"]), session=first)
                self.assertEqual(status, 200)
                self.assertEqual(hashlib.sha256(downloaded).hexdigest(), artifact["sha256"])
                from docx import Document
                self.assertIn("Result: 42", "\n".join(p.text for p in Document(io.BytesIO(downloaded)).paragraphs))

                if model:
                    job_id = submit(first, "Reply with a short friendly greeting.", direct_chat=True)
                    result = finish(first, job_id, 180)
                    self.assertEqual(result["status"], "answered", result["status"])
                    self.assertTrue(result["output"].strip())
                    self.assertTrue(any(e["kind"] == "usage" and e.get("eval_count", 0) > 0
                                        for e in result["events"]))
                self.assertEqual(request("POST", "/api/logout", {}, first)[0], 200)
                self.assertEqual(request("GET", "/api/work/jobs", session=first)[0], 401)
                print("Hosted HTTPS, separate durable worker, private accounts, verified arithmetic and DOCX download passed.")
                if model:
                    print("Real hosted model inference passed.")
            except BaseException:
                for log in logs:
                    print(log.name + ":\n" + log.read_text(errors="replace")[-5000:])
                raise
            finally:
                for child in reversed(children):
                    child.terminate()
                    try:
                        child.wait(timeout=8)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()
