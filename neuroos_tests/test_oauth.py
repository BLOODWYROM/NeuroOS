import json
import tempfile
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs,urlsplit
from neuroos.oauth import OAuthConfig,OAuthService,OPERATIONS
from neuroos.vault import Vault,create_key
from neuroos.work_store import WorkStore
from neuroos.work_runtime import WorkRuntime
from neuroos_tests.test_work import ScriptedModel,calls,tool,finish

class FixtureTransport:
    def __init__(self):self.requests=[]
    def request(self,method,url,headers=None,body=None,**kw):
        self.requests.append((method,url,headers,body,kw))
        if url.endswith("/token") or "oauth.v2.access" in url:
            if "slack.com" in url:
                return {"ok":True,"authed_user":{"access_token":"slack_secret","scope":"channels:read,channels:history,groups:read,groups:history"}}
            return {"access_token":"private_access","refresh_token":"private_refresh","expires_in":3600}
        if "slack.com" in url:return {"ok":True,"channels":[{"id":"ABC","name":"test"}]}
        return {"items":[{"id":"observed","name":"content"}]}

class OAuthTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();root=Path(self.temp.name)
        key=root/"key";create_key(key);self.vault=Vault(root,key);self.transport=FixtureTransport()
        self.config=OAuthConfig("https://floki.example",{k:{"client_id":"client","client_secret":"secret"} for k in OPERATIONS})
        self.service=OAuthService(self.config,self.vault,self.transport)
    def tearDown(self):self.temp.cleanup()
    def connect(self,provider,session="csrf"):
        url=self.service.begin(provider,session);state=parse_qs(urlsplit(url).query)["state"][0]
        self.assertEqual(self.service.finish(state,"authcode",session),provider)
        return url,state
    def test_oauth_state_pkce_replay_revocation(self):
        url,state=self.connect("gmail")
        self.assertEqual(parse_qs(urlsplit(url).query)["code_challenge_method"],["S256"])
        self.assertNotIn("secret",url)
        self.assertIn(b"code_verifier",self.transport.requests[-1][3])
        self.assertNotIn(b"private_access",self.vault.path.read_bytes())
        with self.assertRaises(ValueError):self.service.finish(state,"replay","csrf")
        url=self.service.begin("drive","right")
        with self.assertRaises(ValueError):self.service.finish(parse_qs(urlsplit(url).query)["state"][0],"authcode","wrong")
        self.service.disconnect("gmail")
        with self.assertRaises(RuntimeError):self.service.token("gmail")
    def test_all_provider_paths_and_read_only(self):
        for name in OPERATIONS:self.connect(name)
        for provider,op in [("gmail","list_messages"),("drive","list_files"),("calendar","list_events"),("microsoft","list_messages"),("slack","list_channels"),("notion","search_pages")]:
            r=self.service.reader(provider)
            self.assertIn("content",r.read(op,""))
            with self.assertRaises(ValueError):r.read("send_message","")
            with self.assertRaises(ValueError):r.read(op,"https://evil.example")
        self.assertEqual(self.transport.requests[-1][0:2],("POST","https://api.notion.com/v1/search"))
    def test_refresh_and_work_scope(self):
        self.connect("gmail")
        record=self.vault.read("provider-gmail");record["expires"]=time.time()-10;self.vault.save("provider-gmail",record)
        self.assertEqual(self.service.token("gmail"),"private_access")
        self.assertIn(b"grant_type=refresh_token",self.transport.requests[-1][3])
        store=WorkStore(Path(self.temp.name)/"work");job=store.create("read account",connected_provider="gmail")
        runtime=WorkRuntime(store,ScriptedModel(calls(tool("connected_read",operation="list_messages",resource="")),finish),oauth_service=self.service)
        runtime.run(store.claim())
        self.assertEqual(store.get(job["id"])["status"],"delivered")
        with self.assertRaises(ValueError):store.create("both",connected_provider="gmail",network_allowed=True)
        with self.assertRaises(ValueError):store.create("leak",parent_id=job["id"],network_allowed=True)
        with self.assertRaises(ValueError):store.create("other",parent_id=job["id"],connected_provider="drive")
        self.assertNotIn("private_access",json.dumps(store.get(job["id"])))

    def test_reconnect_and_disconnect_invalidate_stale_callbacks_and_readers(self):
        self.connect("gmail")
        old=self.service.connection_id("gmail")
        reader=self.service.reader("gmail")
        state=parse_qs(urlsplit(self.service.begin("gmail","csrf")).query)["state"][0]
        self.service.disconnect("gmail",expected_id=old)
        with self.assertRaises(ValueError):
            self.service.finish(state,"old-code","csrf")
        self.connect("gmail")
        self.assertNotEqual(old,self.service.connection_id("gmail"))
        with self.assertRaises(ValueError):
            reader.read("list_messages","")
        with self.assertRaises(ValueError):
            self.service.disconnect("gmail",expected_id=old,revoke=True)
        self.assertEqual(self.service.token("gmail"),"private_access")

    def test_disconnect_during_exchange_cannot_restore_removed_consent(self):
        from unittest.mock import patch
        self.connect("drive")
        state=parse_qs(urlsplit(self.service.begin("drive","csrf")).query)["state"][0]
        exchange=self.service._exchange
        def concurrent_exchange(*args):
            value=exchange(*args)
            self.service.disconnect("drive")
            return value
        with patch.object(self.service,"_exchange",side_effect=concurrent_exchange):
            with self.assertRaises(ValueError):
                self.service.finish(state,"code","csrf")
        with self.assertRaises(RuntimeError):
            self.service.token("drive")

    def test_provider_revocation_and_failure_are_distinct(self):
        from unittest.mock import patch
        for name, url in [("gmail","https://oauth2.googleapis.com/revoke"),
                          ("calendar","https://oauth2.googleapis.com/revoke"),
                          ("drive","https://oauth2.googleapis.com/revoke"),
                          ("notion","https://api.notion.com/v1/oauth/revoke"),
                          ("slack","https://slack.com/api/auth.revoke")]:
            self.connect(name)
            current=self.service.connection_id(name)
            reply={"ok":True,"revoked":True} if name=="slack" else {"confirmed":True}
            with patch.object(self.transport,"request",return_value=reply) as post:
                result=self.service.disconnect(name,expected_id=current,revoke=True)
                self.assertEqual(result["revocation"],"accepted")
                self.assertEqual(post.call_args.args[1],url)
                self.assertNotIn("private",json.dumps(result))
                if name=="gmail":self.assertEqual(post.call_args.args[3],b"token=private_refresh")
                if name=="notion":self.assertEqual(json.loads(post.call_args.args[3]),{"token":"private_access"})
                if name=="slack":self.assertEqual(post.call_args.args[2]["Authorization"],"Bearer slack_secret")
            with self.assertRaises(RuntimeError):
                self.service.token(name)
        self.connect("slack")
        with patch.object(self.transport,"request",return_value={"ok":True,"revoked":False}):
            self.assertEqual(self.service.disconnect("slack",revoke=True)["revocation"],"unconfirmed")
        self.connect("gmail")
        with patch.object(self.transport,"request",side_effect=TimeoutError):
            self.assertEqual(self.service.disconnect("gmail",revoke=True)["revocation"],"unconfirmed")
        self.assertIsNone(self.vault.read("provider-gmail"))
        self.connect("microsoft")
        with self.assertRaises(ValueError):
            self.service.disconnect("microsoft",revoke=True)
        self.assertEqual(self.service.disconnect("microsoft")["revocation"],"not_requested")
