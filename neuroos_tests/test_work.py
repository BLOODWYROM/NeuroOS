"""Work runtime tests use scripted model decisions ONLY in tests; tools/files are real."""
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib.util
import json
import os
import re
import tempfile
import threading
import unittest
from pathlib import Path

from neuroos.server import make_server
from neuroos.work_runtime import OllamaGateway, WorkRuntime, validate_decision
from neuroos.work_store import WorkStore
from neuroos.work_tools import Workspace, validate_call


def tool(tool_name, **args):
    return {"tool": tool_name, "arguments": args}


def calls(*items):
    return {"kind": "tools", "calls": list(items)}


class ScriptedModel:
    def __init__(self, *steps):
        self.steps = iter(steps)

    def name_for(self, effort):
        return "test-only"

    def decide(self, job, context):
        step = next(self.steps)
        return step(job, context) if callable(step) else step


def finish(job, context):
    return {"kind": "answer", "text": "Output created.", "evidence": context["prior_receipt_ids"]}


class WorkTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = WorkStore(Path(self.temp.name) / "work")

    def tearDown(self):
        self.temp.cleanup()

    def run_job(self, *steps, approve=False, effort="medium"):
        job = self.store.create("Create an actual report", effort, approve)
        WorkRuntime(self.store, ScriptedModel(*steps)).run(self.store.claim())
        return self.store.get(job["id"])

    def test_parallel_compute_and_verified_artifact(self):
        j = self.run_job(calls(tool("calculate", expression="6*7"), tool("calculate", expression="10+2")),
                         calls(tool("create_artifact", name="report.md", content="# Report\n42 and 12")), finish)
        self.assertEqual(j["status"], "delivered")
        self.assertEqual([e["result"]["value"] for e in j["events"] if e["kind"]=="receipt" and "value" in e["result"]], ["42","12"])
        ws = Workspace(self.store.artifact_dir(j["id"]))
        self.assertEqual(ws.read("report.md"), b"# Report\n42 and 12")
        self.assertTrue(any(e["kind"]=="verification" for e in j["events"]))

    def test_direct_and_unverified_answers_are_distinct(self):
        j = self.run_job({"kind":"answer","text":"Hello","evidence":[]})
        self.assertEqual(j["status"],"answered")
        j = self.run_job(calls(tool("calculate", expression="10+2")), {"kind":"answer","text":"12","evidence":[]})
        self.assertEqual(j["status"],"reported_done")

    def test_exact_approval_continues_after_restart(self):
        j = self.run_job(calls(tool("create_artifact", name="test.txt", content="real")), approve=True)
        self.assertEqual(j["status"],"awaiting_approval")
        ws = Workspace(self.store.artifact_dir(j["id"]))
        self.assertEqual(ws.list(), [])
        with self.assertRaises(ValueError):
            self.store.decide(j["id"],True,"stale")
        reopened = WorkStore(self.store.root)
        reopened.decide(j["id"], True, j["pending"]["id"])
        WorkRuntime(reopened, ScriptedModel(finish)).run(reopened.claim())
        self.assertEqual(reopened.get(j["id"])["status"],"delivered")
        self.assertEqual(ws.read("test.txt"),b"real")
        with self.assertRaises(ValueError):
            self.store.decide(j["id"],True,j["pending"]["id"])

    def test_decline_and_cancel(self):
        j = self.run_job(calls(tool("create_artifact",name="note.txt",content="no")),approve=True)
        self.assertEqual(self.store.decide(j["id"],False,j["pending"]["id"])["status"],"cancelled")
        j = self.store.create("queued")
        self.assertEqual(self.store.cancel(j["id"])["status"],"cancelled")
        self.assertIsNone(self.store.claim())

    def test_cancellation_during_model_request_prevents_dispatch(self):
        def cancel(job, context):
            self.store.cancel(job["id"])
            return calls(tool("create_artifact",name="no.txt",content="no"))
        j = self.run_job(cancel)
        self.assertEqual(j["status"],"cancelled")
        self.assertEqual(Workspace(self.store.artifact_dir(j["id"])).list(),[])

    def test_interrupted_job_explicit_resume(self):
        j = self.store.create("resume")
        self.store.claim()
        reopened=WorkStore(self.store.root)
        reopened.recover_interrupted()
        self.assertEqual(reopened.get(j["id"])["status"],"interrupted")
        self.assertIsNone(reopened.claim())
        reopened.resume(j["id"])
        WorkRuntime(reopened,ScriptedModel({"kind":"answer","text":"Resumed","evidence":[]})).run(reopened.claim())
        self.assertEqual(reopened.get(j["id"])["status"],"answered")

    def test_path_traversal_symlink_and_overwrite(self):
        j=self.store.create("files")
        ws=Workspace(self.store.artifact_dir(j["id"]))
        for filename in ("../secret.txt","/etc/passwd","foo/bar.txt",".hidden.txt"):
            with self.assertRaises(ValueError):
                ws.create(filename,b"x")
        ws.create("safe.txt",b"before")
        with self.assertRaises(FileExistsError):
            ws.create("safe.txt",b"after")
        self.assertEqual(ws.read("safe.txt"),b"before")
        other=Path(self.temp.name)/"outside.txt";other.write_text("outside")
        os.symlink(other,ws.directory/"link.txt")
        with self.assertRaises(OSError):
            ws.read("link.txt")
        self.assertNotIn("link.txt",[f["name"] for f in ws.list()])

    def test_failed_tool_replan_and_invalid_evidence(self):
        j=self.run_job(calls(tool("calculate",expression="1/0")),
                       {"kind":"answer","text":"Made it up","evidence":[987654]},
                       calls(tool("calculate",expression="6/2")),finish)
        self.assertEqual(j["status"],"delivered")
        self.assertTrue(any(e["kind"]=="invalid_decision" for e in j["events"]))
        self.assertTrue(any(e["kind"]=="receipt" and not e["ok"] for e in j["events"]))

    def test_changed_artifact_does_not_verify(self):
        def tamper(job, context):
            path=self.store.artifact_dir(job["id"])/"report.txt"
            path.write_text("changed")
            return finish(job,context)
        j=self.run_job(calls(tool("create_artifact",name="report.txt",content="expected")),tamper,
                       {"kind":"blocked","text":"Artifact was changed"})
        self.assertEqual(j["status"],"blocked")
        self.assertTrue(any(e["kind"]=="invalid_decision" for e in j["events"]))

    def test_models_cannot_invent_tools_or_arguments(self):
        for call in [tool("shell",command="ls"),tool("calculate",expression="2+2",extra="no")]:
            with self.assertRaises(ValueError):
                validate_call(call)
        with self.assertRaises(ValueError):
            validate_decision(calls(tool("create_artifact", name="a.txt",content="x"),tool("calculate",expression="1")))
        j=self.run_job(*([{"kind":"unknown"}]*4),effort="instant")
        self.assertEqual(j["status"],"failed")

    @unittest.skipUnless(all(importlib.util.find_spec(n) for n in ("docx","openpyxl","pptx","reportlab","pypdf")), "Install documents extra")
    def test_real_office_files(self):
        j=self.run_job(
            calls(tool("create_document", name="report.docx", title="Report", sections=[{"heading":"Findings","text":"One result."}])),
            calls(tool("create_document", name="report.pdf", title="Report", sections=[{"heading":"Findings","text":"One result."}])),
            calls(tool("create_document", name="report.pptx", title="Report", sections=[{"heading":"Findings","text":"One result."}])),
            calls(tool("create_spreadsheet",name="report.xlsx",rows=[["Metric","Value"],["Count",42],["Literal","=1+1"]])),finish)
        self.assertEqual(j["status"],"delivered")
        ws=Workspace(self.store.artifact_dir(j["id"]))
        self.assertEqual(len(ws.list()),4)
        self.assertTrue(ws.read("report.pdf").startswith(b"%PDF-"))
        from openpyxl import load_workbook
        book=load_workbook(ws.directory/"report.xlsx")
        self.assertEqual(book.active["B3"].data_type,"s")
        self.assertEqual(book.active["B2"].value,42)
        book.close()

    def test_repeated_calculation_reuses_receipt_without_skipping_next_step(self):
        first = tool("calculate", expression="17*3")
        def follow_up(job, context):
            self.assertIn("already succeeded", context["recent_errors"][-1])
            self.assertEqual(len(context["prior_receipt_ids"]), 1)
            self.assertEqual(context["observations_untrusted"][0]["expression"], "17*3")
            return calls(first, tool("calculate", expression="51+6"))
        job = self.run_job(calls(first), calls(first), follow_up,
                           calls(tool("create_artifact", name="answer.txt", content="57")), finish)
        self.assertEqual(job["status"], "delivered")
        calculations = [e["result"]["value"] for e in job["events"]
                        if e["kind"] == "receipt" and e["tool"] == "calculate"]
        self.assertEqual(calculations, ["51", "57"])
        self.assertEqual(Workspace(self.store.artifact_dir(job["id"])).read("answer.txt"), b"57")

    def test_repeating_model_cannot_claim_unfinished_objective(self):
        same = calls(tool("calculate", expression="9+4"))
        job = self.run_job(*([same] * 4), effort="instant")
        self.assertEqual(job["status"], "failed")
        self.assertEqual(sum(e["kind"] == "receipt" for e in job["events"]), 1)
        self.assertFalse(any(e["kind"] == "verification" for e in job["events"]))

    def test_gateway_routes_and_runs_real_http_contract(self):
        requests = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.path, payload))
                context = json.loads(payload["messages"][1]["content"])
                decision = (calls(tool("calculate", expression="7*6")) if not context["prior_receipt_ids"]
                            else {"kind":"answer","text":"42","evidence":context["prior_receipt_ids"]})
                body=json.dumps({"message":{"content":json.dumps(decision)}}).encode()
                self.send_response(200)
                self.send_header("Content-Length",str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            j=self.store.create("Calculate 7*6","high")
            gateway=OllamaGateway("base",{"high":"large"},server.server_port)
            WorkRuntime(self.store,gateway).run(self.store.claim())
            final=self.store.get(j["id"])
            self.assertEqual((final["status"],final["model"],final["output"]),("delivered","large","42"))
            self.assertEqual(len(requests),2)
            messages = requests[1][1]["messages"]
            self.assertEqual(json.loads(messages[-2]["content"])["calls"][0]["arguments"], {"expression":"7*6"})
            receipt = next(e for e in final["events"] if e["kind"] == "receipt")
            self.assertEqual(json.loads(messages[-1]["content"])["completed_calculation"],
                             {"value":"42","receipt_id":receipt["seq"]})
            self.assertTrue(all(path=="/api/chat" and req["model"]=="large" for path,req in requests))
        finally:
            server.shutdown();server.server_close();thread.join()

    def test_http_queue_token_and_download(self):
        server,controller=make_server(0,":memory:",str(self.store.root))
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        def request(method,path,data=None,headers=None):
            conn=http.client.HTTPConnection("127.0.0.1",server.server_port,timeout=5)
            try:
                conn.request(method,path,json.dumps(data) if data is not None else None,headers or {})
                r=conn.getresponse();return r.status,r.read(),dict(r.getheaders())
            finally:conn.close()
        try:
            _,html,_=request("GET","/")
            token=re.search(rb'name="neuroos-token" content="([^"]+)"',html).group(1).decode()
            headers={"X-NeuroOS-Token":token,"Content-Type":"application/json","Origin":f"http://127.0.0.1:{server.server_port}"}
            self.assertEqual(request("GET","/api/work/jobs")[0],403)
            code,body,_=request("POST","/api/work/jobs",{"goal":"Write","effort":"medium","approve_writes":False},headers)
            self.assertEqual(code,201)
            j=json.loads(body)
            WorkRuntime(self.store,ScriptedModel(calls(tool("create_artifact",name="file.txt",content="actual")),finish)).run(self.store.claim())
            path="/api/work/jobs/"+j["id"]
            code,body,_=request("GET",path,headers=headers)
            self.assertEqual(json.loads(body)["status"],"delivered")
            self.assertEqual(request("GET",path+"/files/file.txt")[0],403)
            code,body,h=request("GET",path+"/files/file.txt",headers=headers)
            self.assertEqual((code,body),(200,b"actual"))
            self.assertIn("attachment",h["Content-Disposition"])
            self.assertEqual(request("GET",path+"/files/%2e%2e%2fsecret.txt",headers=headers)[0],400)
        finally:
            server.shutdown();server.server_close();thread.join();controller.memory.close()
