import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs,urlsplit
from neuroos.oauth import OAuthConfig,OAuthService,PROVIDERS,WRITE_SCOPES
from neuroos.vault import Vault,create_key
from neuroos.work_store import WorkStore
from neuroos.work_runtime import WorkRuntime
from neuroos_tests.test_work import ScriptedModel, calls, tool, finish


class Transport:
    """Contract fixture, not a live provider account."""
    def __init__(self,granted=True):
        self.granted=granted;self.requests=[];self.name="gmail";self.draft=None;self.event=None
    def request(self,method,url,headers=None,body=None,**kwargs):
        self.requests.append((method,url,body))
        if url.endswith("/token"):
            scopes=list(PROVIDERS[self.name].scopes)
            if self.granted:scopes.append(WRITE_SCOPES[self.name])
            return {"access_token":"test-token","refresh_token":"test-refresh","expires_in":3600,"scope":" ".join(scopes)}
        if method=="POST" and url.endswith("/drafts"):
            self.draft=json.loads(body)["message"]["raw"]
            return {"id":"draft123"}
        if method=="GET" and "/drafts/draft123" in url:
            return {"id":"draft123","message":{"labelIds":["DRAFT"],"raw":self.draft}}
        if method=="POST" and "/events?sendUpdates=none" in url:
            self.event=json.loads(body);return {"id":self.event["id"]}
        if method=="GET" and "/events/" in url:
            return self.event
        raise AssertionError("Unexpected provider endpoint")


class ConnectorWriteTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name);key=self.root/"key";create_key(key)
        self.vault=Vault(self.root,key);self.transport=Transport()
        apps={name:{"client_id":"client","client_secret":"secret"} for name in ("gmail","calendar")}
        self.service=OAuthService(OAuthConfig("https://floki.example",apps,["gmail","calendar"]),self.vault,self.transport)
    def connect(self,name):
        self.transport.name=name
        url=self.service.begin(name,"session")
        state=parse_qs(urlsplit(url).query)
        self.assertIn(WRITE_SCOPES[name],state["scope"][0])
        self.service.finish(state["state"][0],"code","session")

    def test_gmail_draft_requires_scope_job_opt_in_and_exact_approval(self):
        self.connect("gmail")
        store=WorkStore(self.root/"work")
        job=store.create("draft",connected_provider="gmail",connected_write_allowed=True)
        arguments=json.dumps({"to":"person@example.com","subject":"Test","body":"A draft, not a send."})
        command=tool("connected_create",operation="create_draft",arguments_json=arguments)
        runtime=WorkRuntime(store,ScriptedModel(calls(command),finish),oauth_service=self.service)
        runtime.run(store.claim())
        waiting=store.get(job["id"])
        self.assertEqual(waiting["status"],"awaiting_approval")
        self.assertIsNone(self.transport.draft)
        store.decide(job["id"],True,waiting["pending"]["id"])
        runtime.run(store.claim())
        result=store.get(job["id"])
        self.assertEqual(result["status"],"delivered")
        receipt=next(e for e in result["events"] if e["kind"]=="receipt")
        self.assertTrue(receipt["result"]["confirmed"])
        self.assertEqual(receipt["result"]["resource_id"],"draft123")
        self.assertFalse(any("/send" in x[1] for x in self.transport.requests))
        self.assertNotIn("test-token",json.dumps(result))
        # A read-only objective cannot even propose the write tool.
        read_only=store.create("read only",connected_provider="gmail")
        def inspect_tools(job,context):
            self.assertNotIn("connected_create",{t["name"] for t in context["tools"]})
            return {"kind":"answer","text":"read only","evidence":[]}
        WorkRuntime(store,ScriptedModel(inspect_tools),oauth_service=self.service).run(store.claim())
        self.assertEqual(store.get(read_only["id"])["status"],"answered")

    def test_approved_write_cannot_follow_account_switch(self):
        self.connect("gmail")
        store=WorkStore(self.root/"work")
        connection=self.service.connection_id("gmail")
        job=store.create("draft",connected_provider="gmail",connected_write_allowed=True,connection_id=connection)
        args=json.dumps({"to":"person@example.com","subject":"Test","body":"draft"})
        command=tool("connected_create",operation="create_draft",arguments_json=args)
        runtime=WorkRuntime(store,ScriptedModel(calls(command),finish),oauth_service=self.service)
        runtime.run(store.claim())
        pending=store.get(job["id"])["pending"]
        store.decide(job["id"],True,pending["id"])
        self.service.disconnect("gmail")
        self.connect("gmail")
        runtime.run(store.claim())
        result=store.get(job["id"])
        self.assertEqual(result["status"],"blocked")
        self.assertIsNone(self.transport.draft)
        self.assertIsNone(result["pending"])
        with self.assertRaises(ValueError):
            store.create("continue",connected_provider="gmail",parent_id=job["id"],
                         connection_id=self.service.connection_id("gmail"))

    def test_refresh_preserves_connection_and_approved_account(self):
        self.connect("gmail")
        original=self.service.connection_id("gmail")
        writer=self.service.writer("gmail","job")
        old=self.vault.read("provider-gmail")
        old["expires"]=1
        self.vault.save("provider-gmail",old)
        args=json.dumps({"to":"person@example.com","subject":"Test","body":"draft"})
        self.assertTrue(writer.create("create_draft",args)["confirmed"])
        self.assertEqual(self.service.connection_id("gmail"),original)

    def test_calendar_creates_no_guests_and_verifies_readback(self):
        self.connect("calendar")
        writer=self.service.writer("calendar","job")
        args={"title":"Focus work","start":"2027-01-02T12:00:00+05:30","end":"2027-01-02T13:00:00+05:30","description":"Personal"}
        result=writer.create("create_personal_event",json.dumps(args))
        self.assertTrue(result["confirmed"])
        self.assertEqual(self.transport.event["summary"],"Focus work")
        self.assertNotIn("attendees",self.transport.event)
        with self.assertRaises(ValueError):writer.create("create_personal_event",json.dumps({**args,"attendees":["person@example.com"]}))

    def test_revocation_missing_scope_and_invalid_operation_fail_closed(self):
        self.transport.granted=False;self.connect("gmail")
        self.assertFalse(self.service.write_allowed("gmail"))
        with self.assertRaises(ValueError):self.service.writer("gmail","job")
        self.transport.granted=True;self.connect("gmail")
        writer=self.service.writer("gmail","job")
        with self.assertRaises(ValueError):writer.create("send_email","{}")
        self.service.disconnect("gmail")
        with self.assertRaises(ValueError):writer.create("create_draft",json.dumps({"to":"a@example.com","subject":"x","body":"y"}))
        self.assertIsNone(self.transport.draft)


