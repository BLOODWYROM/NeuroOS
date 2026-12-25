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
