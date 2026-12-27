import http.client
import json
import re
import tempfile
import threading
import unittest

from neuroos.server import make_server
from neuroos.work_store import WorkStore
from neuroos.work_runtime import WorkRuntime
from neuroos_tests.test_work import ScriptedModel, calls, tool, finish


class NativeVoiceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = WorkStore(self.tmp.name)
        self.server, self.controller = make_server(0, ":memory:", self.tmp.name)
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.controller.memory.close)
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join, 5)
        self.addCleanup(self.server.shutdown)
        code, html = self.request("GET", "/")
        self.assertEqual(code, 200)
        self.headers = {"Origin":f"http://127.0.0.1:{self.server.server_port}",
                        "Content-Type":"application/json",
                        "X-NeuroOS-Token":re.search(rb'name="neuroos-token" content="([^"]+)"',html).group(1).decode()}

    def request(self, method, path, data=None, auth=False):
        conn = http.client.HTTPConnection("127.0.0.1",self.server.server_port,timeout=5)
        try:
            conn.request(method,path,json.dumps(data) if data is not None else None,
                         self.headers if auth else {"Content-Type":"application/json"})
            response=conn.getresponse()
            raw=response.read()
            return response.status, raw if path == "/" else json.loads(raw)
        finally:
            conn.close()

    def create(self, goal, mode="auto", parent=None):
        code, result = self.request("POST","/api/work/voice",{"goal":goal,"mode":mode,"parent_id":parent},True)
        self.assertEqual(code,201,result)
        return self.store.get(result["id"])

    def state(self, job):
        code, result=self.request("GET",f'/api/work/jobs/{job["id"]}/native',auth=True)
        self.assertEqual(code,200,result)
        return result

    def test_voice_calculation_is_real_and_keeps_context(self):
        goal="Calculate 6 * 7"
        code,_=self.request("POST","/api/work/voice",{"goal":goal,"mode":"auto","parent_id":None})
        self.assertEqual(code,403)
        job=self.create(goal)
        code,_=self.request("GET",f'/api/work/jobs/{job["id"]}/native')
        self.assertEqual(code,403)
        WorkRuntime(self.store,None).run(self.store.claim())
        result=self.state(job)
        self.assertTrue(result["terminal"])
        self.assertEqual(result["status"],"delivered")
        self.assertIn("42",result["answer"])
        self.assertIn("Completed calculate",result["activity"])
        child=self.create("Explain that result",parent=job["id"])
        self.assertEqual(child["parent_id"],job["id"])

    def test_voice_intents_are_scoped_and_never_enable_connectors(self):
        code=self.create("Write and run a Python program")
        self.assertIsNotNone(self.store.repository_dir(code["id"]))
        self.assertFalse(code["network_allowed"])
        self.store.cancel(code["id"])
        child=self.create("Run the code again",parent=code["id"])
        self.assertIsNotNone(self.store.repository_dir(child["id"]))
        self.assertFalse(child["network_allowed"])
        self.store.cancel(child["id"])
        research=self.create("Deep research the latest AI news with citations",parent=child["id"])
        self.assertTrue(research["network_allowed"])
        self.assertTrue(research["deep_research"])
        self.assertIsNone(research["parent_id"])
        self.assertFalse(research["connected_write_allowed"])
        self.assertFalse(research["external_model_allowed"])

    def test_exact_approval_and_stop(self):
        job=self.create("Type a search into a website","web")
        j=self.store.claim()
        call={"tool":"browser_type","arguments":{"element_id":"field","text":"Floki","observation_id":"one"}}
        self.store.update(j["id"],"running","awaiting_approval","Review action",
                          pending={"id":"exact-checkpoint","call":call,"approved":False})
        state=self.state(job)
        self.assertEqual(state["pending"]["call"],call)
        path=f'/api/work/jobs/{job["id"]}/approve'
        code,_=self.request("POST",path,{"allowed":True,"approval_id":"stale"},True)
        self.assertEqual(code,400)
        code,_=self.request("POST",path,{"allowed":False,"approval_id":"exact-checkpoint"},True)
        self.assertEqual(code,200)
        self.assertEqual(self.state(job)["status"],"cancelled")
        self.assertIsNone(self.state(job)["pending"])

    def test_voice_stop_before_admission_is_durable(self):
        request="1"*32
        body={"goal":"Write and run a Python program","mode":"code","parent_id":None,"request_id":request}
        self.assertEqual(self.request("POST","/api/work/voice/stop",{"request_id":request})[0],403)
        self.assertEqual(self.request("POST","/api/work/voice/stop",{"request_id":request},True)[0],200)
        self.assertEqual(self.request("POST","/api/work/voice",body,True)[0],400)
        self.assertIsNone(WorkStore(self.tmp.name).claim())
        self.assertFalse(any((self.store.root/"repositories").glob("*")))
        # A later, independent task still works.
        other=self.create("Calculate 6 * 7")
        self.assertEqual(self.store.claim()["id"],other["id"])

    def test_voice_stop_running_and_pending_approval(self):
        for index,waiting in enumerate((False,True)):
            request=str(index+2)*32
            body={"goal":"Open a website","mode":"web","parent_id":None,"request_id":request}
            code,data=self.request("POST","/api/work/voice",body,True)
            self.assertEqual(code,201,data)
            job=self.store.claim()
            self.assertEqual(job["id"],data["id"])
            if waiting:
                self.store.update(job["id"],"running","awaiting_approval","Review",
                                  pending={"id":"review","call":{"tool":"browser_type"},"approved":False})
            code,result=self.request("POST","/api/work/voice/stop",{"request_id":request},True)
            self.assertEqual(code,200)
            self.assertEqual(result["status"],"cancelled" if waiting else "cancel_requested")
            self.assertIsNone(self.store.get(job["id"])["pending"])
            self.assertEqual(self.request("POST","/api/work/voice",body,True)[0],400)
            self.assertEqual(self.request("POST",f'/api/work/jobs/{job["id"]}/approve',
                                          {"allowed":True,"approval_id":"review"},True)[0],400)
            self.assertFalse(WorkRuntime(self.store,None).active(job["id"]))
            self.assertEqual(self.state(job)["status"],"cancelled")
            self.assertEqual(self.request("POST","/api/work/voice/stop",{"request_id":request},True)[1]["status"],"cancelled")