class DriveUploadTransport(Transport):
    def __init__(self):
        super().__init__();self.name="drive";self.upload=None;self.corrupt=False
    def request(self,method,url,headers=None,body=None,**kwargs):
        from email.parser import BytesParser
        from email.policy import default
        if url.endswith("/token"):return super().request(method,url,headers,body,**kwargs)
        self.requests.append((method,url,body))
        if method=="GET" and "/generateIds?" in url:return {"ids":["file-generated-1"]}
        if method=="POST" and "/upload/drive/v3/files?" in url:
            assert "ignoreDefaultVisibility=true" in url
            raw=("Content-Type: "+headers["Content-Type"]+"\r\nMIME-Version: 1.0\r\n\r\n").encode()+body
            parts=list(BytesParser(policy=default).parsebytes(raw).iter_parts())
            assert len(parts)==2
            self.upload=(json.loads(parts[0].get_payload(decode=True)),parts[1].get_payload(decode=True))
            return {"id":"file-generated-1"}
        if method=="GET" and "/files/file-generated-1?fields=" in url:
            meta,data=self.upload
            return {**meta,"size":str(len(data)),"trashed":False,"ownedByMe":True}
        if method=="GET" and "/files/file-generated-1?alt=media" in url:
            assert kwargs.get("binary")
            return b"wrong bytes" if self.corrupt else self.upload[1]
        raise AssertionError("Unexpected Drive endpoint")


class DriveUploadTests(unittest.TestCase):
    def test_drive_requires_exact_approval_and_verifies_real_multipart_bytes(self):
        import hashlib
        from neuroos.work_tools import Workspace
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);key=root/"key";create_key(key);transport=DriveUploadTransport()
            config=OAuthConfig("https://floki.example",{"drive":{"client_id":"client","client_secret":"secret"}},["drive"])
            service=OAuthService(config,Vault(root,key),transport)
            query=parse_qs(urlsplit(service.begin("drive","session")).query)
            self.assertIn(WRITE_SCOPES["drive"],query["scope"][0])
            service.finish(query["state"][0],"code","session")
            store=WorkStore(root/"work");job=store.create("Save generated report",connected_provider="drive",connected_write_allowed=True)
            ws=Workspace(store.artifact_dir(job["id"]));raw=b"Report data\n"
            art=ws.create("report.txt",raw)
            upload=tool("connected_upload",name=art["name"],expected_sha=art["sha256"])
            def propose(job,context):
                names={x["name"] for x in context["tools"]}
                self.assertIn("connected_upload",names);self.assertNotIn("connected_create",names)
                return calls(upload)
            runtime=WorkRuntime(store,ScriptedModel(propose,finish),oauth_service=service)
            runtime.run(store.claim());waiting=store.get(job["id"])
            self.assertEqual(waiting["status"],"awaiting_approval");self.assertIsNone(transport.upload)
            store.decide(job["id"],True,waiting["pending"]["id"]);runtime.run(store.claim())
            result=store.get(job["id"]);self.assertEqual(result["status"],"delivered")
            receipt=next(e["result"] for e in result["events"] if e["kind"]=="receipt")
            self.assertTrue(receipt["confirmed"]);self.assertEqual(receipt["sha256"],hashlib.sha256(raw).hexdigest())
            self.assertEqual(transport.upload[1],raw)
            self.assertEqual(set(transport.upload[0]),{"id","name","mimeType"})
            self.assertNotIn("test-token",json.dumps(result))
            writer=service.writer("drive",job["id"])
            with self.assertRaises(ValueError):writer.upload_artifact("report.txt",raw,"0"*64)
            with self.assertRaises(ValueError):writer.upload_artifact("unsafe.html",raw,art["sha256"])
            transport.corrupt=True
            with self.assertRaisesRegex(RuntimeError,"not independently confirmed"):
                writer.upload_artifact("report.txt",raw,art["sha256"])
            service.disconnect("drive")
            with self.assertRaises(ValueError):writer.upload_artifact("report.txt",raw,art["sha256"])
