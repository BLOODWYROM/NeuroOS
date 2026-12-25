import base64
import hashlib
import json
import http.client
import re
import tempfile
import threading
import unittest
from pathlib import Path
from neuroos.personal import PersonalStore
from neuroos.work_store import WorkStore
from neuroos.work_runtime import WorkRuntime, OllamaGateway, validate_decision
from neuroos.components import validate_components
from neuroos.connectors import GitHubReader
from neuroos.research import Response
from neuroos.server import make_server
from neuroos_tests.test_work import ScriptedModel

ANSWER={"kind":"answer","text":"Finished","evidence":[]}

class PersonalTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.store=WorkStore(Path(self.temp.name)/"work")
        self.personal=PersonalStore(self.store)
        self.a=self.personal.save_agent("Helper","Use concise answers")
        self.b=self.personal.save_agent("Other","Different scope")
    def tearDown(self):
        self.temp.cleanup()
    def test_memory_opt_in_scope_and_edit(self):
        m=self.personal.save_memory("global","Project apple budget")
        self.personal.save_memory("agent:"+self.a["id"],"Apple delivery")
        self.personal.save_memory("agent:"+self.b["id"],"Apple private")
        def inspect(job,context):
            self.assertEqual(context["assistant_instructions"],"Use concise answers")
            self.assertEqual(len(context["memory"]),2)
            self.assertFalse(any("private" in x["content"] for x in context["memory"]))
            return ANSWER
        j=self.store.create("apple",agent_id=self.a["id"],memory_enabled=True)
        WorkRuntime(self.store,ScriptedModel(inspect)).run(self.store.claim())
        self.assertEqual(self.store.get(j["id"])["status"],"answered")
        self.personal.save_memory("global","Edited",m["id"])
        self.personal.delete_memory(m["id"])
        self.assertEqual(len(self.personal.retrieve("apple",self.a["id"])["entries"]),1)
        j=self.store.create("apple",agent_id=self.a["id"])
        def off(job,context):
            self.assertEqual(context["memory"],[])
            return ANSWER
        WorkRuntime(self.store,ScriptedModel(off)).run(self.store.claim())
        self.assertEqual(self.store.get(j["id"])["status"],"answered")
    def test_project_memory_scope_and_thread(self):
        project=self.personal.create_project("Development")
        other=self.personal.create_project("Private")
        self.personal.save_memory("project:"+project["id"],"Project apple notes")
        self.personal.save_memory("project:"+other["id"],"Apple secret")
        j=self.store.create("apple",project_id=project["id"],memory_enabled=True)
        def check(job,context):
            self.assertEqual([x["content"] for x in context["memory"]],["Project apple notes"])
            return ANSWER
        WorkRuntime(self.store,ScriptedModel(check)).run(self.store.claim())
        self.assertEqual(self.store.get(j["id"])["status"],"answered")
        with self.assertRaises(ValueError):self.store.create("cross project",project_id=other["id"],parent_id=j["id"])
        with self.assertRaises(ValueError):self.personal.delete_project(project["id"])
        self.store.delete_job(j["id"]);self.personal.delete_project(project["id"])
        self.assertEqual(self.personal.retrieve("apple",project_id=project["id"])["entries"],[])
    def test_hybrid_and_fallback(self):
        self.personal.save_memory("global","Vehicle")
        class Embed:
            def embed(self,inputs):return [[1,0] for x in inputs]
        self.assertEqual(self.personal.retrieve("car",embedding=Embed())["mode"],"hybrid")
        self.assertEqual(len(self.personal.retrieve("car",embedding=Embed())["entries"]),1)
        class Broken:
            def embed(self,inputs):raise OSError("offline")
        self.assertEqual(self.personal.retrieve("Vehicle",embedding=Broken())["mode"],"lexical (embedding unavailable)")
    def test_conversation_scope(self):
        j=self.store.create("first",agent_id=self.a["id"])
        with self.assertRaises(ValueError):self.store.create("premature",agent_id=self.a["id"],parent_id=j["id"])
        WorkRuntime(self.store,ScriptedModel(ANSWER)).run(self.store.claim())
        with self.assertRaises(ValueError):self.store.create("foreign",agent_id=self.b["id"],parent_id=j["id"])
        n=self.store.create("follow up",agent_id=self.a["id"],parent_id=j["id"])
        self.assertEqual(self.store.conversation(n["id"])[0]["output"],"Finished")
    def test_scheduler_durability_and_no_overlap(self):
        self.personal.create_schedule(self.a["id"],"check report","medium",900)
        due=self.personal.list()["schedules"][0]["next_run"]
        self.assertEqual(self.personal.enqueue_due(due-.01),[])
        ids=self.personal.enqueue_due(due)
        self.assertEqual(len(ids),1)
        reopened=PersonalStore(WorkStore(self.store.root))
        self.assertEqual(reopened.enqueue_due(due+901),[])
        WorkRuntime(self.store,ScriptedModel(ANSWER)).run(self.store.claim())
        self.assertEqual(len(reopened.enqueue_due(due+1802)),1)
        reopened.disable_agent(self.a["id"])
        self.assertEqual(reopened.enqueue_due(due+99999),[])
        self.assertEqual(self.store.get(ids[0])["agent_instructions"],"Use concise answers")
    def test_model_allowlist_and_components(self):
        gateway=OllamaGateway("llama",{"high":"reasoning"},allowed_models=["other"])
        self.assertEqual(gateway.name_for_job({"effort":"high"}),"reasoning")
        self.assertEqual(gateway.name_for_job({"effort":"medium","requested_model":"other"}),"other")
        with self.assertRaises(ValueError):gateway.name_for_job({"effort":"high","requested_model":"unknown"})
        component={"type":"bars","title":"Results","items":[{"label":"A","value":2}]}
        with self.assertRaises(ValueError):validate_components([{"type":"html","title":"unsafe","html":"<script>"}])
        with self.assertRaises(ValueError):validate_components([{**component,"items":[{"label":"A","value":float("nan")}]}])
        j=self.store.create("chart")
        WorkRuntime(self.store,ScriptedModel({**ANSWER,"components":[component]})).run(self.store.claim())
        self.assertEqual(next(e["components"] for e in self.store.get(j["id"])["events"] if e["kind"]=="components"),[component])
    def test_connector_scope_no_exfiltration(self):
        with self.assertRaises(ValueError):self.store.create("both",network_allowed=True,connector_allowed=True)
        j=self.store.create("private",connector_allowed=True)
        WorkRuntime(self.store,ScriptedModel(ANSWER)).run(self.store.claim())
        with self.assertRaises(ValueError):self.store.create("web",parent_id=j["id"],network_allowed=True)
        raw=b"hello\nworld"
        blob=hashlib.sha1(b"blob "+str(len(raw)).encode()+b"\0"+raw).hexdigest()
        commit="a"*40;tree="b"*40
        class Transport:
            def request(self,url,**kwargs):
                assert url.startswith("https://api.github.com/repos/owner/repo/")
                assert kwargs["redirects"]==0
                assert kwargs["headers"]["Authorization"]=="Bearer test_token"
                if "/commits/" in url:data={"sha":commit,"tree":{"sha":tree}}
                elif "/trees/" in url:data={"tree":[{"path":"hello.txt","type":"blob","mode":"100644","sha":blob,"size":len(raw)},{"path":"alias","type":"blob","mode":"120000","sha":blob,"size":len(raw)}]}
                else:data={"sha":blob,"size":len(raw),"encoding":"base64","content":base64.b64encode(raw).decode()}
                return Response(url,200,"application/json",json.dumps(data).encode())
        repo=GitHubReader("owner/repo",commit,"test_token",Transport())
        self.assertEqual(repo.tree()["paths"],["hello.txt"])
        self.assertEqual(repo.read("hello.txt",1,2)["content"],"hello\nworld")
        with self.assertRaises(ValueError):repo.read("alias",1,2)
        with self.assertRaises(ValueError):repo.read("../secret",1,2)
    def test_real_http_personal_and_sse(self):
        server,controller=make_server(0,":memory:",str(self.store.root))
        port=server.server_port
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        def req(method,path,data=None,headers=None):
            conn=http.client.HTTPConnection("127.0.0.1",port,timeout=5)
            try:
                conn.request(method,path,json.dumps(data) if data is not None else None,headers or {})
                r=conn.getresponse();return r.status,r.read()
            finally:conn.close()
        try:
            token=re.search(rb'name="neuroos-token" content="([^"]+)"',req("GET","/")[1]).group(1).decode()
            h={"X-NeuroOS-Token":token,"Origin":f"http://127.0.0.1:{port}","Content-Type":"application/json"}
            self.assertEqual(req("GET","/api/work/personal")[0],403)
            self.assertEqual(req("GET","/api/work/personal",headers=h)[0],200)
            self.assertEqual(req("POST","/api/work/memory",{"scope":"global","content":"Saved"},h)[0],200)
            code,body=req("POST","/api/work/jobs",{"goal":"Hello","effort":"medium","approve_writes":False,"agent_id":self.a["id"],"memory_enabled":True},h)
            self.assertEqual(code,201)
            j=json.loads(body)
            WorkRuntime(self.store,ScriptedModel(ANSWER)).run(self.store.claim())
            code,body=req("GET","/api/work/jobs/"+j["id"]+"/events?since=0",headers=h)
            self.assertEqual(code,200);self.assertIn(b"data:",body);self.assertIn(b"answered",body)
        finally:
            server.shutdown();server.server_close();thread.join();controller.memory.close()
