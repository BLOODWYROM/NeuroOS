import http.client
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from neuroos.work_store import WorkStore
from neuroos.work_runtime import WorkRuntime,OllamaGateway
from neuroos_tests.test_work import ScriptedModel,calls,tool

class ExperienceTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.store=WorkStore(self.temp.name)
    def tearDown(self):self.temp.cleanup()
    def test_pause_manual_and_resume(self):
        job=self.store.create("browse",network_allowed=True)
        def pause(job,context):
            self.store.pause(job["id"])
            return calls(tool("create_artifact",name="never.txt",content="not dispatched"))
        WorkRuntime(self.store,ScriptedModel(pause)).run(self.store.claim())
        self.assertEqual(self.store.get(job["id"])["status"],"paused")
        self.assertFalse((self.store.artifact_dir(job["id"])/"never.txt").exists())
        with self.assertRaises(ValueError):self.store.manual_browser(job["id"],tool("create_artifact",name="bad.txt",content="bad"))
        observations=[]
        class Manager:
            def act(self,job_id,research,cancelled,ws,action,args):
                observations.append((job_id,action,args))
                return {"url":args["url"],"observation_id":"observed"}
        self.store.manual_browser(job["id"],tool("browser_navigate",url="https://example.com/"))
        WorkRuntime(self.store,ScriptedModel(),research_enabled=True,browser_manager=Manager()).run(self.store.claim())
        self.assertEqual(self.store.get(job["id"])["status"],"paused")
        self.assertEqual(observations,[(job["id"],"navigate",{"url":"https://example.com/"})])
        self.assertIsNone(self.store.claim())
        self.store.resume(job["id"])
        WorkRuntime(self.store,ScriptedModel({"kind":"answer","text":"Finished","evidence":[]})).run(self.store.claim())
        self.assertEqual(self.store.get(job["id"])["status"],"reported_done")
    def test_stream_frames_and_hidden_reasoning_not_published(self):
        requests=[]
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                req=json.loads(self.rfile.read(int(self.headers["Content-Length"])));requests.append(req)
                self.send_response(200);self.send_header("Content-Type","application/x-ndjson");self.end_headers()
                frames=[{"message":{"thinking":"SECRET THOUGHT","content":"<thi"},"done":False},
                        {"message":{"content":"nk>private</th"},"done":False},
                        {"message":{"content":"ink>Hello "},"done":False},
                        {"message":{"content":"world"},"done":False},
                        {"message":{"content":""},"done":True,"eval_count":5}]
                for frame in frames:self.wfile.write((json.dumps(frame)+"\n").encode());self.wfile.flush()
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        try:
            j=self.store.create("hello",direct_chat=True)
            WorkRuntime(self.store,OllamaGateway("local",port=server.server_port)).run(self.store.claim())
            result=self.store.get(j["id"]);self.assertEqual(result["status"],"answered");self.assertEqual(result["output"],"Hello world")
            self.assertNotIn("private",json.dumps(result));self.assertNotIn("SECRET THOUGHT",json.dumps(result))
            self.assertTrue(requests[0]["stream"])
            self.assertEqual("".join(e["delta"] for e in result["events"] if e["kind"]=="answer_delta"),"Hello world")
            with self.assertRaises(ValueError):self.store.create("bad",direct_chat=True,network_allowed=True)
        finally:server.shutdown();server.server_close();thread.join()
    def test_interrupted_stream_not_completed(self):
        class Model:
            def name_for_job(self,job):return "test"
            def stream_answer(self,job,context):
                yield {"delta":"unfinished"*20}
                raise RuntimeError("interrupted")
        j=self.store.create("hello",direct_chat=True)
        WorkRuntime(self.store,Model()).run(self.store.claim())
        result=self.store.get(j["id"]);self.assertEqual(result["status"],"failed");self.assertIsNone(result["output"])
        self.assertTrue(any(e["kind"]=="answer_delta" for e in result["events"]))
    @unittest.skipUnless(os.name=="posix","POSIX worker lock")
    def test_independent_worker_parallel_jobs(self):
        barrier=threading.Barrier(2)
        class Handler(BaseHTTPRequestHandler):
            def log_message(self,*args):pass
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                try:barrier.wait(timeout=6)
                except threading.BrokenBarrierError:
                    self.send_error(503);return
                raw=json.dumps({"message":{"content":json.dumps({"kind":"answer","text":"parallel","evidence":[]})}}).encode()
                self.send_response(200);self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler);thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        a=self.store.create("first");b=self.store.create("second")
        proc=subprocess.Popen([sys.executable,"-m","neuroos","worker","--work-dir",str(self.store.root),"--model","local","--port",str(server.server_port),"--concurrency","2"],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        try:
            deadline=time.monotonic()+12
            while time.monotonic()<deadline:
                if all(self.store.get(x["id"])["status"]=="answered" for x in (a,b)):break
                if proc.poll() is not None:break
                time.sleep(.2)
            self.assertEqual([self.store.get(x["id"])["status"] for x in (a,b)],["answered","answered"])
        finally:
            proc.terminate()
            try:proc.communicate(timeout=8)
            except subprocess.TimeoutExpired:proc.kill();proc.communicate()
            server.shutdown();server.server_close();thread.join()
